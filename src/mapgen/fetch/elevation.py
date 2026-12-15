"""1 m DEM / DSM from the keyless LINZ ``nz-elevation`` bucket.

The bucket has a static STAC catalogue: catalog.json links to one collection
per survey and kind (``<region>/<survey>/dem_1m/2193/collection.json``), and
each collection links to items, one per Cloud-Optimised GeoTIFF tile.

Items are named after the LINZ Topo50 tile grid (e.g. ``CE17_10000_0301``), so
the tiles covering a bbox are worked out from their names before any item JSON
is fetched. Only the window covering the area is read from each COG.

Surveys are used newest (by year) first, and among surveys of the same year the
smallest extent first (city surveys are denser than regional ones). Later
surveys only fill pixels the first leaves empty. The national composite is last.

Data: Toitū Te Whenua LINZ and the survey's licensor (see dem.json), CC BY 4.0.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import numpy as np
import rasterio
import requests
from rasterio.transform import array_bounds, from_origin
from rasterio.warp import Resampling, reproject
from rasterio.windows import from_bounds

from mapgen.area import NZTM, Area
from mapgen.cache import Workspace, atomic_write_json, session
from mapgen.fetch.osm import Sleep, request_with_retry

log = logging.getLogger(__name__)

CATALOG_URL = "https://nz-elevation.s3.ap-southeast-2.amazonaws.com/catalog.json"
NODATA = -9999.0
WORKERS = 8
STAC_MAX_AGE_S = 7 * 86400  # catalog/collection listings are refetched after this
GDAL_ENV = {
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif,.tiff",
    "GDAL_HTTP_MAX_RETRY": "4",
    "GDAL_HTTP_RETRY_DELAY": "2",
}

# LINZ Topo50 sheet grid (as used by linz/basemaps MapSheet): sheets are
# 24 km wide and 36 km tall from this origin. Sheet codes are two letters
# (alphabet without I and O, row + 16) and a two-digit column number.
SHEET_W, SHEET_H = 24_000, 36_000
ORIGIN_X, ORIGIN_Y = 988_000, 6_234_000
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
TILE_NAME = re.compile(r"^([A-Z]{2}\d{2})_(\d+)_(\d+)$")

JsonGetter = Callable[[str], dict[str, Any]]


@dataclass(frozen=True)
class Collection:
    url: str
    title: str
    bbox: tuple[float, float, float, float]  # lon/lat
    end: str  # ISO date the survey ended
    national: bool
    providers: tuple[str, ...]
    item_hrefs: tuple[str, ...]


def sheet_code(row: int, col: int) -> str:
    code = row + 16
    return f"{LETTERS[code // len(LETTERS)]}{LETTERS[code % len(LETTERS)]}{col:02d}"


def tile_names(scale: int, bbox: tuple[float, float, float, float]) -> set[tuple[str, int, int]]:
    """(sheet, row, col) of the Topo50-grid tiles at ``scale`` covering an NZTM bbox."""
    per_side = 50_000 // scale
    tw, th = SHEET_W / per_side, SHEET_H / per_side
    minx, miny, maxx, maxy = bbox
    gc0, gc1 = math.floor((minx - ORIGIN_X) / tw), math.floor((maxx - ORIGIN_X) / tw)
    gr0, gr1 = math.floor((ORIGIN_Y - maxy) / th), math.floor((ORIGIN_Y - miny) / th)
    names = set()
    for gr in range(gr0, gr1 + 1):
        for gc in range(gc0, gc1 + 1):
            sheet = sheet_code(gr // per_side, gc // per_side)
            names.add((sheet, gr % per_side + 1, gc % per_side + 1))
    return names


def parse_tile_name(name: str) -> tuple[int, tuple[str, int, int]] | None:
    """'CE17_10000_0301' -> (10000, ('CE17', 3, 1)); None if not a grid name."""
    m = TILE_NAME.match(name)
    if not m or len(m.group(3)) % 2:
        return None
    digits = m.group(3)
    half = len(digits) // 2
    return int(m.group(2)), (m.group(1), int(digits[:half]), int(digits[half:]))


def _intersects(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _json_getter(folder: Path, http: requests.Session, sleep: Sleep = time.sleep) -> JsonGetter:
    """GET JSON (with retries), cached on disk by URL path.

    Item JSONs never change in place. catalog.json and the collection JSONs
    gain links when LINZ publishes a survey, so they are fetched again once
    older than STAC_MAX_AGE_S; if that fails (offline), the cached copy is used.
    """
    prefix = CATALOG_URL.rsplit("/", 1)[0] + "/"

    def get(url: str) -> dict[str, Any]:
        rel = url[len(prefix) :] if url.startswith(prefix) else re.sub(r"\W+", "_", url)
        path = folder / "stac" / rel
        cached: dict[str, Any] | None = None
        if path.exists():
            try:
                cached = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                log.warning("STAC cache %s is unreadable; fetching it again", rel)
        listing = rel == "catalog.json" or rel.endswith("collection.json")
        if cached is not None and (
            not listing or time.time() - path.stat().st_mtime < STAC_MAX_AGE_S
        ):
            return cached
        try:
            resp = request_with_retry(
                http, "GET", url, what=f"STAC {rel}", retries=2, sleep=sleep, timeout=60
            )
            data: dict[str, Any] = resp.json()
        except (RuntimeError, ValueError) as err:
            if cached is None:
                raise
            log.warning("STAC %s: refresh failed (%s); using the cached copy", rel, err)
            return cached
        atomic_write_json(path, data)
        return data

    return get


def _collection(url: str, data: dict[str, Any]) -> Collection:
    bbox = data["extent"]["spatial"]["bbox"][0]
    interval = data["extent"]["temporal"]["interval"][0]
    return Collection(
        url=url,
        title=str(data.get("title", "")),
        bbox=(bbox[0], bbox[1], bbox[2], bbox[3]),
        end=str(interval[1] or interval[0] or ""),
        national="/new-zealand/" in url,
        providers=tuple(
            f"{p.get('name')} ({', '.join(p.get('roles', []))})" for p in data.get("providers", [])
        ),
        item_hrefs=tuple(
            urljoin(url, link["href"]) for link in data.get("links", []) if link["rel"] == "item"
        ),
    )


def find_collections(
    get: JsonGetter, kind: str, bbox_wgs84: tuple[float, float, float, float]
) -> list[Collection]:
    """Collections of ``kind`` (dem/dsm) whose extent overlaps the bbox, best first."""
    catalog = get(CATALOG_URL)
    urls = [
        urljoin(CATALOG_URL, link["href"])
        for link in catalog.get("links", [])
        if link.get("rel") == "child" and f"/{kind}_1m/" in link.get("href", "")
    ]
    with ThreadPoolExecutor(WORKERS) as pool:
        collections = [_collection(u, d) for u, d in zip(urls, pool.map(get, urls), strict=True)]
    hits = [c for c in collections if _intersects(c.bbox, bbox_wgs84)]
    # Specific surveys before the national composite, then newest year first, then
    # the smallest extent (a city survey is usually denser than a regional one).
    hits.sort(key=lambda c: (c.bbox[2] - c.bbox[0]) * (c.bbox[3] - c.bbox[1]))
    hits.sort(key=lambda c: c.end[:4], reverse=True)
    hits.sort(key=lambda c: c.national)
    return hits


def candidate_items(collection: Collection, bbox: tuple[float, float, float, float]) -> list[str]:
    """Item URLs whose tile name says they may cover the NZTM bbox."""
    parsed = [
        (href, parse_tile_name(href.rsplit("/", 1)[-1].removesuffix(".json")))
        for href in collection.item_hrefs
    ]
    if not parsed or any(p is None for _, p in parsed):
        return list(collection.item_hrefs)  # unknown naming: check every item's bbox
    wanted: dict[int, set[tuple[str, int, int]]] = {}
    hits = []
    for href, p in parsed:
        assert p is not None
        scale, name = p
        if scale not in wanted:
            wanted[scale] = tile_names(scale, bbox)
        if name in wanted[scale]:
            hits.append(href)
    return hits


def _asset_urls(
    get: JsonGetter, item_urls: Iterable[str], bbox_wgs84: tuple[float, ...]
) -> list[str]:
    urls = []
    for item_url in item_urls:
        item = get(item_url)
        if not _intersects(tuple(item["bbox"]), bbox_wgs84):
            continue
        for asset in item.get("assets", {}).values():
            if "image/tiff" in asset.get("type", ""):
                urls.append(urljoin(item_url, asset["href"]))
    return urls


def raster_path(url: str) -> str:
    """GDAL path for a COG URL (read over HTTP range requests)."""
    return f"/vsicurl/{url}" if url.startswith("http") else url


def _read_into(url: str, dest: np.ndarray, transform: Any) -> None:
    """Read the part of a COG under dest's grid and fill dest's empty pixels."""
    bounds = array_bounds(*dest.shape, transform)
    with rasterio.open(raster_path(url)) as src:
        window = from_bounds(*bounds, transform=src.transform).round_offsets().round_lengths()
        nodata = src.nodata if src.nodata is not None else NODATA
        data = src.read(1, window=window, boundless=True, fill_value=nodata)
        part = np.full(dest.shape, NODATA, dtype=np.float32)
        reproject(
            data,
            part,
            src_transform=src.window_transform(window),
            src_crs=src.crs,
            src_nodata=nodata,
            dst_transform=transform,
            dst_crs=NZTM,
            dst_nodata=NODATA,
            resampling=Resampling.bilinear,
        )
    fill = (dest == NODATA) & (part != NODATA)
    dest[fill] = part[fill]


def fetch_dem(
    area: Area,
    ws: Workspace,
    kind: str = "dem",
    *,
    http: requests.Session | None = None,
    force: bool = False,
) -> Path:
    """1 m elevation GeoTIFF (float32, EPSG:2193) over the buffered bbox.

    ``kind`` is "dem" (bare ground) or "dsm" (surface: buildings and trees).
    Writes ``<kind>.tif`` and ``<kind>.json`` (sources, for attribution).
    """
    if kind not in ("dem", "dsm"):
        raise ValueError(f"kind must be 'dem' or 'dsm', not {kind!r}")
    folder = ws.cache("elevation")
    out = folder / f"{kind}.tif"
    if out.exists() and not force:
        return out
    get = _json_getter(folder, http or session())
    bbox_wgs84 = area.bbox_wgs84()
    minx, miny, maxx, maxy = area.buffered_bbox
    left, top = math.floor(minx), math.ceil(maxy)
    width, height = math.ceil(maxx) - left, top - math.floor(miny)
    transform = from_origin(left, top, 1.0, 1.0)
    dem = np.full((height, width), NODATA, dtype=np.float32)
    used = []
    with rasterio.Env(**GDAL_ENV):
        for coll in find_collections(get, kind, bbox_wgs84):
            assets = _asset_urls(get, candidate_items(coll, area.buffered_bbox), bbox_wgs84)
            if not assets:
                continue
            before = int((dem == NODATA).sum())
            for url in assets:
                _read_into(url, dem, transform)
            filled = before - int((dem == NODATA).sum())
            if filled:
                used.append(
                    {
                        "collection": coll.url,
                        "title": coll.title,
                        "end": coll.end,
                        "providers": list(coll.providers),
                        "tiles": assets,
                        "pixels": filled,
                    }
                )
                log.info("%s: %s filled %d pixels", kind, coll.title, filled)
            if not (dem == NODATA).any():
                break
    if not used:
        raise RuntimeError(f"no nz-elevation {kind} covers area {area.name}")
    missing = int((dem == NODATA).sum())
    if missing:
        log.warning("%s: %d pixels have no data", kind, missing)
    tmp = out.with_name(f"{kind}.part.tif")
    with rasterio.open(
        tmp,
        "w",
        driver="GTiff",
        width=width,
        height=height,
        count=1,
        dtype="float32",
        crs=NZTM,
        transform=transform,
        nodata=NODATA,
        tiled=True,
        compress="deflate",
        num_threads="ALL_CPUS",
        predictor=3,
    ) as dst:
        dst.write(dem, 1)
    meta = {
        "kind": kind,
        "bbox": [left, top - height, left + width, top],
        "missing": missing,
        "sources": used,
    }
    # The sources first: a crash then leaves no <kind>.tif, never one without credits.
    atomic_write_json(out.with_suffix(".json"), meta, indent=1)
    tmp.replace(out)
    return out

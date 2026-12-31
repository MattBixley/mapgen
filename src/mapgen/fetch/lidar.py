"""Find and download the OpenTopography lidar tiles that cover an area.

OpenTopography serves LINZ point clouds from a public bucket, no key needed:

1. otCatalog (bbox search) names the dataset, unless the area file sets one.
   The catalogue is only asked when needed: a dataset the area names and whose
   metadata is already cached is used offline. Good cached metadata is never
   replaced by the empty stub used when the catalogue is unreachable.
2. ``<NAME>_TileIndex.zip`` (a zipped shapefile, EPSG:2193) lists every tile
   with its bounds, ``file_name`` and download ``URL``.
3. The tiles that touch the buffered bbox are downloaded into the lidar cache,
   one folder per dataset (lidar/tiles/<dataset>/).

Dataset metadata (name, DOI, temporal coverage, citation) is saved as JSON
next to the tiles, for the map's credits.
"""

from __future__ import annotations

import html
import json
import logging
import re
import time
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import geopandas as gpd
import requests
import shapely
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

from mapgen.area import NZTM, Area
from mapgen.cache import TIMEOUT_S, Workspace, atomic_write_json, download, session
from mapgen.fetch.osm import Sleep, request_with_retry

log = logging.getLogger(__name__)

CATALOG_URL = "https://portal.opentopography.org/API/otCatalog"
BULK_URL = "https://opentopography.s3.sdsc.edu/pc-bulk"
LICENCE = "CC BY 4.0"
METADATA_FILE = "dataset.json"
TILES_DIR = "tiles"  # tiles go in lidar/tiles/<dataset>/: names repeat across surveys


@dataclass(frozen=True)
class LidarFetch:
    tiles: list[Path]
    dataset: str  # OpenTopography short name, e.g. NZ21_Dunedin
    metadata: Path  # JSON with name, DOI, temporal coverage, citation, licence
    footprint: BaseGeometry | None = None  # NZTM outline of the tiles


def query_catalog(
    bbox_wgs84: tuple[float, float, float, float],
    *,
    http: requests.Session | None = None,
    retries: int = 3,
    sleep: Sleep = time.sleep,
) -> list[dict[str, Any]]:
    """Point-cloud datasets on OpenTopography that overlap the bbox (no key).

    Retries connection errors and 429/5xx; raises RuntimeError when the
    catalogue stays unreachable or does not answer JSON.
    """
    minx, miny, maxx, maxy = bbox_wgs84
    params = {
        "productFormat": "PointCloud",
        "minx": f"{minx:.6f}",
        "miny": f"{miny:.6f}",
        "maxx": f"{maxx:.6f}",
        "maxy": f"{maxy:.6f}",
        "detail": "true",
        "outputFormat": "json",
    }
    client = http or session()
    resp = request_with_retry(
        client,
        "GET",
        CATALOG_URL,
        what="OpenTopography catalogue",
        retries=retries,
        sleep=sleep,
        params=params,
        timeout=TIMEOUT_S,
    )
    try:
        data = resp.json()
    except ValueError:
        raise RuntimeError("OpenTopography catalogue: reply was not JSON") from None
    out: list[dict[str, Any]] = []
    for item in data.get("Datasets", []):
        ds = item.get("Dataset", item)
        if isinstance(ds, dict) and ds.get("alternateName"):
            out.append(ds)
    return out


def _area_km2(ds: dict[str, Any]) -> float:
    for prop in ds.get("spatialCoverage", {}).get("variableMeasured", []):
        if prop.get("name") == "Area":
            match = re.match(r"\s*([\d.]+)", str(prop.get("value", "")))
            if match:
                return float(match.group(1))
    return float("inf")


def _start_year(ds: dict[str, Any]) -> int:
    match = re.match(r"\s*(\d{4})", str(ds.get("temporalCoverage", "")))
    return int(match.group(1)) if match else 0


def choose_dataset(datasets: list[dict[str, Any]], wanted: str | None = None) -> dict[str, Any]:
    """Pick the dataset to use.

    If the area names one, that one (it must be in the catalog result, or a
    stub is returned so a known name still works offline from the catalog).
    Otherwise the newest capture year, and within a year the smallest survey:
    small surveys are city captures, which are denser than regional ones.
    """
    if wanted:
        for ds in datasets:
            if ds.get("alternateName") == wanted:
                return ds
        return {"alternateName": wanted}
    if not datasets:
        raise LookupError(
            "no OpenTopography point cloud covers this area: set the lidar source to none in the "
            "area file, or build with --no-lidar"
        )
    return sorted(datasets, key=lambda d: (-_start_year(d), _area_km2(d)))[0]


def dataset_metadata(ds: dict[str, Any]) -> dict[str, Any]:
    """The fields the map credits need, with HTML entities decoded."""

    def text(key: str) -> str:
        return html.unescape(str(ds.get(key, "") or ""))

    ident = ds.get("identifier")
    return {
        "dataset": ds["alternateName"],
        "name": text("name"),
        "doi": text("url"),
        "opentopo_id": ident.get("value", "") if isinstance(ident, dict) else "",
        "temporal_coverage": text("temporalCoverage"),
        "date_created": text("dateCreated"),
        "citation": text("citation"),
        "description": text("description"),
        "licence": LICENCE,
        "source": "OpenTopography / Toitū Te Whenua LINZ",
    }


def _good_metadata(meta: dict[str, Any] | None, dataset: str | None = None) -> bool:
    """Metadata from a real catalogue entry (not the offline stub), for ``dataset`` if given."""
    if not meta or not meta.get("name") or not meta.get("dataset"):
        return False
    return dataset is None or meta["dataset"] == dataset


def _read_metadata(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def resolve_dataset(
    area: Area,
    cached: dict[str, Any] | None,
    *,
    http: requests.Session,
    refresh: bool = False,
    sleep: Sleep = time.sleep,
) -> dict[str, Any]:
    """Metadata of the dataset to use, asking the catalogue only when needed.

    - A dataset the area names, with good cached metadata: no network.
    - Otherwise the catalogue (with retries). If it is unreachable and the area
      names a dataset, the cached metadata (or a stub) is used, so a rebuild
      works offline. Unnamed datasets need the catalogue.
    - Good metadata is never replaced by a stub.
    """
    wanted = area.lidar.dataset
    if wanted and not refresh and cached is not None and _good_metadata(cached, wanted):
        return cached
    try:
        catalog = query_catalog(area.bbox_wgs84(buffered=True), http=http, sleep=sleep)
    except RuntimeError as err:
        if not wanted:
            # Offline rebuild of an area that names no dataset: the dataset
            # chosen last time (with its tiles cached) is still the best guess.
            if cached is not None and _good_metadata(cached):
                log.warning("lidar: %s; using cached dataset %s", err, cached["dataset"])
                return cached
            raise
        log.warning("lidar: %s; using dataset %s without catalogue metadata", err, wanted)
        catalog = []
    meta = dataset_metadata(choose_dataset(catalog, wanted))
    if cached is not None and not _good_metadata(meta) and _good_metadata(cached, meta["dataset"]):
        return cached  # keep the real citation rather than the stub
    return meta


def select_tiles(
    index: gpd.GeoDataFrame, bbox: tuple[float, float, float, float]
) -> tuple[list[str], BaseGeometry]:
    """URLs of the tiles whose footprint intersects the bbox (NZTM), and their joint outline."""
    if index.crs is not None and index.crs.to_epsg() != 2193:
        index = index.to_crs(NZTM)
    hits = index[index.intersects(box(*bbox))]
    outline = shapely.union_all(shapely.make_valid(shapely.force_2d(hits.geometry.to_numpy())))
    return sorted(str(u) for u in hits["URL"]), outline


def _migrate_flat_tiles(
    folder: Path, tile_dir: Path, cached: dict[str, Any] | None, urls: list[str]
) -> None:
    """Move tiles from the old flat cache (lidar/<file>.laz) into tile_dir.

    LINZ tile names hold only sheet, year and tile, so two surveys can share a
    name: a flat tile is moved only when the cached metadata says it was
    downloaded for this same dataset. Flat tiles that can't be attributed are
    deleted; they would never be used again.
    """
    flat = sorted(folder.glob("*.laz"))
    if not flat:
        return
    tile_dir.mkdir(parents=True, exist_ok=True)
    ours = set()
    if cached is not None and cached.get("dataset") == tile_dir.name:
        ours = {str(t) for t in cached.get("tiles", [])}
    wanted = {u.rsplit("/", 1)[-1] for u in urls}
    moved = 0
    for tile in flat:
        if tile.name in ours and tile.name in wanted and not (tile_dir / tile.name).exists():
            tile.replace(tile_dir / tile.name)
            moved += 1
        else:
            tile.unlink()
    log.info(
        "lidar: moved %d cached tiles to %s, dropped %d", moved, tile_dir.name, len(flat) - moved
    )


def fetch_lidar(
    area: Area,
    ws: Workspace,
    *,
    http: requests.Session | None = None,
    force: bool = False,
    sleep: Sleep = time.sleep,
) -> LidarFetch:
    """Download the lidar tiles covering area.buffered_bbox (cached).

    Tiles are cached per dataset (lidar/tiles/<dataset>/), because LINZ tile
    names hold only sheet, year and tile: two surveys of the same year over
    the same sheet share names. ``force`` asks the catalogue again and
    re-downloads the tile index; tiles already downloaded for this dataset are
    kept (``mapgen build --refresh`` empties the whole lidar cache instead).
    """
    client = http or session()
    folder = ws.cache("lidar")
    meta_path = folder / METADATA_FILE

    if area.lidar.source != "opentopography":
        raise ValueError(f"lidar source {area.lidar.source!r} is not supported")

    cached = _read_metadata(meta_path)
    meta = resolve_dataset(area, cached, http=client, refresh=force, sleep=sleep)
    name = str(meta["dataset"])

    index_zip = download(
        f"{BULK_URL}/{name}/{name}_TileIndex.zip",
        folder / f"{name}_TileIndex.zip",
        http=client,
        force=force,
    )
    with warnings.catch_warnings():
        # The OpenTopography index is "Measured 3D Polygon"; GDAL drops the M.
        warnings.filterwarnings("ignore", message="Measured")
        index = gpd.read_file(f"zip://{index_zip.resolve()}")
    urls, footprint = select_tiles(index, area.buffered_bbox)
    if not urls:
        raise LookupError(f"{name}: no tiles intersect the area bbox")

    tile_dir = folder / TILES_DIR / name
    _migrate_flat_tiles(folder, tile_dir, cached, urls)
    tiles = [download(url, tile_dir / url.rsplit("/", 1)[-1], http=client) for url in urls]
    meta = {**meta, "tiles": [t.name for t in tiles]}
    atomic_write_json(meta_path, meta, indent=2)
    return LidarFetch(tiles=tiles, dataset=name, metadata=meta_path, footprint=footprint)

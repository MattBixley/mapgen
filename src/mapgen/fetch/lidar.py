"""Find and download the OpenTopography lidar tiles that cover an area.

OpenTopography serves LINZ point clouds from a public bucket, no key needed:

1. otCatalog (bbox search) names the dataset, unless the area file sets one.
2. ``<NAME>_TileIndex.zip`` (a zipped shapefile, EPSG:2193) lists every tile
   with its bounds, ``file_name`` and download ``URL``.
3. The tiles that touch the buffered bbox are downloaded into the lidar cache.

Dataset metadata (name, DOI, temporal coverage, citation) is saved as JSON
next to the tiles, for the map's credits.
"""

from __future__ import annotations

import html
import json
import re
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import geopandas as gpd
import requests
from shapely.geometry import box

from mapgen.area import NZTM, Area
from mapgen.cache import TIMEOUT_S, Workspace, download, session

CATALOG_URL = "https://portal.opentopography.org/API/otCatalog"
BULK_URL = "https://opentopography.s3.sdsc.edu/pc-bulk"
LICENCE = "CC BY 4.0"
METADATA_FILE = "dataset.json"


@dataclass(frozen=True)
class LidarFetch:
    tiles: list[Path]
    dataset: str  # OpenTopography short name, e.g. NZ21_Dunedin
    metadata: Path  # JSON with name, DOI, temporal coverage, citation, licence


def query_catalog(
    bbox_wgs84: tuple[float, float, float, float],
    *,
    http: requests.Session | None = None,
) -> list[dict[str, Any]]:
    """Point-cloud datasets on OpenTopography that overlap the bbox (no key)."""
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
    resp = client.get(CATALOG_URL, params=params, timeout=TIMEOUT_S)
    resp.raise_for_status()
    data = resp.json()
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
        raise LookupError("no OpenTopography point cloud covers this area (see PLAN.md M6)")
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


def select_tiles(index: gpd.GeoDataFrame, bbox: tuple[float, float, float, float]) -> list[str]:
    """URLs of tiles whose footprint intersects the bbox (NZTM)."""
    if index.crs is not None and index.crs.to_epsg() != 2193:
        index = index.to_crs(NZTM)
    hits = index[index.intersects(box(*bbox))]
    return sorted(str(u) for u in hits["URL"])


def fetch_lidar(area: Area, ws: Workspace, *, http: requests.Session | None = None) -> LidarFetch:
    """Download the lidar tiles covering area.buffered_bbox (cached)."""
    client = http or session()
    folder = ws.cache("lidar")
    meta_path = folder / METADATA_FILE

    if area.lidar.source != "opentopography":
        raise ValueError(f"lidar source {area.lidar.source!r} is not supported")

    catalog = query_catalog(area.bbox_wgs84(buffered=True), http=client)
    ds = choose_dataset(catalog, area.lidar.dataset)
    name = str(ds["alternateName"])
    meta = dataset_metadata(ds)
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")

    index_zip = download(
        f"{BULK_URL}/{name}/{name}_TileIndex.zip", folder / f"{name}_TileIndex.zip", http=client
    )
    with warnings.catch_warnings():
        # The OpenTopography index is "Measured 3D Polygon"; GDAL drops the M.
        warnings.filterwarnings("ignore", message="Measured")
        index = gpd.read_file(f"zip://{index_zip.resolve()}")
    urls = select_tiles(index, area.buffered_bbox)
    if not urls:
        raise LookupError(f"{name}: no tiles intersect the area bbox")

    tiles = [download(url, folder / url.rsplit("/", 1)[-1], http=client) for url in urls]
    meta["tiles"] = [t.name for t in tiles]
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
    return LidarFetch(tiles=tiles, dataset=name, metadata=meta_path)

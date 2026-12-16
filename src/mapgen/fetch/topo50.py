"""LINZ Topo50 (1:50k topographic map data) as shapefiles for an area.

Topo50 is too coarse (about +-22 m) for sprint maps, but useful as reference
or for forest/rural maps. Each non-empty layer is fetched over WFS, clipped
to the buffered area and written to output/<area>/topo50/<name>.shp, plus
one topo50.gpkg holding every layer.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import geopandas as gpd
import requests
import yaml
from shapely.geometry import box

from mapgen.area import NZTM, Area
from mapgen.cache import Workspace, atomic_write_json, session
from mapgen.fetch.lds import _get_features
from mapgen.fetch.osm import Sleep
from mapgen.resources import CONFIG_DIR

log = logging.getLogger(__name__)

TOPO50_LAYERS = CONFIG_DIR / "topo50_layers.yaml"
CREDIT = "Topo50 map data: LINZ (CC BY 4.0)"

Fetcher = Callable[[int, tuple[float, float, float, float]], list[dict[str, Any]]]


@dataclass(frozen=True)
class Topo50Export:
    folder: Path
    gpkg: Path | None
    counts: dict[str, int]  # non-empty layers only


def load_topo50_layers(path: Path = TOPO50_LAYERS) -> dict[str, int]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {str(name): int(layer_id) for name, layer_id in data.items()}


def _cached_fetcher(ws: Workspace, http: requests.Session, sleep: Sleep, force: bool) -> Fetcher:
    folder = ws.cache("topo50")

    def fetch(layer_id: int, bbox: tuple[float, float, float, float]) -> list[dict[str, Any]]:
        raw = folder / f"layer-{layer_id}.geojson"
        if force or not raw.exists():
            feats = _get_features(layer_id, bbox, http, sleep)
            atomic_write_json(raw, {"type": "FeatureCollection", "features": feats})
        features: list[dict[str, Any]] = json.loads(raw.read_text(encoding="utf-8"))["features"]
        return features

    return fetch


def export_topo50(
    area: Area,
    ws: Workspace,
    layers: Mapping[str, int] | None = None,
    *,
    fetcher: Fetcher | None = None,
    http: requests.Session | None = None,
    force: bool = False,
    workers: int = 6,
    sleep: Sleep = time.sleep,
) -> Topo50Export:
    layers = dict(layers if layers is not None else load_topo50_layers())
    fetch = fetcher or _cached_fetcher(ws, http or session(), sleep, force)
    bbox = area.buffered_bbox
    clip = box(*bbox)
    out = ws.output / "topo50"
    out.mkdir(parents=True, exist_ok=True)
    gpkg = out / "topo50.gpkg"

    # Fetch first: a network failure must leave the previous export in place.
    with ThreadPoolExecutor(workers) as pool:
        results = dict(
            zip(layers, pool.map(lambda i: fetch(i, bbox), layers.values()), strict=True)
        )
    for old in out.iterdir():  # a re-run replaces the previous export
        if old.suffix in (".gpkg", ".shp", ".shx", ".dbf", ".prj", ".cpg"):
            old.unlink()

    counts: dict[str, int] = {}
    for name, feats in results.items():
        feats = [f for f in feats if f.get("geometry")]
        if not feats:
            continue
        frame = gpd.GeoDataFrame.from_features(feats, crs=NZTM).clip(clip)
        frame = frame[~frame.geometry.is_empty]
        if frame.empty:
            continue
        # Shapefiles hold one geometry type; clipping can mix e.g. Polygon/MultiPolygon.
        frame = frame.explode(index_parts=False).reset_index(drop=True)
        for kind, part in frame.groupby(frame.geom_type):
            suffix = "" if frame.geom_type.nunique() == 1 else f"_{str(kind).lower()}"
            part.to_file(out / f"{name}{suffix}.shp", driver="ESRI Shapefile", engine="pyogrio")
        frame.to_file(gpkg, layer=name, driver="GPKG")
        counts[name] = len(frame)
        log.info("topo50 %s: %d features", name, len(frame))
    return Topo50Export(out, gpkg if counts else None, counts)

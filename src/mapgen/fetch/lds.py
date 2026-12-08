"""LINZ Data Service (LDS) vector layers via WFS 2.0.

The key goes in the URL path (``/services;key=KEY/wfs``), so it is kept out of
every error message, log line and cached filename. Features come back in NZTM.

Data: Toitū Te Whenua LINZ, CC BY 4.0.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import geopandas as gpd
import requests
from dotenv import load_dotenv

from mapgen.area import NZTM, Area
from mapgen.cache import Workspace, env_key, session
from mapgen.fetch.osm import Sleep, request_with_retry

log = logging.getLogger(__name__)

WFS_URL = "https://data.linz.govt.nz/services;key={key}/wfs"
KEY_VAR = "LINZ_LDS_KEY"
PAGE_SIZE = 1000

BUILDINGS_LAYER = 101290  # NZ Building Outlines (checked current Dec 2026)
BUILDING_COLUMNS = (
    "building_id",
    "name",
    "use",
    "suburb_locality",
    "capture_method",
    "capture_source_name",
    "capture_source_from",
    "capture_source_to",
    "last_modified",
)


def _lds_key() -> str:
    load_dotenv(Path.cwd() / ".env")
    return env_key(KEY_VAR)


def wfs_params(
    layer_id: int, bbox: tuple[float, float, float, float], start: int
) -> dict[str, str]:
    """GetFeature parameters. NZTM in WFS 2.0 is northing,easting axis order."""
    minx, miny, maxx, maxy = bbox
    return {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": f"layer-{layer_id}",
        "outputFormat": "application/json",
        "srsName": NZTM,
        "bbox": f"{miny},{minx},{maxy},{maxx},urn:ogc:def:crs:EPSG::2193",
        "count": str(PAGE_SIZE),
        "startIndex": str(start),
    }


def _get_features(
    layer_id: int,
    bbox: tuple[float, float, float, float],
    http: requests.Session,
    sleep: Sleep,
) -> list[dict[str, Any]]:
    url = WFS_URL.format(key=_lds_key())
    features: list[dict[str, Any]] = []
    start = 0
    while True:
        resp = request_with_retry(
            http,
            "GET",
            url,
            what=f"LDS WFS layer {layer_id}",
            params=wfs_params(layer_id, bbox, start),
            sleep=sleep,
        )
        try:
            page = resp.json()
        except ValueError:
            # WFS errors come back as XML with a 200; don't echo them (may hold the URL).
            raise RuntimeError(f"LDS WFS layer {layer_id}: response was not GeoJSON") from None
        batch = page.get("features") or []
        features.extend(batch)
        if len(batch) < PAGE_SIZE:
            return features
        start += len(batch)


def fetch_lds_layer(
    area: Area,
    ws: Workspace,
    layer_id: int,
    name: str,
    *,
    columns: Sequence[str] | None = None,
    http: requests.Session | None = None,
    force: bool = False,
    sleep: Sleep = time.sleep,
) -> Path:
    """Fetch one LDS layer over the buffered bbox into lds.gpkg as layer ``name``.

    ``columns`` limits the attributes kept (all are kept when None).
    """
    folder = ws.cache("lds")
    raw = folder / f"layer-{layer_id}.geojson"
    if force or not raw.exists():
        features = _get_features(layer_id, area.buffered_bbox, http or session(), sleep)
        tmp = raw.with_name(raw.name + ".part")
        tmp.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
        tmp.replace(raw)
    data = json.loads(raw.read_text())
    features = [f for f in data["features"] if f.get("geometry")]
    if features:
        frame = gpd.GeoDataFrame.from_features(features, crs=NZTM)
    else:
        frame = gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=NZTM)
    if columns is not None:
        frame = frame[[c for c in columns if c in frame.columns] + ["geometry"]]
    out = folder / "lds.gpkg"
    frame.to_file(out, layer=name, driver="GPKG")
    log.info("LDS layer %s: %d features -> %s:%s", layer_id, len(frame), out, name)
    return out


def fetch_buildings(
    area: Area,
    ws: Workspace,
    *,
    http: requests.Session | None = None,
    force: bool = False,
    sleep: Sleep = time.sleep,
) -> Path:
    """NZ Building Outlines over the buffered bbox, as layer ``buildings``."""
    return fetch_lds_layer(
        area,
        ws,
        BUILDINGS_LAYER,
        "buildings",
        columns=BUILDING_COLUMNS,
        http=http,
        force=force,
        sleep=sleep,
    )

"""LINZ Data Service (LDS) vector layers via WFS 2.0.

The key goes in the URL path (``/services;key=KEY/wfs``), so it is kept out of
every error message, log line and cached filename. Features come back in NZTM.

Data: Toitū Te Whenua LINZ, CC BY 4.0.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import geopandas as gpd
import requests
from dotenv import load_dotenv

from mapgen.area import NZTM, Area
from mapgen.cache import Workspace, atomic_write_json, env_key, fetch_pages, session
from mapgen.fetch.osm import Sleep, request_with_retry

log = logging.getLogger(__name__)

WFS_URL = "https://data.linz.govt.nz/services;key={key}/wfs"
KEY_VAR = "LINZ_LDS_KEY"
PAGE_SIZE = 1000
GPKG_NAME = "lds.gpkg"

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
    """Every feature in the bbox, page by page. Paging follows numberMatched
    when the server gives it, so a server page cap below PAGE_SIZE can't end
    the loop early; without it, a short page is the last one."""
    url = WFS_URL.format(key=_lds_key())

    def page(start: int) -> tuple[list[dict[str, Any]], bool]:
        resp = request_with_retry(
            http,
            "GET",
            url,
            what=f"LDS WFS layer {layer_id}",
            params=wfs_params(layer_id, bbox, start),
            sleep=sleep,
        )
        try:
            data = resp.json()
        except ValueError:
            # WFS errors come back as XML with a 200; don't echo them (may hold the URL).
            raise RuntimeError(f"LDS WFS layer {layer_id}: response was not GeoJSON") from None
        batch: list[dict[str, Any]] = data.get("features") or []
        matched = data.get("numberMatched")
        if isinstance(matched, int):  # WFS 2.0 may also say "unknown"
            return batch, start + len(batch) < matched
        return batch, len(batch) >= PAGE_SIZE

    return fetch_pages(page, f"LDS WFS layer {layer_id}")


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
    gpkg: Path | None = None,
) -> Path:
    """Fetch one LDS layer over the buffered bbox into lds.gpkg as layer ``name``.

    ``columns`` limits the attributes kept (all are kept when None). ``gpkg``
    writes to another GeoPackage (see :func:`fetch_lds`, which builds a fresh
    one per run).
    """
    folder = ws.cache("lds")
    raw = folder / f"layer-{layer_id}.geojson"
    if force or not raw.exists():
        features = _get_features(layer_id, area.buffered_bbox, http or session(), sleep)
        atomic_write_json(raw, {"type": "FeatureCollection", "features": features})
    data = json.loads(raw.read_text())
    features = [f for f in data["features"] if f.get("geometry")]
    if features:
        frame = gpd.GeoDataFrame.from_features(features, crs=NZTM)
    else:
        frame = gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=NZTM)
    if columns is not None:
        frame = frame[[c for c in columns if c in frame.columns] + ["geometry"]]
    out = gpkg if gpkg is not None else folder / GPKG_NAME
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
    gpkg: Path | None = None,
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
        gpkg=gpkg,
    )


@dataclass(frozen=True)
class LdsFetch:
    gpkg: Path
    skipped: list[str]  # "LINZ layer <id> (<name>) skipped: <reason>"


def fetch_lds(
    area: Area,
    ws: Workspace,
    extra: Sequence[tuple[int, str, Sequence[str] | None]] = (),
    *,
    http: requests.Session | None = None,
    force: bool = False,
    sleep: Sleep = time.sleep,
) -> LdsFetch:
    """Buildings plus the ``extra`` (id, name, columns) layers, in a lds.gpkg built fresh.

    The GeoPackage is written to ``lds.part.gpkg`` and renamed over lds.gpkg at
    the end, so it holds exactly this run's layers: none left over from an
    older config, and none for a layer whose fetch failed this time. A failed
    extra layer is skipped (the map still builds); buildings are required.
    """
    folder = ws.cache("lds")
    out = folder / GPKG_NAME
    part = folder / "lds.part.gpkg"
    part.unlink(missing_ok=True)
    client = http or session()
    fetch_buildings(area, ws, http=client, force=force, sleep=sleep, gpkg=part)
    skipped: list[str] = []
    for layer_id, name, columns in extra:
        try:
            fetch_lds_layer(
                area,
                ws,
                layer_id,
                name,
                columns=columns,
                http=client,
                force=force,
                sleep=sleep,
                gpkg=part,
            )
        except Exception as err:  # one bad layer shouldn't stop the map
            reason = f"LINZ layer {layer_id} ({name}) skipped: {err}"
            log.warning("%s", reason)
            skipped.append(reason)
    os.replace(part, out)
    return LdsFetch(out, skipped)

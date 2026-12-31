"""Magnetic declination from the BGS World Magnetic Model web service (no key)."""

from __future__ import annotations

import datetime as dt
import json
import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

import requests
from pyproj import Transformer

from mapgen.area import NZTM, Area
from mapgen.cache import Workspace, atomic_write_json, session

log = logging.getLogger(__name__)

BGS_URL = "https://geomag.bgs.ac.uk/web_service/GMModels/wmm/2025/"


def _find(data: Any, key: str) -> Any:
    """First value under ``key`` anywhere in nested JSON."""
    if isinstance(data, dict):
        if key in data:
            return data[key]
        for value in data.values():
            found = _find(value, key)
            if found is not None:
                return found
    elif isinstance(data, list):
        for value in data:
            found = _find(value, key)
            if found is not None:
                return found
    return None


def parse_declination(data: dict[str, Any]) -> float:
    found = _find(data, "declination")
    value = found.get("value") if isinstance(found, dict) else found
    if value is None:
        raise ValueError("no declination in the BGS response")
    return float(value)


def declination(
    lat: float,
    lon: float,
    *,
    date: dt.date | None = None,
    http: requests.Session | None = None,
) -> float:
    """Magnetic declination in degrees, east positive (WMM2025)."""
    params = {
        "latitude": f"{lat:.5f}",
        "longitude": f"{lon:.5f}",
        "altitude": "0",
        "date": (date or dt.date.today()).isoformat(),
        "format": "json",
    }
    resp = (http or session()).get(BGS_URL, params=params, timeout=30)
    resp.raise_for_status()
    return parse_declination(resp.json())


def with_declination(
    area: Area, ws: Workspace, *, refresh: bool = False, online: bool = True
) -> Area:
    """The area with its declination: from its YAML, else looked up once and cached.

    The value is kept in the area's cache because the printed frame, and so every
    download, turns with it: a new value each day would refetch everything.
    ``online=False`` reads the cache only, and returns the area unchanged without one.
    """
    if area.declination_deg is not None:
        return area
    path = ws.cache_root / area.name / "declination.json"
    bbox = list(area.bbox)
    if not refresh or not online:
        saved = _cached(path, bbox)
        if saved is not None:
            return replace(area, declination_deg=saved)
    if not online:
        return area
    minx, miny, maxx, maxy = area.bbox
    lon, lat = Transformer.from_crs(NZTM, "EPSG:4326", always_xy=True).transform(
        (minx + maxx) / 2, (miny + maxy) / 2
    )
    try:
        value = round(declination(lat, lon), 2)
    except (requests.RequestException, ValueError) as err:
        raise RuntimeError(
            f"area {area.name}: could not look up the magnetic declination ({err}). "
            "Try again, or set declination_deg in the area file."
        ) from err
    log.info("magnetic declination: %.2f degrees east (WMM2025, BGS)", value)
    today = dt.date.today().isoformat()
    atomic_write_json(path, {"bbox": bbox, "declination_deg": value, "date": today}, indent=1)
    return replace(area, declination_deg=value)


def _cached(path: Path, bbox: list[float]) -> float | None:
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        return float(saved["declination_deg"]) if saved["bbox"] == bbox else None
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as err:
        log.warning("ignoring unreadable %s: %s", path, err)
        return None

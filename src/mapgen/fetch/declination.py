"""Magnetic declination from the BGS World Magnetic Model web service (no key)."""

from __future__ import annotations

import datetime as dt
from typing import Any

import requests

from mapgen.cache import session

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

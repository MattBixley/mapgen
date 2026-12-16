"""OpenStreetMap features for an area, via the Overpass API.

One query fetches every tagged node, every way and every multipolygon relation
in the buffered bbox (a sprint area is small, so this is a few MB at most).
The raw JSON is cached; geometries are built in NZTM (EPSG:2193) and written to
``<cache>/osm/osm.gpkg`` with layers ``points``, ``lines`` and ``polygons``.

Data © OpenStreetMap contributors, ODbL.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import requests
import shapely
from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import linemerge, polygonize, unary_union

from mapgen.area import NZTM, WGS84, Area
from mapgen.cache import Workspace, atomic_write_json, session

log = logging.getLogger(__name__)

ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)
MAX_RETRY_AFTER_S = 120.0  # longest Retry-After wait honoured
OVERPASS_ROUNDS = 5  # each round tries every endpoint once
OVERPASS_BACKOFF_S = 10.0  # wait before round n: 10, 30, 90, 270 s
MAX_DATA_AGE_DAYS = 7  # older mirror data is used only if nothing fresher answers
RETRY_STATUS = frozenset({429, 502, 503, 504})
OVERPASS_TIMEOUT_S = 180

# Tag keys copied into their own columns. A colon is not handy in a column name,
# so "area:highway" becomes "area_highway".
COLUMN_KEYS = (
    "highway",
    "area:highway",
    "building",
    "barrier",
    "natural",
    "landuse",
    "leisure",
    "amenity",
    "man_made",
    "railway",
    "power",
    "surface",
    "access",
    "waterway",
    "layer",
    "area",
)

# Closed ways with these keys are areas (simplified from the OSM wiki area rules
# and the iD editor's areaKeys). Values listed in _LINE_VALUES stay lines.
_AREA_KEYS = frozenset(
    {
        "area:highway",
        "building",
        "building:part",
        "landuse",
        "leisure",
        "amenity",
        "natural",
        "man_made",
        "shop",
        "tourism",
        "historic",
        "military",
        "place",
        "craft",
        "office",
        "emergency",
        "golf",
        "parking",
        "playground",
        "water",
        "wetland",
        "boundary",
        "landcover",
        "public_transport",
        "aeroway",
        "power",
        "railway",
        "waterway",
        "roof",
        "indoor",
    }
)
_LINE_VALUES: Mapping[str, frozenset[str]] = {
    "natural": frozenset({"coastline", "cliff", "ridge", "arete", "tree_row", "earth_bank"}),
    "man_made": frozenset({"cutline", "embankment", "pipeline", "breakwater", "groyne", "dyke"}),
    "power": frozenset({"line", "minor_line", "cable"}),
    "aeroway": frozenset({"taxiway", "runway"}),
    "leisure": frozenset({"track", "slipway"}),
    "boundary": frozenset({"administrative", "political"}),
}
# Keys that only make an area for some values.
_AREA_ONLY_VALUES: Mapping[str, frozenset[str]] = {
    "highway": frozenset({"rest_area", "services", "platform"}),
    "railway": frozenset({"platform", "station", "turntable"}),
    "waterway": frozenset({"riverbank", "dock", "boatyard", "dam"}),
    "public_transport": frozenset({"platform", "station"}),
    "barrier": frozenset(),  # closed fences, walls and hedges stay lines
}

Sleep = Callable[[float], None]


def overpass_query(bbox_wgs84: tuple[float, float, float, float]) -> str:
    """Overpass QL for everything a sprint map might use inside a lon/lat bbox."""
    w, s, e, n = bbox_wgs84
    bb = f"{s:.7f},{w:.7f},{n:.7f},{e:.7f}"
    return (
        f"[out:json][timeout:{OVERPASS_TIMEOUT_S}];"
        f"(node({bb})(if:count_tags() > 0);way({bb});rel({bb})[type=multipolygon];);"
        "out geom;"
    )


def request_with_retry(
    http: requests.Session,
    method: str,
    url: str,
    *,
    what: str,
    retries: int = 4,
    backoff_s: float = 5.0,
    sleep: Sleep = time.sleep,
    **kwargs: Any,
) -> requests.Response:
    """Send a request, retrying 429/5xx gateway errors and connection errors.

    Errors name ``what`` and never the URL, so a key in the URL can't leak into
    logs or tracebacks.
    """
    last = ""
    timeout = kwargs.pop("timeout", 300)
    for attempt in range(retries + 1):
        try:
            resp = http.request(method, url, timeout=timeout, **kwargs)
        except requests.RequestException as exc:
            last = type(exc).__name__
        else:
            if resp.status_code == 200:
                return resp
            last = f"HTTP {resp.status_code}"
            if resp.status_code not in RETRY_STATUS:
                break
            retry_after = resp.headers.get("Retry-After", "")
            # Only worth waiting when another attempt follows.
            if retry_after.isdigit() and attempt < retries:
                # Capped: a server asking for an hour must not stall the build that long.
                sleep(min(float(retry_after), MAX_RETRY_AFTER_S))
                continue
        if attempt < retries:
            delay = backoff_s * 3**attempt
            log.info("%s: %s, retrying in %.0f s", what, last, delay)
            sleep(delay)
    raise RuntimeError(f"{what} failed: {last}") from None


def _data_age_days(data: dict[str, Any]) -> float | None:
    stamp = str(data.get("osm3s", {}).get("timestamp_osm_base", ""))
    try:
        when = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt.datetime.now(dt.UTC) - when).total_seconds() / 86400


def _try_endpoint(url: str, query: str, http: requests.Session, sleep: Sleep) -> dict[str, Any]:
    """One attempt; raises RuntimeError naming the endpoint on any failure."""
    resp = request_with_retry(
        http, "POST", url, what=f"Overpass {url}", retries=0, sleep=sleep, data={"data": query}
    )
    try:
        data: dict[str, Any] = resp.json()
    except ValueError:
        # Busy or broken servers answer 200 with an HTML error page.
        raise RuntimeError(f"Overpass {url}: reply was not JSON (server error page)") from None
    remark = str(data.get("remark", ""))
    if "error" in remark.lower():
        raise RuntimeError(f"Overpass {url}: {remark}")
    return data


def _run_overpass(query: str, http: requests.Session, sleep: Sleep) -> dict[str, Any]:
    """Try every endpoint in turn, in rounds with a growing wait between them.

    Mirrors can lag: data older than MAX_DATA_AGE_DAYS is kept only as a
    fallback in case no endpoint returns fresh data.
    """
    errors: list[str] = []
    stale: tuple[float, dict[str, Any]] | None = None
    for attempt in range(OVERPASS_ROUNDS):
        if attempt:
            delay = OVERPASS_BACKOFF_S * 3 ** (attempt - 1)
            log.info("Overpass: no endpoint answered, retrying all in %.0f s", delay)
            sleep(delay)
        for url in ENDPOINTS:
            try:
                data = _try_endpoint(url, query, http, sleep)
            except RuntimeError as exc:
                errors.append(str(exc))
                log.info("%s", exc)
                continue
            age = _data_age_days(data)
            if age is not None and age > MAX_DATA_AGE_DAYS:
                log.info("Overpass %s: data is %.0f days old, trying others", url, age)
                if stale is None or age < stale[0]:
                    stale = (age, data)
                continue
            return data
        if stale is not None:
            break  # every endpoint answered or failed; take the freshest stale copy
    if stale is not None:
        log.warning("OpenStreetMap data is %.0f days old (a lagging Overpass mirror)", stale[0])
        return stale[1]
    raise RuntimeError(
        "the OpenStreetMap (Overpass) servers are not answering; nothing is wrong with the area, "
        "build it again in a few minutes (all Overpass endpoints failed: "
        + "; ".join(errors[-len(ENDPOINTS) :])
        + ")"
    )


def is_area(tags: Mapping[str, str]) -> bool:
    """Whether a closed way with these tags is an area rather than a closed line."""
    area = tags.get("area")
    if area == "yes":
        return True
    if area == "no":
        return False
    for key, value in tags.items():
        if key in _AREA_ONLY_VALUES:
            if value in _AREA_ONLY_VALUES[key]:
                return True
            continue
        if key in _AREA_KEYS and value != "no" and value not in _LINE_VALUES.get(key, ()):
            return True
    return False


def _coords(geometry: Sequence[Mapping[str, float] | None]) -> list[tuple[float, float]]:
    return [(g["lon"], g["lat"]) for g in geometry if g]


def _valid_polygon(polygon: Polygon) -> shapely.Geometry | None:
    """A valid polygonal geometry: make_valid can return a GeometryCollection
    (a ring with a spike gives Polygon + LineString), which must not reach the
    polygons layer. Only the polygon parts are kept; None when there are none."""
    if polygon.is_valid:
        return polygon
    parts = [
        p
        for p in shapely.get_parts(shapely.make_valid(polygon))
        if isinstance(p, Polygon) and not p.is_empty  # get_parts flattens multis
    ]
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else unary_union(parts)


def _multipolygon(element: Mapping[str, Any]) -> shapely.Geometry | None:
    rings: dict[str, list[LineString]] = {"outer": [], "inner": []}
    for member in element.get("members", []):
        if member.get("type") != "way":
            continue
        coords = _coords(member.get("geometry") or [])
        if len(coords) < 2:
            continue
        role = "inner" if member.get("role") == "inner" else "outer"
        rings[role].append(LineString(coords))
    outer = list(polygonize(linemerge(rings["outer"]))) if rings["outer"] else []
    if not outer:
        return None
    shape = unary_union(outer)
    inner = list(polygonize(linemerge(rings["inner"]))) if rings["inner"] else []
    if inner:
        shape = shape.difference(unary_union(inner))
    return None if shape.is_empty else shape


def element_geometry(element: Mapping[str, Any]) -> tuple[str, shapely.Geometry] | None:
    """(layer, lon/lat geometry) for one Overpass element, or None if unusable."""
    kind = element.get("type")
    tags: Mapping[str, str] = element.get("tags") or {}
    if kind == "node":
        if not tags:
            return None
        return "points", Point(element["lon"], element["lat"])
    if kind == "way":
        coords = _coords(element.get("geometry") or [])
        if len(coords) < 2:
            return None
        nodes = element.get("nodes") or []
        closed = (nodes[0] == nodes[-1]) if len(nodes) > 1 else coords[0] == coords[-1]
        if closed and len(coords) >= 4 and is_area(tags):
            polygon = _valid_polygon(Polygon(coords))
            return ("polygons", polygon) if polygon is not None else None
        if not tags:
            return None  # untagged ways only matter as relation members
        return "lines", LineString(coords)
    if kind == "relation" and tags.get("type") == "multipolygon":
        if set(tags) <= {"type"}:
            return None  # old-style multipolygon: tags are on the ways
        shape = _multipolygon(element)
        return ("polygons", shape) if shape is not None else None
    return None


def elements_to_frames(elements: Iterable[Mapping[str, Any]]) -> dict[str, gpd.GeoDataFrame]:
    """Turn Overpass elements into NZTM GeoDataFrames keyed by layer name."""
    rows: dict[str, list[dict[str, Any]]] = {"points": [], "lines": [], "polygons": []}
    for element in elements:
        built = element_geometry(element)
        if built is None:
            continue
        layer, geometry = built
        tags: Mapping[str, str] = element.get("tags") or {}
        row: dict[str, Any] = {
            "osm_id": int(element["id"]),
            "osm_type": str(element["type"]),
            "tags": json.dumps(tags, ensure_ascii=False, sort_keys=True),
        }
        for key in COLUMN_KEYS:
            row[key.replace(":", "_")] = tags.get(key)
        row["geometry"] = geometry
        rows[layer].append(row)
    to_nztm = Transformer.from_crs(WGS84, NZTM, always_xy=True)

    def project(xy: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
        x, y = to_nztm.transform(xy[:, 0], xy[:, 1])
        return np.column_stack([x, y])

    columns = ["osm_id", "osm_type", "tags", *(k.replace(":", "_") for k in COLUMN_KEYS)]
    frames = {}
    for layer, layer_rows in rows.items():
        frame = gpd.GeoDataFrame(layer_rows, columns=[*columns, "geometry"], geometry="geometry")
        frame["geometry"] = shapely.transform(frame.geometry.values, project)
        frames[layer] = frame.set_crs(NZTM, allow_override=True)
    return frames


def fetch_osm(
    area: Area,
    ws: Workspace,
    *,
    http: requests.Session | None = None,
    force: bool = False,
    sleep: Sleep = time.sleep,
) -> Path:
    """Fetch OSM data for the area's buffered bbox; return the path of osm.gpkg."""
    folder = ws.cache("osm")
    raw = folder / "overpass.json"
    if force or not raw.exists():
        data = _run_overpass(overpass_query(area.bbox_wgs84()), http or session(), sleep)
        atomic_write_json(raw, data)
    data = json.loads(raw.read_text(encoding="utf-8"))
    frames = elements_to_frames(data.get("elements", []))
    out = folder / "osm.gpkg"
    part = folder / "osm.part.gpkg"
    part.unlink(missing_ok=True)
    for layer, frame in frames.items():
        frame.to_file(part, layer=layer, driver="GPKG")
    if frames:
        os.replace(part, out)
    else:
        out.unlink(missing_ok=True)
    log.info(
        "OSM: %s",
        ", ".join(f"{layer} {len(frame)}" for layer, frame in frames.items()),
    )
    return out

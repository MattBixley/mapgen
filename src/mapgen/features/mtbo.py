"""Steps only mountain bike orienteering maps (ISMTBOM 2022) need.

ISMTBOM is a small symbol set: the track network carries the map, and detail a
rider cannot use is left out. These steps run around clean and compliance:

- ``adopt_doc_grades``: an OSM track without speed data takes the grade of the DOC
  track it repeats, before clean drops the DOC line;
- ``to_mtbo``: ISSprOM/ISOM codes from the shared stages become ISMTBOM ones, or
  are dropped where ISMTBOM has no symbol (or an optional one it advises against);
- ``cut_no_entry``: a no-entry area is broken where a track passes through it;
- ``overprint``: forbidden routes (716, 718) and one-way chevrons (841) from the
  access and direction tags;
- ``near_misses``: track ends that stop just short of another track.
"""

from __future__ import annotations

import math
from collections import Counter

from shapely import STRtree
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from mapgen.features.model import MapFeature
from mapgen.features.rideability import SPEEDS
from mapgen.features.symbols import MTBO_TRACKS

TRACKS = MTBO_TRACKS
RIDEABLE = TRACKS | {"502"}
AREAS = ("Polygon", "MultiPolygon")
LINES = ("LineString", "MultiLineString")

HEDGE_FLAG = "hedge or shelterbelt (410, optional symbol): distinct enough to navigate by?"
WATER_FLAG = "shallow water has no ISMTBOM symbol: uncrossable (301), or leave out?"

# Shared stage code -> ISMTBOM code, for areas and for lines; None drops it.
AREA_CODES: dict[str, str | None] = {
    "408": "406", "409": "406", "410": "406", "411": "406",  # one green: reduced rideability
    "302": "301", "310": "308", "412": "401", "501.5": "501", "714": "709",
    "208": None, "209": None, "210": None, "211": None, "212": None, "214": "403",
}  # fmt: skip
LINE_CODES: dict[str, str | None] = {
    "410.1": "410", "410.4": "410", "509.1": "509", "509.2": "509", "532.6": "532",
    "103": None, "202": None, "513": None, "513.1": None, "513.2": None, "516": None,
    "415": None, "416": None,
}  # fmt: skip
# Points no ISMTBOM map needs: knolls, pits, boulders, passable cliffs, trees,
# springs and small objects (missing from ISMTBOM, or optional).
POINT_DROPS = frozenset(
    {"109", "110", "111", "112", "115", "202.1", "203.1", "203.2", "204", "204.5", "205", "207"}
    | {"303", "310.1", "311", "312", "313", "417", "418", "419", "526", "530", "531", "714.1"}
)

# Paper sizes in mm at 1:15000 (enlarged with the symbols).
NO_ENTRY_MARGIN = 0.15  # white each side of a track through a 520 area
HALF_WIDTH = {"502": 0.33} | {c: 0.3 if int(c) % 2 else 0.2 for c in TRACKS}
FORBIDDEN_PERIOD = 6.0  # one zigzag: shorter pieces cannot show it
FORBIDDEN_CLEAR = 1.5  # keep the zigzag (3 mm high) off other routes
CHEVRON_IN = 2.0  # chevron centre from a track end or junction
CHEVRON_GAP = 3.0  # closer chevrons run into each other
UNCONNECTED_GAP = 2.0  # paths that do not join must end this far apart
TOUCH_M = 0.5  # ends this close are joined in the source data

FORBIDDEN_FLAG = "forbidden route from bicycle/access tags: check, and leave gates where crossable"
ONEWAY_FLAG = "one-way riding from tags: check the direction and that the organiser requires it"
NEAR_MISS_FLAG = "track ends just short of another: joined, or a real gap (2 mm or 718)?"


DEFAULT_FLAG = "rideability not in the data, default used: ride it"  # as in ismtbom2022.yaml
ACCESS_FLAG = "bike access not recorded: is riding allowed?"
DOC_FLAG = "rideability from the DOC grade of the same track: ride it"
DOC_NEAR_M = 25.0  # as clean.DOC_PATH_M, which drops the DOC line
DOC_SHARE = 0.5


def adopt_doc_grades(features: list[MapFeature]) -> list[MapFeature]:
    """Give OSM tracks without speed data the DOC mountain bike grade of the same track."""
    graded = [
        f
        for f in features
        if f.tags.get("source") == "doc" and "MTB grade" in f.tags.get("mapgen:ride-basis", "")
    ]
    if not graded:
        return features
    tree = STRtree([f.geometry for f in graded])
    out = []
    for f in features:
        if (
            f.symbol not in TRACKS
            or f.tags.get("source") != "osm"
            or f.tags.get("mapgen:ride-data") != "default"
        ):
            out.append(f)
            continue
        best: tuple[float, MapFeature] | None = None
        for i in tree.query(f.geometry, predicate="dwithin", distance=DOC_NEAR_M):
            doc = graded[int(i)]
            zone = doc.geometry.buffer(DOC_NEAR_M)
            share = f.geometry.intersection(zone).length / max(f.geometry.length, 1e-9)
            if share >= DOC_SHARE and (best is None or share > best[0]):
                best = (share, doc)
        if best is not None:
            speed = best[1].tags["mapgen:ride"].split("-", 1)[1]
            width = f.tags["mapgen:ride"].split("-", 1)[0]
            symbol = str(815 + 2 * SPEEDS.index(speed) + (width == "path"))
            tags = dict(f.tags) | {
                "mapgen:ride": f"{width}-{speed}",
                "mapgen:ride-basis": best[1].tags["mapgen:ride-basis"],
                "mapgen:ride-data": "estimated",
            }
            flags = [x for x in f.flags if x != DEFAULT_FLAG]
            if tags.get("mapgen:bike", "unknown") == "unknown":
                tags["mapgen:bike"] = "yes"
                flags = [x for x in flags if x != ACCESS_FLAG]
            f = MapFeature(symbol, f.geometry, tags, [*flags, DOC_FLAG], f.rotation_deg)
        out.append(f)
    return out


def to_mtbo(features: list[MapFeature]) -> tuple[list[MapFeature], Counter[str]]:
    """Features in ISMTBOM codes, and how many of each code were left out."""
    out: list[MapFeature] = []
    dropped: Counter[str] = Counter()
    for f in features:
        kind = f.geometry.geom_type
        code: str | None = f.symbol
        if kind in AREAS:
            code = AREA_CODES.get(f.symbol, f.symbol)
        elif kind in LINES:
            code = LINE_CODES.get(f.symbol, f.symbol)
        elif f.symbol in POINT_DROPS:
            code = None
        if code is None:
            dropped[f.symbol] += 1
            continue
        if code != f.symbol:
            flags = list(f.flags)
            extra = {"302": WATER_FLAG, "410.1": HEDGE_FLAG}.get(f.symbol)
            if extra and extra not in flags:
                flags.append(extra)
            f = MapFeature(code, f.geometry, dict(f.tags), flags, f.rotation_deg)
        out.append(f)
    return out, dropped


def cut_no_entry(features: list[MapFeature], m_per_mm: float) -> list[MapFeature]:
    """Break 520 areas along the roads, tracks and paths through them."""
    ways = [f for f in features if f.symbol in RIDEABLE and f.geometry.geom_type in LINES]
    if not ways:
        return features
    tree = STRtree([f.geometry for f in ways])
    out = []
    for f in features:
        hits = tree.query(f.geometry, predicate="intersects") if f.symbol == "520" else []
        if not len(hits):
            out.append(f)
            continue
        strips = [
            ways[int(i)].geometry.buffer(
                (HALF_WIDTH[ways[int(i)].symbol] + NO_ENTRY_MARGIN) * m_per_mm, cap_style="flat"
            )
            for i in hits
        ]
        left = f.geometry.difference(unary_union(strips))
        for part in getattr(left, "geoms", [left]):
            if part.geom_type == "Polygon" and not part.is_empty:
                out.append(MapFeature("520", part, dict(f.tags), list(f.flags)))
    return out


def _lines(geom: BaseGeometry) -> list[LineString]:
    parts = getattr(geom, "geoms", [geom])
    return [p for p in parts if p.geom_type == "LineString" and p.length > 0]


def _heading(line: LineString, at: float, backward: bool) -> float:
    """Riding direction at a distance along the line, degrees ccw from east."""
    a = line.interpolate(max(at - 1.0, 0.0))
    b = line.interpolate(min(at + 1.0, line.length))
    return math.degrees(math.atan2(b.y - a.y, b.x - a.x)) + (180.0 if backward else 0.0)


def _forbidden(
    f: MapFeature, line: LineString, others: BaseGeometry, mm: float
) -> list[MapFeature]:
    """716 along the way, off the other routes; 718 where the zigzag does not fit."""
    tags = {"source": "mapgen", "mapgen:for": f.tags.get("osm_id", "")}
    clear = _lines(line.difference(others.buffer(FORBIDDEN_CLEAR * mm)))
    long = [p for p in clear if p.length >= FORBIDDEN_PERIOD * mm]
    if long:
        return [MapFeature("716", p, dict(tags), [FORBIDDEN_FLAG]) for p in long]
    spot = max(clear, key=lambda p: p.length, default=line).interpolate(0.5, normalized=True)
    return [MapFeature("718", spot, tags, [FORBIDDEN_FLAG])]


def _chevrons(
    f: MapFeature, line: LineString, others: list[BaseGeometry], mm: float
) -> list[MapFeature]:
    """841 at the start, after each junction and at the end, in riding order."""
    backward = f.tags.get("mapgen:oneway") == "backward"
    inset = CHEVRON_IN * mm
    if line.length < 2 * inset + CHEVRON_GAP * mm:
        stops = [line.length / 2]
    else:
        stops = [inset]
        parts = [part for g in others for part in _lines(g)]
        for end in (Point(p) for part in parts for p in (part.coords[0], part.coords[-1])):
            at = line.project(end)
            after = at - inset if backward else at + inset
            if line.distance(end) <= TOUCH_M and inset < after < line.length - inset:
                stops.append(after)
        stops.append(line.length - inset)
        kept: list[float] = []
        for stop in sorted(stops):
            if not kept or stop - kept[-1] >= CHEVRON_GAP * mm:
                kept.append(stop)
        stops = kept
    tags = {"source": "mapgen", "mapgen:for": f.tags.get("osm_id", "")}
    return [
        MapFeature(
            "841", line.interpolate(s), dict(tags), [ONEWAY_FLAG], _heading(line, s, backward)
        )
        for s in stops
    ]


def overprint(features: list[MapFeature], m_per_mm: float) -> list[MapFeature]:
    """Forbidden-route and one-way symbols for the tracks whose tags ask for them."""
    ways = [f for f in features if f.symbol in RIDEABLE and f.geometry.geom_type in LINES]
    tree = STRtree([f.geometry for f in ways])
    out: list[MapFeature] = []
    for i, f in enumerate(ways):
        forbidden = f.tags.get("mapgen:bike") == "no"
        if not forbidden and not f.tags.get("mapgen:oneway"):
            continue
        reach = 2 * FORBIDDEN_CLEAR * m_per_mm
        near = [int(j) for j in tree.query(f.geometry, predicate="dwithin", distance=reach)]
        for line in _lines(f.geometry):
            if forbidden:  # keep off the routes that may be used
                allowed = [
                    ways[j].geometry
                    for j in near
                    if j != i and ways[j].tags.get("mapgen:bike") != "no"
                ]
                out += _forbidden(f, line, unary_union(allowed), m_per_mm)
            else:
                others = [ways[j].geometry for j in near if j != i]
                out += _chevrons(f, line, others, m_per_mm)
    return out


def near_misses(features: list[MapFeature], m_per_mm: float) -> int:
    """Flag tracks that end closer to another track than a real gap may be drawn."""
    ways = [f for f in features if f.symbol in RIDEABLE and f.geometry.geom_type in LINES]
    tree = STRtree([f.geometry for f in ways])
    gap = UNCONNECTED_GAP * m_per_mm
    count = 0
    for i, f in enumerate(ways):
        for line in _lines(f.geometry):
            if line.length <= gap:
                continue
            for end in (Point(line.coords[0]), Point(line.coords[-1])):
                near = [int(j) for j in tree.query(end, predicate="dwithin", distance=gap)]
                away = [ways[j].geometry.distance(end) for j in near if j != i]
                if away and min(away) > TOUCH_M:
                    count += 1
                    if NEAR_MISS_FLAG not in f.flags:
                        f.flags.append(NEAR_MISS_FLAG)
    return count

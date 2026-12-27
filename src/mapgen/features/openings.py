"""Openings in fences, walls and hedges (ISSprOM 519 and section 3.3).

OSM and some councils map gates as points on a barrier. Each becomes a 519
crossing point turned along its barrier; whether it is open on race day stays a
field-check flag. Gaps the data already leaves in a barrier must be at least
1.0 mm wide on paper to be readable, and narrower ones are reported.
"""

from __future__ import annotations

import math
from dataclasses import replace

from shapely import STRtree
from shapely.geometry import LineString, Point

from mapgen.features.clean import TOUCH_M, NarrowPassage
from mapgen.features.model import MapFeature
from mapgen.features.symbols import DEFAULT_SCALE, ground_m

CROSSING = "519"
BARRIER_LINES = frozenset({"513.1", "513.2", "515", "516", "518", "410.1"})
SOLID = BARRIER_LINES | {"521", "201", "411"}  # an end on one of these is no opening
MIN_OPENING_MM = 1.0
ON_BARRIER_M = 1.0  # an OSM gate is a node of its fence; allow for cleanup
COUNCIL_NEAR_M = 3.0  # council gates and fences are separate surveys


def _barriers(features: list[MapFeature]) -> list[tuple[str, LineString]]:
    return [
        (f.symbol, g)
        for f in features
        if f.symbol in BARRIER_LINES
        for g in getattr(f.geometry, "geoms", [f.geometry])
        if isinstance(g, LineString)
    ]


def _direction_deg(line: LineString, at: Point) -> float:
    """Direction of ``line`` near ``at``, ccw from east."""
    s = line.project(at)
    a, b = (line.interpolate(max(0.0, min(line.length, s + d))) for d in (-0.5, 0.5))
    return math.degrees(math.atan2(b.y - a.y, b.x - a.x))


def place_crossings(features: list[MapFeature]) -> list[MapFeature]:
    """Turn crossing points along their barrier; drop OSM ones that are on none.

    A gate across a road with no fence mapped beside it opens nothing on the map.
    """
    lines = [g for _, g in _barriers(features)]
    tree = STRtree(lines)
    out = []
    for f in features:
        if f.symbol != CROSSING or not isinstance(f.geometry, Point):
            out.append(f)
            continue
        from_osm = f.tags.get("source") == "osm"
        reach = ON_BARRIER_M if from_osm else COUNCIL_NEAR_M
        near = tree.query(f.geometry, predicate="dwithin", distance=reach)
        if len(near):
            line = min((lines[int(i)] for i in near), key=f.geometry.distance)
            out.append(replace(f, rotation_deg=_direction_deg(line, f.geometry)))
        elif not from_osm:
            out.append(f)
    return out


def narrow_openings(features: list[MapFeature], scale: int = DEFAULT_SCALE) -> list[NarrowPassage]:
    """Openings between two loose barrier ends narrower than 1.0 mm on paper."""
    lines = _barriers(features)
    solid = [
        (i, g)
        for i, f in enumerate(features)
        if f.symbol in SOLID
        for g in getattr(f.geometry, "geoms", [f.geometry])
    ]
    tree = STRtree([g for _, g in solid])
    ends: list[tuple[str, Point]] = []
    for symbol, line in lines:
        if line.is_closed:
            continue
        for c in (line.coords[0], line.coords[-1]):
            end = Point(c)
            # Only its own line touches a loose end.
            if len(tree.query(end, predicate="dwithin", distance=TOUCH_M)) <= 1:
                ends.append((symbol, end))
    end_tree = STRtree([p for _, p in ends])
    width = ground_m(MIN_OPENING_MM, scale)
    found = []
    for i, (symbol, p) in enumerate(ends):
        for j in end_tree.query(p, predicate="dwithin", distance=width):
            other, q = ends[int(j)]
            d = p.distance(q)
            if int(j) > i and TOUCH_M < d < width:
                mid = Point((p.x + q.x) / 2, (p.y + q.y) / 2)
                found.append(NarrowPassage(mid, round(d, 2), (symbol, other)))
    return found

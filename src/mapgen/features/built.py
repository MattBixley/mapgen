"""How ISSprOM 2019-2 draws ground and yards around buildings and stairs.

- 101 Contour: contours are continuous through every symbol, buildings
  included, so a contour keeps one straight stretch inside a building instead
  of a gap (the IOF sprint best practice asks for exactly that simplification
  where the ground can't be seen). They are cut where they touch stairs (532)
  and the small landform symbols.
- 521 Building: areas totally contained within a building are part of it. A
  courtyard with no mapped way in is filled, always with a field-check flag:
  data can't show an unmapped archway.
"""

from __future__ import annotations

from collections.abc import Iterable

from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import substring, unary_union

from mapgen.features.model import MapFeature
from mapgen.features.symbols import ground_m

BUILDING = "521"
CONTOURS = frozenset({"101", "102", "103"})
# Outer half width of each stairs symbol, and radius of each small landform
# symbol a contour may not touch (paper mm, from the symbol dimensions).
STAIRS_HALF_MM = {"532.6": 0.3, "532.7": 0.3, "532.8": 0.425, "532.9": 0.55}
LANDFORM_RADIUS_MM = {"109": 0.375, "110": 0.6, "111": 0.6, "112": 0.65, "115": 0.8}
CONTOUR_HALF_MM = 0.105
GAP_MM = 0.15  # ISSprOM 3.3
MIN_PIECE_MM = 1.0  # shorter contour scraps left between cuts are dropped
CHORD_TOLERANCE_M = 0.5  # a chord may shave a building corner by this much

COURTYARD_FILLED = "courtyard filled as building: no mapped way in; open to runners?"
COURTYARD_OPEN = "courtyard: a mapped path or canopy leads in; passable on race day?"


def _parts(geom: BaseGeometry) -> list[BaseGeometry]:
    return [g for g in getattr(geom, "geoms", [geom]) if not g.is_empty]


def _lines(geom: BaseGeometry) -> list[LineString]:
    return [g for g in _parts(geom) if isinstance(g, LineString)]


def straighten_inside(line: LineString, zone: BaseGeometry) -> list[LineString]:
    """``line`` with each stretch inside ``zone`` made straight.

    A stretch that runs into the zone and stops there is dropped, and so is a
    line wholly inside. A stretch whose straight version would leave the zone
    keeps its own course, so it can't cut across open ground.
    """
    outside = sorted(
        _lines(line.difference(zone)),
        key=lambda p: line.project(p.interpolate(0.5, normalized=True)),
    )
    if not outside:
        return []
    allowed = zone.buffer(CHORD_TOLERANCE_M)
    runs: list[list[tuple[float, ...]]] = [list(outside[0].coords)]
    for part in outside[1:]:
        runs[-1] += _bridge(line, runs[-1][-1], part.coords[0], allowed)
        runs[-1] += list(part.coords)
    coords = runs[0]
    if line.is_closed and coords[0] != coords[-1]:
        coords += _bridge(line, coords[-1], coords[0], allowed)
        coords.append(coords[0])
    return [LineString(coords)] if len(coords) > 1 else []


def _bridge(
    line: LineString, a: tuple[float, ...], b: tuple[float, ...], allowed: BaseGeometry
) -> list[tuple[float, ...]]:
    """Points between a and b: none for a straight chord, else the line's own."""
    if a == b or allowed.covers(LineString([a, b])):
        return []
    start, end = line.project(Point(a)), line.project(Point(b))
    if start >= end:  # across the start of a closed line: keep the chord
        return []
    own = substring(line, start, end)
    return list(own.coords)[1:-1] if isinstance(own, LineString) else []


def crop_contours(features: list[MapFeature], scale: int) -> list[MapFeature]:
    """Contours straight through buildings, cut at stairs and small landforms."""
    buildings = [f.geometry for f in features if f.symbol == BUILDING]
    reach = CONTOUR_HALF_MM + GAP_MM
    cuts: list[BaseGeometry] = []
    for f in features:
        half = STAIRS_HALF_MM.get(f.symbol) or LANDFORM_RADIUS_MM.get(f.symbol)
        if half is not None:
            cuts.append(
                f.geometry.buffer(
                    ground_m(half + reach, scale),
                    cap_style="flat" if f.symbol in STAIRS_HALF_MM else "round",
                )
            )
    building_tree, cut_tree = STRtree(buildings), STRtree(cuts)
    shortest = ground_m(MIN_PIECE_MM, scale)
    out = []
    for f in features:
        if f.symbol not in CONTOURS:
            out.append(f)
            continue
        near = building_tree.query(f.geometry, predicate="intersects")
        gaps = cut_tree.query(f.geometry, predicate="intersects")
        if not len(near) and not len(gaps):
            out.append(f)
            continue
        pieces = _lines(f.geometry)
        if len(near):
            zone = unary_union([buildings[int(i)] for i in near])
            pieces = [p for line in pieces for p in straighten_inside(line, zone)]
        if len(gaps):
            cut = unary_union([cuts[int(i)] for i in gaps])
            pieces = [p for line in pieces for p in _lines(line.difference(cut))]
        out += [
            MapFeature(f.symbol, p, dict(f.tags), list(f.flags), f.rotation_deg)
            for p in pieces
            if p.length >= shortest
        ]
    return out


def _leads_in(f: MapFeature) -> bool:
    """A mapped way that could take a runner into a courtyard."""
    if f.symbol == "522":
        return True
    is_line = f.geometry.geom_type in ("LineString", "MultiLineString")
    return is_line and f.symbol.split(".")[0] in {"501", "505", "506", "507", "512", "532"}


def fill_courtyards(features: list[MapFeature]) -> list[MapFeature]:
    """Fill holes in buildings that no mapped path, stairs or canopy leads into.

    Whatever lies wholly inside a filled courtyard goes with it, except contours.
    """
    ways = [f.geometry for f in features if _leads_in(f)]
    tree = STRtree(ways)
    filled: list[Polygon] = []
    out = []
    for f in features:
        g = f.geometry
        if f.symbol != BUILDING or not isinstance(g, Polygon) or not g.interiors:
            out.append(f)
            continue
        keep, flags = [], list(f.flags)
        for ring in g.interiors:
            hole = Polygon(ring)
            is_open = any(
                ways[int(i)].intersects(g) for i in tree.query(hole, predicate="intersects")
            )
            if is_open:
                keep.append(ring)
            else:
                filled.append(hole)
            flag = COURTYARD_OPEN if is_open else COURTYARD_FILLED
            if flag not in flags:
                flags.append(flag)
        out.append(MapFeature(BUILDING, Polygon(g.exterior, keep), dict(f.tags), flags))
    return _outside(out, filled) if filled else out


def _outside(features: Iterable[MapFeature], holes: list[Polygon]) -> list[MapFeature]:
    tree = STRtree(holes)
    return [
        f
        for f in features
        if f.symbol in CONTOURS or not len(tree.query(f.geometry, predicate="within"))
    ]

"""Clean classified features into a legible sprint draft.

Follows ISSprOM 2019-2 and the IOF "Best practices for sprint mapping"
(2025): merge touching buildings, keep contours and knolls off buildings and
paved areas, and report passages narrower than 0.4 mm on paper (1.6 m at
1:4000) between uncrossable features instead of silently drawing them.
Paper sizes are converted to ground metres with the map scale.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
import shapely
from shapely import STRtree, make_valid
from shapely.errors import GEOSException
from shapely.geometry import Point, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points, unary_union

from mapgen.area import BBox
from mapgen.features.built import crop_contours, fill_courtyards
from mapgen.features.model import MapFeature
from mapgen.features.symbols import (
    DEFAULT_SCALE,
    LIDAR_SOURCES,
    MTBO_TRACKS,
    SPRINT_CODES,
    StageCodes,
    ground_m,
)

BUILDING = "521"
CONTOUR_SYMBOLS = frozenset({"101", "102", "103"})
KNOLL_SYMBOLS = frozenset({"109", "110", "111", "112"})
PAVED_PREFIX = "501"
MIN_PASSAGE_MM = 0.4  # ISSprOM 3.3: minimum gap between uncrossable features
MIN_SAME_COLOUR_GAP_MM = 0.15  # ISSprOM 3.3: minimum gap between same-colour areas


@dataclass(frozen=True)
class NarrowPassage:
    location: Point
    width_m: float
    symbols: tuple[str, str]


def _parts(geom: BaseGeometry) -> list[BaseGeometry]:
    if geom.is_empty:
        return []
    if hasattr(geom, "geoms"):
        return [g for g in geom.geoms if not g.is_empty]
    return [geom]


def clip_to_extent(features: Iterable[MapFeature], extent: BBox | BaseGeometry) -> list[MapFeature]:
    """Clip every feature to the map extent (bbox or frame polygon); drop what falls outside."""
    frame = box(*extent) if isinstance(extent, tuple) else extent
    out: list[MapFeature] = []
    for f in features:
        if not f.geometry.intersects(frame):
            continue
        clipped = f.geometry if frame.contains(f.geometry) else f.geometry.intersection(frame)
        for part in _parts(clipped):
            if _same_dim(part, f.geometry):  # drop slivers of a lower dimension
                out.append(MapFeature(f.symbol, part, dict(f.tags), list(f.flags), f.rotation_deg))
    return out


def _same_dim(a: BaseGeometry, b: BaseGeometry) -> bool:
    dims = {"Point": 0, "LineString": 1, "Polygon": 2}
    return dims.get(a.geom_type) == dims.get(b.geom_type.removeprefix("Multi"))


def prefer_lds_buildings(features: list[MapFeature], overlap: float = 0.5) -> list[MapFeature]:
    """Drop OSM buildings mostly covered by a LINZ building outline."""
    lds = [f.geometry for f in features if f.symbol == BUILDING and f.tags.get("source") == "lds"]
    if not lds:
        return features
    tree = STRtree(lds)
    out = []
    for f in features:
        if f.symbol == BUILDING and f.tags.get("source") == "osm":
            hits = tree.query(f.geometry, predicate="intersects")
            covered = sum(f.geometry.intersection(lds[i]).area for i in hits)
            if f.geometry.area > 0 and covered / f.geometry.area >= overlap:
                continue
        out.append(f)
    return out


LINE_TYPES = ("LineString", "MultiLineString")
# Topo50 line symbol (rules/isom2017.yaml) -> (related symbol group, distance m).
TOPO50_LINES: dict[str, tuple[str, float]] = {
    "504": ("path", 25.0),
    "505": ("path", 25.0),
    "506": ("path", 25.0),
    "507": ("path", 25.0),
    "304": ("water", 25.0),
    "305": ("water", 25.0),
    "306": ("water", 15.0),  # drains and water races
    "516": ("fence", 15.0),
    "510": ("power", 15.0),
    "511": ("power", 15.0),
} | dict.fromkeys(MTBO_TRACKS, ("path", 25.0))
FENCE_SYMBOLS = frozenset({"513", "513.1", "513.2", "515", "516", "518"})
POWER_SYMBOLS = frozenset({"510", "511", "511.1", "511.2"})


def _line_group(symbol: str) -> str | None:
    """The group a mapped line belongs to: roads and paths (50x except railway
    509), water lines (30x), walls and fences, power lines."""
    if symbol.startswith("50") and not symbol.startswith("509"):
        return "path"
    if symbol in MTBO_TRACKS:  # ISMTBOM 815-822
        return "path"
    if symbol.startswith("30"):
        return "water"
    if symbol in FENCE_SYMBOLS:
        return "fence"
    if symbol in POWER_SYMBOLS:
        return "power"
    return None


# Lines from a less precise source give way to the same line from a better one:
# Topo50 (lds, 1:50k) < DOC tracks (often traced by script) < OSM and council.
LINE_RANK = {"lds": 0, "doc": 1}
TOP_RANK = 2
DOC_PATH_M = 25.0  # DOC track vs the same track in OSM


def _dedupe_spec(f: MapFeature) -> tuple[str, float] | None:
    """(group, distance m) for a line that may be dropped as a duplicate."""
    source = f.tags.get("source")
    if source == "lds":
        return TOPO50_LINES.get(f.symbol)
    if source == "doc" and _line_group(f.symbol) == "path":
        return ("path", DOC_PATH_M)
    return None


def drop_duplicate_lines(
    features: list[MapFeature], near_fraction: float = 0.5
) -> list[MapFeature]:
    """Drop lines that repeat a line mapped from a more precise source.

    A Topo50 (LINZ 1:50k) line (tracks, streams, drains, races, fences, power
    lines) goes when at least `near_fraction` of its length lies within its
    group's distance (TOPO50_LINES) of a DOC, OSM or council line of the same
    group: those are more precise than Topo50's ±22 m. A DOC track goes the
    same way when OSM or council has it (DOC_PATH_M). Each line is compared
    only with the lines an STRtree finds near it.
    """
    # refs[(group, rank)]: lines of that group from sources of that rank or better.
    refs: dict[tuple[str, int], list[BaseGeometry]] = {}
    for f in features:
        group = _line_group(f.symbol)
        if group and f.geometry.geom_type in LINE_TYPES:
            rank = LINE_RANK.get(str(f.tags.get("source")), TOP_RANK)
            for above in range(1, rank + 1):
                refs.setdefault((group, above), []).append(f.geometry)
    trees: dict[tuple[str, int], STRtree] = {}
    out = []
    for f in features:
        spec = _dedupe_spec(f)
        if spec and f.geometry.geom_type in LINE_TYPES:
            group, distance = spec
            key = (group, LINE_RANK[str(f.tags.get("source"))] + 1)
            lines = refs.get(key)
            length = f.geometry.length
            if lines and length > 0:
                tree = trees.get(key) or trees.setdefault(key, STRtree(lines))
                hits = tree.query(f.geometry, predicate="dwithin", distance=distance)
                if len(hits):
                    zone = unary_union([lines[i] for i in hits]).buffer(distance)
                    if f.geometry.intersection(zone).length >= near_fraction * length:
                        continue
        out.append(f)
    return out


POINT_SYMBOLS = frozenset({"111", "203.1", "311", "312", "313", "524", "525", "526"})
TOPO50_POINT_M = 25.0


def drop_duplicate_points(features: list[MapFeature]) -> list[MapFeature]:
    """Drop Topo50 (lds) points with the same symbol from a better source within 25 m."""
    refs: dict[str, list[BaseGeometry]] = {}
    for f in features:
        if f.symbol in POINT_SYMBOLS and f.tags.get("source") != "lds":
            refs.setdefault(f.symbol, []).append(f.geometry)
    trees = {symbol: STRtree(geoms) for symbol, geoms in refs.items()}
    return [
        f
        for f in features
        if f.tags.get("source") != "lds"
        or f.symbol not in trees
        or not len(trees[f.symbol].query(f.geometry, "dwithin", TOPO50_POINT_M))
    ]


def _merged_tags(inputs: list[MapFeature]) -> dict[str, str]:
    """Tags of a merged feature: each key's distinct input values, joined by ";".

    So the source, osm_id and building_id of every merged outline stay traceable.
    """
    keys = sorted({k for f in inputs for k in f.tags})
    tags: dict[str, str] = {}
    for key in keys:
        values = sorted({f.tags[key] for f in inputs if key in f.tags})
        tags[key] = ";".join(values)
    return tags


def merge_touching(features: list[MapFeature], symbol: str, tolerance_m: float) -> list[MapFeature]:
    """Union polygons of one symbol that touch or are closer than tolerance.

    A merged part takes the tags and flags of the inputs it was made from
    only; a part made from one input is that input, unchanged.
    """
    same = [f for f in features if f.symbol == symbol]
    if len(same) < 2:
        return features
    rest = [f for f in features if f.symbol != symbol]
    half = tolerance_m / 2
    grown = [f.geometry.buffer(half, join_style="mitre") for f in same]
    merged = unary_union(grown)
    tree = STRtree(grown)
    out = list(rest)
    for part in _parts(merged):
        idx = [int(i) for i in tree.query(part, predicate="intersects")]
        idx = [i for i in idx if grown[i].intersection(part).area > 0]
        inputs = [same[i] for i in idx]
        if len(idx) == 1 and grown[idx[0]].difference(part).area < 1e-6:
            out.append(inputs[0])  # touched nothing: pass through unchanged
            continue
        tags = _merged_tags(inputs)
        flags = sorted({flag for f in inputs for flag in f.flags})
        shrunk = part.buffer(-half, join_style="mitre")
        for p in _parts(shrunk):
            if p.geom_type == "Polygon":
                out.append(MapFeature(symbol, p, dict(tags), list(flags)))
    return out


def remove_terrain_on_structures(
    features: list[MapFeature], *, scale: int = DEFAULT_SCALE, codes: StageCodes = SPRINT_CODES
) -> list[MapFeature]:
    """Drop knolls on buildings or paved areas; fit contours to structures.

    Forest maps cut contours out of buildings. Sprint maps carry them straight
    through (ISSprOM 101), and cut them at stairs and small landform symbols:
    see built.crop_contours.
    """
    buildings = [f.geometry for f in features if f.symbol == BUILDING]
    paved = [
        f.geometry
        for f in features
        if f.symbol.startswith(PAVED_PREFIX) and f.geometry.geom_type == "Polygon"
    ]
    building_union = unary_union(buildings) if buildings else None
    hard = unary_union(buildings + paved) if (buildings or paved) else None
    out: list[MapFeature] = []
    for f in features:
        if (
            codes.forest
            and f.symbol in CONTOUR_SYMBOLS
            and building_union is not None
            and f.geometry.intersects(building_union)
        ):
            rest = f.geometry.difference(building_union)
            for part in _parts(rest):
                if part.geom_type == "LineString" and part.length >= 1.0:
                    out.append(MapFeature(f.symbol, part, dict(f.tags), list(f.flags)))
            continue
        if f.symbol in KNOLL_SYMBOLS and hard is not None and f.geometry.intersects(hard):
            continue
        out.append(f)
    return out if codes.forest else crop_contours(out, scale)


NO_ENTRY = "520"
# What stays inside 520: symbols.KEEP_IN_NO_ENTRY (per standard in StageCodes).


EDGE_TOLERANCE_M = 0.5
LIDAR_EDGE_TOLERANCE_M = 2.0


def simplify_no_entry(
    features: list[MapFeature], inside: float = 0.9, *, codes: StageCodes = SPRINT_CODES
) -> list[MapFeature]:
    """Drop detail lying (mostly) inside areas that shall not be entered."""
    areas = [f.geometry for f in features if f.symbol == NO_ENTRY]
    if not areas:
        return features
    no_entry = unary_union(areas)
    # Measure lines against the interior only, so fences and walls running
    # along a 520 edge (e.g. a lot boundary on the street) are kept.
    interior = no_entry.buffer(-EDGE_TOLERANCE_M)
    lidar_interior = no_entry.buffer(-LIDAR_EDGE_TOLERANCE_M)
    out = []
    for f in features:
        if f.symbol not in codes.keep_in_no_entry and f.geometry.intersects(no_entry):
            g = f.geometry
            size = g.area if g.geom_type.endswith("Polygon") else g.length
            if g.geom_type.endswith("Polygon"):
                zone = no_entry
            else:  # lidar lines (barriers and pullauta cliffs) sit ~1 m off the LINZ lot edge
                zone = lidar_interior if f.tags.get("source") in LIDAR_SOURCES else interior
            covered = g.intersection(zone)
            part = covered.area if g.geom_type.endswith("Polygon") else covered.length
            if g.geom_type.endswith("Point") or (size > 0 and part / size >= inside):
                continue
        out.append(f)
    return out


# Lidar steps: pullauta cliffs, and the 513.2 retaining walls that
# terrain/barriers.py converts from them near buildings.
LIDAR_CLIFFS = frozenset({"201", "202", "513.2"})


def _from_lidar(f: MapFeature) -> bool:
    return f.tags.get("source") in LIDAR_SOURCES


def drop_duplicate_cliffs(
    features: list[MapFeature], distance_m: float = 2.0, *, codes: StageCodes = SPRINT_CODES
) -> list[MapFeature]:
    """Drop lidar steps lying mostly along a mapped wall, fence or building edge.

    Only mapped edges (OSM, LINZ, council) count: a lidar-derived 513.2 is
    never a reference, so it cannot suppress a real lidar 201 beside it.
    """
    edges = [
        f.geometry.boundary if f.geometry.geom_type.endswith("Polygon") else f.geometry
        for f in features
        if f.symbol in codes.edges and not _from_lidar(f)
    ]
    if not edges:
        return features
    near = unary_union(edges).buffer(distance_m)
    out = []
    for f in features:
        is_lidar = f.symbol in LIDAR_CLIFFS and _from_lidar(f)
        if is_lidar and f.geometry.length > 0:
            inside = f.geometry.intersection(near).length / f.geometry.length
            if inside >= 0.6:
                continue
        out.append(f)
    return out


TOUCH_M = 0.05  # closer than this counts as touching (a join, not a gap)
SAMPLE_M = 0.5  # spacing of the outline samples that look for pinches


def _outline(g: BaseGeometry) -> BaseGeometry:
    return g.boundary if g.geom_type.endswith("Polygon") else g


def _samples(line: BaseGeometry, step: float) -> list[Point]:
    """Every vertex of a (multi)line, plus points every `step` along it."""
    pts: list[Point] = []
    for part in _parts(line):
        if part.geom_type != "LineString":
            continue
        pts += [Point(c) for c in part.coords]
        n = int(part.length // step)
        if n > 0:
            dist = np.linspace(0, part.length, n + 1)
            pts += list(shapely.line_interpolate_point(part, dist))
    return pts


def _local(g: BaseGeometry, rect: tuple[float, float, float, float]) -> BaseGeometry:
    if rect[0] >= rect[2] or rect[1] >= rect[3]:
        return g
    try:
        return shapely.clip_by_rect(g, *rect)
    except GEOSException:  # nearly collapsed rings; see gaps._clip
        return g


def _pinches(g: BaseGeometry, h: BaseGeometry, min_width: float) -> list[tuple[Point, float]]:
    """(location, width) of each place narrower than min_width between g and h.

    Samples both outlines where they come within min_width of the other.
    Near a place where the two touch or overlap (a fence ending on a
    building), the narrowing is a join, not a passage: samples within
    min_width of the contact are skipped. Chains of neighbouring hits are
    one passage, reported at its narrowest sample.
    """
    # Work near the pair only (big 520 blocks stay cheap). Every outline point
    # within min_width of the other feature is at least min_width inside this
    # box, so the cut edges the clip adds can never look like a pinch.
    r = 2 * min_width
    gx0, gy0, gx1, gy1 = g.bounds
    hx0, hy0, hx1, hy1 = h.bounds
    rect = (max(gx0, hx0) - r, max(gy0, hy0) - r, min(gx1, hx1) + r, min(gy1, hy1) + r)
    g, h = _local(g, rect), _local(h, rect)
    if g.is_empty or h.is_empty:
        return []
    contact = g.buffer(TOUCH_M).intersection(h)
    hits: list[tuple[Point, float]] = []
    for a, b in ((g, h), (h, g)):
        ob = _outline(b)
        near = _outline(a).intersection(b.buffer(min_width))
        pts = _samples(near, SAMPLE_M)
        if not pts:
            continue
        arr = np.array(pts, dtype=object)
        dists = shapely.distance(arr, ob)
        joins = (
            shapely.distance(arr, contact) if not contact.is_empty else np.full(len(pts), np.inf)
        )
        for p, d, j in zip(pts, dists, joins, strict=True):
            if not (TOUCH_M < d < min_width) or j <= min_width or b.contains(p):
                continue
            q = nearest_points(p, ob)[1]
            hits.append((Point((p.x + q.x) / 2, (p.y + q.y) / 2), float(d)))
    if not hits:
        return []
    # Neighbouring samples of one passage are SAMPLE_M apart: chain them.
    zones = _parts(unary_union([loc.buffer(SAMPLE_M) for loc, _ in hits]))
    best: dict[int, tuple[Point, float]] = {}
    for loc, d in hits:
        k = next(i for i, z in enumerate(zones) if z.intersects(loc))
        if k not in best or d < best[k][1]:
            best[k] = (loc, d)
    return [best[k] for k in sorted(best)]


def narrow_passages(
    features: list[MapFeature],
    min_width_m: float | None = None,
    *,
    scale: int = DEFAULT_SCALE,
    codes: StageCodes = SPRINT_CODES,
) -> list[NarrowPassage]:
    """Find gaps narrower than the minimum between separate uncrossable features.

    min_width_m defaults to MIN_PASSAGE_MM on paper at `scale` (1.6 m at
    1:4000). Features that touch somewhere are still checked elsewhere along
    their length, and each pinch between a pair is reported. A standard may ask
    for less beside some symbols (codes.passage_mm: ISOM cliffs and boulders).
    """
    width = ground_m(MIN_PASSAGE_MM, scale) if min_width_m is None else min_width_m
    hard = [f for f in features if f.symbol in codes.uncrossable]
    geoms = [f.geometry for f in hard]
    if len(geoms) < 2:
        return []
    tree = STRtree(geoms)
    found: list[NarrowPassage] = []
    for i, g in enumerate(geoms):
        for j in tree.query(g, predicate="dwithin", distance=width):
            j = int(j)
            if j <= i:
                continue
            pair = (hard[i].symbol, hard[j].symbol)
            special = [codes.passage_mm[s] for s in pair if s in codes.passage_mm]
            gap = min(width, ground_m(min(special), scale)) if special else width
            for loc, d in _pinches(g, geoms[j], gap):
                found.append(NarrowPassage(loc, round(d, 2), pair))
    return found


def repair_areas(features: list[MapFeature]) -> list[MapFeature]:
    """Make invalid area geometries valid (self-crossing outlines from OSM/LINZ
    break GEOS unions). Repaired areas keep only their polygon parts, one
    feature per part; empty results are dropped."""
    out: list[MapFeature] = []
    for f in features:
        g = f.geometry
        if g.geom_type not in ("Polygon", "MultiPolygon") or g.is_valid:
            out.append(f)
            continue
        fixed = make_valid(g)
        parts = [p for p in getattr(fixed, "geoms", [fixed]) if p.geom_type == "Polygon"]
        for sub in fixed.geoms if fixed.geom_type == "GeometryCollection" else []:
            parts += [p for p in getattr(sub, "geoms", []) if p.geom_type == "Polygon"]
        for part in parts:
            if not part.is_empty:
                out.append(MapFeature(f.symbol, part, dict(f.tags), list(f.flags), f.rotation_deg))
    return out


def clean(
    features: list[MapFeature],
    extent: BBox | BaseGeometry,
    building_merge_m: float | None = None,
    *,
    scale: int = DEFAULT_SCALE,
    codes: StageCodes = SPRINT_CODES,
) -> tuple[list[MapFeature], list[NarrowPassage]]:
    """Run every cleanup step in order; return features and legibility problems.

    building_merge_m: buildings closer than the minimum same-colour gap
    (MIN_SAME_COLOUR_GAP_MM on paper at `scale`) are merged, as the gap
    couldn't be printed. Narrow passages are tested at MIN_PASSAGE_MM.
    ``codes``: the map standard's symbol groups (symbols.stage_codes).
    """
    if building_merge_m is None:
        building_merge_m = ground_m(MIN_SAME_COLOUR_GAP_MM, scale)
    out = drop_duplicate_lines(prefer_lds_buildings(repair_areas(features)))
    out = drop_duplicate_points(out)
    out = merge_touching(out, BUILDING, building_merge_m)
    if not codes.forest:
        out = fill_courtyards(out)
    out = repair_areas(clip_to_extent(out, extent))
    out = remove_terrain_on_structures(out, scale=scale, codes=codes)
    out = drop_duplicate_cliffs(out, codes=codes)
    out = simplify_no_entry(out, codes=codes)
    return out, narrow_passages(out, scale=scale, codes=codes)

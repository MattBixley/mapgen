"""Clean classified features into a legible sprint draft.

Follows ISSprOM 2019-2 and the IOF "Best practices for sprint mapping"
(2025): merge touching buildings, keep contours and knolls off buildings and
paved areas, and report passages narrower than 0.4 mm on paper (1.6 m at
1:4000) between uncrossable features instead of silently drawing them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from shapely import STRtree, make_valid
from shapely.geometry import Point, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points, unary_union

from mapgen.area import BBox
from mapgen.features.model import MapFeature

BUILDING = "521"
CONTOUR_SYMBOLS = frozenset({"101", "102", "103"})
KNOLL_SYMBOLS = frozenset({"109", "110", "111", "112"})
PAVED_PREFIX = "501"
# Symbols a runner cannot cross: narrow gaps between them are legibility problems.
UNCROSSABLE = frozenset(
    {"521", "515", "518", "520", "410", "410.1", "301", "201", "714", "529", "307"}
)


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


def merge_touching(features: list[MapFeature], symbol: str, tolerance_m: float) -> list[MapFeature]:
    """Union polygons of one symbol that touch or are closer than tolerance."""
    same = [f for f in features if f.symbol == symbol]
    if len(same) < 2:
        return features
    rest = [f for f in features if f.symbol != symbol]
    half = tolerance_m / 2
    merged = unary_union([f.geometry.buffer(half, join_style="mitre") for f in same])
    flags = sorted({flag for f in same for flag in f.flags})
    out = list(rest)
    for part in _parts(merged):
        shrunk = part.buffer(-half, join_style="mitre")
        for p in _parts(shrunk):
            if p.geom_type == "Polygon":
                out.append(MapFeature(symbol, p, {"source": "merged"}, list(flags)))
    return out


def remove_terrain_on_structures(features: list[MapFeature]) -> list[MapFeature]:
    """Cut contours out of buildings; drop knolls on buildings or paved areas."""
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
            f.symbol in CONTOUR_SYMBOLS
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
    return out


NO_ENTRY = "520"
# Kept inside 520 (IOF sprint best practice): big buildings, railways, big
# water, prominent trees, and terrain. Green vegetation is kept too, so the
# draft shows both and the field check decides which stays. Everything else
# there is left out.
GREENS = frozenset({"406", "408", "410"})
KEEP_IN_NO_ENTRY = (
    frozenset(
        {"520", "521", "509.1", "509.2", "301", "302", "417", "101", "102", "201", "601", "900"}
    )
    | GREENS
)


EDGE_TOLERANCE_M = 0.5
LIDAR_EDGE_TOLERANCE_M = 2.0


def simplify_no_entry(features: list[MapFeature], inside: float = 0.9) -> list[MapFeature]:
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
        if f.symbol not in KEEP_IN_NO_ENTRY and f.geometry.intersects(no_entry):
            g = f.geometry
            size = g.area if g.geom_type.endswith("Polygon") else g.length
            if g.geom_type.endswith("Polygon"):
                zone = no_entry
            else:  # lidar lines sit ~1 m off the LINZ lot edge
                zone = lidar_interior if f.tags.get("source") == "lidar" else interior
            covered = g.intersection(zone)
            part = covered.area if g.geom_type.endswith("Polygon") else covered.length
            if g.geom_type.endswith("Point") or (size > 0 and part / size >= inside):
                continue
        out.append(f)
    return out


LIDAR_CLIFFS = frozenset({"201", "202"})
# Mapped man-made edges that lidar also sees as cliffs.
EDGE_SYMBOLS = frozenset({"521", "515", "513.1", "513.2", "518", "516", "522", "532.6"})


def drop_duplicate_cliffs(features: list[MapFeature], distance_m: float = 2.0) -> list[MapFeature]:
    """Drop lidar cliffs lying mostly along an already-mapped wall, fence or building edge."""
    edges = [
        f.geometry.boundary if f.geometry.geom_type.endswith("Polygon") else f.geometry
        for f in features
        if f.symbol in EDGE_SYMBOLS
    ]
    if not edges:
        return features
    near = unary_union(edges).buffer(distance_m)
    out = []
    for f in features:
        is_lidar = f.symbol in LIDAR_CLIFFS and f.tags.get("source") == "terrain"
        if is_lidar and f.geometry.length > 0:
            inside = f.geometry.intersection(near).length / f.geometry.length
            if inside >= 0.6:
                continue
        out.append(f)
    return out


def narrow_passages(features: list[MapFeature], min_width_m: float = 1.6) -> list[NarrowPassage]:
    """Find gaps narrower than min_width_m between separate uncrossable features."""
    hard = [f for f in features if f.symbol in UNCROSSABLE]
    geoms = [f.geometry for f in hard]
    if len(geoms) < 2:
        return []
    tree = STRtree(geoms)
    found: list[NarrowPassage] = []
    for i, g in enumerate(geoms):
        for j in tree.query(g, predicate="dwithin", distance=min_width_m):
            j = int(j)
            if j <= i:
                continue
            d = g.distance(geoms[j])
            if 0 < d < min_width_m:
                a, b = nearest_points(g, geoms[j])
                mid = Point((a.x + b.x) / 2, (a.y + b.y) / 2)
                found.append(NarrowPassage(mid, round(d, 2), (hard[i].symbol, hard[j].symbol)))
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
    features: list[MapFeature], extent: BBox | BaseGeometry, building_merge_m: float = 0.6
) -> tuple[list[MapFeature], list[NarrowPassage]]:
    """Run every cleanup step in order; return features and legibility problems.

    building_merge_m: buildings closer than the minimum same-colour gap
    (0.15 mm = 0.6 m at 1:4000) are merged, as the gap couldn't be printed.
    """
    out = prefer_lds_buildings(repair_areas(features))
    out = merge_touching(out, BUILDING, building_merge_m)
    out = repair_areas(clip_to_extent(out, extent))
    out = remove_terrain_on_structures(out)
    out = drop_duplicate_cliffs(out)
    out = simplify_no_entry(out)
    return out, narrow_passages(out)

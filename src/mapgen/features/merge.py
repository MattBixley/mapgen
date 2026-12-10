"""Merge lidar/aerial landcover into the mapped features.

Mapped sources (OSM, LINZ, council) win: landcover areas only fill gaps no
mapped area covers. Trees are thinned for sprint maps (IOF best practice:
keep only prominent trees): small-tree points are dropped, and large-tree
points need a big enough canopy and must not duplicate a mapped tree.
"""

from __future__ import annotations

from shapely import STRtree
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from mapgen.features.model import MapFeature

TREE_SYMBOLS = frozenset({"417", "418"})
SMALL_TREE = "418"
MIN_TREE_CANOPY_M2 = 50.0  # about an 8 m crown: "prominent" at 1:4000
NEAR_MAPPED_TREE_M = 4.0
MIN_FILL_AREA_M2 = 25.0
# Map-surround and line-only symbols never block landcover fills.
NOT_COVER = frozenset({"900", "901", "902", "601"})


def _is_area(f: MapFeature) -> bool:
    return f.geometry.geom_type in ("Polygon", "MultiPolygon")


def _parts(geom: BaseGeometry) -> list[BaseGeometry]:
    return [g for g in getattr(geom, "geoms", [geom]) if not g.is_empty]


def merge_landcover(
    mapped: list[MapFeature],
    landcover: list[MapFeature],
    *,
    min_tree_canopy_m2: float = MIN_TREE_CANOPY_M2,
    near_tree_m: float = NEAR_MAPPED_TREE_M,
    min_fill_m2: float = MIN_FILL_AREA_M2,
) -> list[MapFeature]:
    covered_parts = [f.geometry for f in mapped if _is_area(f) and f.symbol not in NOT_COVER]
    covered = unary_union(covered_parts) if covered_parts else None
    buildings = [f.geometry for f in mapped if f.symbol == "521"]
    building_tree = STRtree(buildings) if buildings else None
    mapped_trees = [f.geometry for f in mapped if f.symbol in TREE_SYMBOLS]
    tree_tree = STRtree(mapped_trees) if mapped_trees else None

    out = list(mapped)
    for f in landcover:
        if f.symbol in TREE_SYMBOLS:
            if f.symbol == SMALL_TREE:
                continue
            if float(f.tags.get("area_m2", "0")) < min_tree_canopy_m2:
                continue
            if building_tree is not None and len(
                building_tree.query(f.geometry, predicate="intersects")
            ):
                continue
            if tree_tree is not None and len(
                tree_tree.query(f.geometry, predicate="dwithin", distance=near_tree_m)
            ):
                continue
            out.append(f)
        elif _is_area(f):
            rest = f.geometry.difference(covered) if covered is not None else f.geometry
            for part in _parts(rest):
                if part.geom_type == "Polygon" and part.area >= min_fill_m2:
                    out.append(MapFeature(f.symbol, part, dict(f.tags), list(f.flags)))
        else:
            out.append(f)
    return out


# Green vegetation never covers these: buildings, water, paved areas. Not 520:
# green stays under private land in the draft so the field check can choose.
FOREST = "405"
GREEN_BLOCKERS = frozenset({"521", "522", "301", "302", "714"})


def _blocks_green(f: MapFeature) -> bool:
    return _is_area(f) and (f.symbol in GREEN_BLOCKERS or f.symbol.startswith("501"))


def add_greens(
    mapped: list[MapFeature], greens: list[MapFeature], *, min_area_m2: float = MIN_FILL_AREA_M2
) -> list[MapFeature]:
    """Add green vegetation areas, cut out of buildings, water and paved areas.

    Greens may overlap open land (green is drawn above it); forest (405) is
    cut where green lies, as its white fill is drawn above green.
    """
    blockers = [f.geometry for f in mapped if _blocks_green(f)]
    blocked = unary_union(blockers) if blockers else None
    out = []
    added = []
    for f in greens:
        rest = f.geometry.difference(blocked) if blocked is not None else f.geometry
        for part in _parts(rest):
            if part.geom_type == "Polygon" and part.area >= min_area_m2:
                added.append(MapFeature(f.symbol, part, dict(f.tags), list(f.flags)))
    # 405 is filled with "white over green", drawn above the greens: cut it
    # where there is green so the green shows.
    green = unary_union([g.geometry for g in added]) if added else None
    for f in mapped:
        if (
            f.symbol != FOREST
            or green is None
            or not _is_area(f)
            or not f.geometry.intersects(green)
        ):
            out.append(f)
            continue
        for part in _parts(f.geometry.difference(green)):
            if part.geom_type == "Polygon" and part.area >= min_area_m2:
                out.append(MapFeature(f.symbol, part, dict(f.tags), list(f.flags)))
    return out + added

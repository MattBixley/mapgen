"""Merge lidar/aerial landcover into the mapped features.

Mapped sources (OSM, LINZ, council) win: landcover areas only fill gaps no
mapped area covers. Trees are thinned for sprint maps (IOF best practice:
keep only prominent trees): small-tree points are dropped, and large-tree
points need a big enough canopy and must not duplicate a mapped tree.
"""

from __future__ import annotations

from shapely import STRtree
from shapely.geometry import Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from mapgen.area import BBox
from mapgen.features.model import MapFeature
from mapgen.features.symbols import DEFAULT_SCALE, SPRINT_CODES, StageCodes, ground_m2
from mapgen.features.water import add_sea, is_coastline

TREE_SYMBOLS = frozenset({"417", "418"})
SMALL_TREE = "418"
MIN_TREE_CANOPY_M2 = 50.0  # about an 8 m crown: a real tree, so not scaled
NEAR_MAPPED_TREE_M = 4.0
MIN_FILL_MM2 = 1.5625  # 25 m2 at 1:4000
MIN_FILL_AREA_M2 = ground_m2(MIN_FILL_MM2)
# Ground covers that may lie under a screen such as marsh (StageCodes.overlays);
# paved ground and water never do.
UNDER_SCREENS = frozenset({"401", "402", "403", "404", "405", "406", "408", "410"})
# Map-surround and line-only symbols never block landcover fills.
NOT_COVER = frozenset({"900", "901", "902", "601"})


def _is_area(f: MapFeature) -> bool:
    return f.geometry.geom_type in ("Polygon", "MultiPolygon")


def _parts(geom: BaseGeometry) -> list[BaseGeometry]:
    return [g for g in getattr(geom, "geoms", [geom]) if not g.is_empty]


def _landcover_extent(landcover: list[MapFeature]) -> Polygon:
    areas = [f.geometry for f in landcover if _is_area(f)]
    if not areas:
        return Polygon()
    return box(*unary_union(areas).bounds)


def merge_landcover(
    mapped: list[MapFeature],
    landcover: list[MapFeature],
    *,
    min_tree_canopy_m2: float = MIN_TREE_CANOPY_M2,
    near_tree_m: float = NEAR_MAPPED_TREE_M,
    min_fill_m2: float | None = None,
    scale: int = DEFAULT_SCALE,
    extent: BBox | Polygon | None = None,
    overlays: frozenset[str] = frozenset(),
) -> list[MapFeature]:
    """Add landcover where no mapped area lies; thin landcover trees.

    `overlays` (StageCodes.overlays) are screens that don't hide the ground
    cover under them: vegetation and open land are kept there.

    Water (including the sea built here from coastline lines, over `extent`
    or else the landcover's bounds) is mapped, so landcover never covers it.
    min_fill_m2 defaults to MIN_FILL_MM2 on paper at `scale`.
    """
    if min_fill_m2 is None:
        min_fill_m2 = ground_m2(MIN_FILL_MM2, scale)
    if any(is_coastline(f) for f in mapped):
        mapped = add_sea(mapped, extent if extent is not None else _landcover_extent(landcover))
    covered_parts = [f.geometry for f in mapped if _is_area(f) and f.symbol not in NOT_COVER]
    covered = unary_union(covered_parts) if covered_parts else None
    solid = covered
    if any(f.symbol in overlays for f in mapped):
        hiding = [f for f in mapped if f.symbol not in NOT_COVER | overlays]
        solid = unary_union([f.geometry for f in hiding if _is_area(f)])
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
            cover = solid if f.symbol in UNDER_SCREENS else covered
            rest = f.geometry.difference(cover) if cover is not None else f.geometry
            for part in _parts(rest):
                if part.geom_type == "Polygon" and part.area >= min_fill_m2:
                    out.append(MapFeature(f.symbol, part, dict(f.tags), list(f.flags)))
        else:
            out.append(f)
    return out


# Green vegetation never covers GREEN_BLOCKERS (features/symbols.py) or paved
# areas. Not 520: green stays under private land in the draft.
FOREST = "405"


def _blocks_green(f: MapFeature, blockers: frozenset[str]) -> bool:
    return _is_area(f) and (f.symbol in blockers or f.symbol.startswith("501"))


def _cut(geom: BaseGeometry, blockers: list[BaseGeometry], tree: STRtree | None) -> BaseGeometry:
    """``geom`` minus the blockers that intersect it."""
    if tree is None:
        return geom
    near = tree.query(geom, predicate="intersects")
    if not len(near):
        return geom
    return geom.difference(unary_union([blockers[int(i)] for i in near]))


def add_greens(
    mapped: list[MapFeature],
    greens: list[MapFeature],
    *,
    min_area_m2: float | None = None,
    scale: int = DEFAULT_SCALE,
    codes: StageCodes = SPRINT_CODES,
) -> list[MapFeature]:
    """Add green vegetation areas, cut out of buildings, water and paved areas.

    Greens may overlap open land (green is drawn above it); forest (405) is
    cut where green lies, as its white fill is drawn above green.
    """
    if min_area_m2 is None:
        min_area_m2 = ground_m2(MIN_FILL_MM2, scale)
    # Each green is cut by the union of only the blockers it touches: one
    # union of every building and road of a suburb made each difference slow
    # (bayfield: 7160 greens, 2 minutes; now seconds).
    blockers = [f.geometry for f in mapped if _blocks_green(f, codes.green_blockers)]
    tree = STRtree(blockers) if blockers else None
    out = []
    added = []
    for f in greens:
        rest = _cut(f.geometry, blockers, tree)
        for part in _parts(rest):
            if part.geom_type == "Polygon" and part.area >= min_area_m2:
                added.append(MapFeature(f.symbol, part, dict(f.tags), list(f.flags)))
    # 405 is filled with "white over green", drawn above the greens: cut it
    # where there is green so the green shows.
    green_geoms = [g.geometry for g in added]
    green_tree = STRtree(green_geoms) if green_geoms else None
    for f in mapped:
        near = (
            green_tree.query(f.geometry, predicate="intersects")
            if green_tree is not None and f.symbol == FOREST and _is_area(f)
            else []
        )
        if not len(near):
            out.append(f)
            continue
        cut = f.geometry.difference(unary_union([green_geoms[int(i)] for i in near]))
        for part in _parts(cut):
            if part.geom_type == "Polygon" and part.area >= min_area_m2:
                out.append(MapFeature(f.symbol, part, dict(f.tags), list(f.flags)))
    return out + added

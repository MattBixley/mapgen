"""Places where the building outlines and the lidar heights disagree.

- An outline with nothing standing in it: the building was demolished, or built
  after the lidar was flown.
- Something flat, not green and at least ``TALL_M`` high outside every outline:
  a building that is missing, or a stand, tank or parked truck. Bridges are left out.

Both are drawn as a red hatched area (symbol 951) to look at in the field. The
map itself is not changed: only a visit tells which source is right. Buildings on
private land (520) are left out, since nobody runs there.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
from rasterio.features import geometry_mask, shapes
from rasterio.windows import Window, from_bounds
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry
from shapely.strtree import STRtree

from mapgen.features.model import MapFeature
from mapgen.terrain import landcover as lc
from mapgen.terrain.surfaces import blur

DISAGREE_CODE = "951"
BUILDING_CODES = ("521", "521.1")
PRIVATE_CODE = "520"

EMPTY_MEDIAN_M = 1.0  # half of the outline is lower than this ...
EMPTY_HIGH_M = 1.5  # ... and nine tenths lower than this
TALL_M = 3.0
MIN_AREA_M2 = 20.0  # an outline, or the flat middle of a roof
ROOF_EDGE_M = 1.0  # the drop at its edge hides this much of a flat roof
CLEAR_M = 1.0  # eaves reach this far past an outline
ROUGH_M = 0.3  # a cell further than this from its neighbours' mean is not a roof

# Landcover of a roof outside the outlines: mostly paved, and grass where it is greenish.
NOT_GREEN = (lc.PAVED, lc.GRASS, lc.OTHER)

Array = np.ndarray[Any, Any]


def _polygons(geom: BaseGeometry) -> list[BaseGeometry]:
    parts = getattr(geom, "geoms", [geom])
    return [p for p in parts if p.geom_type == "Polygon" and not p.is_empty]


def _is_bridge(feature: MapFeature) -> bool:
    return feature.symbol.startswith("512") or any(f.startswith("bridge") for f in feature.flags)


def _is_empty(outline: BaseGeometry, height: rasterio.DatasetReader) -> bool:
    """Whether the lidar has nothing building-high inside the outline."""
    inside = outline.buffer(-1)
    exact = from_bounds(*outline.bounds, transform=height.transform)
    col, row = math.floor(exact.col_off), math.floor(exact.row_off)
    width = math.ceil(exact.col_off + exact.width) - col
    window = Window(col, row, width, math.ceil(exact.row_off + exact.height) - row)
    data = height.read(1, window=window, boundless=True, masked=True)
    if data.size == 0:
        return False
    cells = ~geometry_mask(
        [outline if inside.is_empty else inside], data.shape, height.window_transform(window)
    )
    values = data[cells].compressed()
    if values.size < max(4, cells.sum() / 2):
        return False  # mostly unknown
    return bool(np.median(values) < EMPTY_MEDIAN_M and np.percentile(values, 90) < EMPTY_HIGH_M)


def _roofs(height: rasterio.DatasetReader, classes: Array) -> list[BaseGeometry]:
    """Flat, tall areas that are neither green nor inside a building outline."""
    h = height.read(1, masked=True).filled(0.0).astype(np.float32)
    near = np.pad(h, 1, mode="edge")
    mean = (near[:-2, 1:-1] + near[2:, 1:-1] + near[1:-1, :-2] + near[1:-1, 2:]) / 4
    flat = blur((np.abs(h - mean) < ROUGH_M).astype(np.float32), 1.0) > 0.6
    roof = (h >= TALL_M) & flat & np.isin(classes, NOT_GREEN)
    found = shapes(roof.astype(np.uint8), mask=roof, transform=height.transform)
    opened = [shape(s).buffer(-1).buffer(1) for s, _ in found]  # drops thin edges
    middles = [p for g in opened for p in _polygons(g) if p.area >= MIN_AREA_M2]
    return [p.buffer(ROOF_EDGE_M, join_style="mitre") for p in middles]


def disagreements(
    features: list[MapFeature], ndsm: Path, landcover: Path, lidar_year: str = ""
) -> list[MapFeature]:
    """Red hatched areas where building outlines and heights do not match."""
    private = [f.geometry for f in features if f.symbol == PRIVATE_CODE]
    private_tree = STRtree(private)

    def open_ground(geom: BaseGeometry) -> bool:
        spot = geom.representative_point()
        return len(private_tree.query(spot, predicate="within")) == 0

    outlines = [p for f in features if f.symbol in BUILDING_CODES for p in _polygons(f.geometry)]
    survey = f"the lidar ({lidar_year})" if lidar_year else "the lidar"
    gone = f"building: nothing stands here in {survey}. Demolished, or newer?"
    missing = f"no building mapped, but {survey} has something 3 m or higher. What is it?"
    out: list[MapFeature] = []
    with rasterio.open(landcover) as src:
        classes = src.read(1)
    with rasterio.open(ndsm) as height:
        for outline in outlines:
            if outline.area >= MIN_AREA_M2 and open_ground(outline) and _is_empty(outline, height):
                out.append(MapFeature(DISAGREE_CODE, outline, flags=[gone]))
        bridges = [f.geometry for f in features if _is_bridge(f)]
        tree = STRtree(outlines + bridges)
        for roof in _roofs(height, classes):
            touching = tree.query(roof, predicate="dwithin", distance=CLEAR_M)
            if len(touching) == 0 and open_ground(roof):
                out.append(
                    MapFeature(DISAGREE_CODE, roof.simplify(math.sqrt(0.5)), flags=[missing])
                )
    return out

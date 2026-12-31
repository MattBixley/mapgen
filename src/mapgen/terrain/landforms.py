"""Small knolls and pits from the DEM, as places to check in the field.

karttapullautin only reports features from about 1.2 m high, and club maps show
many lower ones. Each bump in the ground is measured from its top down to where
it joins higher ground, after the wider slope is taken out, then ranked by its
height against the steepness around it. Most candidates are not on club maps, so
they are drawn on a hidden template and never as map symbols.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import rasterio

from mapgen.terrain import landcover as lc
from mapgen.terrain.rasters import _write
from mapgen.terrain.surfaces import blur

Float = np.ndarray[Any, np.dtype[np.float32]]
Mask = np.ndarray[Any, np.dtype[np.bool_]]

SMOOTH_M = 1.0  # takes out lidar noise
TREND_M = 8.0  # the wider ground a bump stands on
SLOPE_M = 6.0  # the ground whose steepness it is ranked against
MIN_HEIGHT_M = 0.2
MAX_WIDTH_M = 12.0  # wider features show in the contours
LIKELY_PER_KM2 = 60  # knolls and pits each
POSSIBLE_PER_KM2 = 120  # with the likely ones
RING_M = 6.0

# Palette values: kind, then likely or only possible.
KNOLL, KNOLL_WEAK, PIT, PIT_WEAK = 1, 2, 3, 4
PALETTE = {
    0: (0, 0, 0, 0),
    KNOLL: (200, 60, 0, 255),
    KNOLL_WEAK: (250, 160, 90, 255),
    PIT: (90, 0, 180, 255),
    PIT_WEAK: (180, 130, 230, 255),
}


@dataclass(frozen=True)
class Landform:
    row: int
    col: int
    height_m: float  # above the ground around it, or depth of a pit
    likely: bool


def _smooth(z: Float, seen: Float, sigma: float) -> Float:
    """Blur ``z`` from the cells with data only."""
    return np.asarray(blur(z * seen, sigma) / np.maximum(blur(seen, sigma), 1e-3))


def _prominence(z: Float, row: int, col: int, max_cells: int) -> float:
    """Height of a top above the lowest ground in reach before anything higher.

    Spreads out from the top, highest cell first, until it meets higher ground,
    the edge of the grid, or ``max_cells``.
    """
    top = low = float(z[row, col])
    rows, cols = z.shape
    reached = {(row, col)}
    heap = [(-top, row, col)]
    for _ in range(max_cells):
        if not heap:
            break
        level, y, x = heapq.heappop(heap)
        low = min(low, -level)
        for q in ((y + dy, x + dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1)):
            if q in reached:
                continue
            if not (0 <= q[0] < rows and 0 <= q[1] < cols):
                return top - low
            height = float(z[q])
            if height > top:
                return top - low
            reached.add(q)
            heapq.heappush(heap, (-height, *q))
    return top - low


def _peaks(z: Float) -> Mask:
    """Cells at least as high as their eight neighbours."""
    padded = np.pad(z, 1, constant_values=-np.inf)
    rows, cols = z.shape
    peak = np.ones(z.shape, dtype=np.bool_)
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            peak &= z >= padded[dy : dy + rows, dx : dx + cols]
    return peak


def find_landforms(z: Float, usable: Mask, cell_m: float, pits: bool = False) -> list[Landform]:
    """The best knoll (or pit) candidates, strongest first, by number per km²."""
    seen = usable.astype(np.float32)
    if not usable.any():
        return []
    z = np.where(usable, z - z[usable].mean(), 0).astype(np.float32)
    if pits:
        z = -z
    bumps = _smooth(z, seen, SMOOTH_M / cell_m) - _smooth(z, seen, TREND_M / cell_m)
    d_rows, d_cols = np.gradient(_smooth(z, seen, SLOPE_M / cell_m), cell_m)
    slope = np.hypot(d_rows, d_cols)
    # Beside a gap or the edge the wider ground is only half known.
    clear = usable & (blur(seen, TREND_M / cell_m) > 0.95)
    max_cells = int(math.pi * (MAX_WIDTH_M / 2 / cell_m) ** 2)
    found: list[tuple[float, float, int, int]] = []
    for row, col in np.argwhere(_peaks(bumps) & clear).tolist():
        height = _prominence(bumps, row, col, max_cells)
        if height >= MIN_HEIGHT_M:
            found.append((height / (float(slope[row, col]) + 0.1), height, row, col))
    found.sort(reverse=True)
    km2 = float(clear.sum()) * cell_m**2 / 1e6
    likely = math.ceil(LIKELY_PER_KM2 * km2)
    return [
        Landform(row, col, height, likely=i < likely)
        for i, (_, height, row, col) in enumerate(found[: math.ceil(POSSIBLE_PER_KM2 * km2)])
    ]


def _ring(cell_m: float) -> Mask:
    r = math.ceil(RING_M / cell_m)
    y, x = np.mgrid[-r : r + 1, -r : r + 1]
    d = np.hypot(y, x) * cell_m
    return np.asarray((d <= RING_M) & (d > RING_M - max(1.5, cell_m)))


def landform_template(dem: Path, out: Path, landcover: Path | None = None) -> Path:
    """Rings round knoll (orange) and pit (purple) candidates; pale ones are weaker.

    Water and buildings are left out where ``landcover`` is on the DEM's grid.
    """
    with rasterio.open(dem) as src:
        ground = src.read(1, masked=True)
        profile = dict(src.profile)
        cell_m = abs(float(src.transform.a))
    usable = ~np.ma.getmaskarray(ground)
    if landcover is not None:
        with rasterio.open(landcover) as src:
            if src.shape == ground.shape and src.transform == profile["transform"]:
                usable &= ~np.isin(src.read(1), (lc.WATER, lc.BUILDING))
    z = ground.filled(0).astype(np.float32)
    ring = _ring(cell_m)
    r = ring.shape[0] // 2
    canvas = np.zeros((z.shape[0] + 2 * r, z.shape[1] + 2 * r), dtype=np.uint8)
    for pits, strong, weak in ((True, PIT, PIT_WEAK), (False, KNOLL, KNOLL_WEAK)):
        for f in reversed(find_landforms(z, usable, cell_m, pits)):  # strongest on top
            window = canvas[f.row : f.row + 2 * r + 1, f.col : f.col + 2 * r + 1]
            window[ring] = strong if f.likely else weak
    rings = canvas[r : r + z.shape[0], r : r + z.shape[1]]
    return _write(out, rings, profile, nodata=0, palette=PALETTE)

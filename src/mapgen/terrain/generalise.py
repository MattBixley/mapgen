"""Raster generalisation of nested green levels before vectorising.

After cassini ``src/vegetation_areas.rs`` and Trier 2015:

1. each level is taken cumulatively (``levels >= k``: everything at least that
   dense), then closed and opened with growing disc kernels, so gaps narrower
   than the closing close and strips narrower than the opening go;
2. islands are removed densest level first and holes filled lightest level
   first, each with its own minimum area, and the levels are re-nested
   (a denser level never pokes out of a lighter one);
3. the cleaned levels are one class raster again, so vectorising it gives
   polygons that are cut out of each other and share their boundaries;
4. ``shapely.coverage_simplify`` simplifies the whole coverage at once, which
   keeps the shared edges shared (no gaps, no overlaps, no slivers).

Sizes are ground metres for 1:4000 (1 mm² on the map = 16 m²); ISSprOM
2019-2 minimums are 1 / 0.5 / 0.3 mm² for 406 / 408 / 410.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace

import numpy as np
import numpy.typing as npt
import shapely
from affine import Affine
from rasterio.features import shapes, sieve
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

from mapgen.terrain.lidar_grid import closing, opening

Levels = npt.NDArray[np.uint8]


@dataclass(frozen=True)
class CleanupParams:
    """Generalisation settings, one entry per level from light to dark."""

    # (closing radius, opening radius) in metres, applied in order (growing kernels;
    # Trier: close 7 / open 3, close 9 / open 5 ... px at 1:15k, scaled to 1:4000).
    kernels_m: tuple[tuple[float, float], ...] = ((1.0, 1.0), (2.0, 1.0))
    min_area_m2: tuple[float, ...] = (16.0, 8.0, 5.0)  # islands, per level
    min_hole_m2: tuple[float, ...] = (16.0, 12.0, 8.0)  # holes filled, per level
    simplify_m: float = 0.5  # coverage_simplify tolerance (about 0.12 mm at 1:4000)
    sliver_factor: float = 0.5  # drop polygons under this x the level's minimum area
    # Open land: closing only, so small clearings survive (Schaad 2017).
    open_land: tuple[bool, ...] = field(default_factory=tuple)


DEFAULT_CLEANUP = CleanupParams()


def scaled_cleanup(factor: float, base: CleanupParams = DEFAULT_CLEANUP) -> CleanupParams:
    """``base`` with radii x factor and areas x factor² (a coarser map scale)."""
    if factor == 1.0:
        return base
    return replace(
        base,
        kernels_m=tuple((c * factor, o * factor) for c, o in base.kernels_m),
        min_area_m2=tuple(a * factor * factor for a in base.min_area_m2),
        min_hole_m2=tuple(a * factor * factor for a in base.min_hole_m2),
        simplify_m=base.simplify_m * factor,
    )


def _px(m: float, cell: float) -> int:
    return max(0, round(m / cell))


def _drop_islands(mask: npt.NDArray[np.bool_], px: int) -> npt.NDArray[np.bool_]:
    if px <= 1 or not mask.any():
        return mask
    sieved = np.asarray(sieve(mask.astype(np.uint8), px, connectivity=8), dtype=bool)
    return mask & sieved  # sieving may also fill holes; keep only removals here


def _fill_holes(mask: npt.NDArray[np.bool_], px: int) -> npt.NDArray[np.bool_]:
    if px <= 1 or mask.all() or not mask.any():
        return mask
    sieved = np.asarray(sieve(mask.astype(np.uint8), px, connectivity=4), dtype=bool)
    return mask | sieved  # keep only fills here


def clean_levels(levels: Levels, cell_m: float, params: CleanupParams = DEFAULT_CLEANUP) -> Levels:
    """Generalise a raster of nested levels (0 = none, 1..n light to dark)."""
    n = int(levels.max()) if levels.size else 0
    n = max(n, len(params.min_area_m2))
    cell2 = cell_m * cell_m
    masks: list[npt.NDArray[np.bool_]] = []
    for k in range(1, n + 1):
        m = levels >= k
        open_only = k - 1 < len(params.open_land) and params.open_land[k - 1]
        for close_m, open_m in params.kernels_m:
            m = closing(m, _px(close_m, cell_m))
            if not open_only:
                m = opening(m, _px(open_m, cell_m))
        masks.append(m)

    def area(seq: Sequence[float], k: int) -> int:
        return round(seq[min(k, len(seq) - 1)] / cell2)

    # Islands, densest first; a removed dense island falls back to the level below.
    # The denser level is added back after the drop: a dense patch that passed its
    # own minimum must not be lost to a lighter level's bigger one (review B2).
    for k in range(n - 1, -1, -1):
        masks[k] = _drop_islands(masks[k], area(params.min_area_m2, k))
        if k + 1 < n:
            masks[k] = masks[k] | masks[k + 1]
    # Holes, lightest first, never outside the level below.
    for k in range(n):
        masks[k] = _fill_holes(masks[k], area(params.min_hole_m2, k))
        if k > 0:
            masks[k] &= masks[k - 1]
    out = np.zeros(levels.shape, dtype=np.uint8)
    for m in masks:
        out += m.astype(np.uint8)
    return out


def levels_to_polygons(
    levels: Levels,
    transform: Affine,
    symbols: Sequence[str],
    params: CleanupParams = DEFAULT_CLEANUP,
) -> dict[str, list[BaseGeometry]]:
    """Vectorise a level raster as one coverage, simplify it together, and
    return the polygons per symbol (``symbols[k-1]`` for level k)."""
    cell = abs(transform.a)
    data = levels.astype(np.uint8)
    polys: list[BaseGeometry] = []
    values: list[int] = []
    for geom, value in shapes(data, mask=data > 0, connectivity=4, transform=transform):
        polys.append(shape(geom))
        values.append(int(value))
    out: dict[str, list[BaseGeometry]] = {s: [] for s in symbols}
    if not polys:
        return out
    simplified = shapely.coverage_simplify(np.asarray(polys, dtype=object), params.simplify_m)
    for geom, value in zip(simplified, values, strict=True):
        k = min(value, len(symbols))
        floor = params.sliver_factor * params.min_area_m2[min(k - 1, len(params.min_area_m2) - 1)]
        parts = getattr(geom, "geoms", [geom])
        for part in parts:
            if part.geom_type == "Polygon" and part.area >= max(floor, cell * cell):
                out[symbols[k - 1]].append(part)
    return out

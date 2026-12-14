"""Green (406 / 408 / 410) from lidar vegetation density on a 1 m grid.

pullauta's undergrowth is counted on 18 m cells, too coarse for 1:4000, and
height-only shrub classes call gorse "light green". This measures how much of
the lidar is stopped between 0.2 and 2 m above ground (review section 5,
research ideas 1, 5 and 6):

- V = occupied 0.5 m voxels in the band, G = occupied voxels below it
  (``lidar_grid``; voxel thinning removes the flight-line overlap bias);
- both are blurred with Trier's tapered 2 m neighbourhood as a normalised
  convolution ``blur(v·m)/blur(m)``, where the mask m drops roofs, water and
  cells with too few pulses (fewer than 8 in the 3x3 window = no data);
- ``NDVD = (V - G)/(V + G)`` with Trier 2015's 2 pts/m² thresholds
  -0.2 / 0.20 / 0.60 for 406 / 408 / 410, or Blaze's blocked proportion
  ``V/(V + G)`` with 0.1 / 0.4 / 0.7. The two are the same ratio
  (NDVD = 2 p - 1); only the thresholds differ;
- walk-or-denser cells under 3 m canopy with NDVI above 0.2 are gorse,
  broom or flax more often than not in NZ: they become 410 with a flag;
- the levels are generalised in raster space (``generalise``) and
  vectorised as one coverage.

Output matches ``pullauta_greens``: nested 406/408/410 MapFeatures, tagged
``source=lidar-density``. ``pullauta_greens`` stays as the fallback.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
import rasterio
from rasterio.warp import Resampling, reproject
from shapely import STRtree

from mapgen.area import NZTM
from mapgen.features.model import MapFeature
from mapgen.terrain.generalise import (
    DEFAULT_CLEANUP,
    CleanupParams,
    clean_levels,
    levels_to_polygons,
)
from mapgen.terrain.lidar_grid import LidarRasters, box_sum, dilate, masked_blur, taper_kernel
from mapgen.terrain.water import ndvi_on_grid

log = logging.getLogger(__name__)

F64 = npt.NDArray[np.float64]
Bool2D = npt.NDArray[np.bool_]

SYMBOLS = ("406", "408", "410")
SOURCE = "lidar-density"
FLAG = "green from lidar density (0.2-2 m); runnability?"
GORSE_FLAG = "dense low shrub (gorse, broom, flax?): impassable?"
LANDCOVER_BUILDING, LANDCOVER_CANOPY, LANDCOVER_SHRUB, LANDCOVER_WATER = 1, 2, 3, 7


@dataclass(frozen=True)
class DensityParams:
    """Thresholds and windows; tunable by the calibration harness."""

    method: str = "ndvd"  # "ndvd" (Trier) or "blocked" (Blaze)
    ndvd_thresholds: tuple[float, float, float] = (-0.2, 0.20, 0.60)  # Trier, 2 pts/m²
    blocked_thresholds: tuple[float, float, float] = (0.1, 0.4, 0.7)  # Blaze default
    full_m: float = 1.0  # Trier neighbourhood: full weight inside 1 m ...
    zero_m: float = 2.0  # ... falling to zero at 2 m
    min_pulses: int = 8  # pulses in the 3x3 window, else no data (lidar-o)
    min_samples: float = 1.0  # blurred V + G per cell, else no data
    roof_share: float = 0.3  # building-class share of returns that marks a roof cell
    gorse_max_chm_m: float = 3.0
    gorse_min_ndvi: float = 0.2
    gorse_min_level: int = 2  # 408 or denser
    gorse_flag_share: float = 0.5  # share of a 410 polygon that must be gorse cells


DEFAULT_DENSITY = DensityParams()


def _read_classes(landcover: Path, r: LidarRasters) -> npt.NDArray[np.uint8]:
    out = np.zeros(r.shape, dtype=np.uint8)
    with rasterio.open(landcover) as src:
        reproject(
            rasterio.band(src, 1),
            out,
            dst_transform=r.transform,
            dst_crs=NZTM,
            resampling=Resampling.nearest,
        )
    return out


def density_index(
    r: LidarRasters, exclude: Bool2D | None = None, params: DensityParams = DEFAULT_DENSITY
) -> tuple[F64, Bool2D]:
    """(index, valid): NDVD or blocked proportion per cell; valid marks cells
    with enough pulses that are not roof or excluded (water)."""
    p = params
    returns = r.returns.astype(np.float64)
    with np.errstate(invalid="ignore", divide="ignore"):
        roof = np.where(returns > 0, r.building / returns, 0.0) > p.roof_share
    valid = (box_sum(r.pulses, 1) >= p.min_pulses) & ~roof
    if exclude is not None:
        valid &= ~exclude
    kernel = taper_kernel(p.full_m, p.zero_m, r.cell_m)
    v = masked_blur(r.band, valid, kernel)
    g = masked_blur(r.below, valid, kernel)
    total = v + g
    valid &= np.nan_to_num(total) >= p.min_samples
    with np.errstate(invalid="ignore", divide="ignore"):
        blocked = np.where(total > 0, v / total, np.nan)
    index = blocked if p.method == "blocked" else 2.0 * blocked - 1.0
    return np.where(valid, index, np.nan), valid


def density_levels(
    r: LidarRasters,
    *,
    exclude: Bool2D | None = None,
    vegetation: Bool2D | None = None,
    ndvi: npt.NDArray[np.float32] | None = None,
    params: DensityParams = DEFAULT_DENSITY,
) -> tuple[npt.NDArray[np.uint8], Bool2D]:
    """(levels, gorse): 0 none, 1-3 for 406/408/410, and the cells promoted
    to 410 as likely gorse/broom/flax."""
    p = params
    index, valid = density_index(r, exclude, p)
    thresholds = p.blocked_thresholds if p.method == "blocked" else p.ndvd_thresholds
    levels = np.zeros(r.shape, dtype=np.uint8)
    filled = np.nan_to_num(index, nan=-np.inf)
    for t in thresholds:
        levels += (filled >= t).astype(np.uint8)
    levels[~valid] = 0
    if vegetation is not None:
        levels[~vegetation] = 0
    gorse = np.zeros(r.shape, dtype=bool)
    if ndvi is not None:
        low = np.nan_to_num(r.chm, nan=np.inf) < p.gorse_max_chm_m
        gorse = (levels >= p.gorse_min_level) & low & (np.nan_to_num(ndvi) > p.gorse_min_ndvi)
        levels[gorse] = len(thresholds)
    return levels, gorse


def lidar_greens(
    r: LidarRasters,
    *,
    landcover: Path | None = None,
    nir: Path | None = None,
    water: Bool2D | None = None,
    params: DensityParams = DEFAULT_DENSITY,
    cleanup: CleanupParams = DEFAULT_CLEANUP,
) -> list[MapFeature]:
    """Nested 406/408/410 areas from lidar density (see the module docstring).

    ``landcover``: landcover.tif; its buildings and water are masked out and
    green is kept only near canopy or shrub cells (cars, walls and fences also
    return 0.2-2 m hits). ``nir``: the (R, G, B, NIR) nir.tif, for the gorse
    flag. ``water``: a water mask on the lidar grid (``water.water_mask``).
    """
    exclude = np.zeros(r.shape, dtype=bool) if water is None else water.copy()
    vegetation: Bool2D | None = None
    if landcover is not None and landcover.exists():
        classes = _read_classes(landcover, r)
        exclude |= np.isin(classes, (LANDCOVER_BUILDING, LANDCOVER_WATER))
        vegetation = dilate(np.isin(classes, (LANDCOVER_CANOPY, LANDCOVER_SHRUB)), 1)
    ndvi = ndvi_on_grid(nir, r.transform, r.shape) if nir is not None and nir.exists() else None
    levels, gorse = density_levels(
        r, exclude=exclude, vegetation=vegetation, ndvi=ndvi, params=params
    )
    levels = clean_levels(levels, r.cell_m, cleanup)
    polys = levels_to_polygons(levels, r.transform, SYMBOLS, cleanup)
    gorse_polys = _gorse_polygons(gorse, r)
    out: list[MapFeature] = []
    for symbol in SYMBOLS:
        for poly in polys[symbol]:
            tags = {"source": SOURCE, "class": symbol, "area_m2": f"{poly.area:.0f}"}
            flags = [FLAG]
            if symbol == SYMBOLS[-1] and _share(poly, gorse_polys) >= params.gorse_flag_share:
                tags["shrub"] = "gorse/broom/flax?"
                flags = [GORSE_FLAG]
            out.append(MapFeature(symbol, poly, tags, flags))
    counts = {s: sum(1 for f in out if f.symbol == s) for s in SYMBOLS}
    log.info("lidar density greens: %s", counts)
    return out


def _gorse_polygons(gorse: Bool2D, r: LidarRasters) -> STRtree | None:
    if not gorse.any():
        return None
    from rasterio.features import shapes
    from shapely.geometry import shape

    data = gorse.astype(np.uint8)
    geoms = [shape(g) for g, _ in shapes(data, mask=gorse, connectivity=8, transform=r.transform)]
    return STRtree(geoms)


def _share(poly: object, tree: STRtree | None) -> float:
    if tree is None:
        return 0.0
    area = float(getattr(poly, "area", 0.0)) or 1.0
    hits = tree.query(poly, predicate="intersects")
    return float(sum(tree.geometries[i].intersection(poly).area for i in hits)) / area


def level_areas(features: list[MapFeature]) -> dict[str, float]:
    """Total area per symbol in hectares (for reports)."""
    out: dict[str, float] = {}
    for f in features:
        out[f.symbol] = out.get(f.symbol, 0.0) + f.geometry.area / 10_000
    return {k: round(v, 2) for k, v in sorted(out.items())}

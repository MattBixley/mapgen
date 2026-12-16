"""Open water from lidar (and near-infrared imagery where present).

Water is what the landcover classifier used to call paved: flat, low and not
green (review M1: 33 ha of Otago Harbour at bayfield became 501.5). Lidar
sees it three ways:

- returns classified as water (ASPRS class 9, which LINZ surveys use);
- voids: still water reflects the laser away, so there are no returns at all;
- few returns on low ground, with a strongly negative NDVI (water absorbs
  near-infrared) in sunlit imagery. NDVI just below zero is not enough: dry
  asphalt and gravel sit at -0.02 to -0.2, which once drew most roads at
  Wanaka as water. Nor is dark imagery: tree shade reads -0.3 to -0.6.

Pale or shallow water above that NDVI is left to class 9 and to the mapped
water of OSM, LINZ and the councils.

Voids only count when they touch class 9 water. Other evidence never spreads
into them: one false cell beside a gap in the survey flooded 3.9 km2. The mask is closed, opened and
sieved to a minimum area, and building cells are never water.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
import rasterio
from affine import Affine
from rasterio.features import rasterize, shapes, sieve
from rasterio.warp import Resampling, reproject
from shapely.geometry import shape

from mapgen.area import NZTM
from mapgen.terrain.lidar_grid import LidarRasters, box_sum, closing, dilate, opening

Bool2D = npt.NDArray[np.bool_]
F32 = npt.NDArray[np.float32]


@dataclass(frozen=True)
class WaterParams:
    min_class9_share: float = 0.5  # share of a cell's returns classified as water
    void_radius_m: float = 1.0  # a void cell has no returns within this radius
    max_ndvi: float = -0.3  # clear water; roads reach about -0.2
    max_height_m: float = 0.3  # nothing standing on it
    sparse_ratio: float = 0.5  # returns under this x the median: sparse
    close_m: float = 2.0
    open_m: float = 1.0
    min_area_m2: float = 50.0
    building_buffer_m: float = 1.0


DEFAULT_WATER = WaterParams()
# max(R, G, B) on 0-255. Tree shade at Kuriheka is 31-41; rivers and lakes are 50 or more.
SHADE_MAX_BRIGHTNESS = 45.0


def ndvi_on_grid(nir: Path, transform: Affine, shape_: tuple[int, int]) -> F32:
    """NDVI from a (R, G, B, NIR) GeoTIFF such as landcover/nir.tif, resampled
    onto a grid (bilinear); NaN where there is no imagery."""
    bands = np.full((2, *shape_), np.nan, dtype=np.float32)
    with rasterio.open(nir) as src:
        for i, b in enumerate((1, 4)):
            reproject(
                rasterio.band(src, b),
                bands[i],
                src_nodata=src.nodata,
                dst_transform=transform,
                dst_crs=NZTM,
                dst_nodata=np.nan,
                resampling=Resampling.bilinear,
            )
    red, near = bands
    with np.errstate(invalid="ignore", divide="ignore"):
        out = (near - red) / (near + red)
    return np.where(near + red > 0, out, np.nan).astype(np.float32)


def sunlit_ndvi(nir: Path, transform: Affine, shape_: tuple[int, int]) -> F32:
    """ndvi_on_grid, NaN in deep shade, where NDVI is as low as over water."""
    ndvi = ndvi_on_grid(nir, transform, shape_)
    brightness = np.zeros(shape_, dtype=np.float32)
    band = np.empty(shape_, dtype=np.float32)
    with rasterio.open(nir) as src:
        for b in (1, 2, 3):
            reproject(
                rasterio.band(src, b),
                band,
                src_nodata=src.nodata,
                dst_transform=transform,
                dst_crs=NZTM,
                dst_nodata=0,
                resampling=Resampling.bilinear,
            )
            brightness = np.fmax(brightness, band)
    return np.where(brightness < SHADE_MAX_BRIGHTNESS, np.nan, ndvi).astype(np.float32)


def label_components(mask: Bool2D, transform: Affine) -> npt.NDArray[np.int32]:
    """8-connected component labels (1..n; 0 = background), no scipy."""
    data = mask.astype(np.uint8)
    polys = [
        (shape(g), i)
        for i, (g, _) in enumerate(
            shapes(data, mask=mask, connectivity=8, transform=transform), start=1
        )
    ]
    if not polys:
        return np.zeros(mask.shape, dtype=np.int32)
    labels = rasterize(polys, out_shape=mask.shape, transform=transform, fill=0, dtype="int32")
    return np.where(mask, labels, 0).astype(np.int32)


def water_mask(
    r: LidarRasters,
    ndvi: F32 | None = None,
    buildings: Bool2D | None = None,
    params: WaterParams = DEFAULT_WATER,
) -> Bool2D:
    """Water cells on the lidar 1 m grid (see the module docstring).

    ``ndvi``: from :func:`sunlit_ndvi`, NaN where it says nothing about water.
    """
    p = params
    cell = r.cell_m
    returns = r.returns.astype(np.float64)
    with np.errstate(invalid="ignore", divide="ignore"):
        share9 = np.where(returns > 0, r.water / returns, 0.0)
    core = share9 >= p.min_class9_share
    candidate = core

    low = ~(np.nan_to_num(r.chm, nan=0.0) > p.max_height_m)
    if ndvi is not None:
        covered = returns > 0
        med_ret = float(np.median(returns[covered])) if covered.any() else 0.0
        sparse = returns < p.sparse_ratio * med_ret
        candidate = core | ((np.nan_to_num(ndvi, nan=1.0) < p.max_ndvi) & low & sparse)

    rpx = max(0, round(p.void_radius_m / cell))
    void = box_sum(returns > 0, rpx) == 0
    if void.any() and core.any():
        # The void test leaves a rim of rpx cells next to returns: bridge it.
        labels = label_components(void | dilate(core, rpx + 1), r.transform)
        keep = np.zeros(int(labels.max()) + 1, dtype=bool)
        keep[np.unique(labels[core])] = True
        keep[0] = False
        candidate = candidate | (void & keep[labels])

    roofs = r.building > 0
    if buildings is not None:
        roofs |= buildings
    roofs = dilate(roofs, max(0, round(p.building_buffer_m / cell)))
    m = closing(candidate, max(0, round(p.close_m / cell)))
    m = opening(m, max(0, round(p.open_m / cell))) & ~roofs
    px = max(1, round(p.min_area_m2 / (cell * cell)))
    if m.any():
        m = m & np.asarray(sieve(m.astype(np.uint8), px, connectivity=8), dtype=bool)
    return np.asarray(m, dtype=bool)


def write_water_mask(mask: Bool2D, transform: Affine, path: Path) -> Path:
    """uint8 GeoTIFF, 1 = water, 0 = not; derive_landcover(water=...) reads it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        path, "w", driver="GTiff", width=mask.shape[1], height=mask.shape[0], count=1,
        dtype="uint8", crs=NZTM, transform=transform, nodata=255, compress="deflate",
        num_threads="ALL_CPUS",
    ) as dst:  # fmt: skip
        dst.write(mask.astype(np.uint8), 1)
    return path

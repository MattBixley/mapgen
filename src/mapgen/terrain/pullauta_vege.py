"""Green vegetation areas from pullauta's classified vegetation bitmap.

With ``vege_bitmode=1`` karttapullautin writes ``temp/vegetation_bit.png`` on
the same 1 m grid as ``vegetation.png``/``.pgw``. Its codes are 0 = white
(runnable), 1 = yellow (open), and 2.. = green shades, one per
``greenshades`` threshold (0.2|0.35|0.5|0.7|1.3|2.6|4 -> codes 2-8; see
karttapullautin src/vegetation.rs). Green measures lidar returns 0.9-2 m
above ground, i.e. undergrowth that slows running.

The shades become the green gradient: 406 slow running, 408 walk, 410
impassable. Each level is taken cumulatively (everything at least that
dense), sieved, vectorised and smoothed with round buffers (opening then
closing), then cut out of the level below so the areas nest without
overlap. In town, cars, walls and fences also return 0.9-2 m hits, so
green is kept only where the landcover classes say canopy or shrub.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import numpy.typing as npt
import rasterio
from affine import Affine
from rasterio.enums import Resampling
from rasterio.features import shapes, sieve
from rasterio.warp import reproject
from shapely import prepare
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from mapgen.area import NZTM
from mapgen.features.model import MapFeature

# (symbol, lowest bitmap code) from light to dark green.
GREEN_LEVELS: tuple[tuple[str, int], ...] = (("406", 2), ("408", 4), ("410", 7))
VEGETATION_CLASSES = (2, 3)  # landcover.tif: canopy, shrub
MIN_AREA_M2 = 16.0  # 1 mm² at 1:4000; compliance applies per-symbol minimums later
SMOOTH_M = 2.0  # majority-filter radius (5x5 cells at 1 m)
SIMPLIFY_M = 0.3
FLAG = "green from lidar undergrowth density; runnability?"


def read_world_file(pgw: Path) -> Affine:
    a, d, b, e, c, f = (float(v) for v in pgw.read_text().split()[:6])
    # World files give the centre of the top-left pixel; Affine wants its corner.
    return Affine(a, b, c - a / 2 - b / 2, d, e, f - d / 2 - e / 2)


def _read_bitmap(png: Path) -> npt.NDArray[np.uint8]:
    with rasterio.open(png) as src:
        return np.asarray(src.read(1), dtype=np.uint8)


def _vegetation_mask(
    landcover: Path, shape_: tuple[int, int], transform: Affine
) -> npt.NDArray[np.bool_]:
    classes = np.zeros(shape_, dtype=np.uint8)
    with rasterio.open(landcover) as src:
        reproject(
            rasterio.band(src, 1),
            classes,
            dst_transform=transform,
            dst_crs=NZTM,
            resampling=Resampling.nearest,
        )
    return np.isin(classes, VEGETATION_CLASSES)


def _majority(mask: npt.NDArray[np.bool_], r: int) -> npt.NDArray[np.bool_]:
    """True where most cells of the (2r+1)^2 window are True: rounds edges,
    removes specks and fills pinholes (summed-area table, no scipy)."""
    k = 2 * r + 1
    s = np.pad(mask.astype(np.int32), ((r + 1, r), (r + 1, r))).cumsum(0).cumsum(1)
    count = s[k:, k:] - s[:-k, k:] - s[k:, :-k] + s[:-k, :-k]
    return np.asarray(count * 2 > k * k)


def _smooth(mask: npt.NDArray[np.bool_], transform: Affine) -> list[BaseGeometry]:
    cell = abs(transform.a)
    smoothed = _majority(mask, max(1, round(SMOOTH_M / cell)))
    px = max(1, round(MIN_AREA_M2 / (cell * cell)))
    data = np.asarray(sieve(smoothed.astype(np.uint8), px, connectivity=4), dtype=np.uint8)
    out = []
    for g, _ in shapes(data, mask=data == 1, connectivity=4, transform=transform):
        # Round off the raster staircase: a small closing, then simplify.
        poly = shape(g).buffer(cell, quad_segs=2).buffer(-cell, quad_segs=2)
        out.append(poly.simplify(SIMPLIFY_M))
    return out


def _polygons(geom: BaseGeometry) -> list[BaseGeometry]:
    parts = getattr(geom, "geoms", [geom])
    return [p for p in parts if p.geom_type == "Polygon" and p.area >= MIN_AREA_M2]


def pullauta_greens(bitmap: Path, pgw: Path, landcover: Path | None = None) -> list[MapFeature]:
    """Smoothed, nested 406/408/410 areas from vegetation_bit.png."""
    codes = _read_bitmap(bitmap)
    transform = read_world_file(pgw)
    if landcover is not None and landcover.exists():
        codes = np.where(_vegetation_mask(landcover, codes.shape, transform), codes, 0)
    levels = [(sym, _smooth(codes >= lo, transform)) for sym, lo in GREEN_LEVELS]
    out: list[MapFeature] = []
    for i, (symbol, polys) in enumerate(levels):
        denser = unary_union(levels[i + 1][1]) if i + 1 < len(levels) else None
        if denser is not None:
            prepare(denser)
        for poly in polys:
            cut = denser is not None and not denser.is_empty and denser.intersects(poly)
            own = poly.difference(denser) if cut else poly
            for part in _polygons(own):
                tags = {"source": "pullauta", "class": symbol, "area_m2": f"{part.area:.0f}"}
                out.append(MapFeature(symbol, part, tags, [FLAG]))
    return out

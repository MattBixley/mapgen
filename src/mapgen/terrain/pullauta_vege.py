"""Green vegetation areas from pullauta's classified vegetation bitmap.

With ``vege_bitmode=1`` karttapullautin writes ``temp/vegetation_bit.png`` on
the same 1 m grid as ``vegetation.png``/``.pgw``. Its codes are 0 = white
(runnable), 1 = yellow (open), and 2.. = green shades, one per
``greenshades`` threshold (karttapullautin src/vegetation.rs). The sprint
ini has three shades (0.27|0.81|1.89, mapant-germany), so codes 2, 3 and 4
map one-to-one to 406 slow running, 408 walk and 410 impassable. Green
measures lidar returns 0.9-2 m above ground, i.e. undergrowth that slows
running.

``pullauta_greens`` turns the codes into a level raster and generalises it
in raster space (``generalise``: growing-kernel closing and opening, nested
island and hole removal, one coverage simplified together), so the areas
nest without overlap and share their edges. ``lidar_vege.lidar_greens`` is
the finer 1 m density alternative; this stays as the fallback.

In town, cars, walls and fences also return 0.9-2 m hits; pass
``landcover`` to keep green only where the landcover classes say canopy or
shrub. The build passes none, so the draft shows all of pullauta's green.
"""

from __future__ import annotations

import warnings
from pathlib import Path

import geopandas as gpd
import numpy as np
import numpy.typing as npt
import pandas as pd
import rasterio
from affine import Affine
from rasterio.enums import Resampling
from rasterio.errors import NotGeoreferencedWarning
from rasterio.features import shapes, sieve
from rasterio.warp import reproject
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from mapgen.area import NZTM
from mapgen.features.model import MapFeature
from mapgen.terrain.generalise import (
    DEFAULT_CLEANUP,
    CleanupParams,
    clean_levels,
    levels_to_polygons,
)

# (symbol, lowest bitmap code) from light to dark green; one shade each with
# greenshades=0.27|0.81|1.89 in config/pullauta-sprint.ini.
GREEN_LEVELS: tuple[tuple[str, int], ...] = (("406", 2), ("408", 3), ("410", 4))
VEGETATION_CLASSES = (2, 3)  # landcover.tif: canopy, shrub
MIN_AREA_M2 = 16.0  # 1 mm² at 1:4000; compliance applies per-symbol minimums later
SMOOTH_M = 2.0  # majority-filter radius (5x5 cells at 1 m)
SIMPLIFY_M = 0.3
FLAG = "green from lidar undergrowth density; runnability?"


def read_world_file(pgw: Path) -> Affine:
    a, d, b, e, c, f = (float(v) for v in pgw.read_text(encoding="utf-8").split()[:6])
    # World files give the centre of the top-left pixel; Affine wants its corner.
    return Affine(a, b, c - a / 2 - b / 2, d, e, f - d / 2 - e / 2)


def _read_bitmap(png: Path) -> npt.NDArray[np.uint8]:
    # The PNG has no georeferencing of its own (the .pgw gives it), so GDAL's
    # NotGeoreferencedWarning is expected and only noise.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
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


def pullauta_greens(
    bitmap: Path,
    pgw: Path,
    landcover: Path | None = None,
    cleanup: CleanupParams = DEFAULT_CLEANUP,
) -> list[MapFeature]:
    """Generalised, nested 406/408/410 areas from vegetation_bit.png."""
    codes = _read_bitmap(bitmap)
    transform = read_world_file(pgw)
    if landcover is not None and landcover.exists():
        codes = np.where(_vegetation_mask(landcover, codes.shape, transform), codes, 0)
    levels = np.zeros(codes.shape, dtype=np.uint8)
    for _, lo in GREEN_LEVELS:
        levels += (codes >= lo).astype(np.uint8)
    levels = clean_levels(levels, abs(transform.a), cleanup)
    symbols = [s for s, _ in GREEN_LEVELS]
    polys = levels_to_polygons(levels, transform, symbols, cleanup)
    out: list[MapFeature] = []
    for symbol in symbols:
        for part in polys[symbol]:
            tags = {"source": "pullauta", "class": symbol, "area_m2": f"{part.area:.0f}"}
            out.append(MapFeature(symbol, part, tags, [FLAG]))
    return out


# Runnability levels written as shapefiles, light to dark. Codes 0 white,
# 1 yellow, 2-8 green shades; greens are cumulative (at least that dense).
LEVEL_NAMES: dict[str, str] = {
    "401": "open land",
    "405": "forest, easy running",
    "406": "slow running",
    "408": "walk",
    "410": "impassable",
}
GREEN_SYMBOLS = ("406", "408", "410")


def vegetation_levels(bitmap: Path, pgw: Path) -> dict[str, list[BaseGeometry]]:
    """Pullauta's vegetation as non-overlapping 401/405/406/408/410 polygons.

    No landcover mask: the levels match pullauta's vegetation.png. Each level
    is smoothed like pullauta_greens, then the denser levels are cut out of it.
    """
    codes = _read_bitmap(bitmap)
    transform = read_world_file(pgw)
    lo = dict(GREEN_LEVELS)
    raw = {
        "401": unary_union(_smooth(codes == 1, transform)),
        "405": unary_union(_smooth(codes == 0, transform)),
        **{s: unary_union(_smooth(codes >= lo[s], transform)) for s in GREEN_SYMBOLS},
    }
    cut = {
        "401": raw["401"].difference(raw["406"]).difference(raw["405"]),
        "405": raw["405"].difference(raw["406"]),
        "406": raw["406"].difference(raw["408"]),
        "408": raw["408"].difference(raw["410"]),
        "410": raw["410"],
    }
    return {s: _polygons(g) for s, g in cut.items()}


def write_level_shapefiles(levels: dict[str, list[BaseGeometry]], folder: Path) -> Path:
    """One <symbol>.shp per level plus vegetation_levels.shp with all of them (NZTM)."""
    folder.mkdir(parents=True, exist_ok=True)
    frames = []
    for symbol, polys in levels.items():
        frame = gpd.GeoDataFrame(
            {
                "symbol": [symbol] * len(polys),
                "level": [LEVEL_NAMES[symbol]] * len(polys),
                "area_m2": [round(p.area) for p in polys],
            },
            geometry=list(polys),
            crs=NZTM,
        )
        frame.to_file(folder / f"{symbol}.shp")
        frames.append(frame)
    all_levels = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs=NZTM)
    all_levels.to_file(folder / "vegetation_levels.shp")
    return folder


def greens_from_shapefiles(folder: Path) -> list[MapFeature]:
    """The 406/408/410 areas from write_level_shapefiles, as map features."""
    out: list[MapFeature] = []
    for symbol in GREEN_SYMBOLS:
        path = folder / f"{symbol}.shp"
        if not path.exists():
            continue
        for geom in gpd.read_file(path).geometry:
            tags = {"source": "pullauta", "class": symbol, "area_m2": f"{geom.area:.0f}"}
            out.append(MapFeature(symbol, geom, tags, [FLAG]))
    return out

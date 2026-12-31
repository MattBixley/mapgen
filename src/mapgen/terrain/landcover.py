"""Vegetation, single trees and paved-surface candidates from rasters.

Everything is computed on the 1 m DEM grid:

- nDSM = DSM - DEM (height above ground, negatives clipped to 0);
- greenness from LINZ near-infrared imagery (NDVI) where the ``nz-imagery``
  bucket has an RGBNIR survey over the area, else from the RGB aerial
  (chromatic excess green, 2g - r - b);
- slope from the DEM, and a building mask from the LINZ outlines (+1 m).

Each cell gets one class (codes in ``landcover.tif``):

====  ========  =========================================================
code  class     rule
====  ========  =========================================================
0     nodata    DEM or DSM missing
1     building  inside a LINZ building outline (dilated by 1 m)
2     canopy    nDSM >= 2.5 m and green (or rough and in shadow)
3     shrub     0.5 <= nDSM < 2.5 m and green
4     grass     nDSM < 0.3 m and green
5     paved     nDSM < 0.3 m, not green, grey or dark, slope < 15 degrees
6     other     everything else (bare soil, coloured surfaces, cars...)
7     water     lidar water mask (see ``water.py``); without lidar, NDVI
                < -0.3, low, flat and sunlit
====  ========  =========================================================

Water is tested before paved: dark, grey, flat water used to come out as
paved (review M1, 33 ha of Otago Harbour at bayfield).

Specks are sieved out, the classes vectorised and turned into MapFeatures:
small canopy blobs become single trees (418 / 417), large ones white forest
(405); shrub areas 408, grass 401, paved candidates 501.5 and water 301
(``CLASS_SYMBOLS``). All are drafts
for field check; OSM / LINZ area features take precedence when merged.

Imagery: Toitū Te Whenua LINZ, CC BY 4.0.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urljoin

import geopandas as gpd
import numpy as np
import rasterio
import rasterio.errors
import requests
from affine import Affine
from rasterio.features import rasterize, shapes, sieve
from rasterio.transform import array_bounds
from rasterio.warp import Resampling, reproject
from rasterio.windows import Window, from_bounds
from shapely.geometry import Point, shape
from shapely.geometry.base import BaseGeometry

from mapgen.area import NZTM, Area
from mapgen.cache import Workspace, session
from mapgen.features.model import MapFeature
from mapgen.fetch.elevation import (
    GDAL_ENV,
    WORKERS,
    Collection,
    JsonGetter,
    _asset_urls,
    _collection,
    _intersects,
    _json_getter,
    candidate_items,
    raster_path,
)

log = logging.getLogger(__name__)

FloatArray = np.ndarray[Any, np.dtype[np.float32]]
BoolArray = np.ndarray[Any, np.dtype[np.bool_]]
ByteArray = np.ndarray[Any, np.dtype[np.uint8]]

IMAGERY_CATALOG_URL = "https://nz-imagery.s3.ap-southeast-2.amazonaws.com/catalog.json"

# Class codes in landcover.tif.
NODATA, BUILDING, CANOPY, SHRUB, GRASS, PAVED, OTHER, WATER = range(8)
CLASS_NAMES = {
    NODATA: "nodata",
    BUILDING: "building",
    CANOPY: "canopy",
    SHRUB: "shrub",
    GRASS: "grass",
    PAVED: "paved",
    OTHER: "other",
    WATER: "water",
}
# Area symbol for each class code, for every stage that turns codes into map
# areas (gap fill should use this too; review features.md #4). Canopy is 405
# here; small canopy blobs become single trees in to_features.
CLASS_SYMBOLS: dict[int, str] = {
    CANOPY: "405",
    SHRUB: "408",
    GRASS: "401",
    PAVED: "501.5",
    WATER: "301",
}
PALETTE = {
    NODATA: (0, 0, 0, 0),
    BUILDING: (90, 90, 90, 255),
    CANOPY: (0, 140, 0, 255),
    SHRUB: (120, 200, 80, 255),
    GRASS: (255, 220, 90, 255),
    PAVED: (200, 170, 130, 255),
    OTHER: (255, 255, 255, 255),
    WATER: (0, 160, 230, 255),
}

# Heights above ground (nDSM), metres. Terje's bands are 0.3 / 1.3 / 4 m; the
# tree line is lower here so street trees and hedgerow trees are caught.
TREE_MIN_M = 2.5
SHRUB_MIN_M = 0.5
GROUND_MAX_M = 0.3
CANOPY_ROUGHNESS_M = 0.5  # 3x3 nDSM std: tree crowns are rough, roofs smooth

# Greenness. NDVI from RGBNIR; chromatic excess green (2g - r - b) from RGB.
NDVI_GREEN = 0.2
NDVI_WATER = -0.3  # clear water; asphalt and gravel reach about -0.2 (see water.py)
WATER_MAX_SLOPE_DEG = 5.0
EXG_GREEN = 0.05
# Spectral tests on 0-255 RGB: brightness = max(R,G,B), saturation = (max-min)/max.
SHADOW_MAX_BRIGHTNESS = 60.0  # darker than this: greenness is unreliable
PAVED_MAX_SATURATION = 0.2  # grey
PAVED_DARK_BRIGHTNESS = 80.0  # or dark (asphalt)
PAVED_MAX_SLOPE_DEG = 15.0  # Dunedin streets: median grey low cell missed at 8° was 11°

BUILDING_BUFFER_M = 1.0
NIR_READ_RES_M = 0.5  # read the COG at about this (picks an overview), then average to 1 m

# Raster cleaning and vectorising.
SIEVE_CANOPY_M2 = 4.0
SIEVE_OTHER_M2 = 10.0
SIMPLIFY_M = 0.5

# Feature rules (areas in m²).
SMALL_TREE_MAX_M2 = 20.0  # below: 418 small tree
LARGE_TREE_MAX_M2 = 150.0  # below: 417 prominent large tree; above: 405 forest
SHRUB_MIN_AREA_M2 = 25.0
GRASS_MIN_AREA_M2 = 30.0
PAVED_MIN_AREA_M2 = 30.0
WATER_MIN_AREA_M2 = 50.0

FLAG_CANOPY = "vegetation: canopy from lidar; runnable underneath?"
FLAG_SHRUB = "vegetation: shrubs from lidar/aerial; runnability?"
FLAG_PAVED = "paved? (from aerial + lidar)"
FLAG_BARE = "bare ground from aerial + lidar: rough open (403), or paved (501)?"
FLAG_TREE = "tree from lidar canopy; prominent?"
FLAG_WATER = "water from lidar/NDVI: shoreline? crossable?"


@dataclass
class Grid:
    transform: Any  # affine.Affine
    shape: tuple[int, int]  # rows, cols

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        left, bottom, right, top = array_bounds(*self.shape, self.transform)
        return (left, bottom, right, top)

    @property
    def cell_m2(self) -> float:
        return float(abs(self.transform.a * self.transform.e))


@dataclass
class Spectral:
    """Per-cell spectral layers on the grid (NaN = no imagery)."""

    green: BoolArray
    brightness: FloatArray
    saturation: FloatArray
    valid: BoolArray
    source: str  # human-readable, for the report
    nir_fraction: float = 0.0  # share of cells whose greenness came from NIR
    ndvi: FloatArray | None = None  # NaN where there is no NIR


class Surfacer(Protocol):
    """Redoes the ground cells: new classes, and smooth polygons per class."""

    def __call__(
        self,
        classes: ByteArray,
        ndsm: FloatArray,
        slope: FloatArray,
        grid: Grid,
        rgb: FloatArray,
        nir: FloatArray | None,
    ) -> tuple[ByteArray, dict[int, list[BaseGeometry]]]: ...


@dataclass
class LandcoverResult:
    features: list[MapFeature]
    classes: Path  # landcover.tif (uint8 codes, with palette)
    ndsm: Path  # ndsm.tif (float32 metres)
    greenness_source: str
    nir_fraction: float
    fractions: dict[str, float] = field(default_factory=dict)  # class -> share of valid cells
    counts: dict[str, int] = field(default_factory=dict)  # symbol -> features


# --- raster inputs -----------------------------------------------------------


def _read_on_grid(
    path: Path, grid: Grid, band: int = 1, resampling: Resampling = Resampling.bilinear
) -> FloatArray:
    """One band resampled onto the grid (bilinear by default), NaN where missing."""
    dest = np.full(grid.shape, np.nan, dtype=np.float32)
    with rasterio.open(path) as src:
        reproject(
            rasterio.band(src, band),
            dest,
            src_nodata=src.nodata,
            dst_transform=grid.transform,
            dst_crs=NZTM,
            dst_nodata=np.nan,
            resampling=resampling,
        )
    return dest


def slope_deg(dem: FloatArray, grid: Grid) -> FloatArray:
    """Slope in degrees (NaN cells are filled with the mean before differencing)."""
    z = np.where(np.isnan(dem), np.nanmean(dem) if np.isfinite(dem).any() else 0.0, dem)
    if min(z.shape) < 2:
        return np.zeros(z.shape, dtype=np.float32)
    res = float(abs(grid.transform.a))
    d_rows, d_cols = np.gradient(z, res, res)
    out: FloatArray = np.degrees(np.arctan(np.hypot(d_rows, d_cols))).astype(np.float32)
    return out


def roughness(ndsm: FloatArray) -> FloatArray:
    """Standard deviation of nDSM in a 3x3 window."""
    padded = np.pad(np.nan_to_num(ndsm), 1, mode="edge")
    win = np.lib.stride_tricks.sliding_window_view(padded, (3, 3))
    return win.std(axis=(-1, -2)).astype(np.float32)


def building_mask(buildings: Path | None, grid: Grid) -> BoolArray:
    if buildings is None or not buildings.exists():
        return np.zeros(grid.shape, dtype=bool)
    # lds.gpkg holds several layers; name it, or a change in fetch order would
    # turn parcels into the building mask (review outputs.md, W6).
    layer = "buildings" if "buildings" in set(gpd.list_layers(buildings)["name"]) else None
    df = gpd.read_file(buildings, layer=layer)
    if df.empty:
        return np.zeros(grid.shape, dtype=bool)
    if df.crs is not None and df.crs.to_epsg() != 2193:
        df = df.to_crs(NZTM)
    geoms = [(g.buffer(BUILDING_BUFFER_M), 1) for g in df.geometry if g is not None]
    burned = rasterize(geoms, out_shape=grid.shape, transform=grid.transform, fill=0)
    return np.asarray(burned, dtype=bool)


def _brightness_saturation(rgb: FloatArray) -> tuple[FloatArray, FloatArray]:
    hi = rgb.max(axis=0)
    lo = rgb.min(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        sat = np.where(hi > 0, (hi - lo) / hi, 0.0)
    return hi.astype(np.float32), sat.astype(np.float32)


def excess_green(rgb: FloatArray) -> FloatArray:
    """Chromatic excess green 2g - r - b (g = G / (R+G+B)); ~0 for grey."""
    total = rgb.sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        r, g, b = (np.where(total > 0, rgb[i] / total, np.nan) for i in range(3))
    return (2 * g - r - b).astype(np.float32)


def ndvi(red: FloatArray, nir: FloatArray) -> FloatArray:
    with np.errstate(invalid="ignore", divide="ignore"):
        out = (nir - red) / (nir + red)
    return np.where(nir + red > 0, out, np.nan).astype(np.float32)


def read_aerial(aerial: Path, grid: Grid) -> FloatArray:
    """RGB aerial averaged onto the grid: (3, rows, cols) float32, NaN outside."""
    out = np.full((3, *grid.shape), np.nan, dtype=np.float32)
    with rasterio.open(aerial) as src:
        for i in range(3):
            reproject(
                rasterio.band(src, i + 1),
                out[i],
                src_nodata=src.nodata,
                dst_transform=grid.transform,
                dst_crs=NZTM,
                dst_nodata=np.nan,
                resampling=Resampling.average,
            )
    return out


# --- LINZ near-infrared imagery ------------------------------------------------


def find_nir_collections(
    get: JsonGetter,
    bbox_wgs84: tuple[float, float, float, float],
    *,
    catalog_url: str = IMAGERY_CATALOG_URL,
    ref_year: int | None = None,
) -> list[Collection]:
    """RGBNIR imagery collections over the bbox, best first.

    Best = closest in year to ``ref_year`` (the DSM survey) if given, else
    newest; then the finest ground sample distance. Drafts are skipped.
    """
    catalog = get(catalog_url)
    urls = [
        urljoin(catalog_url, link["href"])
        for link in catalog.get("links", [])
        if link.get("rel") == "child" and "/rgbnir/" in link.get("href", "")
    ]
    with ThreadPoolExecutor(WORKERS) as pool:
        raw = list(pool.map(get, urls))
    gsd = {u: float(d.get("gsd") or 99.0) for u, d in zip(urls, raw, strict=True)}
    colls = [_collection(u, d) for u, d in zip(urls, raw, strict=True)]
    hits = [c for c in colls if _intersects(c.bbox, bbox_wgs84) and "draft" not in c.title.lower()]
    hits.sort(key=lambda c: gsd[c.url])
    if ref_year is None:
        hits.sort(key=lambda c: c.end[:4], reverse=True)
    else:
        hits.sort(key=lambda c: abs(int(c.end[:4] or 0) - ref_year))
    return hits


def _read_nir_asset(url: str, dest: FloatArray, grid: Grid) -> None:
    """Average one RGBNIR(+alpha) COG onto ``dest`` (4, rows, cols), filling empty cells."""
    with rasterio.open(raster_path(url)) as src:
        if src.count < 4:
            return
        window = from_bounds(*grid.bounds, transform=src.transform)
        window = window.round_offsets().round_lengths()
        full = Window(0, 0, src.width, src.height)
        try:
            window = window.intersection(full)
        except rasterio.errors.WindowError:  # no overlap
            return
        factor = max(1.0, NIR_READ_RES_M / abs(src.transform.a))
        out_shape = (
            max(1, math.ceil(window.height / factor)),
            max(1, math.ceil(window.width / factor)),
        )
        bands = [1, 2, 3, 4] + ([5] if src.count >= 5 else [])
        data = src.read(bands, window=window, out_shape=(len(bands), *out_shape))
        win_tf = src.window_transform(window) @ Affine.scale(
            window.width / out_shape[1], window.height / out_shape[0]
        )
        alpha = data[4] if len(bands) == 5 else np.full(out_shape, 255, dtype=data.dtype)
        valid = alpha > 0
        part = np.full((4, *grid.shape), np.nan, dtype=np.float32)
        for i in range(4):
            reproject(
                np.where(valid, data[i], np.nan).astype(np.float32),
                part[i],
                src_transform=win_tf,
                src_crs=src.crs,
                src_nodata=np.nan,
                dst_transform=grid.transform,
                dst_crs=NZTM,
                dst_nodata=np.nan,
                resampling=Resampling.average,
            )
    fill = np.isnan(dest[3]) & ~np.isnan(part[3])
    dest[:, fill] = part[:, fill]


def fetch_nir(
    area: Area,
    ws: Workspace,
    grid: Grid,
    *,
    get: JsonGetter | None = None,
    http: requests.Session | None = None,
    catalog_url: str = IMAGERY_CATALOG_URL,
    ref_year: int | None = None,
) -> tuple[FloatArray, list[str]] | None:
    """(R, G, B, NIR) on the grid from LINZ RGBNIR imagery, or None if none covers it.

    Cached as ``landcover/nir.tif`` (float32, NaN = no data) plus ``nir.json``.
    """
    folder = ws.cache("landcover")
    out, meta = folder / "nir.tif", folder / "nir.json"
    if out.exists() and meta.exists():
        with rasterio.open(out) as src:
            if src.shape == grid.shape and src.transform == grid.transform:
                titles: list[str] = json.loads(meta.read_text(encoding="utf-8"))["sources"]
                return src.read().astype(np.float32), titles
    getter = get or _json_getter(folder, http or session())
    dest = np.full((4, *grid.shape), np.nan, dtype=np.float32)
    used: list[str] = []
    with rasterio.Env(**GDAL_ENV):
        for coll in find_nir_collections(
            getter, area.bbox_wgs84(), catalog_url=catalog_url, ref_year=ref_year
        ):
            assets = _asset_urls(
                getter, candidate_items(coll, area.buffered_bbox), area.bbox_wgs84()
            )
            before = int(np.isnan(dest[3]).sum())
            for url in assets:
                _read_nir_asset(url, dest, grid)
            if int(np.isnan(dest[3]).sum()) < before:
                used.append(coll.title)
                log.info("landcover: NIR from %s", coll.title)
            if not np.isnan(dest[3]).any():
                break
    if not used:
        return None
    with rasterio.open(
        out,
        "w",
        driver="GTiff",
        width=grid.shape[1],
        height=grid.shape[0],
        count=4,
        dtype="float32",
        crs=NZTM,
        transform=grid.transform,
        nodata=np.nan,
        compress="deflate",
        num_threads="ALL_CPUS",
    ) as dst:
        dst.write(dest)
    meta.write_text(json.dumps({"sources": used}, indent=1), encoding="utf-8")
    return dest, used


def spectral_layers(rgb: FloatArray, nir: FloatArray | None, source: str) -> Spectral:
    """Greenness and grey/dark tests, from NIR where present, else from RGB."""
    exg = excess_green(rgb)
    green = exg > EXG_GREEN
    valid = ~np.isnan(rgb).any(axis=0)
    nir_cells = np.zeros(green.shape, dtype=bool)
    spec_rgb = rgb
    index: FloatArray | None = None
    if nir is not None:
        nir_cells = ~np.isnan(nir).any(axis=0)
        index = ndvi(nir[0], nir[3])
        green = np.where(nir_cells, index > NDVI_GREEN, green)
        # Use the NIR survey's own RGB for the grey/dark tests, to match dates.
        spec_rgb = np.where(nir_cells[None], nir[:3], rgb)
        valid = valid | nir_cells
    brightness, saturation = _brightness_saturation(spec_rgb)
    frac = float(nir_cells.mean()) if nir_cells.size else 0.0
    return Spectral(green & valid, brightness, saturation, valid, source, frac, index)


# --- classification ----------------------------------------------------------


def classify(
    ndsm: FloatArray,
    slope: FloatArray,
    spec: Spectral,
    buildings: BoolArray,
    water: BoolArray | None = None,
) -> ByteArray:
    """Per-cell class codes (see module docstring).

    ``water``: a lidar water mask on the grid (``water.water_mask``); it wins
    over every class but buildings, also where the DEM or DSM is missing.
    Without it, sunlit, low, flat cells with NDVI < NDVI_WATER are water when
    NIR is present.
    """
    known = ~np.isnan(ndsm)
    h = np.nan_to_num(ndsm)
    green = spec.green
    shadow = spec.valid & (spec.brightness < SHADOW_MAX_BRIGHTNESS)
    rough = roughness(ndsm) > CANOPY_ROUGHNESS_M
    grey_or_dark = (spec.saturation < PAVED_MAX_SATURATION) | (
        spec.brightness < PAVED_DARK_BRIGHTNESS
    )
    out = np.full(ndsm.shape, OTHER, dtype=np.uint8)
    low = h < GROUND_MAX_M
    out[low & spec.valid & ~green & grey_or_dark & (slope < PAVED_MAX_SLOPE_DEG)] = PAVED
    out[low & green] = GRASS
    out[(h >= SHRUB_MIN_M) & (h < TREE_MIN_M) & green] = SHRUB
    out[(h >= TREE_MIN_M) & (green | (shadow & rough))] = CANOPY
    wet = np.zeros(ndsm.shape, dtype=bool)
    if water is not None:
        wet = water.copy()
    elif spec.ndvi is not None:
        dark_nir = np.nan_to_num(spec.ndvi, nan=1.0) < NDVI_WATER
        wet = low & known & dark_nir & ~shadow & (slope < WATER_MAX_SLOPE_DEG)
    out[wet] = WATER
    out[buildings] = BUILDING
    out[~known & ~wet] = NODATA
    return out


def clean(classes: ByteArray, cell_m2: float = 1.0) -> ByteArray:
    """Sieve specks: canopy blobs < SIEVE_CANOPY_M2, other blobs < SIEVE_OTHER_M2.

    Pass 1 removes every speck below the canopy size. Pass 2 sieves the rest at
    the larger size with canopy hidden (so small canopy blobs survive), then
    puts the canopy back.
    """
    mask = classes != NODATA
    canopy_px = max(1, round(SIEVE_CANOPY_M2 / cell_m2))
    other_px = max(1, round(SIEVE_OTHER_M2 / cell_m2))
    first = np.asarray(sieve(classes, canopy_px, mask=mask, connectivity=4), dtype=np.uint8)
    canopy = first == CANOPY
    hidden = np.where(canopy, OTHER, first).astype(np.uint8)
    second = np.asarray(sieve(hidden, other_px, mask=mask, connectivity=4), dtype=np.uint8)
    second[canopy] = CANOPY
    second[~mask] = NODATA
    return second


def vectorise(classes: ByteArray, grid: Grid) -> dict[int, list[BaseGeometry]]:
    """Polygons per class code (EPSG:2193), unsimplified."""
    kinds = [CANOPY, SHRUB, GRASS, PAVED, WATER]
    wanted = np.isin(classes, kinds)
    out: dict[int, list[BaseGeometry]] = {k: [] for k in kinds}
    for geom, value in shapes(classes, mask=wanted, connectivity=4, transform=grid.transform):
        out[int(value)].append(shape(geom))
    return out


def _height_at(ndsm: FloatArray, grid: Grid, pt: Point) -> float:
    col, row = ~grid.transform @ (pt.x, pt.y)
    r, c = math.floor(row), math.floor(col)  # int() truncates -0.5 to 0
    if 0 <= r < grid.shape[0] and 0 <= c < grid.shape[1] and not np.isnan(ndsm[r, c]):
        return float(ndsm[r, c])
    return 0.0


def paved_as(features: list[MapFeature], symbol: str | None) -> list[MapFeature]:
    """Landcover with its paved candidates drawn as ``symbol`` (None: unchanged).

    Low, flat, grey ground is asphalt in town, but bare earth or gravel elsewhere.
    """
    if symbol is None:
        return features
    return [
        MapFeature(symbol, f.geometry, dict(f.tags) | {"class": "bare"}, [FLAG_BARE])
        if f.symbol == CLASS_SYMBOLS[PAVED]
        else f
        for f in features
    ]


def to_features(
    polygons: dict[int, list[BaseGeometry]],
    ndsm: FloatArray | None = None,
    grid: Grid | None = None,
) -> list[MapFeature]:
    """MapFeatures from class polygons, by the area rules in the module constants."""
    feats: list[MapFeature] = []

    def tags(cls: str, area: float, extra: Iterable[tuple[str, str]] = ()) -> dict[str, str]:
        return {"source": "landcover", "class": cls, "area_m2": f"{area:.0f}", **dict(extra)}

    def area_feature(symbol: str, cls: str, poly: BaseGeometry, flags: list[str]) -> None:
        geom = poly.simplify(SIMPLIFY_M, preserve_topology=True)
        if not geom.is_empty:
            feats.append(MapFeature(symbol, geom, tags(cls, poly.area), flags))

    for poly in polygons.get(CANOPY, []):
        a = poly.area
        if a >= LARGE_TREE_MAX_M2:
            area_feature(CLASS_SYMBOLS[CANOPY], "canopy", poly, [FLAG_CANOPY])
            continue
        pt = poly.centroid
        extra = []
        if ndsm is not None and grid is not None:
            extra.append(("height_m", f"{_height_at(ndsm, grid, pt):.1f}"))
        symbol = "418" if a < SMALL_TREE_MAX_M2 else "417"
        feats.append(MapFeature(symbol, pt, tags("tree", a, extra), [FLAG_TREE]))
    for poly in polygons.get(SHRUB, []):
        if poly.area >= SHRUB_MIN_AREA_M2:
            area_feature(CLASS_SYMBOLS[SHRUB], "shrub", poly, [FLAG_SHRUB])
    for poly in polygons.get(GRASS, []):
        if poly.area >= GRASS_MIN_AREA_M2:
            area_feature(CLASS_SYMBOLS[GRASS], "grass", poly, [])
    for poly in polygons.get(PAVED, []):
        if poly.area >= PAVED_MIN_AREA_M2:
            area_feature(CLASS_SYMBOLS[PAVED], "paved", poly, [FLAG_PAVED])
    for poly in polygons.get(WATER, []):
        if poly.area >= WATER_MIN_AREA_M2:
            area_feature(CLASS_SYMBOLS[WATER], "water", poly, [FLAG_WATER])
    return feats


# --- outputs -------------------------------------------------------------------


def _write(path: Path, data: np.ndarray[Any, Any], grid: Grid, nodata: float) -> Path:
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=grid.shape[1],
        height=grid.shape[0],
        count=1,
        dtype=data.dtype.name,
        crs=NZTM,
        transform=grid.transform,
        nodata=nodata,
        compress="deflate",
        num_threads="ALL_CPUS",
    ) as dst:
        if data.dtype == np.uint8:
            dst.write_colormap(1, PALETTE)  # before the data, or GDAL refuses
        dst.write(data, 1)
    return path


def _dsm_year(dsm: Path) -> int | None:
    meta = dsm.with_suffix(".json")
    try:
        end = json.loads(meta.read_text(encoding="utf-8"))["sources"][0]["end"]
        return int(str(end)[:4])
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None


def _nir_imagery(
    area: Area,
    ws: Workspace,
    grid: Grid,
    dsm: Path,
    *,
    get: JsonGetter | None = None,
    catalog_url: str = IMAGERY_CATALOG_URL,
) -> tuple[FloatArray, list[str]] | None:
    """``fetch_nir`` for the DSM's survey year; None (with a warning) if unreadable."""
    try:
        return fetch_nir(area, ws, grid, get=get, catalog_url=catalog_url, ref_year=_dsm_year(dsm))
    except (OSError, requests.RequestException, rasterio.errors.RasterioError) as err:
        log.warning("landcover: NIR imagery unavailable (%s); using RGB", err)
        return None


def landcover_nir(
    area: Area,
    ws: Workspace,
    dem: Path,
    dsm: Path,
    *,
    get: JsonGetter | None = None,
    catalog_url: str = IMAGERY_CATALOG_URL,
) -> Path | None:
    """Fetch the RGBNIR imagery ``derive_landcover`` uses, ahead of it.

    Returns ``landcover/nir.tif`` (on the DEM grid), or None when no RGBNIR
    survey covers the area or it can't be read. The pipeline calls this before
    the lidar water mask, so every build's water mask sees the same NDVI, not
    whatever an earlier build left in the cache (review B3).
    """
    with rasterio.open(dem) as src:
        grid = Grid(src.transform, (src.height, src.width))
    got = _nir_imagery(area, ws, grid, dsm, get=get, catalog_url=catalog_url)
    return ws.cache("landcover") / "nir.tif" if got is not None else None


def derive_landcover(
    area: Area,
    ws: Workspace,
    dem: Path,
    dsm: Path,
    aerial: Path,
    buildings: Path | None,
    *,
    use_nir: bool = True,
    nir_getter: JsonGetter | None = None,
    nir_catalog_url: str = IMAGERY_CATALOG_URL,
    water: Path | None = None,
    surfacer: Surfacer | None = None,
) -> LandcoverResult:
    """Classify land cover on the DEM grid and return draft MapFeatures.

    ``water``: optional lidar water mask GeoTIFF (1 = water), as written by
    ``water.write_water_mask``; it is resampled onto the DEM grid.
    ``surfacer``: redoes the grass and paved ground (``surfaces.py``, sprint maps).

    Writes ``landcover/landcover.tif`` (uint8 class codes with a palette) and
    ``landcover/ndsm.tif`` (float32 metres), both usable as OOM templates.
    """
    with rasterio.open(dem) as src:
        grid = Grid(src.transform, (src.height, src.width))
    z = _read_on_grid(dem, grid)
    surface = _read_on_grid(dsm, grid)
    ndsm = np.clip(surface - z, 0.0, None).astype(np.float32)
    slope = slope_deg(z, grid)
    rgb = read_aerial(aerial, grid)

    nir: FloatArray | None = None
    source = "RGB excess green (LINZ aerial basemap)"
    if use_nir:
        got = _nir_imagery(area, ws, grid, dsm, get=nir_getter, catalog_url=nir_catalog_url)
        if got is not None:
            nir = got[0]
            source = "NDVI (" + "; ".join(got[1]) + ")"
    spec = spectral_layers(rgb, nir, source)
    if nir is not None and spec.nir_fraction < 1.0:
        spec.source += f", RGB excess green for {1 - spec.nir_fraction:.0%} of cells"

    wet = None
    if water is not None and water.exists():
        wet = np.nan_to_num(_read_on_grid(water, grid, resampling=Resampling.nearest)) >= 0.5
    classes = classify(ndsm, slope, spec, building_mask(buildings, grid), wet)
    classes = clean(classes, grid.cell_m2)
    polygons = vectorise(classes, grid)
    if surfacer is not None:
        classes, smooth = surfacer(classes, ndsm, slope, grid, rgb, nir)
        # Small crowns stay single trees; the ground now runs on below them.
        trees = [p for p in polygons[CANOPY] if p.area < LARGE_TREE_MAX_M2]
        woods = [p for p in smooth.get(CANOPY, []) if p.area >= LARGE_TREE_MAX_M2]
        polygons |= {
            GRASS: smooth.get(GRASS, []),
            PAVED: smooth.get(PAVED, []),
            CANOPY: trees + woods,
        }

    folder = ws.cache("landcover")
    classes_path = _write(folder / "landcover.tif", classes, grid, nodata=NODATA)
    ndsm_out = np.where(np.isnan(ndsm), -9999.0, ndsm).astype(np.float32)
    ndsm_path = _write(folder / "ndsm.tif", ndsm_out, grid, nodata=-9999.0)

    valid = classes != NODATA
    n_valid = max(1, int(valid.sum()))
    fractions = {
        CLASS_NAMES[c]: int((classes == c).sum()) / n_valid for c in range(1, len(CLASS_NAMES))
    }
    feats = to_features(polygons, ndsm, grid)
    counts: dict[str, int] = {}
    for f in feats:
        counts[f.symbol] = counts.get(f.symbol, 0) + 1
    log.info("landcover: %s; %s", spec.source, counts)
    return LandcoverResult(
        feats, classes_path, ndsm_path, spec.source, spec.nir_fraction, fractions, counts
    )

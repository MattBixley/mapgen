"""Paved and grass ground for sprint maps: learned per area, filled and smoothed.

Fixed colour limits fail when grass is dry (it looks grey-brown, like asphalt)
or courts are painted. Every area holds its own examples, though: streets in
OpenStreetMap are paved, and its pitches, parks and golf courses are grass. A
small logistic model learns the difference from the aerial photo, the
near-infrared imagery and the lidar intensity, then rates every ground cell.

The ratings are blurred, so edges run smooth and specks go, and carried under
cars, buildings and small trees, where no ground is seen, so no white is left
beside them. A street's carriageway stays paved below tree crowns.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
import numpy.typing as npt
import pyogrio
import rasterio
import shapely
from rasterio.features import rasterize, shapes, sieve
from rasterio.warp import Resampling, reproject
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

from mapgen.area import NZTM
from mapgen.features.model import MapFeature
from mapgen.terrain import landcover as lc
from mapgen.terrain.lidar_grid import LidarRasters

Float = npt.NDArray[np.float32]
Double = npt.NDArray[np.float64]
Mask = npt.NDArray[np.bool_]
Tags = dict[str, str]

# Carriageway half-widths in metres where OSM has no width or lanes tag.
STREET_HALF_M = {
    "trunk": 5.0, "primary": 5.0, "secondary": 5.0, "tertiary": 4.0,
    "unclassified": 3.5, "residential": 3.5, "living_street": 3.0,
}  # fmt: skip
LANE_M = 3.0
MAX_HALF_M = 10.0
HARD = frozenset({"asphalt", "concrete", "paved", "paving_stones", "tartan", "acrylic"})
SOFT = frozenset({"grass", "ground", "dirt", "earth"})
HARD_SPORTS = frozenset({"tennis", "netball", "basketball", "skateboard", "multi", "bowls"})
GRASS_LANDUSE = frozenset({"grass", "recreation_ground", "cemetery", "village_green"})
GRASS_LEISURE = frozenset({"pitch", "park", "golf_course"})
SAMPLE_HALF_M = 2.0  # middle of a street: no parked cars, kerbs or berms
WAY_CLEAR_M = 2.5  # keep path cells out of the grass examples

MIN_SAMPLES = 500  # cells of each kind
MAX_SAMPLES = 20_000
MIN_ACCURACY = 0.85  # on its own examples; below this the fixed rules are used
RIDGE = 1e-4  # per example

EDGE_SIGMA_M = 1.5  # blur of the ratings: rounds off cell steps
FILL_SIGMAS_M = (4.0, 12.0)  # reach under cars and trees, then under buildings
MIN_SUPPORT = 0.05  # share of the blur window that must be seen ground
FINE = 2  # outline cells per landcover cell
SIMPLIFY_M = 0.8

# Painted courts can reflect like grass in part; grass pitches read under 10 % paved.
PITCH_PAVED_SHARE = 0.35
FLAG_COURT = "court: paved (501), or grass (401)?"

log = logging.getLogger(__name__)


@dataclass
class Examples:
    """Where OpenStreetMap says what the ground is, on the landcover grid."""

    paved: Mask
    grass: Mask
    street: Mask  # carriageways: paved also under tree crowns


@dataclass
class Imagery:
    """What the model sees; NaN where missing."""

    rgb: Float  # 0-255
    nir: Float | None  # red, green, blue, near infrared
    intensity: Float | None  # lidar, uncalibrated


@dataclass
class Surfaces:
    classes: lc.ByteArray  # landcover with the ground cells redone
    polygons: dict[int, list[BaseGeometry]]  # GRASS, PAVED and large CANOPY, smooth
    learned: bool


# --- examples from OSM -------------------------------------------------------


def _read(osm: Path, layer: str) -> list[tuple[BaseGeometry, Tags]]:
    if layer not in {str(name) for name, _ in pyogrio.list_layers(osm)}:
        return []
    df = gpd.read_file(osm, layer=layer)
    tags = [json.loads(t) if isinstance(t, str) else {} for t in df["tags"]]
    return [(g, t) for g, t in zip(df.geometry, tags, strict=True) if g is not None]


def _burn(geoms: Iterable[BaseGeometry], grid: lc.Grid) -> Mask:
    kept = [g for g in geoms if not g.is_empty]
    if not kept:
        return np.zeros(grid.shape, dtype=bool)
    return np.asarray(rasterize(kept, grid.shape, transform=grid.transform), dtype=bool)


def half_width(tags: Tags) -> float | None:
    """Half a street's carriageway in metres; None if it is no paved street at ground level."""
    default = STREET_HALF_M.get(tags.get("highway", ""))
    if default is None or tags.get("surface", "asphalt") not in HARD:
        return None
    if tags.get("tunnel", "no") != "no" or tags.get("bridge", "no") != "no":
        return None
    for key, unit in (("width", 1.0), ("lanes", LANE_M)):
        try:
            return min(max(float(tags[key]) * unit / 2, SAMPLE_HALF_M), MAX_HALF_M)
        except (KeyError, ValueError):  # not tagged, or text such as "narrow"
            continue
    return default


def is_grass(tags: Tags) -> bool:
    land = tags.get("landuse") in GRASS_LANDUSE or tags.get("leisure") in GRASS_LEISURE
    sports = set(tags.get("sport", "").split(";"))
    return land and tags.get("surface", "grass") == "grass" and not sports & HARD_SPORTS


def is_hard(tags: Tags) -> bool:
    """Paved ground inside a park: courts, car parks, playgrounds."""
    if tags.get("surface") in SOFT:
        return False
    sports = set(tags.get("sport", "").split(";"))
    return bool(
        tags.get("surface") in HARD | {"artificial_turf"}
        or sports & HARD_SPORTS
        or tags.get("amenity") == "parking"
        or tags.get("leisure") == "playground"
    )


def osm_examples(osm: Path, grid: lc.Grid) -> Examples:
    lines, areas = _read(osm, "lines"), _read(osm, "polygons")
    streets = [(g, half) for g, t in lines if (half := half_width(t)) is not None]
    ways = _burn((g.buffer(WAY_CLEAR_M) for g, t in lines if t.get("highway")), grid)
    parking = _burn(
        (
            g for g, t in areas
            if t.get("amenity") == "parking"
            and t.get("parking", "surface") == "surface"
            and t.get("surface", "asphalt") in HARD
        ),
        grid,
    )  # fmt: skip
    grass = _burn((g for g, t in areas if is_grass(t)), grid)
    hard = _burn((g.buffer(1.0) for g, t in areas if is_hard(t)), grid)
    return Examples(
        paved=_burn((g.buffer(SAMPLE_HALF_M) for g, _ in streets), grid) | parking,
        grass=grass & ~ways & ~hard,
        street=_burn((g.buffer(half, cap_style="flat") for g, half in streets), grid),
    )


# --- the model ---------------------------------------------------------------


def _colour(rgb: Float) -> list[Float]:
    """Greenness, red against blue, brightness."""
    r, g, b = rgb / 255.0
    total = r + g + b + 1e-3
    return [(2 * g - r - b) / total, (r - b) / total, total / 3]


def signal_sets(img: Imagery) -> list[Float]:
    """Signal stacks, richest first: a later one rates cells an earlier one lacks."""
    rgb = _colour(img.rgb)
    lidar = [] if img.intensity is None else [np.log1p(np.clip(img.intensity, 0, None))]
    nir = [] if img.nir is None else [*_colour(img.nir[:3]), lc.ndvi(img.nir[0], img.nir[3])]
    sets = [rgb + nir + lidar] if nir else []
    sets += [rgb + lidar] if lidar else []
    return [np.stack(s).astype(np.float32) for s in [*sets, rgb]]


def _design(x: Double) -> Double:
    z = np.clip(x, -4, 4)
    return np.column_stack([np.ones(len(z)), z, z**2])


def _sigmoid(x: Double) -> Double:
    return np.asarray(1 / (1 + np.exp(-np.clip(x, -30, 30))))


def fit_paved(signals: Float, paved: Mask, grass: Mask) -> Float | None:
    """Chance that each cell is paved (NaN without signals); None if it can't be learned."""
    seen = np.isfinite(signals).all(axis=0)
    cells = [np.flatnonzero(m & seen) for m in (paved, grass)]
    n = min(MAX_SAMPLES, *(len(c) for c in cells))
    if n < MIN_SAMPLES:
        log.info("paved model: too few examples (%d paved, %d grass)", *(len(c) for c in cells))
        return None
    rng = np.random.default_rng(0)  # the same map every build
    pick = np.concatenate([rng.choice(c, n, replace=False) for c in cells])
    y = np.repeat([1.0, 0.0], n)
    flat = signals.reshape(len(signals), -1).T.astype(np.float64)
    mid, spread = np.median(flat[pick], axis=0), flat[pick].std(axis=0) + 1e-6
    a = _design((flat[pick] - mid) / spread)
    ridge = RIDGE * n
    w = np.zeros(a.shape[1])
    for _ in range(15):  # Newton steps; settles in fewer than ten
        p = _sigmoid(a @ w)
        hess = (a * (p * (1 - p))[:, None]).T @ a + ridge * np.eye(len(w))
        w += np.linalg.solve(hess, a.T @ (y - p) - ridge * w)
    accuracy = float(((a @ w > 0) == (y > 0.5)).mean())
    log.info("paved model: %d examples of each, %.0f%% right", n, 100 * accuracy)
    if accuracy < MIN_ACCURACY:
        return None
    out = np.full(seen.size, np.nan, dtype=np.float32)
    known = seen.ravel()
    out[known] = _sigmoid(_design((flat[known] - mid) / spread) @ w)
    return out.reshape(seen.shape)


def rate_paved(img: Imagery, paved: Mask, grass: Mask) -> Float | None:
    out: Float | None = None
    for signals in signal_sets(img):
        if out is not None and np.isfinite(out).all():
            break
        p = fit_paved(signals, paved, grass)
        if p is not None:
            out = p if out is None else np.where(np.isfinite(out), out, p)
    return out


# --- filling and smoothing ---------------------------------------------------


def blur(a: Float, sigma: float) -> Float:
    """Gaussian blur, zero outside the grid (``sigma`` in cells)."""
    reach = max(1, round(2.5 * sigma))
    k = np.exp(-0.5 * (np.arange(-reach, reach + 1) / sigma) ** 2)
    k /= k.sum()
    for axis in (0, 1):
        pad = [(reach, reach) if i == axis else (0, 0) for i in (0, 1)]
        padded = np.pad(a, pad)
        n = a.shape[axis]
        total = np.zeros_like(a)
        for i, weight in enumerate(k):
            part = padded[i : i + n] if axis == 0 else padded[:, i : i + n]
            total += np.float32(weight) * part
        a = total
    return a


def spread_ratings(rating: Float, seen: Mask, cell_m: float) -> Float:
    """Smooth ratings of the seen ground, carried on under what hides it."""
    values = np.where(seen, rating, 0).astype(np.float32)
    weights = seen.astype(np.float32)
    out = np.full(rating.shape, np.nan, dtype=np.float32)
    for sigma in (EDGE_SIGMA_M, *FILL_SIGMAS_M):
        todo = np.isnan(out)
        if not todo.any():
            break
        support = blur(weights, sigma / cell_m)
        ok = todo & (support > MIN_SUPPORT)
        out[ok] = blur(values, sigma / cell_m)[ok] / support[ok]
    return out


def _finer(a: Float) -> Float:
    """Bilinear ``FINE`` times finer grid."""
    for axis in (0, 1):
        n = a.shape[axis]
        at = np.clip((np.arange(n * FINE) + 0.5) / FINE - 0.5, 0, n - 1)
        low = np.floor(at).astype(int)
        high = np.minimum(low + 1, n - 1)
        t = (at - low).astype(np.float32)
        t = t[:, None] if axis == 0 else t[None, :]
        a = np.take(a, low, axis) * (1 - t) + np.take(a, high, axis) * t
    return a


def _big(mask: Mask, min_cells: int) -> Mask:
    """``mask`` without blobs, and without holes, smaller than ``min_cells``."""
    return np.asarray(sieve(mask.astype(np.uint8), min_cells, connectivity=4), dtype=bool)


def _outlines(labels: lc.ByteArray, grid: lc.Grid) -> dict[int, list[BaseGeometry]]:
    """Polygons per class; neighbours keep one common, simplified edge."""
    transform = grid.transform @ type(grid.transform).scale(1 / FINE)
    found = [
        (shape(g), int(v))
        for g, v in shapes(labels, mask=labels > 0, connectivity=4, transform=transform)
    ]
    out: dict[int, list[BaseGeometry]] = {}
    if found:
        smooth = shapely.coverage_simplify([g for g, _ in found], SIMPLIFY_M)
        for geom, (_, value) in zip(smooth, found, strict=True):
            out.setdefault(value, []).append(geom)
    return out


def derive_surfaces(
    classes: lc.ByteArray,
    ndsm: Float,
    slope: Float,
    grid: lc.Grid,
    img: Imagery,
    examples: Examples,
) -> Surfaces:
    """Redo the grass and paved cells of ``classes``, and outline them smoothly."""
    cell_m = float(abs(grid.transform.a))
    height = np.nan_to_num(ndsm, nan=np.inf)
    fixed = np.isin(classes, (lc.BUILDING, lc.WATER, lc.NODATA))
    ground = (height < lc.GROUND_MAX_M) & ~fixed
    rating = rate_paved(img, examples.paved & ground, examples.grass & ground)
    learned = rating is not None
    if rating is None:  # the fixed limits of landcover.classify
        rating = np.where(classes == lc.PAVED, 1.0, np.where(classes == lc.GRASS, 0.0, np.nan))
    # Steep bare ground is rock or earth: let the ground around it decide.
    steep = (slope >= lc.PAVED_MAX_SLOPE_DEG) & (rating > 0.5)
    seen = ground & np.isfinite(rating) & ~steep
    seen |= examples.street & ~fixed
    rating = np.where(examples.street, 1.0, rating).astype(np.float32)
    paved = spread_ratings(rating, seen, cell_m)

    canopy = _big(
        (classes == lc.CANOPY) & ~examples.street, round(lc.LARGE_TREE_MAX_M2 / cell_m**2)
    )
    shrub = _big((classes == lc.SHRUB) & ~examples.street, round(lc.SHRUB_MIN_AREA_M2 / cell_m**2))
    hidden = shrub | np.isin(classes, (lc.WATER, lc.NODATA)) | np.isnan(paved)

    # Outlines on a finer grid, from the smooth fields rather than from cells.
    big = np.ones((FINE, FINE), dtype=bool)
    is_paved = _finer(np.nan_to_num(paved)) > 0.5
    min_cells = round(lc.PAVED_MIN_AREA_M2 * (FINE / cell_m) ** 2)
    labels = np.where(_big(is_paved, min_cells), lc.PAVED, lc.GRASS).astype(np.uint8)
    labels[_finer(blur(canopy.astype(np.float32), EDGE_SIGMA_M / cell_m)) > 0.5] = lc.CANOPY
    labels[np.kron(hidden, big)] = 0

    redo = ~(fixed | canopy | shrub | (classes == lc.CANOPY)) | examples.street & ~fixed
    coarse = np.where(paved > 0.5, lc.PAVED, lc.GRASS)
    out = np.where(redo & np.isfinite(paved), coarse, classes).astype(np.uint8)
    return Surfaces(out, _outlines(labels, grid), learned)


def _on_grid(r: LidarRasters, grid: lc.Grid) -> Float:
    """Lidar intensity averaged onto the landcover grid."""
    out = np.full(grid.shape, np.nan, dtype=np.float32)
    reproject(
        r.intensity,
        out,
        src_transform=r.fine_transform,
        src_crs=NZTM,
        src_nodata=np.nan,
        dst_transform=grid.transform,
        dst_crs=NZTM,
        dst_nodata=np.nan,
        resampling=Resampling.average,
    )
    return out


def sprint_surfacer(osm: Path | None, lidar: LidarRasters | None) -> lc.Surfacer | None:
    """The ``surfacer`` of landcover.derive_landcover for this build's sources."""
    if osm is None or not osm.exists():
        return None

    def run(
        classes: lc.ByteArray,
        ndsm: Float,
        slope: Float,
        grid: lc.Grid,
        rgb: Float,
        nir: Float | None,
    ) -> tuple[lc.ByteArray, dict[int, list[BaseGeometry]]]:
        img = Imagery(rgb, nir, _on_grid(lidar, grid) if lidar is not None else None)
        got = derive_surfaces(classes, ndsm, slope, grid, img, osm_examples(osm, grid))
        if not got.learned:
            log.warning("paved and grass: too few clear examples in OSM, using fixed limits")
        return got.classes, got.polygons

    return run


def pitches_by_ground(features: list[MapFeature], landcover: Path | None) -> list[MapFeature]:
    """Pitches with no ``surface`` tag drawn as grass (401) but found paved become 501.5."""
    if landcover is None or not landcover.exists():
        return features
    with rasterio.open(landcover) as src:
        classes, transform = src.read(1), src.transform
    out = []
    for f in features:
        if f.symbol == "401" and f.tags.get("leisure") == "pitch" and "surface" not in f.tags:
            inside = rasterize([f.geometry], classes.shape, transform=transform).astype(bool)
            paved = int((classes[inside] == lc.PAVED).sum())
            if paved > PITCH_PAVED_SHARE * max(1, int(inside.sum())):
                f = MapFeature("501.5", f.geometry, dict(f.tags), [FLAG_COURT])
        out.append(f)
    return out

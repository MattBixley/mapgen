"""Walls, fences, hedges and retaining walls from lidar heights.

OSM rarely has the walls and fences of a suburb, which are the main
barriers on an urban sprint map (Terje Mathisen's Åsmaløy map: 3.8 km of
walls/fences per km²; bayfield from OSM: ~0). Two sources:

1. Freestanding barriers from the 1 m nDSM (DSM - DEM): cells 0.5-2.5 m
   above ground, not buildings, and thin (removed by a 3x3 opening, i.e.
   at most about 2 m wide). They are thinned to centrelines (Zhang-Suen),
   traced to lines and kept when long enough. Green underneath (landcover
   canopy/shrub) makes a hedge (410.1); otherwise a wall, impassable (515)
   from 1.5 m, passable (513.1) below. Walls and fences can't be told apart
   at 1 m, so every line is flagged.
2. Retaining walls: pullauta's lidar cliffs near buildings are mostly garden
   and street retaining walls, so small ones become 513.2 (unless they run
   along a mapped wall or a building outline: then they are duplicates).

Detected lines along roads (parked cars look the same), and lines that
duplicate mapped barriers, are dropped.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path

import numpy as np
import numpy.typing as npt
import rasterio
from affine import Affine
from rasterio.enums import Resampling
from rasterio.features import sieve
from rasterio.warp import reproject
from shapely import STRtree
from shapely.geometry import LineString, MultiLineString
from shapely.geometry.base import BaseGeometry
from shapely.ops import linemerge, unary_union

from mapgen.area import NZTM
from mapgen.features.model import MapFeature

log = logging.getLogger(__name__)

Bool2D = npt.NDArray[np.bool_]

MIN_HEIGHT_M = 0.5
MAX_HEIGHT_M = 2.5
IMPASSABLE_M = 1.5
MIN_LINE_M = 8.0
GROUND_M = 0.3  # ridge test: both sides lower than this
RIDGE_REACH = 2  # cells to each side
SIMPLIFY_M = 0.5
ROAD_CLEARANCE_M = 5.0  # from a road centreline: parked cars, kerbs
DUPLICATE_M = 1.5
NEAR_BUILDING_M = 15.0
BUILDING, CANOPY, SHRUB = 1, 2, 3
# Road and rail centrelines where parked cars and kerbs look like walls
# (ISSprOM 2019 line symbols; review features.md #12: 501.10 is an area and
# 501.20 does not exist). Footpaths (501.6/501.7) are left out on purpose:
# real walls and fences run along them.
ROAD_LINES = frozenset({"501.8", "501.9", "501.16", "501.17", "501.18", "501.19", "509.1", "509.2"})
MAPPED_BARRIERS = frozenset({"513.1", "513.2", "515", "516", "518", "410.1"})
FLAG = "lidar barrier: wall or fence? passable? (height in the height_m tag)"
HEDGE_FLAG = "lidar hedge: impassable? gaps?"
RETAINING_FLAG = "lidar step near buildings: retaining wall (513.2) or bank?"


def _box_count(mask: Bool2D, r: int = 1) -> npt.NDArray[np.int32]:
    k = 2 * r + 1
    s = np.pad(mask.astype(np.int32), ((r + 1, r), (r + 1, r))).cumsum(0).cumsum(1)
    return np.asarray(s[k:, k:] - s[:-k, k:] - s[k:, :-k] + s[:-k, :-k], dtype=np.int32)


def thin_mask(mask: Bool2D) -> Bool2D:
    """Cells that a 3x3 opening removes: structures up to about 2 cells wide."""
    eroded = _box_count(mask) == 9
    opened = _box_count(eroded) > 0
    return mask & ~opened


def ridge_mask(height: npt.NDArray[np.float32], reach: int = RIDGE_REACH) -> Bool2D:
    """Cells with ground-level cells `reach` away on both opposite sides, in any
    of four directions: narrow raised ridges such as walls, fences, hedges.
    Canopy edges (tall on one side) and wide objects fail."""
    low = np.pad(height < GROUND_M, reach, constant_values=False)
    h, w = height.shape
    out = np.zeros((h, w), dtype=bool)
    for dr, dc in ((0, reach), (reach, 0), (reach, reach), (reach, -reach)):
        a = low[reach + dr : reach + dr + h, reach + dc : reach + dc + w]
        b = low[reach - dr : reach - dr + h, reach - dc : reach - dc + w]
        out |= a & b
    return out


def zhang_suen(mask: Bool2D) -> Bool2D:
    """Thin a binary mask to 1-cell-wide 8-connected lines (vectorised Zhang-Suen)."""
    img = np.pad(mask.astype(np.uint8), 1)
    while True:
        changed = False
        for step in (0, 1):
            p = img
            n = [
                p[:-2, 1:-1], p[:-2, 2:], p[1:-1, 2:], p[2:, 2:],
                p[2:, 1:-1], p[2:, :-2], p[1:-1, :-2], p[:-2, :-2],
            ]  # fmt: skip
            centre = p[1:-1, 1:-1] == 1
            b = sum(x.astype(np.int32) for x in n)
            seq = [*n, n[0]]
            a = sum(((seq[i] == 0) & (seq[i + 1] == 1)).astype(np.int32) for i in range(8))
            if step == 0:
                c1 = (n[0] * n[2] * n[4]) == 0
                c2 = (n[2] * n[4] * n[6]) == 0
            else:
                c1 = (n[0] * n[2] * n[6]) == 0
                c2 = (n[0] * n[4] * n[6]) == 0
            remove = centre & (b >= 2) & (b <= 6) & (a == 1) & c1 & c2
            if remove.any():
                img[1:-1, 1:-1][remove] = 0
                changed = True
        if not changed:
            return np.asarray(img[1:-1, 1:-1] == 1)


def trace(skeleton: Bool2D, transform: Affine) -> list[LineString]:
    """Skeleton cells -> merged lines in ground coordinates (cell centres)."""
    rows, cols = np.nonzero(skeleton)
    on = skeleton
    h, w = on.shape
    segs: list[LineString] = []

    def xy(r: int, c: int) -> tuple[float, float]:
        x, y = transform @ (c + 0.5, r + 0.5)
        return float(x), float(y)

    for r, c in zip(rows.tolist(), cols.tolist(), strict=True):
        right = c + 1 < w and on[r, c + 1]
        down = r + 1 < h and on[r + 1, c]
        if right:
            segs.append(LineString([xy(r, c), xy(r, c + 1)]))
        if down:
            segs.append(LineString([xy(r, c), xy(r + 1, c)]))
        # Diagonals only where no orthogonal path already joins the two cells.
        if r + 1 < h and c + 1 < w and on[r + 1, c + 1] and not right and not on[r + 1, c]:
            segs.append(LineString([xy(r, c), xy(r + 1, c + 1)]))
        if r + 1 < h and c > 0 and on[r + 1, c - 1] and not down and not on[r, c - 1]:
            segs.append(LineString([xy(r, c), xy(r + 1, c - 1)]))
    if not segs:
        return []
    merged = linemerge(unary_union(segs))
    parts = merged.geoms if isinstance(merged, MultiLineString) else [merged]
    return [p for p in parts if isinstance(p, LineString)]


def _read(path: Path) -> tuple[npt.NDArray[np.float32], Affine]:
    with rasterio.open(path) as src:
        return np.asarray(src.read(1), dtype=np.float32), src.transform


def _read_on(path: Path, shape: tuple[int, int], transform: Affine) -> npt.NDArray[np.float32]:
    out = np.zeros(shape, dtype=np.float32)
    with rasterio.open(path) as src:
        reproject(
            rasterio.band(src, 1),
            out,
            dst_transform=transform,
            dst_crs=NZTM,
            resampling=Resampling.nearest,
        )
    return out


def _mean_along(line: BaseGeometry, grid: npt.NDArray[np.float32], transform: Affine) -> float:
    inv = ~transform
    vals = []
    n = max(2, int(line.length))
    for i in range(n + 1):
        p = line.interpolate(i / n, normalized=True)
        c, r = inv @ (p.x, p.y)
        ri, ci = math.floor(r), math.floor(c)  # int() would truncate -0.5 to 0
        if 0 <= ri < grid.shape[0] and 0 <= ci < grid.shape[1]:
            vals.append(float(grid[ri, ci]))
    return float(np.mean(vals)) if vals else 0.0


def detect_barriers(ndsm: Path, landcover: Path, mapped: list[MapFeature]) -> list[MapFeature]:
    """Wall/fence/hedge lines from the nDSM; see the module docstring."""
    height, transform = _read(ndsm)
    classes = _read_on(landcover, height.shape, transform)
    candidate = (height >= MIN_HEIGHT_M) & (height <= MAX_HEIGHT_M) & (classes != BUILDING)
    thin = thin_mask(candidate) & ridge_mask(height)
    thin = np.asarray(sieve(thin.astype(np.uint8), 4, connectivity=8), dtype=bool)
    lines = trace(zhang_suen(thin), transform)
    green = np.isin(classes, (CANOPY, SHRUB)).astype(np.float32)

    roads = [f.geometry for f in mapped if f.symbol in ROAD_LINES]
    road_zone = unary_union(roads).buffer(ROAD_CLEARANCE_M) if roads else None
    existing = [f.geometry for f in mapped if f.symbol in MAPPED_BARRIERS]
    existing_zone = unary_union(existing).buffer(DUPLICATE_M) if existing else None
    paved = [f.geometry for f in mapped if f.symbol.startswith("501") and _is_area(f)]
    paved_zone = unary_union(paved) if paved else None

    out: list[MapFeature] = []
    for line in lines:
        line = line.simplify(SIMPLIFY_M)
        if line.length < MIN_LINE_M:
            continue
        for zone in (road_zone, existing_zone, paved_zone):
            if zone is not None and line.intersection(zone).length > 0.5 * line.length:
                break
        else:
            h = _mean_along(line, height, transform)
            tags = {"source": "lidar", "height_m": f"{h:.1f}"}
            if _mean_along(line, green, transform) > 0.5:
                out.append(MapFeature("410.1", line, tags, [HEDGE_FLAG]))
            else:
                symbol = "515" if h >= IMPASSABLE_M else "513.1"
                out.append(MapFeature(symbol, line, tags, [FLAG]))
    log.info("lidar barriers: %d lines from %d traced", len(out), len(lines))
    return out


def _is_area(f: MapFeature) -> bool:
    return f.geometry.geom_type in ("Polygon", "MultiPolygon")


def cliffs_to_retaining_walls(features: list[MapFeature]) -> list[MapFeature]:
    """Small lidar cliffs (202) within NEAR_BUILDING_M of a building become 513.2.

    A cliff that runs along a mapped wall, fence or hedge, or along a building
    outline (eaves, steps at the wall), is dropped instead of converted: it is
    a duplicate, and as 513.2 it would escape the duplicate-cliff cleanup
    (review features.md #1).
    """
    buildings = [f.geometry for f in features if f.symbol == "521"]
    if not buildings:
        return features
    tree = STRtree(buildings)
    edges = [
        f.geometry
        for f in features
        if f.symbol in MAPPED_BARRIERS and f.tags.get("source") != "terrain"
    ]
    edges += [b.boundary for b in buildings]
    edge_zone = unary_union(edges).buffer(DUPLICATE_M)
    out = []
    for f in features:
        if (
            f.symbol == "202"
            and f.tags.get("source") == "terrain"
            and len(tree.query(f.geometry, predicate="dwithin", distance=NEAR_BUILDING_M))
        ):
            if f.geometry.intersection(edge_zone).length > 0.5 * f.geometry.length:
                continue
            out.append(MapFeature("513.2", f.geometry, dict(f.tags), [RETAINING_FLAG]))
        else:
            out.append(f)
    return out

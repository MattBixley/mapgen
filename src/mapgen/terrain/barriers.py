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
   at 1 m, so every line is flagged. Rocks look the same too: the small ones
   away from houses become boulders later (boulders.walls_to_boulders).
2. Retaining walls: pullauta's lidar cliffs near buildings are mostly garden
   and street retaining walls, so small ones become 513.2 (unless they run
   along a mapped wall or a building outline: then they are duplicates).
3. Shelterbelts and tall hedges above the 2.5 m cap (``detect_shelterbelts``,
   from the lidar grid): long, narrow canopy. The share of ground hits under
   it tells pine belts with runnable ground (405, flagged) from macrocarpa
   and privet hedges dense to the ground (410.1 line, or 410 when wide).

Detected lines along roads (parked cars look the same), and lines that
duplicate mapped barriers, are dropped.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
import rasterio
from affine import Affine
from rasterio.enums import Resampling
from rasterio.features import rasterize, shapes, sieve
from rasterio.warp import reproject
from shapely import STRtree, linestrings, prepare
from shapely.geometry import LineString, MultiLineString, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import linemerge, unary_union

from mapgen.area import NZTM
from mapgen.features.model import MapFeature
from mapgen.features.symbols import SPRINT_CODES, StageCodes
from mapgen.terrain.lidar_grid import LidarRasters, dilate, opening

log = logging.getLogger(__name__)

Bool2D = npt.NDArray[np.bool_]
F64 = npt.NDArray[np.float64]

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
# Road clearance and mapped barriers: symbols.ROAD_LINES and MAPPED_BARRIERS
# (per standard in StageCodes).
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


_NEIGHBOURS = ((-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1))  # P2..P9


def zhang_suen(mask: Bool2D) -> Bool2D:
    """Thin a binary mask to 1-cell-wide 8-connected lines (Zhang-Suen).

    Each sub-iteration tests only the cells still set (gathered by index), so
    the cost follows the mask, not the grid: rock faces cover well under 1 %
    of a 0.5 m grid. The parallel semantics are the textbook ones: every
    removal in a sub-iteration is decided on the image as it was before it."""
    img = np.pad(mask.astype(np.uint8), 1)
    rr, cc = np.nonzero(img)
    while True:
        changed = False
        for step in (0, 1):
            n = [img[rr + dr, cc + dc] for dr, dc in _NEIGHBOURS]
            b = sum(x.astype(np.int32) for x in n)
            seq = [*n, n[0]]
            a = sum(((seq[i] == 0) & (seq[i + 1] == 1)).astype(np.int32) for i in range(8))
            if step == 0:
                c1 = (n[0] * n[2] * n[4]) == 0
                c2 = (n[2] * n[4] * n[6]) == 0
            else:
                c1 = (n[0] * n[2] * n[6]) == 0
                c2 = (n[0] * n[4] * n[6]) == 0
            remove = (b >= 2) & (b <= 6) & (a == 1) & c1 & c2
            if remove.any():
                img[rr[remove], cc[remove]] = 0
                rr, cc = rr[~remove], cc[~remove]
                changed = True
        if not changed:
            return np.asarray(img[1:-1, 1:-1] == 1)


def _apply(t: Affine, vx: F64, vy: F64) -> tuple[F64, F64]:
    """``t * (vx, vy)`` on arrays, in Affine's own order of operations."""
    return vx * t.a + vy * t.b + t.c, vx * t.d + vy * t.e + t.f


def trace(skeleton: Bool2D, transform: Affine) -> list[LineString]:
    """Skeleton cells -> merged lines in ground coordinates (cell centres).

    Each cell joins its right and lower neighbours, and diagonal neighbours
    where no orthogonal path already joins the two cells. Vectorised: the
    segments come out in the same order (row-major, then right, down,
    diagonal, anti-diagonal) as a per-cell loop would make them."""
    rows, cols = np.nonzero(skeleton)
    if not len(rows):
        return []
    pad = np.pad(skeleton.astype(bool), 1)
    r1, c1 = rows + 1, cols + 1
    right, down = pad[r1, c1 + 1], pad[r1 + 1, c1]
    diag = pad[r1 + 1, c1 + 1] & ~right & ~down
    anti = pad[r1 + 1, c1 - 1] & ~down & ~pad[r1, c1 - 1]
    take = np.stack([right, down, diag, anti], axis=1).ravel()
    if not take.any():
        return []
    k, j = np.divmod(np.flatnonzero(take), 4)
    dr, dc = np.array([0, 1, 1, 1])[j], np.array([1, 0, 1, -1])[j]
    r0, c0 = rows[k].astype(np.float64), cols[k].astype(np.float64)
    x0, y0 = _apply(transform, c0 + 0.5, r0 + 0.5)
    x1, y1 = _apply(transform, c0 + dc + 0.5, r0 + dr + 0.5)
    coords = np.stack([np.stack([x0, y0], axis=1), np.stack([x1, y1], axis=1)], axis=1)
    merged = linemerge(unary_union(list(linestrings(coords))))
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


def _values_along(
    line: BaseGeometry, grid: npt.NDArray[np.float32], transform: Affine
) -> list[float]:
    inv = ~transform
    vals = []
    n = max(2, int(line.length))
    for i in range(n + 1):
        p = line.interpolate(i / n, normalized=True)
        c, r = inv @ (p.x, p.y)
        ri, ci = math.floor(r), math.floor(c)  # int() would truncate -0.5 to 0
        if 0 <= ri < grid.shape[0] and 0 <= ci < grid.shape[1]:
            vals.append(float(grid[ri, ci]))
    return vals


def _mean_along(line: BaseGeometry, grid: npt.NDArray[np.float32], transform: Affine) -> float:
    vals = _values_along(line, grid, transform)
    return float(np.mean(vals)) if vals else 0.0


def detect_barriers(
    ndsm: Path, landcover: Path, mapped: list[MapFeature], *, codes: StageCodes = SPRINT_CODES
) -> list[MapFeature]:
    """Wall/fence/hedge lines from the nDSM; see the module docstring."""
    height, transform = _read(ndsm)
    classes = _read_on(landcover, height.shape, transform)
    candidate = (height >= MIN_HEIGHT_M) & (height <= MAX_HEIGHT_M) & (classes != BUILDING)
    thin = thin_mask(candidate) & ridge_mask(height)
    thin = np.asarray(sieve(thin.astype(np.uint8), 4, connectivity=8), dtype=bool)
    lines = trace(zhang_suen(thin), transform)
    green = np.isin(classes, (CANOPY, SHRUB)).astype(np.float32)

    roads = [f.geometry for f in mapped if f.symbol in codes.road_lines]
    road_zone = _prepared(roads, ROAD_CLEARANCE_M)
    existing = [f.geometry for f in mapped if f.symbol in codes.mapped_barriers]
    existing_zone = _prepared(existing, DUPLICATE_M)
    paved = [f.geometry for f in mapped if f.symbol.startswith("501") and _is_area(f)]
    paved_zone = _prepared(paved)

    out: list[MapFeature] = []
    for line in lines:
        line = line.simplify(SIMPLIFY_M)
        if line.length < MIN_LINE_M:
            continue
        if not any(_mostly_inside(line, z) for z in (road_zone, existing_zone, paved_zone)):
            h = _mean_along(line, height, transform)
            tags = {"source": "lidar", "height_m": f"{h:.1f}"}
            if _mean_along(line, green, transform) > 0.5:
                out.append(MapFeature("410.1", line, tags, [HEDGE_FLAG]))
            else:
                tags["top_m"] = f"{max(_values_along(line, height, transform), default=h):.1f}"
                symbol = "515" if h >= IMPASSABLE_M else "513.1"
                out.append(MapFeature(symbol, line, tags, [FLAG]))
    log.info("lidar barriers: %d lines from %d traced", len(out), len(lines))
    return out


def _mostly_inside(geom: BaseGeometry, zone: BaseGeometry | None, share: float = 0.5) -> bool:
    """More than ``share`` of the line length (or polygon area) lies in ``zone``.
    ``zone`` should be prepared: the cheap intersects test skips the costly
    intersection with a large union for the many candidates far from it."""
    if zone is None or not zone.intersects(geom):
        return False
    part = geom.intersection(zone)
    if geom.geom_type in ("Polygon", "MultiPolygon"):
        return bool(part.area > share * geom.area)
    return bool(part.length > share * geom.length)


def _prepared(geoms: list[BaseGeometry], buffer_m: float = 0.0) -> BaseGeometry | None:
    if not geoms:
        return None
    zone = unary_union(geoms)
    zone = zone.buffer(buffer_m) if buffer_m else zone
    prepare(zone)
    return zone


def along_edges(
    line: BaseGeometry, edges: list[BaseGeometry], tree: STRtree, distance: float
) -> bool:
    """More than half the line lies within ``distance`` of an edge in ``edges``.

    Only the edges near this line are buffered and joined: one zone around
    every building and wall of a suburb took 14 minutes on bayfield (steep
    rock), and 5 minutes for the retaining-wall test.
    """
    near = tree.query(line, predicate="dwithin", distance=distance)
    if not len(near):
        return False
    zone = unary_union([edges[int(i)] for i in near]).buffer(distance)
    return bool(line.intersection(zone).length > 0.5 * line.length)


def _is_area(f: MapFeature) -> bool:
    return f.geometry.geom_type in ("Polygon", "MultiPolygon")


def cliffs_to_retaining_walls(
    features: list[MapFeature], *, codes: StageCodes = SPRINT_CODES
) -> list[MapFeature]:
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
        if f.symbol in codes.mapped_barriers and f.tags.get("source") != "terrain"
    ]
    edges += [b.boundary for b in buildings]
    edge_tree = STRtree(edges)
    out = []
    for f in features:
        if (
            f.symbol == "202"
            and f.tags.get("source") == "terrain"
            and len(tree.query(f.geometry, predicate="dwithin", distance=NEAR_BUILDING_M))
        ):
            if along_edges(f.geometry, edges, edge_tree, DUPLICATE_M):
                continue
            out.append(MapFeature("513.2", f.geometry, dict(f.tags), [RETAINING_FLAG]))
        else:
            out.append(f)
    return out


# --- shelterbelts and tall hedges (above MAX_HEIGHT_M) ----------------------------


@dataclass(frozen=True)
class ShelterbeltParams:
    """Long, narrow, tall canopy (research section 8, idea 7). Tunable."""

    min_height_m: float = 3.0  # CHM; the wall/hedge detector stops at MAX_HEIGHT_M
    max_width_m: float = 8.0
    min_length_m: float = 25.0
    min_elongation: float = 4.0  # length / mean width
    # Share of below-band voxels under the canopy, G / (G + V) in the 0.2-2 m
    # band: pines with runnable ground give many ground hits, macrocarpa and
    # privet hedges dense to the ground give few.
    open_ground_share: float = 0.5
    hedge_line_max_width_m: float = 3.0  # narrower tall hedges become 410.1 lines
    building_clear_m: float = 2.0


DEFAULT_SHELTERBELT = ShelterbeltParams()
SHELTERBELT_FLAG = "shelterbelt from lidar (pines?): forest strip, runnable underneath?"
TALL_HEDGE_FLAG = "tall hedge from lidar (macrocarpa?): impassable? gaps?"


def detect_shelterbelts(
    rasters: LidarRasters,
    mapped: list[MapFeature] | None = None,
    params: ShelterbeltParams = DEFAULT_SHELTERBELT,
) -> list[MapFeature]:
    """Shelterbelts (405 area, flagged) and tall hedges (410.1 line or 410 area)
    from long, narrow canopy above the freestanding-barrier height cap."""
    p = params
    cell = rasters.cell_m
    roofs = dilate(rasters.building > 0, max(1, round(p.building_clear_m / cell)))
    tall = (np.nan_to_num(rasters.chm, nan=0.0) >= p.min_height_m) & ~roofs
    wide = opening(tall, max(1, round(p.max_width_m / 2 / cell)))
    narrow = tall & ~dilate(wide, 1)
    narrow = np.asarray(sieve(narrow.astype(np.uint8), 8, connectivity=8), dtype=bool) & narrow
    existing = [
        f.geometry for f in mapped or [] if f.symbol in {"405", "410", "410.1", "411", "521"}
    ]
    existing_zone = _prepared(existing, DUPLICATE_M)
    out: list[MapFeature] = []
    t = rasters.transform
    inv = ~t
    rows, cols = narrow.shape
    for g, _ in shapes(narrow.astype(np.uint8), mask=narrow, connectivity=8, transform=t):
        poly = shape(g)
        rect = poly.minimum_rotated_rectangle
        xs, ys = rect.exterior.coords.xy
        sides = [math.dist((xs[i], ys[i]), (xs[i + 1], ys[i + 1])) for i in range(2)]
        length = max(sides)
        width = poly.area / max(length, 1e-9)
        if length < p.min_length_m or width > p.max_width_m or length < p.min_elongation * width:
            continue
        if _mostly_inside(poly, existing_zone):
            continue
        # Rasterize in the polygon's window (plus a 1-cell margin), not the whole grid.
        minx, miny, maxx, maxy = poly.bounds
        ca, ra = inv * (minx, maxy)
        cb, rb = inv * (maxx, miny)
        r0, c0 = max(0, math.floor(min(ra, rb)) - 1), max(0, math.floor(min(ca, cb)) - 1)
        r1, c1 = min(rows, math.ceil(max(ra, rb)) + 1), min(cols, math.ceil(max(ca, cb)) + 1)
        wt = t * Affine.translation(c0, r0)
        cells = rasterize([(poly, 1)], out_shape=(r1 - r0, c1 - c0), transform=wt, fill=0) == 1
        win = (slice(r0, r1), slice(c0, c1))
        below = float(rasters.below[win][cells].sum())
        band = float(rasters.band[win][cells].sum())
        share = below / (below + band) if below + band > 0 else 1.0
        height = float(np.nanmean(rasters.chm[win][cells])) if cells.any() else 0.0
        tags = {
            "source": "lidar",
            "height_m": f"{height:.1f}",
            "ground_share": f"{share:.2f}",
            "width_m": f"{width:.1f}",
        }
        smooth = poly.buffer(cell, quad_segs=2).buffer(-cell, quad_segs=2).simplify(SIMPLIFY_M)
        if share >= p.open_ground_share:
            out.append(
                MapFeature("405", smooth, {**tags, "kind": "shelterbelt"}, [SHELTERBELT_FLAG])
            )
        elif width <= p.hedge_line_max_width_m:
            lines = trace(zhang_suen(cells), wt)
            for line in lines:
                line = line.simplify(SIMPLIFY_M)
                if line.length >= MIN_LINE_M:
                    out.append(
                        MapFeature("410.1", line, {**tags, "kind": "tall hedge"}, [TALL_HEDGE_FLAG])
                    )
        else:
            out.append(MapFeature("410", smooth, {**tags, "kind": "tall hedge"}, [TALL_HEDGE_FLAG]))
    log.info(
        "shelterbelts/tall hedges: %s",
        {s: sum(1 for f in out if f.symbol == s) for s in ("405", "410", "410.1")},
    )
    return out

"""Steep rock from the 0.5 m lidar ground DEM (cassini ``src/cliff_features.rs``).

Cells steeper than 60 degrees are grouped (8-connected) and each group becomes:

- **205 large boulder** (point): a compact group, at most ``boulder_max_m``
  across, whose top stands ``boulder_min_height_m`` above the 75th
  percentile of the ring around it (schist tors, rock-garden boulders);
- **206 gigantic boulder or rock pillar** (area): the parts of a group that
  survive an opening of ``wide_m`` (wide steep rock: tors, volcanic outcrops);
- **202 passable rock face** (line): the rest, thinned to a centreline,
  with short spurs and lines dropped.

Faces must drop at least ``min_drop_m``. Groups next to buildings are left
out (eaves and walls), and 202 lines that run along an existing cliff, wall
or retaining wall (pullauta's or the lidar barriers') are dropped, so the
pullauta cliffs stay the primary source.

Symbol codes and types are from the ISSprOM 2019 1:4000 OOM set:
202 line, 205 point, 206 area.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
import rasterio
from rasterio.features import shapes
from shapely import STRtree
from shapely.geometry import Point, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from mapgen.area import NZTM
from mapgen.features.model import MapFeature
from mapgen.features.symbols import SPRINT_CODES, StageCodes
from mapgen.terrain.barriers import trace, zhang_suen
from mapgen.terrain.lidar_grid import LidarRasters, box_sum, closing, dilate, opening
from mapgen.terrain.water import label_components

log = logging.getLogger(__name__)

Bool2D = npt.NDArray[np.bool_]
SOURCE = "lidar-rock"
BOULDER_FLAG = "steep rock from lidar: boulder (205)? height in height_m"
OUTCROP_FLAG = "steep rock from lidar: rock pillar / outcrop (206)?"
FACE_FLAG = "steep rock from lidar: rock face (202), bank or wall?"


@dataclass(frozen=True)
class RockParams:
    min_slope_deg: float = 60.0  # cassini cliff_threshold
    boulder_max_m: float = 4.0  # cassini 9 m at 1:15k, scaled down for sprint
    boulder_min_height_m: float = 1.0
    ring_m: float = 1.5
    ring_quantile: float = 75.0
    wide_m: float = 3.0  # cassini 3.75 m at 1:15k
    min_outcrop_m2: float = 6.0
    min_drop_m: float = 1.0  # relief of a group (and its 1-cell rim)
    min_line_m: float = 3.0
    building_clear_m: float = 2.0
    duplicate_m: float = 2.0


DEFAULT_ROCK = RockParams()


def slope_deg(dem: npt.NDArray[np.float32], cell: float) -> npt.NDArray[np.float32]:
    if min(dem.shape) < 2:
        return np.zeros(dem.shape, dtype=np.float32)
    dr, dc = np.gradient(dem.astype(np.float64), cell, cell)
    out: npt.NDArray[np.float32] = np.degrees(np.arctan(np.hypot(dr, dc))).astype(np.float32)
    return out


def _fine_mask(coarse: Bool2D, shape_: tuple[int, int]) -> Bool2D:
    k = shape_[0] // max(1, coarse.shape[0])
    up = np.repeat(np.repeat(coarse, k, axis=0), k, axis=1)
    out = np.zeros(shape_, dtype=bool)
    h, w = min(shape_[0], up.shape[0]), min(shape_[1], up.shape[1])
    out[:h, :w] = up[:h, :w]
    return out


def steep_mask(r: LidarRasters, params: RockParams = DEFAULT_ROCK) -> Bool2D:
    """0.5 m cells over the slope limit, with ground support, away from roofs."""
    cell = float(abs(r.fine_transform.a))
    steep = slope_deg(r.dem, cell) > params.min_slope_deg
    steep &= dilate(r.dem_support, 1)
    roofs = _fine_mask(r.building > 0, r.dem.shape)
    return steep & ~dilate(roofs, max(1, round(params.building_clear_m / cell)))


def steep_rock(
    r: LidarRasters,
    mapped: list[MapFeature] | None = None,
    params: RockParams = DEFAULT_ROCK,
    *,
    codes: StageCodes = SPRINT_CODES,
) -> list[MapFeature]:
    """205 points, 206 areas and 202 lines from steep cells (module docstring)."""
    p = params
    t = r.fine_transform
    cell = float(abs(t.a))
    steep = steep_mask(r, p)
    if not steep.any():
        return []
    labels = label_components(steep, t)
    n = int(labels.max())
    out: list[MapFeature] = []
    used = np.zeros(n + 1, dtype=bool)  # groups already drawn as boulders or dropped
    ring_px = max(1, round(p.ring_m / cell))
    rows, cols = np.nonzero(labels)
    lab = labels[rows, cols]
    order = np.argsort(lab, kind="stable")
    bounds = np.searchsorted(lab[order], np.arange(1, n + 2))
    for k in range(1, n + 1):
        sel = order[bounds[k - 1] : bounds[k]]
        rr, cc = rows[sel], cols[sel]
        r0, r1 = max(0, rr.min() - ring_px - 1), min(labels.shape[0], rr.max() + ring_px + 2)
        c0, c1 = max(0, cc.min() - ring_px - 1), min(labels.shape[1], cc.max() + ring_px + 2)
        win = labels[r0:r1, c0:c1] == k
        z = r.dem[r0:r1, c0:c1]
        rim = dilate(win, 1)
        relief = float(z[rim].max() - z[rim].min())
        if relief < p.min_drop_m:
            used[k] = True
            continue
        extent = max(rr.max() - rr.min() + 1, cc.max() - cc.min() + 1) * cell
        if extent <= p.boulder_max_m:
            ring = dilate(win, ring_px) & ~rim
            if ring.any():
                top = float(z[win].max())
                height = top - float(np.percentile(z[ring], p.ring_quantile))
                if height >= p.boulder_min_height_m:
                    i = int(np.argmax(np.where(win, z, -np.inf)))
                    pr, pc = divmod(i, win.shape[1])
                    x, y = t @ (c0 + pc + 0.5, r0 + pr + 0.5)
                    tags = {"source": SOURCE, "height_m": f"{height:.1f}"}
                    out.append(MapFeature("205", Point(x, y), tags, [BOULDER_FLAG]))
                    used[k] = True
    keep = steep & ~used[labels]
    # Broken rock is steep in patches: close small gaps before the width test.
    wide = opening(closing(keep, 1), max(1, round(p.wide_m / 2 / cell))) & dilate(keep, 1)
    for g, _ in shapes(wide.astype(np.uint8), mask=wide, connectivity=8, transform=t):
        poly = shape(g).buffer(cell / 2, quad_segs=2).buffer(-cell / 2, quad_segs=2)
        if poly.area >= p.min_outcrop_m2:
            tags = {"source": SOURCE, "area_m2": f"{poly.area:.0f}"}
            out.append(MapFeature("206", poly.simplify(cell / 2), tags, [OUTCROP_FLAG]))
    faces = keep & ~dilate(wide, 1)
    lines = [ln.simplify(cell / 2) for ln in trace(zhang_suen(faces), t)]
    edges = _edges(mapped or [], codes.rock_edges)
    tree = STRtree(edges) if edges else None
    for line in lines:
        if line.length < p.min_line_m:
            continue
        if tree is not None and _along_edges(line, edges, tree, p.duplicate_m):
            continue
        out.append(MapFeature("202", line, {"source": SOURCE}, [FACE_FLAG]))
    log.info(
        "steep rock: %d boulders, %d outcrops, %d faces",
        *(sum(1 for f in out if f.symbol == s) for s in ("205", "206", "202")),
    )
    return _away_from_buildings(out, mapped or [], p.building_clear_m)


def _edges(
    mapped: list[MapFeature], symbols: frozenset[str] = SPRINT_CODES.rock_edges
) -> list[BaseGeometry]:
    """Existing cliffs, walls and building outlines a rock face may duplicate."""
    edges = [f.geometry for f in mapped if f.symbol in symbols]
    return edges + [f.geometry.boundary for f in mapped if f.symbol == "521"]


def _along_edges(
    line: BaseGeometry, edges: list[BaseGeometry], tree: STRtree, distance: float
) -> bool:
    """More than half the line lies within ``distance`` of an existing edge.

    Only the edges near this line are buffered and joined: one zone around
    every building and wall of a suburb took 14 minutes on bayfield.
    """
    near = tree.query(line, predicate="dwithin", distance=distance)
    if not len(near):
        return False
    zone = unary_union([edges[int(i)] for i in near]).buffer(distance)
    return bool(line.intersection(zone).length > 0.5 * line.length)


def _away_from_buildings(
    feats: list[MapFeature], mapped: list[MapFeature], distance: float
) -> list[MapFeature]:
    buildings = [f.geometry for f in mapped if f.symbol == "521"]
    if not buildings:
        return feats
    tree = STRtree(buildings)
    return [
        f for f in feats if not len(tree.query(f.geometry, predicate="dwithin", distance=distance))
    ]


# --- ground roughness template --------------------------------------------------

# Window diameters: detrend over 6 m, RMS over 5 m (13 and 11 cells of 0.5 m,
# 6.5 and 5.5 m across; the detrend size used to be read as a 3 m radius, the
# window that was calibrated). Against the Waikaia club map (2026-12-15) the
# roughest 2 % (RMS > 0.55 m) lay within 10 m of a mapped rock feature (stony
# ground, boulders, boulder fields) 44 % of the time, against 15 % for any spot:
# a guide for the mapper, not good enough to draw rock automatically.
ROUGH_DETREND_M = 6.0
ROUGH_WINDOW_M = 5.0
ROUGH_FULL_M = 0.8  # RMS shown black; 0 m is white
# Cells farther than this from a cell with ground points of its own are no data
# (0) in the template: the DEM there is hole-filled, smooth, and would read white.
ROUGH_SUPPORT_M = 3.0


def _box_mean(values: npt.NDArray[np.float64], r: int) -> npt.NDArray[np.float64]:
    """Mean over the (2r+1)² window, edges averaged over the cells inside."""
    ones = np.ones(values.shape, dtype=np.float64)
    return box_sum(values, r) / box_sum(ones, r)


def ground_roughness(r: LidarRasters) -> npt.NDArray[np.float32]:
    """RMS height (m) of the 0.5 m ground model about its 6 m local mean, over 5 m."""
    cell = float(abs(r.fine_transform.a))
    dem = np.asarray(r.dem, dtype=np.float64)
    dem = np.where(np.isfinite(dem), dem, np.nanmean(dem) if np.isfinite(dem).any() else 0.0)
    resid = dem - _box_mean(dem, max(1, round(ROUGH_DETREND_M / 2 / cell)))
    rms = np.sqrt(np.maximum(_box_mean(resid**2, max(1, round(ROUGH_WINDOW_M / 2 / cell))), 0))
    return rms.astype(np.float32)


def write_roughness_template(r: LidarRasters, path: Path) -> Path:
    """Ground roughness as a greyscale GeoTIFF for a hidden OOM template: dark
    where the ground is rough (stony ground, boulders, tailings), white where smooth,
    no data (0) away from ground points (outside the lidar, water)."""
    rough = ground_roughness(r)
    out = (255 - 254 * np.clip(rough / ROUGH_FULL_M, 0, 1)).astype(np.uint8)
    reach = max(1, round(ROUGH_SUPPORT_M / float(abs(r.fine_transform.a))))
    out[box_sum(r.dem_support, reach) == 0] = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        path, "w", driver="GTiff", width=out.shape[1], height=out.shape[0], count=1,
        dtype="uint8", crs=NZTM, transform=r.fine_transform, nodata=0, compress="deflate",
    ) as dst:  # fmt: skip
        dst.write(out, 1)
    return path

"""Fit an old map to a reference map by its tracks, fences, power lines and buildings.

Iterated closest points: each sample along an old line looks for the nearest line of the
same class running the same way, and only the distance across that line counts (along it
the match says nothing). Distances are down-weighted as they grow, so features on one map
only have no pull. Contours are left out: they match at the wrong height just as well.
They are checked against the elevation model instead (contours.py).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, replace

import numpy as np
import numpy.typing as npt
import shapely
from shapely import STRtree

from mapgen.calibrate.model import Kind, MapData
from mapgen.regeo.warp import XY, ShiftGrid, Warp

Mask = npt.NDArray[np.bool_]

CLASSES: dict[str, frozenset[str]] = {
    "tracks": frozenset({"502", "503", "504", "505", "506", "507", "508"}),
    "fences": frozenset({"513", "514", "515", "516", "517", "518"}),
    "power lines": frozenset({"510", "511"}),
    "buildings": frozenset({"521", "522"}),
}
OLD_STEP_M, REF_STEP_M = 5.0, 2.0
PARALLEL = math.cos(math.radians(20))
RADII = (40.0,) * 8 + (25.0,) * 8 + (15.0,) * 8 + (10.0,) * 10
NEAR_M = 30.0  # a match further away than this is another feature
GOOD_M = 5.0
MIN_SAMPLES = 60  # 300 m of shared lines
NODE_STEP_M = 200.0
MAX_NODES = 900
STIFFNESS = 1.0  # of the local grid; tuned on Tekapo (held-out tracks, contour heights)
BLOCK_M = 200.0  # held-out squares
CAP_M = 10.0  # larger held-out errors are features on one map only
GAIN = 0.95  # a freer model must cut the held-out error to this share
MODELS = ("similarity", "affine", "local")


@dataclass(frozen=True)
class Lines:
    """Samples along the lines of one class: point and unit direction."""

    xy: XY
    way: XY

    def where(self, keep: Mask) -> Lines:
        return Lines(self.xy[keep], self.way[keep])


@dataclass(frozen=True)
class Target:
    lines: Lines
    tree: STRtree


def sample_lines(data: MapData, step: float) -> dict[str, Lines]:
    out = {}
    for name, codes in CLASSES.items():
        pts, ways = [], []
        for o in data.objects:
            if o.kind is Kind.POINT or o.code.split(".")[0] not in codes:
                continue
            geom = o.geometry if o.kind is Kind.LINE else o.geometry.boundary
            for part in shapely.get_parts(geom):
                c = shapely.get_coordinates(shapely.segmentize(part, step))
                d = np.diff(c, axis=0)
                size = np.hypot(d[:, 0], d[:, 1])
                ok = size > 0.05
                pts.append(((c[1:] + c[:-1]) / 2)[ok])
                ways.append(d[ok] / size[ok, None])
        if pts and sum(map(len, pts)):
            out[name] = Lines(np.vstack(pts), np.vstack(ways))
    return out


def targets(lines: dict[str, Lines]) -> dict[str, Target]:
    return {k: Target(v, STRtree(shapely.points(v.xy))) for k, v in lines.items()}


def _pairs(
    xy: XY, way: XY, target: Target, radius: float
) -> tuple[npt.NDArray[np.int64], XY, npt.NDArray[np.float64]]:
    """(sample numbers, line normals, distance across the line) for samples with a match."""
    (i, j), _ = target.tree.query_nearest(
        shapely.points(xy), max_distance=radius, return_distance=True, all_matches=False
    )
    ref_way = target.lines.way[j]
    ok = np.abs((way[i] * ref_way).sum(axis=1)) > PARALLEL
    i, j, ref_way = i[ok], j[ok], ref_way[ok]
    normal = np.column_stack([-ref_way[:, 1], ref_way[:, 0]])
    return i, normal, ((target.lines.xy[j] - xy[i]) * normal).sum(axis=1)


def _moved(lines: Lines, warp: Warp) -> tuple[XY, XY]:
    way = lines.way @ warp.matrix.T
    return warp(lines.xy), way / np.hypot(way[:, 0], way[:, 1])[:, None]


def _rows(
    old: dict[str, Lines], ref: dict[str, Target], warp: Warp, radius: float
) -> tuple[XY, XY, npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """Old points, normals, distances and weights of every match. Each class counts by the
    square root of its size, so long tracks don't drown a few good buildings."""
    pts, normals, dists, weights = [], [], [], []
    for name, lines in old.items():
        if name not in ref or not len(lines.xy):
            continue
        xy, way = _moved(lines, warp)
        i, n, d = _pairs(xy, way, ref[name], radius)
        if len(i):
            pts.append(lines.xy[i])
            normals.append(n)
            dists.append(d)
            weights.append((1 - np.minimum(np.abs(d) / radius, 1) ** 2) ** 2 / math.sqrt(len(i)))
    if sum(map(len, pts)) < MIN_SAMPLES:
        raise ValueError(
            "too few tracks, fences or buildings match the new map: mark matching points by hand"
        )
    return np.vstack(pts), np.vstack(normals), np.concatenate(dists), np.concatenate(weights)


def fit_linear(
    old: dict[str, Lines], ref: dict[str, Target], start: Warp, *, affine: bool = False
) -> Warp:
    warp = replace(start, grid=None)
    c = np.asarray(warp.centre)
    for radius in RADII:
        pts, n, d, w = _rows(old, ref, warp, radius)
        p = pts - c
        goal = d + (n * (warp.linear(pts) - c)).sum(axis=1)
        if affine:
            cols = np.column_stack([n[:, [0]] * p, n[:, [1]] * p, n])
        else:
            along = (n * p).sum(axis=1)
            across = n[:, 1] * p[:, 0] - n[:, 0] * p[:, 1]
            cols = np.column_stack([along, across, n])
        root = np.sqrt(w)
        s = np.linalg.lstsq(cols * root[:, None], goal * root, rcond=None)[0]
        m = s[:4].reshape(2, 2) if affine else np.array([[s[0], -s[1]], [s[1], s[0]]])
        warp = Warp(warp.centre, m, s[-2:])
    return warp


def fit_local(old: dict[str, Lines], ref: dict[str, Target], linear: Warp) -> Warp:
    """Add a stiff grid of local shifts to a linear fit."""
    pts = linear(_rows(old, ref, linear, RADII[-1])[0])
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    step = max(NODE_STEP_M, math.sqrt(float(np.prod(hi - lo + NODE_STEP_M)) / MAX_NODES))
    nx, ny = (int(v) for v in np.maximum(np.ceil((hi - lo) / step), 1) + 1)
    grid = ShiftGrid(float(lo[0]), float(lo[1]), step, np.zeros((ny, nx, 2)))
    number = np.arange(nx * ny).reshape(ny, nx)
    edges = np.vstack(
        [
            np.column_stack([number[:, :-1].ravel(), number[:, 1:].ravel()]),
            np.column_stack([number[:-1].ravel(), number[1:].ravel()]),
        ]
    )
    stiff = np.zeros((nx * ny, nx * ny))
    for a, b, v in ((0, 0, 1), (1, 1, 1), (0, 1, -1), (1, 0, -1)):
        np.add.at(stiff, (edges[:, a], edges[:, b]), v * STIFFNESS)
    stiff += np.eye(nx * ny) * 1e-3
    warp = replace(linear, grid=grid)
    for _ in range(12):
        old_pts, n, d, w = _rows(old, ref, warp, RADII[-1])
        w = w / w.max()
        at = linear(old_pts)
        nodes, weights = grid.nodes(at)
        goal = d + (n * grid.at(at)).sum(axis=1)
        idx = np.hstack([nodes * 2, nodes * 2 + 1])
        val = np.hstack([weights * n[:, [0]], weights * n[:, [1]]])
        lhs = np.kron(stiff, np.eye(2))
        rhs = np.zeros(2 * nx * ny)
        np.add.at(rhs, idx, val * (w * goal)[:, None])
        np.add.at(
            lhs,
            (idx[:, :, None], idx[:, None, :]),
            val[:, :, None] * val[:, None, :] * w[:, None, None],
        )
        grid = replace(grid, shifts=np.linalg.solve(lhs, rhs).reshape(ny, nx, 2))
        warp = replace(linear, grid=grid)
    return warp


def fit_model(old: dict[str, Lines], ref: dict[str, Target], start: Warp, model: str) -> Warp:
    if model not in MODELS:
        raise ValueError(f"model must be one of {', '.join(MODELS)}")
    warp = fit_linear(old, ref, start)
    if model == "similarity":
        return warp
    warp = fit_linear(old, ref, warp, affine=True)
    return fit_local(old, ref, warp) if model == "local" else warp


# ----------------------------------------------------------------- how good is it


@dataclass(frozen=True)
class Fit:
    """Distance from old lines to the same lines on the reference."""

    median_m: float
    within_5m: float  # share of samples with a match in reach
    samples: int


def errors(lines: Lines, target: Target, warp: Warp) -> npt.NDArray[np.float64]:
    xy, way = _moved(lines, warp)
    return np.abs(_pairs(xy, way, target, NEAR_M)[2])


def quality(old: dict[str, Lines], ref: dict[str, Target], warp: Warp) -> dict[str, Fit]:
    out = {}
    for name in old.keys() & ref.keys():
        d = errors(old[name], ref[name], warp)
        if len(d) >= 5:
            out[name] = Fit(float(np.median(d)), float(np.mean(d <= GOOD_M)), len(d))
    return {k: out[k] for k in CLASSES if k in out}


def matched(old: dict[str, Lines], ref: dict[str, Target], warp: Warp) -> tuple[int, float]:
    """Samples within 5 m of their match, and their share of those with any match near."""
    d = np.concatenate(
        [errors(old[k], ref[k], warp) for k in old.keys() & ref.keys()] or [np.empty(0)]
    )
    good = int((d <= GOOD_M).sum())
    return good, good / len(d) if len(d) else 0.0


def _blocks(lines: dict[str, Lines], odd: int) -> dict[str, Lines]:
    """Every other square of a chessboard, for fitting or for checking."""
    return {
        k: v.where((np.floor(v.xy / BLOCK_M).sum(axis=1).astype(int) % 2) == odd)
        for k, v in lines.items()
    }


def held_out_error(old: dict[str, Lines], ref: dict[str, Target], start: Warp, model: str) -> float:
    """Mean distance (metres) on squares the fit did not see."""
    d = []
    for odd in (0, 1):
        warp = fit_model(_blocks(old, odd), ref, start, model)
        check = _blocks(old, 1 - odd)
        d += [errors(check[k], ref[k], warp) for k in check.keys() & ref.keys()]
    return float(np.minimum(np.concatenate(d), CAP_M).mean())


def choose_model(
    old: dict[str, Lines], ref: dict[str, Target], start: Warp
) -> tuple[str, dict[str, float]]:
    """The simplest model that a freer one doesn't clearly beat on held-out squares."""
    scores: dict[str, float] = {}
    best = MODELS[0]
    for model in MODELS:
        try:
            scores[model] = held_out_error(old, ref, start, model)
        except (ValueError, np.linalg.LinAlgError):
            continue
        if best in scores and scores[model] < GAIN * scores[best]:
            best = model
    return best, scores


# ------------------------------------------------------------- rough position first


def _mask(xy: XY, lo: XY, cell: float, n: int) -> npt.NDArray[np.float64]:
    out = np.zeros((n, n))
    ij = np.floor((xy - lo) / cell).astype(int)
    ij = ij[((ij >= 0) & (ij < n)).all(axis=1)]
    out[ij[:, 1], ij[:, 0]] = 1.0
    return out


def rough_position(
    old: dict[str, Lines], ref: dict[str, Target], centre: tuple[float, float]
) -> Warp:
    """Turn and shift for a map that is far off or has no coordinates: slide the old lines
    over the new ones (FFT correlation, 10 m cells) at every turn up to 40 degrees."""
    cell = 10.0
    names = sorted(old.keys() & ref.keys())
    if not names:
        raise ValueError("the maps share no tracks, fences, power lines or buildings")
    c = np.asarray(centre)
    ref_all = np.vstack([ref[k].lines.xy for k in names])
    ref_mid = (ref_all.min(axis=0) + ref_all.max(axis=0)) / 2
    span = max(
        float(np.ptp(ref_all, axis=0).max()),
        1.2 * float(np.ptp(np.vstack([old[k].xy for k in names]), axis=0).max()),
    )
    n = 2 ** math.ceil(math.log2(max(2 * span / cell, 64)))
    if n > 8192:
        raise ValueError("the maps are too large to line up automatically: mark points by hand")
    half = n * cell / 2
    freq = np.fft.fftfreq(n)
    blur = np.exp(-2 * (math.pi * 1.5) ** 2 * (freq[:, None] ** 2 + freq[None, : n // 2 + 1] ** 2))
    refs = {}
    for k in names:
        m = _mask(ref[k].lines.xy, ref_mid - half, cell, n)
        refs[k] = np.conj(np.fft.rfft2(m)) * blur / math.sqrt(m.sum() + 1)
    best = (-1.0, np.eye(2), np.zeros(2))
    for deg in np.arange(-40.0, 40.1, 1.0):
        t = math.radians(deg)
        turn = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
        total = np.zeros((n, n // 2 + 1), dtype=complex)
        for k in names:
            m = _mask((old[k].xy - c) @ turn.T, np.full(2, -half), cell, n)
            total += np.fft.rfft2(m) * refs[k] / math.sqrt(m.sum() + 1)
        score = np.fft.irfft2(total, s=(n, n))
        i, j = np.unravel_index(int(score.argmax()), score.shape)
        if score[i, j] > best[0]:
            lag = np.array([j, i], dtype=float)
            lag[lag > n / 2] -= n
            best = (float(score[i, j]), turn, ref_mid - lag * cell - c)
    return Warp(centre, best[1], best[2])


def best_start(old: dict[str, Lines], ref: dict[str, Target], starts: Iterable[Warp]) -> Warp:
    """The linear fit that brings most old lines within 5 m, over several starts."""
    fits: list[tuple[int, int, Warp]] = []
    for start in starts:
        try:
            warp = fit_linear(old, ref, start)
        except ValueError:
            continue
        if 0.8 < warp.scale < 1.25:
            fits.append((matched(old, ref, warp)[0], len(fits), warp))
    if not fits:
        raise ValueError(
            "could not line the old map up with the new one: mark matching points by hand"
        )
    return max(fits, key=lambda f: (f[0], -f[1]))[2]

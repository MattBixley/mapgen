"""Turn cliff lines so their tags point downhill.

OOM draws the tags of 201 (and of 202 in ISSprOM) on the right of the drawing
direction. The lines come from point clusters and centrelines, which have no
direction of their own, so without this step half the cliffs are upside down.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import numpy.typing as npt
from affine import Affine
from shapely.geometry import LineString

from mapgen.features.model import MapFeature

CLIFF_SYMBOLS = frozenset({"201", "202"})
OFFSETS_M = (1.5, 3.0, 4.5)  # how far from the line the two sides are sampled
STATIONS = 7  # sample points along the line


def _mean_height(
    xy: npt.NDArray[np.float64], dem: npt.NDArray[np.floating], transform: Affine
) -> float:
    inv = ~transform
    cols = inv.a * xy[:, 0] + inv.b * xy[:, 1] + inv.c
    rows = inv.d * xy[:, 0] + inv.e * xy[:, 1] + inv.f
    r, c = np.floor(rows).astype(int), np.floor(cols).astype(int)
    inside = (r >= 0) & (r < dem.shape[0]) & (c >= 0) & (c < dem.shape[1])
    z = dem[r[inside], c[inside]]
    z = z[np.isfinite(z)]
    return float(z.mean()) if z.size else float("nan")


def lower_side_is_left(line: LineString, dem: npt.NDArray[np.floating], transform: Affine) -> bool:
    """True when the ground left of the drawing direction is lower than the right."""
    at = np.linspace(0.0, line.length, STATIONS + 1)
    pts = np.array([line.interpolate(d).coords[0][:2] for d in at])
    step = np.diff(pts, axis=0)
    norm = np.hypot(step[:, 0], step[:, 1])
    keep = norm > 0
    mid, step, norm = (pts[:-1] + pts[1:])[keep] / 2, step[keep], norm[keep]
    if not len(mid):
        return False
    left = np.column_stack([-step[:, 1], step[:, 0]]) / norm[:, None]
    on_left = np.concatenate([mid + left * d for d in OFFSETS_M])
    on_right = np.concatenate([mid - left * d for d in OFFSETS_M])
    # NaN (no ground model there) compares False: the line stays as it is.
    return _mean_height(on_left, dem, transform) < _mean_height(on_right, dem, transform)


def orient_cliffs(
    features: list[MapFeature], dem: npt.NDArray[np.floating], transform: Affine
) -> list[MapFeature]:
    """Reverse 201/202 lines whose low side is on the left; other features pass through."""
    out: list[MapFeature] = []
    for f in features:
        g = f.geometry
        if (
            f.symbol in CLIFF_SYMBOLS
            and isinstance(g, LineString)
            and lower_side_is_left(g, dem, transform)
        ):
            f = replace(f, geometry=g.reverse())
        out.append(f)
    return out

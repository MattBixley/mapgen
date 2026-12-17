"""The correction from where an old map puts things to where they are (NZTM metres).

A linear part (turn, scale, shift; optionally skew) about a centre, plus an optional
grid of small local shifts. Outside the grid its edge values carry on unchanged, so
parts of the old map beyond the reference are never bent.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

XY = npt.NDArray[np.float64]


@dataclass(frozen=True)
class ShiftGrid:
    x0: float
    y0: float
    step: float
    shifts: npt.NDArray[np.float64]  # (rows, columns, 2) metres, row 0 in the south

    def nodes(self, xy: XY) -> tuple[npt.NDArray[np.int64], npt.NDArray[np.float64]]:
        """(N, 4) flat node numbers and their bilinear weights."""
        ny, nx = self.shifts.shape[:2]
        c = np.clip((xy[:, 0] - self.x0) / self.step, 0, nx - 1)
        r = np.clip((xy[:, 1] - self.y0) / self.step, 0, ny - 1)
        j = np.minimum(c.astype(np.int64), nx - 2)
        i = np.minimum(r.astype(np.int64), ny - 2)
        fc, fr = c - j, r - i
        k = i * nx + j
        nodes = np.column_stack([k, k + 1, k + nx, k + nx + 1])
        weights = np.column_stack([(1 - fr) * (1 - fc), (1 - fr) * fc, fr * (1 - fc), fr * fc])
        return nodes, weights

    def at(self, xy: XY) -> XY:
        nodes, weights = self.nodes(xy)
        out: XY = (self.shifts.reshape(-1, 2)[nodes] * weights[:, :, None]).sum(axis=1)
        return out


@dataclass(frozen=True)
class Warp:
    centre: tuple[float, float]
    matrix: npt.NDArray[np.float64]  # 2 x 2
    shift: npt.NDArray[np.float64]  # 2
    grid: ShiftGrid | None = None

    @classmethod
    def identity(cls, centre: tuple[float, float]) -> Warp:
        return cls(centre, np.eye(2), np.zeros(2))

    def linear(self, xy: XY) -> XY:
        c = np.asarray(self.centre)
        out: XY = (xy - c) @ self.matrix.T + self.shift + c
        return out

    def __call__(self, xy: XY) -> XY:
        out = self.linear(np.asarray(xy, dtype=float).reshape(-1, 2))
        return out + self.grid.at(out) if self.grid is not None else out

    @property
    def rotation_deg(self) -> float:
        """Turn of the linear part, degrees anticlockwise."""
        m = self.matrix
        return math.degrees(math.atan2(m[1, 0] - m[0, 1], m[0, 0] + m[1, 1]))

    @property
    def scale(self) -> float:
        return math.sqrt(abs(float(np.linalg.det(self.matrix))))

    @property
    def max_local_shift(self) -> float:
        return (
            0.0 if self.grid is None else float(np.hypot(*self.grid.shifts.reshape(-1, 2).T).max())
        )

    def folds(self) -> bool:
        """True if the local shifts would turn part of the map inside out."""
        if self.grid is None:
            return bool(np.linalg.det(self.matrix) <= 0)
        s, h = self.grid.shifts, self.grid.step
        dx = np.diff(s, axis=1)[:-1] / h
        dy = np.diff(s, axis=0)[:, :-1] / h
        det = (1 + dx[..., 0]) * (1 + dy[..., 1]) - dx[..., 1] * dy[..., 0]
        return bool(det.min() <= 0.2)


def similarity(src: XY, dst: XY, *, scale: bool = True) -> tuple[npt.NDArray[np.float64], XY]:
    """Least-squares (matrix, offset) with dst ~ matrix @ src + offset: turn, shift and,
    if asked, one scale. One point gives a shift only."""
    a, b = src.mean(axis=0), dst.mean(axis=0)
    p, q = src - a, dst - b
    cos, sin = float((p * q).sum()), float((p[:, 0] * q[:, 1] - p[:, 1] * q[:, 0]).sum())
    size = math.hypot(cos, sin)
    if size == 0:
        return np.eye(2), b - a
    k = size / float((p * p).sum()) if scale else 1.0
    c, s = k * cos / size, k * sin / size
    m = np.array([[c, -s], [s, c]])
    return m, b - m @ a

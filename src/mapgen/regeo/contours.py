"""Check a correction with the old map's contours and the LINZ elevation model.

A contour drawn where it belongs has the same ground height all along. The mean height
difference along the contours is a check the fit never saw (it uses tracks, fences and
buildings), and it works whatever heights the old contours were drawn at.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
import rasterio
import shapely

from mapgen.calibrate.model import Kind, MapData
from mapgen.regeo.warp import XY, Warp

CONTOURS = frozenset({"101", "102", "103"})
STEP_M = 10.0
MIN_LENGTH_M = 150.0
MIN_POINTS = 12


@dataclass(frozen=True)
class ContourCheck:
    before_m: float  # mean height difference along a contour
    after_m: float
    contours: int


def contour_lines(data: MapData) -> list[XY]:
    out = []
    for o in data.objects:
        if o.kind is Kind.LINE and o.code in CONTOURS:
            for part in shapely.get_parts(o.geometry):
                if part.length >= MIN_LENGTH_M:
                    out.append(shapely.get_coordinates(shapely.segmentize(part, STEP_M)))
    return out


class Heights:
    def __init__(self, path: Path) -> None:
        with rasterio.open(path) as ds:
            self.z = ds.read(1, masked=True).astype(float).filled(np.nan)
            self.inverse = ~ds.transform

    def at(self, xy: XY) -> npt.NDArray[np.float64]:
        """Heights (bilinear), NaN outside the model."""
        t = self.inverse
        c, r = t.a * xy[:, 0] + t.c - 0.5, t.e * xy[:, 1] + t.f - 0.5
        j, i = np.floor(c).astype(int), np.floor(r).astype(int)
        ok = (i >= 0) & (j >= 0) & (i < self.z.shape[0] - 1) & (j < self.z.shape[1] - 1)
        out = np.full(len(xy), np.nan)
        i, j, fr, fc = i[ok], j[ok], (r - i)[ok], (c - j)[ok]
        z = self.z
        out[ok] = (z[i, j] * (1 - fc) + z[i, j + 1] * fc) * (1 - fr) + (
            z[i + 1, j] * (1 - fc) + z[i + 1, j + 1] * fc
        ) * fr
        return out


def height_spread(lines: list[XY], heights: Heights, warp: Warp) -> tuple[float, int]:
    """(mean height difference along the contours, contours used)."""
    spread, weight = [], []
    for line in lines:
        h = heights.at(warp(line))
        h = h[np.isfinite(h)]
        if len(h) >= MIN_POINTS:
            spread.append(float(np.abs(h - np.median(h)).mean()))
            weight.append(len(h))
    return (float(np.average(spread, weights=weight)), len(spread)) if spread else (np.nan, 0)


def check_contours(data: MapData, dem: Path, before: Warp, after: Warp) -> ContourCheck | None:
    lines = contour_lines(data)
    if not lines or not dem.is_file():
        return None
    heights = Heights(dem)
    (a, _), (b, n) = height_spread(lines, heights, before), height_spread(lines, heights, after)
    return ContourCheck(a, b, n) if np.isfinite(a) and np.isfinite(b) else None

"""Contours straight from the DEM, unsmoothed, as a template for the field.

The contours on the map are smoothed and generalised. These are not: five times as
many lines, with every wobble of the lidar. They show small shapes between two map
contours, and where the map's lines moved away from the ground.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio

from mapgen.terrain.rasters import _write

LINES_PER_CONTOUR = 5
MAX_CELLS = 60_000_000  # Mapper keeps the whole picture in memory, 4 bytes a cell
STRIP = 256  # DEM rows drawn at a time

LINE, MAIN = 1, 2
PALETTE = {
    0: (0, 0, 0, 0),
    LINE: (214, 140, 80, 255),
    MAIN: (120, 50, 0, 255),  # at the map's own contour interval
}

Float = np.ndarray[tuple[int, int], np.dtype[np.float32]]
Bytes = np.ndarray[tuple[int, int], np.dtype[np.uint8]]


def _finer(z: Float, rows: np.ndarray, cols: np.ndarray) -> Float:
    """Heights between the cell centres, linear in both directions."""
    r = np.minimum(rows.astype(np.int64), z.shape[0] - 2)
    c = np.minimum(cols.astype(np.int64), z.shape[1] - 2)
    dr = (rows - r).astype(np.float32)[:, None]
    dc = (cols - c).astype(np.float32)[None, :]
    top = z[r][:, c] * (1 - dc) + z[r][:, c + 1] * dc
    below = z[r + 1][:, c] * (1 - dc) + z[r + 1][:, c + 1] * dc
    return np.asarray(top * (1 - dr) + below * dr, dtype=np.float32)


def _edges(z: Float, interval_m: float) -> np.ndarray[tuple[int, int], np.dtype[np.bool_]]:
    """Cells where the height passes a multiple of the interval, one cell wide."""
    band = np.floor(z / interval_m)
    known = np.isfinite(z)
    line = np.zeros(z.shape, dtype=bool)
    line[:-1] |= (band[:-1] != band[1:]) & known[:-1] & known[1:]
    line[:, :-1] |= (band[:, :-1] != band[:, 1:]) & known[:, :-1] & known[:, 1:]
    return line


def raw_contours(dem: Path, out: Path, contour_interval_m: float, finer: int = 4) -> Path:
    """Draw contours at a fifth of the interval on a grid ``finer`` times the DEM's."""
    with rasterio.open(dem) as src:
        z = src.read(1, masked=True).astype(np.float32).filled(np.nan)
        profile = dict(src.profile)
    rows, cols = z.shape
    while finer > 1 and rows * cols * finer**2 > MAX_CELLS:
        finer -= 1
    lines: Bytes = np.zeros((rows * finer, cols * finer), dtype=np.uint8)
    # Centres of the fine cells, counted in DEM cells from the first DEM centre.
    at_col = np.clip((np.arange(cols * finer) + 0.5) / finer - 0.5, 0, cols - 1)
    at_row = np.clip((np.arange(rows * finer) + 0.5) / finer - 0.5, 0, rows - 1)
    step = STRIP * finer
    for start in range(0, len(at_row), step):
        fine = _finer(z, at_row[start : start + step + 1], at_col)  # one row over, for the edges
        strip = np.zeros(fine.shape, dtype=np.uint8)
        strip[_edges(fine, contour_interval_m / LINES_PER_CONTOUR)] = LINE
        strip[_edges(fine, contour_interval_m)] = MAIN
        lines[start : start + step] = strip[:step]
    profile["transform"] = profile["transform"] @ rasterio.Affine.scale(1 / finer)
    return _write(out, lines, profile, nodata=0, palette=PALETTE)

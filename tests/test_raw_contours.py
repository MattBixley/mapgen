"""Unsmoothed contour template."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import rasterio
from affine import Affine

from mapgen.terrain import raw_contours as rc


def _dem(path: Path, z: np.ndarray) -> Path:
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=z.shape[1],
        height=z.shape[0],
        count=1,
        dtype="float32",
        crs="EPSG:2193",
        transform=Affine(1, 0, 1400000, 0, -1, 4900000),
        nodata=-9999,
    ) as dst:
        dst.write(z.astype(np.float32), 1)
    return path


def test_lines_sit_on_their_heights_across_strips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rc, "STRIP", 7)  # strip borders must not show
    slope = np.repeat((np.arange(40) + 0.5)[:, None] * 0.25, 30, axis=1)  # 0.25 m a metre, south
    out = rc.raw_contours(_dem(tmp_path / "dem.tif", slope), tmp_path / "raw.tif", 5.0)
    with rasterio.open(out) as src:
        lines = src.read(1)
        assert src.res == (0.25, 0.25) and src.bounds == (1400000, 4899960, 1400030, 4900000)
        assert src.colormap(1)[0][3] == 0  # clear between the lines
    column = lines[:, 50]
    assert (lines == column[:, None]).all()
    # 1 m lines every 4 m on the ground; 5 m ones darker
    assert [(i + 1) / 4 for i in np.flatnonzero(column)] == [4 * k for k in range(1, 10)]
    assert [(i + 1) / 4 for i in np.flatnonzero(column == rc.MAIN)] == [20]


def test_no_lines_round_holes_and_a_cap_on_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    flat = np.full((40, 40), 3.3)
    flat[10:20, 10:20] = -9999
    monkeypatch.setattr(rc, "MAX_CELLS", 40 * 40 * 9)
    out = rc.raw_contours(_dem(tmp_path / "dem.tif", flat), tmp_path / "raw.tif", 2.5)
    with rasterio.open(out) as src:
        assert src.shape == (120, 120)
        assert not src.read(1).any()

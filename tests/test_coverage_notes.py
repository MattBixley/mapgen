"""Elevation sources that end inside the map frame are reported (coverage.py)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import rasterio
from affine import Affine
from shapely.geometry import box

from mapgen.coverage import coverage_notes, dem_share, lidar_share

FRAME = box(100, 100, 300, 300)


def test_lidar_share() -> None:
    assert lidar_share(box(0, 0, 200, 400), FRAME) == pytest.approx(0.5)
    assert lidar_share(box(0, 0, 400, 400), FRAME) == 1.0


@pytest.mark.parametrize("res", [1.0, 0.1])  # 0.1: read at a coarser step
def test_dem_share_counts_the_frame_only(tmp_path: Path, res: float) -> None:
    n = round(400 / res)
    z = np.full((n, n), 5.0, dtype="float32")
    z[:, : n // 2] = -9999  # west half empty
    z[:, -round(50 / res) :] = -9999  # outside the frame: doesn't count
    path = tmp_path / "dem.tif"
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=n,
        height=n,
        count=1,
        dtype="float32",
        crs="EPSG:2193",
        transform=Affine(res, 0, 0, 0, -res, 400),
        nodata=-9999,
    ) as dst:
        dst.write(z, 1)
    assert dem_share(path, FRAME) == pytest.approx(0.5, abs=0.01)


def test_notes() -> None:
    assert coverage_notes(1.0, 1.0) == [] == coverage_notes(None, None)
    (note,) = coverage_notes(0.56, 1.0, "NZ20_Cant2", "tekapo")
    assert "NZ20_Cant2 covers at most 56%" in note
    assert "DEM covers 100%: `mapgen build tekapo --no-lidar`" in note
    lidar, dem = coverage_notes(0.8, 0.8, "X", "a")  # sea: the DEM is no better
    assert "--no-lidar" not in lidar and "no hillshade" in dem
    assert "no contours" in coverage_notes(None, 0.5)[0]

"""Knoll and pit candidates from the DEM."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin

from mapgen.terrain import landcover as lc
from mapgen.terrain.landforms import (
    KNOLL,
    PIT,
    Float,
    find_landforms,
    landform_template,
)

SIZE = 160
TRANSFORM = from_origin(1_300_000, 4_950_000, 1, 1)


def ground(*bumps: tuple[int, int, float], slope: float = 0.2) -> Float:
    """A plain slope with round bumps (row, col, height) about 6 m across."""
    y, x = np.mgrid[0:SIZE, 0:SIZE]
    z = 300 + slope * x
    for row, col, height in bumps:
        z = z + height * np.exp(-((y - row) ** 2 + (x - col) ** 2) / (2 * 2.0**2))
    return np.asarray(z, dtype=np.float32)


def write(path: Path, data: np.ndarray, nodata: float) -> Path:
    with rasterio.open(
        path, "w", driver="GTiff", width=SIZE, height=SIZE, count=1, dtype=data.dtype.name,
        crs="EPSG:2193", transform=TRANSFORM, nodata=nodata,
    ) as dst:  # fmt: skip
        dst.write(data, 1)
    return path


def test_finds_a_knoll_and_a_pit_on_a_slope() -> None:
    z = ground((60, 60, 1.2), (100, 90, -1.2))
    usable = np.ones(z.shape, dtype=np.bool_)
    knoll = find_landforms(z, usable, 1.0)[0]
    pit = find_landforms(z, usable, 1.0, pits=True)[0]
    assert max(abs(knoll.row - 60), abs(knoll.col - 60)) <= 1 and knoll.likely
    assert max(abs(pit.row - 100), abs(pit.col - 90)) <= 1
    assert 0.4 < knoll.height_m < 1.5


def test_plain_ground_and_wide_hills_have_no_candidates() -> None:
    usable = np.ones((SIZE, SIZE), dtype=np.bool_)
    y, x = np.mgrid[0:SIZE, 0:SIZE]
    hill = 20 * np.exp(-((y - 80) ** 2 + (x - 80) ** 2) / (2 * 40.0**2))
    assert find_landforms(ground(), usable, 1.0) == []
    assert find_landforms(hill.astype(np.float32), usable, 1.0) == []
    assert find_landforms(ground(), ~usable, 1.0) == []


def test_edge_of_a_gap_is_not_a_landform() -> None:
    z = ground()
    usable = np.ones(z.shape, dtype=np.bool_)
    usable[50:90, 50:90] = False
    z[~usable] = 0
    assert find_landforms(z, usable, 1.0) == find_landforms(z, usable, 1.0, pits=True) == []


def test_candidates_are_limited_by_area() -> None:
    bumps = [(r, c, 0.8 + r / 200) for r in range(30, 140, 18) for c in range(30, 140, 18)]
    found = find_landforms(ground(*bumps), np.ones((SIZE, SIZE), dtype=np.bool_), 1.0)
    assert 1 <= len(found) <= 4  # 0.02 km² at 120 per km²
    assert found[0].likely and not found[-1].likely


def test_template_rings_candidates_but_not_on_water(tmp_path: Path) -> None:
    dem = write(tmp_path / "dem.tif", ground((60, 60, 1.2), (100, 90, -1.2)), -9999)
    with rasterio.open(landform_template(dem, tmp_path / "out.tif")) as src:
        rings = src.read(1)
        assert src.transform == TRANSFORM and src.nodata == 0
    assert rings[60, 60] == 0 and KNOLL in rings[60, 52:59] and PIT in rings[100, 82:89]
    classes = np.full((SIZE, SIZE), lc.GRASS, dtype=np.uint8)
    classes[40:80, 40:80] = lc.WATER
    cover = write(tmp_path / "landcover.tif", classes, 0)
    with rasterio.open(landform_template(dem, tmp_path / "wet.tif", cover)) as src:
        rings = src.read(1)
    assert KNOLL not in rings and PIT in rings

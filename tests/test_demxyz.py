from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from mapgen.terrain.demxyz import dem_to_xyz


def _dem(path: Path, data: np.ndarray) -> Path:
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=data.shape[0],
        width=data.shape[1],
        count=1,
        dtype="float32",
        crs="EPSG:2193",
        transform=from_origin(1000.0, 2000.0, 1.0, 1.0),
        nodata=-9999,
    ) as dst:
        dst.write(data.astype("float32"), 1)
    return path


def test_dem_to_xyz_writes_ground_points_at_cell_centres(tmp_path: Path) -> None:
    dem = _dem(tmp_path / "dem.tif", np.array([[10.0, 11.0], [-9999, 12.5]]))
    out = dem_to_xyz(dem, tmp_path / "out" / "dem.xyz")
    rows = np.loadtxt(out)
    assert rows.shape == (3, 6)  # nodata cell skipped
    np.testing.assert_allclose(rows[0], [1000.5, 1999.5, 10.0, 2, 1, 1])
    np.testing.assert_allclose(rows[2], [1001.5, 1998.5, 12.5, 2, 1, 1])


def test_dem_to_xyz_is_cached(tmp_path: Path) -> None:
    dem = _dem(tmp_path / "dem.tif", np.ones((2, 2)))
    out = dem_to_xyz(dem, tmp_path / "dem.xyz")
    out.write_text("cached\n", encoding="utf-8")
    assert dem_to_xyz(dem, out).read_text(encoding="utf-8") == "cached\n"
    assert dem_to_xyz(dem, out, force=True).read_text(encoding="utf-8") != "cached\n"


def test_dem_to_xyz_rejects_empty_dem(tmp_path: Path) -> None:
    dem = _dem(tmp_path / "dem.tif", np.full((2, 2), -9999.0))
    with pytest.raises(ValueError, match="no valid"):
        dem_to_xyz(dem, tmp_path / "dem.xyz")

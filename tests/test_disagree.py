"""Building outlines against lidar heights."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import rasterio
from affine import Affine
from shapely.geometry import box

from mapgen.features.disagree import DISAGREE_CODE, disagreements
from mapgen.features.model import MapFeature
from mapgen.omap.symbols import DISAGREE_CODE as SYMBOL_CODE
from mapgen.terrain import landcover as lc

SIZE = 100


def _write(path: Path, data: np.ndarray) -> Path:
    profile = {
        "driver": "GTiff",
        "width": SIZE,
        "height": SIZE,
        "count": 1,
        "dtype": data.dtype.name,
        "crs": "EPSG:2193",
        "transform": Affine(1, 0, 1400000, 0, -1, 4900100),
        "nodata": -9999 if data.dtype.kind == "f" else None,
    }
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(data, 1)
    return path


@pytest.fixture
def rasters(tmp_path: Path) -> tuple[Path, Path]:
    """A 10 x 10 m block, 4 m high, at rows/cols 10-20 and at 60-70; trees at 60-70, 10-20."""
    height = np.zeros((SIZE, SIZE), dtype=np.float32)
    classes = np.full((SIZE, SIZE), lc.PAVED, dtype=np.uint8)
    height[10:20, 10:20] = height[60:70, 60:70] = height[60:70, 10:20] = 4.0
    classes[60:70, 10:20] = lc.CANOPY
    height[0:5, :] = -9999
    return _write(tmp_path / "ndsm.tif", height), _write(tmp_path / "landcover.tif", classes)


def _block(row: int, col: int, code: str = "521", size: int = 10) -> MapFeature:
    x, y = 1400000 + col, 4900100 - row
    return MapFeature(code, box(x, y - size, x + size, y))


def test_finds_empty_outlines_and_unmapped_roofs(rasters: tuple[Path, Path]) -> None:
    standing, empty = _block(10, 10), _block(30, 30)
    found = disagreements([standing, empty], *rasters, "2021")
    assert [f.symbol for f in found] == [DISAGREE_CODE] * 2
    gone, missing = found
    assert gone.geometry.equals(empty.geometry) and "nothing stands here" in gone.flags[0]
    assert "2021" in gone.flags[0]
    assert missing.geometry.intersection(_block(60, 60).geometry).area > 60  # not the trees
    assert "no building mapped" in missing.flags[0]


def test_leaves_out_private_land_small_sheds_and_unknown_heights(
    rasters: tuple[Path, Path],
) -> None:
    mapped = [_block(10, 10), _block(60, 60)]
    shed, unknown = _block(80, 80, size=3), _block(0, 40, size=5)
    private = [_block(28, 28, "520", size=20), _block(30, 30)]
    assert disagreements([*mapped, shed, unknown, *private], *rasters) == []


def test_a_bridge_is_not_a_missing_building(rasters: tuple[Path, Path]) -> None:
    x, y = 1400065, 4900035
    deck = MapFeature("501.5", box(x - 3, y - 20, x + 3, y + 20), flags=["bridge: edges (512)?"])
    assert disagreements([_block(10, 10), deck], *rasters) == []


def test_the_symbol_set_has_the_hatching() -> None:
    assert SYMBOL_CODE == DISAGREE_CODE

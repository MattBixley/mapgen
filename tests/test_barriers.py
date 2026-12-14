from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import LineString, box

from mapgen.features.model import MapFeature
from mapgen.terrain.barriers import (
    cliffs_to_retaining_walls,
    detect_barriers,
    ridge_mask,
    thin_mask,
    trace,
    zhang_suen,
)

T = from_origin(0, 60, 1, 1)


def _tif(path: Path, data: np.ndarray, dtype: str) -> Path:
    with rasterio.open(
        path, "w", driver="GTiff", height=data.shape[0], width=data.shape[1], count=1,
        dtype=dtype, crs="EPSG:2193", transform=T,
    ) as dst:  # fmt: skip
        dst.write(data.astype(dtype), 1)
    return path


def _scene() -> tuple[np.ndarray, np.ndarray]:
    h = np.zeros((60, 60), dtype=np.float32)
    lc = np.full((60, 60), 4, dtype=np.uint8)  # grass
    h[10, 5:45] = 1.8  # wall, 40 m long, 1 cell wide
    h[30:32, 5:35] = 1.0  # hedge, 2 cells wide, green
    lc[30:32, 5:35] = 3
    h[45:55, 5:15] = 2.0  # 10 x 10 m block: not thin
    h[20, 50:54] = 1.0  # 4 m stub: too short
    return h, lc


def test_masks_and_skeleton() -> None:
    h, _ = _scene()
    cand = (h >= 0.5) & (h <= 2.5)
    thin = thin_mask(cand) & ridge_mask(h)
    assert thin[10, 20] and thin[30, 20] and not thin[50, 10]
    sk = zhang_suen(thin)
    assert sk[30:32, 20].sum() == 1  # 2-wide hedge thinned to 1 cell
    lines = trace(sk, T)
    assert max(line.length for line in lines) >= 38


def test_detect_barriers(tmp_path: Path) -> None:
    h, lc = _scene()
    ndsm = _tif(tmp_path / "ndsm.tif", h, "float32")
    land = _tif(tmp_path / "landcover.tif", lc, "uint8")
    found = detect_barriers(ndsm, land, [])
    symbols = sorted(f.symbol for f in found)
    assert symbols == ["410.1", "515"]  # hedge (green) and wall (1.8 m); stub dropped
    wall = next(f for f in found if f.symbol == "515")
    assert wall.tags["source"] == "lidar" and wall.flags and wall.geometry.length > 35
    road = MapFeature("501.9", LineString([(0, 49.5), (60, 49.5)]))  # along the wall
    assert [f.symbol for f in detect_barriers(ndsm, land, [road])] == ["410.1"]


def test_cliffs_near_buildings_become_retaining_walls() -> None:
    house = MapFeature("521", box(0, 0, 10, 10))
    near = MapFeature("202", LineString([(12, 0), (12, 8)]), {"source": "terrain"})
    far = MapFeature("202", LineString([(100, 0), (100, 8)]), {"source": "terrain"})
    out = cliffs_to_retaining_walls([house, near, far])
    assert [f.symbol for f in out] == ["521", "513.2", "202"]
    assert cliffs_to_retaining_walls([near]) == [near]


def test_cliffs_duplicating_walls_or_building_edges_are_dropped() -> None:
    house = MapFeature("521", box(0, 0, 10, 10))
    wall = MapFeature("515", LineString([(0, 14), (10, 14)]), {"source": "osm"})
    along_wall = MapFeature("202", LineString([(0, 14.5), (10, 14.5)]), {"source": "terrain"})
    eaves = MapFeature("202", LineString([(0, 10.5), (10, 10.5)]), {"source": "terrain"})
    out = cliffs_to_retaining_walls([house, wall, along_wall, eaves])
    assert [f.symbol for f in out] == ["521", "515"]  # review features.md #1


def test_road_lines_are_real_line_symbols() -> None:
    from mapgen.terrain.barriers import ROAD_LINES

    assert "501.10" not in ROAD_LINES and "501.20" not in ROAD_LINES
    assert {"501.8", "501.19", "509.1"} <= ROAD_LINES

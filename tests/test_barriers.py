from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
from affine import Affine
from rasterio.transform import from_origin
from shapely.geometry import LineString, box

from mapgen.features.model import MapFeature
from mapgen.terrain import lidar_grid as lg
from mapgen.terrain.barriers import (
    cliffs_to_retaining_walls,
    detect_barriers,
    detect_shelterbelts,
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
    assert (
        wall.tags["source"] == "lidar"
        and wall.tags["top_m"] == "1.8"
        and wall.flags
        and wall.geometry.length > 35
    )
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
    from mapgen.features.symbols import ROAD_LINES

    assert "501.10" not in ROAD_LINES and "501.20" not in ROAD_LINES
    assert {"501.8", "501.19", "509.1"} <= ROAD_LINES


SX0, SY0 = 1000.0, 2040.0
TS1 = Affine(1, 0, SX0, 0, -1, SY0)
TS05 = Affine(0.5, 0, SX0, 0, -0.5, SY0)


def test_shelterbelts_and_tall_hedges() -> None:
    shape = (60, 60)
    chm = np.zeros(shape, dtype=np.float32)
    below = np.zeros(shape, dtype=np.int32)
    band = np.zeros(shape, dtype=np.int32)
    chm[5:9, 5:50] = 12.0  # pine belt, open underneath
    below[5:9, 5:50], band[5:9, 5:50] = 4, 1
    chm[20:22, 5:50] = 5.0  # 2 m wide macrocarpa hedge, dense to the ground
    below[20:22, 5:50], band[20:22, 5:50] = 1, 10
    chm[35:40, 5:50] = 6.0  # 5 m wide dense belt
    below[35:40, 5:50], band[35:40, 5:50] = 1, 10
    chm[50:58, 50:58] = 9.0  # a block, not a belt
    zi = np.zeros(shape, dtype=np.int32)
    zf = np.zeros((120, 120), dtype=np.float32)
    r = lg.LidarRasters(
        TS1, TS05, zi, zi, zi, zi, zi, below, band, chm, np.zeros(shape, np.float32),
        zf, np.ones((120, 120), bool), zf,
    )  # fmt: skip
    feats = detect_shelterbelts(r)
    symbols = sorted(f.symbol for f in feats)
    assert symbols == ["405", "410", "410.1"]
    pine = next(f for f in feats if f.symbol == "405")
    assert pine.tags["kind"] == "shelterbelt" and float(pine.tags["ground_share"]) > 0.7
    hedge = next(f for f in feats if f.symbol == "410.1")
    assert hedge.geometry.length > 40 and hedge.flags
    mapped = [MapFeature("405", box(SX0, SY0 - 10, SX0 + 60, SY0 - 4))]
    assert "405" not in {f.symbol for f in detect_shelterbelts(r, mapped)}

from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box

from mapgen.features.gaps import FLAG, fill_gaps
from mapgen.features.model import MapFeature


def test_slivers_merge_into_longest_neighbour() -> None:
    frame = box(0, 0, 100, 10)
    feats = [
        MapFeature("520", box(0, 0, 50, 10)),
        MapFeature("401", box(50.5, 0, 100, 10)),  # 0.5 m sliver between them
        MapFeature("521", box(50, 9, 50.5, 10)),  # building: never absorbs
    ]
    out, rep = fill_gaps(feats, frame)
    assert rep.pieces == 1 and sum(rep.merged.values()) == 1 and rep.left_m2 == 0
    covered = sum(f.geometry.area for f in out)
    assert abs(covered - 1000) < 1e-6


def test_large_gap_takes_landcover_class(tmp_path: Path) -> None:
    lc = tmp_path / "landcover.tif"
    classes = np.full((20, 40), 4, dtype=np.uint8)  # grass
    with rasterio.open(
        lc,
        "w",
        driver="GTiff",
        height=20,
        width=40,
        count=1,
        dtype="uint8",
        crs="EPSG:2193",
        transform=from_origin(0, 20, 1, 1),
    ) as dst:
        dst.write(classes, 1)
    frame = box(0, 0, 40, 20)
    feats = [MapFeature("520", box(0, 0, 20, 20))]
    out, rep = fill_gaps(feats, frame, lc)
    assert rep.filled == {"401": 1}
    assert out[-1].symbol == "401" and out[-1].flags == [FLAG] and out[-1].geometry.area == 400


def test_other_class_and_no_neighbour(tmp_path: Path) -> None:
    frame = box(0, 0, 40, 20)
    out, rep = fill_gaps([MapFeature("521", box(0, 0, 20, 20))], frame)
    assert rep.left_m2 == 400 and len(out) == 1  # nothing to merge into, no landcover


def test_large_gap_without_landcover_is_left_white() -> None:
    frame = box(0, 0, 100, 100)
    out, rep = fill_gaps([MapFeature("520", box(0, 0, 50, 100))], frame)
    assert rep.left_m2 == 5000 and len(out) == 1 and out[0].geometry.area == 5000

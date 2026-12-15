from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box

from mapgen.terrain.pullauta_vege import pullauta_greens, read_world_file


def _bitmap(tmp_path: Path, codes: np.ndarray) -> tuple[Path, Path]:
    png = tmp_path / "vegetation_bit.png"
    with rasterio.open(
        png, "w", driver="PNG", height=codes.shape[0], width=codes.shape[1], count=1, dtype="uint8"
    ) as dst:
        dst.write(codes.astype("uint8"), 1)
    pgw = tmp_path / "vegetation.pgw"
    pgw.write_text(
        "1.0\n0.0\n0.0\n-1.0\n1000.5\n2099.5\n", encoding="utf-8"
    )  # pixel centres; corner (1000, 2100)
    return png, pgw


def _codes() -> np.ndarray:
    codes = np.zeros((100, 100), dtype=np.uint8)
    codes[10:60, 10:60] = 2  # light green block
    codes[20:50, 20:50] = 3  # walk inside it
    codes[30:40, 30:40] = 4  # impassable core
    codes[80, 80] = 4  # speck: removed
    codes[70:90, 10:30] = 1  # yellow: not green
    return codes


def test_world_file_is_pixel_centre() -> None:
    pgw = Path(__file__).parent / "_tmp.pgw"
    pgw.write_text("1\n0\n0\n-1\n10.5\n19.5\n", encoding="utf-8")
    try:
        t = read_world_file(pgw)
    finally:
        pgw.unlink()
    assert (t.c, t.f, t.a, t.e) == (10.0, 20.0, 1.0, -1.0)


def test_greens_nest_without_overlap(tmp_path: Path) -> None:
    png, pgw = _bitmap(tmp_path, _codes())
    feats = pullauta_greens(png, pgw)
    by = {s: [f.geometry for f in feats if f.symbol == s] for s in ("406", "408", "410")}
    assert all(len(v) == 1 for v in by.values())
    g406, g408, g410 = by["406"][0], by["408"][0], by["410"][0]
    assert (
        g406.area + g408.area + g410.area == np.round(2500, -2)
        or abs(g406.area + g408.area + g410.area - 2500) < 150
    )
    assert g406.intersection(g408).area < 1 and g408.intersection(g410).area < 1
    assert box(1030, 2060, 1040, 2070).intersection(g410).area > 80  # rows/cols 30-40
    assert feats[0].tags["source"] == "pullauta" and feats[0].flags


def test_landcover_mask_keeps_green_only_on_vegetation(tmp_path: Path) -> None:
    png, pgw = _bitmap(tmp_path, _codes())
    lc = tmp_path / "landcover.tif"
    classes = np.full((100, 100), 4, dtype=np.uint8)  # grass everywhere...
    classes[:, :35] = 3  # ...shrub in the west
    with rasterio.open(
        lc,
        "w",
        driver="GTiff",
        height=100,
        width=100,
        count=1,
        dtype="uint8",
        crs="EPSG:2193",
        transform=from_origin(1000, 2100, 1, 1),
    ) as dst:
        dst.write(classes, 1)
    feats = pullauta_greens(png, pgw, lc)
    assert feats and all(f.geometry.bounds[2] <= 1036 for f in feats)


def test_vegetation_levels_shapefiles_round_trip(tmp_path: Path) -> None:
    from mapgen.terrain.pullauta_vege import (
        greens_from_shapefiles,
        vegetation_levels,
        write_level_shapefiles,
    )

    png, pgw = _bitmap(tmp_path, _codes())
    levels = vegetation_levels(png, pgw)
    assert set(levels) == {"401", "405", "406", "408", "410"}
    assert all(levels[s] for s in levels)
    # Levels don't overlap: total area equals the union's area.
    from shapely.ops import unary_union

    every = [p for polys in levels.values() for p in polys]
    assert abs(sum(p.area for p in every) - unary_union(every).area) < 1.0
    folder = write_level_shapefiles(levels, tmp_path / "vegetation")
    assert (folder / "vegetation_levels.shp").exists()
    greens = greens_from_shapefiles(folder)
    assert sorted({g.symbol for g in greens}) == ["406", "408", "410"]
    assert all(g.tags["source"] == "pullauta" for g in greens)

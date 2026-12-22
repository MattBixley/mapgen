"""Lidar gridding, density greens, water, generalisation, steep rock, intensity.

Everything runs on small synthetic LAS files and rasters; only the LAZ round
trip needs LAStools (skipped when las2las is not configured).
"""

from __future__ import annotations

import os
import struct
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import rasterio
from affine import Affine
from shapely.geometry import LineString, box
from shapely.ops import unary_union

from mapgen.features.model import MapFeature
from mapgen.features.symbols import FOREST_CODES
from mapgen.terrain import generalise as gen
from mapgen.terrain import lastools
from mapgen.terrain import lidar_grid as lg
from mapgen.terrain.lastools import run_logged
from mapgen.terrain.lidar_vege import (
    GORSE_FLAG,
    DensityParams,
    density_index,
    density_levels,
    level_areas,
    lidar_greens,
)
from mapgen.terrain.rock import RockParams, steep_mask, steep_rock
from mapgen.terrain.water import (
    label_components,
    ndvi_on_grid,
    sunlit_ndvi,
    water_mask,
    write_water_mask,
)

X0, Y0 = 1000.0, 2040.0  # top-left corner of every synthetic grid
T1 = Affine(1, 0, X0, 0, -1, Y0)
T05 = Affine(0.5, 0, X0, 0, -0.5, Y0)


# --- synthetic LAS -------------------------------------------------------------


def write_las(path: Path, pts: dict[str, np.ndarray], fmt: int = 6) -> Path:
    """A minimal LAS 1.4 (format 6) or 1.2 (format 1) file."""
    n = len(pts["x"])
    scale, off = 0.001, (1000.0, 2000.0, 0.0)
    xi = np.round((pts["x"] - off[0]) / scale).astype("<i4")
    yi = np.round((pts["y"] - off[1]) / scale).astype("<i4")
    zi = np.round((pts["z"] - off[2]) / scale).astype("<i4")
    ret, nret = pts["ret"].astype(np.uint8), pts["nret"].astype(np.uint8)
    if fmt == 6:
        header_size, rec_len, minor = 375, 30, 4
        rec = np.zeros(n, dtype=[("X", "<i4"), ("Y", "<i4"), ("Z", "<i4"), ("i", "<u2"),
                                 ("bits", "u1"), ("flags", "u1"), ("cls", "u1"),
                                 ("pad", "V13")])  # fmt: skip
        rec["bits"] = ret | (nret << 4)
    else:
        header_size, rec_len, minor = 227, 28, 2
        rec = np.zeros(n, dtype=[("X", "<i4"), ("Y", "<i4"), ("Z", "<i4"), ("i", "<u2"),
                                 ("bits", "u1"), ("cls", "u1"), ("pad", "V12")])  # fmt: skip
        rec["bits"] = ret | (nret << 3)
    rec["X"], rec["Y"], rec["Z"] = xi, yi, zi
    rec["i"] = pts["intensity"].astype("<u2")
    rec["cls"] = pts["cls"].astype(np.uint8)
    assert rec.dtype.itemsize == rec_len
    head = bytearray(header_size)
    head[0:4] = b"LASF"
    head[24], head[25] = 1, minor
    struct.pack_into("<H", head, 94, header_size)
    struct.pack_into("<I", head, 96, header_size)
    head[104] = fmt
    struct.pack_into("<H", head, 105, rec_len)
    struct.pack_into("<I", head, 107, n if fmt < 6 else 0)
    struct.pack_into("<3d", head, 131, scale, scale, scale)
    struct.pack_into("<3d", head, 155, *off)
    bounds = (pts["x"].max(), pts["x"].min(), pts["y"].max(), pts["y"].min())
    struct.pack_into("<6d", head, 179, *bounds, pts["z"].max(), pts["z"].min())
    if fmt == 6:
        struct.pack_into("<Q", head, 247, n)
    path.write_bytes(bytes(head) + rec.tobytes())
    return path


def scene_points() -> dict[str, np.ndarray]:
    """40 x 40 m: harbour in the west (class 9, dark), lawn, a dense shrub
    block, a building, and noise that must be dropped."""
    rng = np.random.default_rng(1)
    cols: dict[str, list[np.ndarray]] = {
        k: [] for k in ("x", "y", "z", "intensity", "ret", "nret", "cls")
    }

    def add(xs: np.ndarray, ys: np.ndarray, z: Any, cls: int, inten: int, ret: int = 1,
            nret: int = 1) -> None:  # fmt: skip
        k = len(xs)
        cols["x"].append(xs)
        cols["y"].append(ys)
        cols["z"].append(np.broadcast_to(np.asarray(z, dtype=float), (k,)).copy())
        cols["intensity"].append(np.full(k, inten))
        cols["ret"].append(np.full(k, ret))
        cols["nret"].append(np.full(k, nret))
        cols["cls"].append(np.full(k, cls))

    gx, gy = np.meshgrid(np.arange(0.25, 40, 0.5), np.arange(0.25, 40, 0.5))
    gx, gy = gx.ravel() + X0, Y0 - gy.ravel()
    sea = gx < X0 + 8
    shrub = (gx >= X0 + 20) & (gx < X0 + 30) & (gy <= Y0 - 10) & (gy > Y0 - 20)
    roof = (gx >= X0 + 30) & (gx < X0 + 38) & (gy <= Y0 - 2) & (gy > Y0 - 10)
    lawn = ~sea & ~shrub & ~roof
    add(gx[sea], gy[sea], 10.0, 9, 30)
    add(gx[lawn], gy[lawn], 10.0, 2, 500)
    add(gx[roof], gy[roof], 16.0, 6, 800)
    # Shrub: dense returns 0.3-1.8 m, almost nothing reaches the ground.
    for h in (0.3, 0.7, 1.1, 1.5, 1.8):
        add(gx[shrub], gy[shrub], 10.0 + h, 1, 200, ret=1, nret=2)
    keep = shrub & (rng.random(gx.size) < 0.05)
    add(gx[keep], gy[keep], 10.0, 2, 300, ret=2, nret=2)
    add(np.array([X0 + 15.2]), np.array([Y0 - 15.2]), 99.0, 7, 0)  # low noise: dropped
    return {k: np.concatenate(v) for k, v in cols.items()}


@pytest.fixture(scope="module")
def gridded(tmp_path_factory: pytest.TempPathFactory) -> lg.LidarRasters:
    las = write_las(tmp_path_factory.mktemp("las") / "p.las", scene_points())
    return lg.grid_points(las)


def test_read_header_and_formats(tmp_path: Path) -> None:
    pts = scene_points()
    a = lg.read_header(write_las(tmp_path / "a.las", pts, 6))
    b = lg.read_header(write_las(tmp_path / "b.las", pts, 1))
    assert (a.point_format, a.record_length, a.count) == (6, 30, len(pts["x"]))
    assert (b.point_format, b.record_length, b.count) == (1, 28, len(pts["x"]))
    c6 = next(lg.iter_points(tmp_path / "a.las"))
    c1 = next(lg.iter_points(tmp_path / "b.las"))
    assert len(c6.x) == len(c1.x) == len(pts["x"]) - 1  # noise dropped
    assert np.allclose(c6.z, c1.z) and (c6.cls == c1.cls).all() and (c6.nret == c1.nret).all()
    (tmp_path / "bad.las").write_bytes(b"LASZ" + bytes(400))
    with pytest.raises(ValueError, match="not a LAS"):
        lg.read_header(tmp_path / "bad.las")
    with pytest.raises(ValueError, match="format"):
        lg._record_dtype(11, 30)


def test_grid_points_counts(gridded: lg.LidarRasters) -> None:
    r = gridded
    assert r.shape == (40, 40) and r.dem.shape == (80, 80)
    assert r.water[20, 2] == 4 and r.ground[20, 2] == 0  # harbour: class 9
    assert r.building[5, 33] == 4
    assert r.band[15, 25] > 4 * r.below[15, 25]  # shrub blocks the band
    assert r.below[30, 15] >= 4 and r.band[30, 15] == 0  # lawn
    assert r.chm[15, 25] == pytest.approx(1.8, abs=0.01)
    assert np.allclose(r.dem, 10.0, atol=0.01)  # holes (sea, roof) filled
    assert not r.dem_support[40, 4] and r.dem_support[60, 30]
    assert r.intensity[60, 30] == pytest.approx(500)
    assert r.pulses[30, 15] == 4 and r.density > 3


def test_rasters_round_trip_and_cache(tmp_path: Path, gridded: lg.LidarRasters) -> None:
    lg.write_rasters(gridded, tmp_path / "g")
    back = lg.read_rasters(tmp_path / "g")
    assert (back.band == gridded.band).all() and np.allclose(back.dem, gridded.dem)
    assert back.transform == gridded.transform and back.fine_transform == gridded.fine_transform
    las = write_las(tmp_path / "p.las", scene_points())
    first = lg.grid_lidar(las, tmp_path / "c")
    stamp = (tmp_path / "c" / lg.STAMP_NAME).stat().st_mtime_ns
    again = lg.grid_lidar(las, tmp_path / "c")  # cached: nothing rewritten
    assert (tmp_path / "c" / lg.STAMP_NAME).stat().st_mtime_ns == stamp
    assert (again.returns == first.returns).all()
    laz = tmp_path / "p.laz"
    laz.write_bytes(b"LASF")
    with pytest.raises(ValueError, match="las2las"):
        lg.grid_lidar(laz, tmp_path / "d")


def test_voxel_counts_with_unnested_voxels(tmp_path: Path) -> None:
    """A voxel size that does not nest in the cell (0.4 in 1 m) takes the
    general bincount path and still counts each occupied voxel once."""
    las = write_las(tmp_path / "p.las", scene_points())
    r = lg.grid_points(las, lg.GridParams(voxel_m=0.4))
    assert r.shape == (40, 40)
    assert r.band[15, 25] > 4 * r.below[15, 25]  # shrub blocks the band
    assert r.below[30, 15] >= 4 and r.band[30, 15] == 0  # lawn


def test_scratch_dir_falls_back_when_temp_is_small(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    laz = tmp_path / "p.laz"
    laz.write_bytes(bytes(1000))
    assert lastools.scratch_dir(laz, tmp_path) == Path(tempfile.gettempdir())

    class Usage:
        free = 5000  # < 12 x the LAZ

    monkeypatch.setattr("mapgen.terrain.lastools.shutil.disk_usage", lambda _: Usage())
    assert lastools.scratch_dir(laz, tmp_path) == tmp_path

    def broken(_: object) -> None:
        raise OSError("no temp")

    monkeypatch.setattr("mapgen.terrain.lastools.shutil.disk_usage", broken)
    assert lastools.scratch_dir(laz, tmp_path) == tmp_path


@pytest.mark.skipif(not os.environ.get("MAPGEN_LAS2LAS"), reason="LAStools not configured")
def test_grid_lidar_decompresses_laz(tmp_path: Path) -> None:  # pragma: no cover - needs tool
    las2las = Path(os.environ["MAPGEN_LAS2LAS"])
    las = write_las(tmp_path / "p.las", scene_points())
    laz = tmp_path / "p.laz"
    run_logged([str(las2las), "-i", str(las), "-o", str(laz)], tmp_path / "zip.log")
    r = lg.grid_lidar(laz, tmp_path / "g", las2las)
    assert r.water[20, 2] == 4 and not list((tmp_path / "g").glob("tmp*"))


def test_morphology_and_blur() -> None:
    m = np.zeros((9, 9), dtype=bool)
    m[2:7, 2:7] = True
    m[0, 8] = True
    assert not lg.opening(m, 1)[0, 8] and lg.opening(m, 1)[4, 4]
    hole = m.copy()
    hole[4, 4] = False
    assert lg.closing(hole, 1)[4, 4]
    assert lg.erode(np.ones((3, 3), bool), 1).all()  # edges do not eat in
    assert lg.dilate(m, 0).sum() == m.sum()
    assert lg.box_sum(np.ones((3, 3)), 1)[1, 1] == 9
    k = lg.taper_kernel(1.0, 2.0, 1.0)
    assert k.shape == (5, 5) and k[2, 2] == 1 and k[0, 0] == 0
    v = np.ones((5, 5))
    valid = np.ones((5, 5), bool)
    valid[2, 2] = False
    v[2, 2] = 100.0  # an invalid cell does not leak into its neighbours
    assert np.allclose(lg.masked_blur(v, valid, k), 1.0)
    assert np.isnan(lg.masked_blur(v, np.zeros((5, 5), bool), k)).all()


def test_intensity_template(tmp_path: Path, gridded: lg.LidarRasters) -> None:
    out = lg.write_intensity_template(gridded, tmp_path / "t" / "intensity.tif")
    with rasterio.open(out) as src:
        a = src.read(1)
        assert src.transform == gridded.fine_transform and src.nodata == 0
    assert a[60, 30] > a[40, 4] >= 0 and a.max() == 255
    empty = lg.LidarRasters(**{**vars(gridded), "intensity": np.full((80, 80), np.nan, "f4")})
    with rasterio.open(lg.write_intensity_template(empty, tmp_path / "e.tif")) as src:
        assert src.read(1).max() == 0


# --- water -----------------------------------------------------------------------


def test_water_mask_from_class9_and_voids(tmp_path: Path, gridded: lg.LidarRasters) -> None:
    w = water_mask(gridded)
    assert w[20, 3] and not w[20, 15] and not w[5, 33]
    assert 280 <= w.sum() <= 330  # the 8 x 40 m harbour
    # A void touching the water joins it; a void alone (survey edge) does not.
    r = lg.LidarRasters(**vars(gridded))
    r.returns = gridded.returns.copy()
    r.returns[:, 8:12] = 0
    r.returns[30:40, 30:40] = 0
    w2 = water_mask(r)
    assert w2[20, 10] and not w2[35, 35]
    path = write_water_mask(w, gridded.transform, tmp_path / "water.tif")
    with rasterio.open(path) as src:
        assert (src.read(1) == w).all()


def test_water_from_ndvi_and_ndvi_grid(tmp_path: Path, gridded: lg.LidarRasters) -> None:
    r = lg.LidarRasters(**vars(gridded))
    r.water = np.zeros_like(gridded.water)  # no class 9 at all
    assert not water_mask(r).any()
    ndvi = np.full(r.shape, 0.4, dtype=np.float32)
    ndvi[:, :8] = -0.4
    r.returns = gridded.returns.copy()
    r.returns[:, :8] = 1  # still water returns little
    r.returns[:, 8:12] = 0  # a gap in the survey next to it
    river = water_mask(r, ndvi)
    assert river[20, 3] and not river[20, 10]  # only class 9 water spreads into gaps
    ndvi[:, :8] = -0.15  # a road, however dark and sparse
    assert not water_mask(r, ndvi).any()
    ndvi[:, :8] = -0.4
    r.returns[:, :8] = int(np.median(gridded.returns[gridded.returns > 0]))
    assert not water_mask(r, ndvi).any()  # a hard surface returns every pulse
    nir = tmp_path / "nir.tif"
    bands = np.ones((4, 40, 40), dtype=np.float32) * 50
    bands[3] = 150  # NDVI 0.5
    bands[:, 0, 0] = np.nan
    with rasterio.open(
        nir, "w", driver="GTiff", width=40, height=40, count=4, dtype="float32",
        crs="EPSG:2193", transform=T1, nodata=np.nan,
    ) as dst:  # fmt: skip
        dst.write(bands)
    got = ndvi_on_grid(nir, T1, (40, 40))
    assert got[10, 10] == pytest.approx(0.5) and np.isnan(got[0, 0])
    assert label_components(np.zeros((3, 3), bool), T1).max() == 0


# --- density greens ----------------------------------------------------------------


def test_density_levels_and_methods(gridded: lg.LidarRasters) -> None:
    idx, valid = density_index(gridded)
    assert idx[15, 25] > 0.6 and idx[30, 15] < -0.9
    assert not valid[5, 33]  # roof
    levels, gorse = density_levels(gridded)
    assert levels[15, 25] == 3 and levels[30, 15] == 0 and not gorse.any()
    blocked, _ = density_levels(gridded, params=DensityParams(method="blocked"))
    assert blocked[15, 25] == 3
    ndvi = np.full(gridded.shape, 0.5, dtype=np.float32)
    _, gorse = density_levels(gridded, ndvi=ndvi)
    assert gorse[15, 25]  # dense, under 3 m, green: gorse/broom/flax?
    water = np.zeros(gridded.shape, dtype=bool)
    water[:, 20:] = True
    excluded, _ = density_levels(gridded, exclude=water)
    assert excluded[15, 25] == 0


def test_lidar_greens_features(tmp_path: Path, gridded: lg.LidarRasters) -> None:
    feats = lidar_greens(gridded)
    assert {f.symbol for f in feats} <= {"406", "408", "410"}
    dark = [f for f in feats if f.symbol == "410"]
    assert dark and dark[0].tags["source"] == "lidar-density"
    assert dark[0].geometry.intersection(box(X0 + 21, Y0 - 19, X0 + 29, Y0 - 11)).area > 50
    every = [f.geometry for f in feats]
    assert abs(sum(g.area for g in every) - unary_union(every).area) < 1.0
    # Landcover: green only near canopy/shrub; NIR: the gorse flag.
    classes = np.full((40, 40), 4, dtype=np.uint8)
    classes[10:20, 20:30] = 3
    lc = tmp_path / "landcover.tif"
    with rasterio.open(
        lc, "w", driver="GTiff", width=40, height=40, count=1, dtype="uint8",
        crs="EPSG:2193", transform=T1,
    ) as dst:  # fmt: skip
        dst.write(classes, 1)
    nir = tmp_path / "nir.tif"
    bands = np.ones((4, 40, 40), dtype=np.float32) * 50
    bands[3] = 150
    with rasterio.open(
        nir, "w", driver="GTiff", width=40, height=40, count=4, dtype="float32",
        crs="EPSG:2193", transform=T1,
    ) as dst:  # fmt: skip
        dst.write(bands)
    flagged = lidar_greens(gridded, landcover=lc, nir=nir, water=water_mask(gridded))
    gorse = [f for f in flagged if f.flags == [GORSE_FLAG]]
    assert gorse and gorse[0].tags["shrub"] == "gorse/broom/flax?"
    assert level_areas(flagged)["410"] > 0.005


# --- generalisation ------------------------------------------------------------------


def test_clean_levels_nests_and_removes_specks() -> None:
    lv = np.zeros((40, 40), dtype=np.uint8)
    lv[5:35, 5:35] = 1
    lv[10:30, 10:30] = 2
    lv[15:25, 15:25] = 3
    lv[20, 20] = 1  # pinhole in the dark core: filled
    lv[2, 38] = 3  # speck: gone
    lv[12, 12] = 0  # hole in walk: filled
    out = gen.clean_levels(lv, 1.0)
    assert out[2, 38] == 0 and out[20, 20] == 3 and out[12, 12] == 2
    assert ((out >= 3) <= (out >= 2)).all() and ((out >= 2) <= (out >= 1)).all()
    params = gen.CleanupParams(open_land=(True,))
    assert gen.clean_levels(lv, 1.0, params)[6, 6] == 1
    polys = gen.levels_to_polygons(out, T1, ("406", "408", "410"))
    assert all(len(polys[s]) == 1 for s in ("406", "408", "410"))
    g = [polys[s][0] for s in ("406", "408", "410")]
    assert sum(p.area for p in g) == pytest.approx(unary_union(g).area, abs=1.0)
    assert gen.levels_to_polygons(np.zeros((4, 4), np.uint8), T1, ("406",)) == {"406": []}


def test_clean_levels_keeps_isolated_dense_patch() -> None:
    """B2: a 12 m² 410 patch alone passes its 5 m² minimum, not 406's 16 m²."""
    lv = np.zeros((20, 20), dtype=np.uint8)
    lv[5:8, 5:9] = 3  # 3 x 4 m of 410, nothing around it
    lv[15, 15] = 3  # 1 m² speck: below every minimum
    out = gen.clean_levels(lv, 1.0, gen.CleanupParams(kernels_m=()))
    assert (out[5:8, 5:9] == 3).all() and out[15, 15] == 0


# --- steep rock ------------------------------------------------------------------------


def _dem_rasters(dem: np.ndarray) -> lg.LidarRasters:
    rows, cols = dem.shape[0] // 2, dem.shape[1] // 2
    zi = np.zeros((rows, cols), dtype=np.int32)
    zf = np.zeros((rows, cols), dtype=np.float32)
    return lg.LidarRasters(
        T1, T05, zi, zi, zi, zi, zi.copy(), zi, zi, zf, zf,
        dem.astype(np.float32), np.ones(dem.shape, bool), np.zeros(dem.shape, np.float32),
    )  # fmt: skip


def test_steep_rock_boulder_outcrop_and_face() -> None:
    dem = np.full((120, 120), 10.0)
    dem[10:14, 10:14] = 12.0  # 2 x 2 m boulder, 2 m high
    dem[60:, 40:] += 2.0  # 40 m long, 2 m step: a rock face...
    yy, xx = np.mgrid[0:120, 0:120] * 0.5
    dist = np.hypot(xx - 44.0, yy - 14.0)
    dem += np.clip(10.0 - 2.5 * dist, 0, None)  # 8 m wide tor, 68 degree sides
    r = _dem_rasters(dem)
    feats = steep_rock(r)
    by = {s: [f for f in feats if f.symbol == s] for s in ("205", "206", "202")}
    assert (
        len(by["205"]) == 1
        and by["205"][0].geometry.distance(box(X0 + 5, Y0 - 7, X0 + 7, Y0 - 5)) < 1.0
    )
    assert by["206"] and by["206"][0].geometry.area > 30
    dem[10:14, 10:14] = 11.9  # 1.9 m high: 204.5 on forest maps, 204 on sprint maps
    small = _dem_rasters(dem)
    assert "204.5" in {f.symbol for f in steep_rock(small, codes=FOREST_CODES)}
    assert "204" in {f.symbol for f in steep_rock(small)}
    assert any(f.geometry.length > 30 for f in by["202"])
    # ... unless pullauta already drew it, or it is a building edge.
    pullauta = MapFeature("202", LineString([(X0 + 20, Y0 - 30), (X0 + 60, Y0 - 30)]))
    again = steep_rock(r, [pullauta])
    assert not any(f.symbol == "202" and f.geometry.length > 30 for f in again)
    house = MapFeature("521", box(X0 + 4, Y0 - 8, X0 + 5.5, Y0 - 4))
    assert not any(f.symbol == "205" for f in steep_rock(r, [house]))
    assert steep_rock(_dem_rasters(np.full((10, 10), 1.0))) == []
    low = RockParams(min_drop_m=20.0)
    assert not steep_rock(r, params=low)
    r.building[5, 5] = 3  # roof returns at the boulder
    assert not steep_mask(r)[10:14, 10:14].any()


def test_rock_face_along_existing_edge_is_dropped() -> None:
    from shapely import STRtree
    from shapely.geometry import LineString, box

    from mapgen.features.model import MapFeature
    from mapgen.terrain.barriers import along_edges as _along_edges
    from mapgen.terrain.rock import _edges

    mapped = [
        MapFeature("521", box(0, 0, 10, 10)),
        MapFeature("515", LineString([(0, 50), (40, 50)])),
    ]
    edges = _edges(mapped)
    tree = STRtree(edges)
    assert _along_edges(LineString([(0, 10.5), (10, 10.5)]), edges, tree, 1.5)  # roof edge
    assert _along_edges(LineString([(5, 51), (30, 51)]), edges, tree, 1.5)  # wall
    assert not _along_edges(LineString([(0, 30), (20, 30)]), edges, tree, 1.5)  # open slope
    assert not _along_edges(LineString([(9, 11), (9, 40)]), edges, tree, 1.5)  # mostly away


def test_ground_roughness_and_template(tmp_path: Path) -> None:
    from mapgen.terrain.rock import ground_roughness, write_roughness_template

    rng = np.random.default_rng(0)
    dem = np.zeros((120, 120), "f4") + np.linspace(0, 6, 120, dtype="f4")  # smooth slope
    dem[20:50, 60:100] += rng.normal(0, 0.6, (30, 40)).astype("f4")  # stony patch
    r = _dem_rasters(dem)
    rough = ground_roughness(r)
    assert rough[35, 80] > 0.3 and rough[90, 20] < 0.05  # a plain slope is not rough
    with rasterio.open(write_roughness_template(r, tmp_path / "t" / "roughness.tif")) as src:
        a = src.read(1)
        assert src.transform == r.fine_transform and src.nodata == 0
    assert a[35, 80] < a[90, 20] == 255 and a.min() >= 1


def test_roughness_windows_and_no_data(tmp_path: Path) -> None:
    """B13: both windows are diameters; cells far from ground points are no data."""
    from mapgen.terrain import rock

    assert round(rock.ROUGH_DETREND_M / 2 / 0.5) == 6  # the calibrated 13-cell window
    dem = np.zeros((120, 120), "f4") + np.linspace(0, 6, 120, dtype="f4")
    r = _dem_rasters(dem)
    r.dem_support[:, 60:] = False  # no ground points: outside the lidar
    with rasterio.open(rock.write_roughness_template(r, tmp_path / "rough.tif")) as src:
        a = src.read(1)
    assert a[50, 20] > 250 and a[50, 62] > 250  # near ground points: smooth
    assert (a[:, 70:] == 0).all()  # hole-filled DEM: no data, not white


def test_sunlit_ndvi_ignores_shade(tmp_path: Path, gridded: lg.LidarRasters) -> None:
    bands = np.full((4, 40, 40), 80, dtype=np.float32)
    bands[3] = 20  # NDVI -0.6 everywhere
    bands[:3, :, 20:] = 35  # deep shade
    bands[3, :, 20:] = 8.75
    nir = tmp_path / "nir.tif"
    with rasterio.open(
        nir, "w", driver="GTiff", width=40, height=40, count=4, dtype="float32",
        crs="EPSG:2193", transform=gridded.transform,
    ) as dst:  # fmt: skip
        dst.write(bands)
    out = sunlit_ndvi(nir, gridded.transform, (40, 40))
    assert out[20, 5] == pytest.approx(-0.6) and np.isnan(out[20, 30])

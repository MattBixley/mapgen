from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pyogrio
import pytest
from ezdxf.filemanagement import new as new_dxf
from shapely.geometry import LineString

from mapgen.area import area_from_dict
from mapgen.cache import Workspace
from mapgen.resources import CONFIG_DIR
from mapgen.terrain import dxf, lastools, pullauta
from mapgen.terrain.dxf import cluster_cliffs, read_contours, read_knolls, read_terrain
from mapgen.terrain.lastools import ToolError, parse_lasinfo, prepare_points
from mapgen.terrain.pullauta import PullautaOutputs, collect_outputs, run_pullauta

FIXTURES = Path(__file__).parent / "fixtures" / "terrain"
X0, Y0 = 1406500.0, 4917300.0  # inside the campus bbox
AREA = area_from_dict({"name": "t", "bbox": [1406486, 4917206, 1407809, 4918360], "buffer_m": 100})


# --- lasinfo / las2las -------------------------------------------------------


def test_parse_lasinfo_real_output() -> None:
    report = parse_lasinfo((FIXTURES / "lasinfo_campus.txt").read_text(encoding="utf-8"))
    assert report.points == 27804665
    assert report.classes[2] == 5625809
    assert report.classes[6] == 5270332
    assert 7 not in report.classes and 18 not in report.classes
    assert sum(report.classes.values()) == report.points
    assert report.density == pytest.approx(13.55)
    assert report.min_xyz == (1406386.0, 4917106.0, -1.359)
    assert report.max_xyz is not None and report.max_xyz[2] == pytest.approx(195.892)


def test_parse_lasinfo_legacy_count_and_missing_fields() -> None:
    report = parse_lasinfo("  number of point records:    42\n")
    assert report.points == 42
    assert report.classes == {} and report.density is None and report.min_xyz is None


def test_las2las_command_flags(tmp_path: Path) -> None:
    cmd = lastools.las2las_command(
        tmp_path / "l.txt", tmp_path / "o.laz", (1.0, 2.0, 3.0, 4.0), Path("las2las64")
    )
    assert cmd[:4] == ["las2las64", "-lof", str(tmp_path / "l.txt"), "-merged"]
    i = cmd.index("-keep_xy")
    assert cmd[i + 1 : i + 5] == ["1.000", "2.000", "3.000", "4.000"]
    j = cmd.index("-drop_class")
    assert cmd[j + 1 : j + 3] == ["7", "18"]
    assert "-drop_withheld" in cmd and cmd[-2:] == ["-o", str(tmp_path / "o.laz")]


class FakeRun:
    """Stands in for subprocess.run: las2las writes its -o file, lasinfo prints."""

    def __init__(self, stderr: str = "", returncode: int = 0, write: bool = True) -> None:
        self.calls: list[list[str]] = []
        self.stderr = stderr
        self.returncode = returncode
        self.write = write

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        stdout = ""
        if "las2las" in cmd[0] and self.write:
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"LASF")
        if "lasinfo" in cmd[0]:
            stdout = (FIXTURES / "lasinfo_campus.txt").read_text(encoding="utf-8")
        return subprocess.CompletedProcess(cmd, self.returncode, stdout, self.stderr)


def _tiles(tmp_path: Path) -> list[Path]:
    tiles = [tmp_path / "a.laz", tmp_path / "b.laz"]
    for t in tiles:
        t.write_bytes(b"x")
    return tiles


def test_prepare_points_runs_and_caches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRun()
    monkeypatch.setattr(subprocess, "run", fake)
    ws = Workspace("t", cache_root=tmp_path / "cache")
    tiles = _tiles(tmp_path)

    got = prepare_points(tiles, AREA, ws, Path("las2las64"), Path("lasinfo64"))
    assert got.laz.read_bytes() == b"LASF"
    assert got.report is not None and got.report.points == 27804665
    assert got.report_path is not None and got.report_path.is_file()
    listed = (ws.cache("terrain") / "tiles.txt").read_text(encoding="utf-8").splitlines()
    assert listed == [str(t.resolve()) for t in tiles]

    again = prepare_points(tiles, AREA, ws, Path("las2las64"), None)
    assert again.report is None
    assert sum("las2las" in c[0] for c in fake.calls) == 1  # cached

    # lasinfo is cached too, while points.laz is unchanged.
    cached = prepare_points(tiles, AREA, ws, Path("las2las64"), Path("lasinfo64"))
    assert cached.report == got.report
    assert sum("lasinfo" in c[0] for c in fake.calls) == 1

    prepare_points(tiles, AREA, ws, Path("las2las64"), None, force=True)
    assert sum("las2las" in c[0] for c in fake.calls) == 2


def test_prepare_points_reruns_for_new_tiles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refetched tiles, or another survey's tiles of the same name, make a new cloud."""
    fake = FakeRun()
    monkeypatch.setattr(subprocess, "run", fake)
    ws = Workspace("t", cache_root=tmp_path / "cache")
    old, new = tmp_path / "NZ20_A", tmp_path / "NZ21_B"
    for folder in (old, new):
        folder.mkdir()
    prepare_points(_tiles(old), AREA, ws, Path("las2las64"), None)
    tiles = _tiles(new)
    prepare_points(tiles, AREA, ws, Path("las2las64"), None)
    assert len(fake.calls) == 2
    tiles[0].write_bytes(b"longer")  # --refresh
    prepare_points(tiles, AREA, ws, Path("las2las64"), None)
    prepare_points(tiles[::-1], AREA, ws, Path("las2las64"), None)  # order doesn't matter
    assert len(fake.calls) == 3


def test_prepare_points_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = Workspace("t", cache_root=tmp_path / "cache")
    with pytest.raises(ValueError):
        prepare_points([], AREA, ws, Path("las2las64"), None)

    monkeypatch.setattr(
        subprocess,
        "run",
        FakeRun(
            stderr="las2las64: error while loading shared libraries: libjpeg.so.62", returncode=127
        ),
    )
    with pytest.raises(ToolError, match="libjpeg62"):
        prepare_points(_tiles(tmp_path), AREA, ws, Path("las2las64"), None)

    monkeypatch.setattr(subprocess, "run", FakeRun(stderr="ERROR: bad", returncode=1))
    with pytest.raises(ToolError, match="exit 1"):
        prepare_points(_tiles(tmp_path), AREA, ws, Path("las2las64"), None)

    monkeypatch.setattr(subprocess, "run", FakeRun(write=False))
    with pytest.raises(ToolError, match="no points"):
        prepare_points(_tiles(tmp_path), AREA, ws, Path("las2las64"), None)


def test_run_logged_reports_missing_program(tmp_path: Path) -> None:
    with pytest.raises(ToolError, match="could not start"):
        lastools.run_logged([str(tmp_path / "nope")], tmp_path / "log.txt")


# --- pullauta ----------------------------------------------------------------


def _fake_pullauta(contours: bool = True) -> Any:
    calls: list[tuple[list[str], Path | None]] = []

    def run(cmd: list[str], log: Path, *, cwd: Path | None = None) -> str:
        assert cwd is not None and (cwd / "pullauta.ini").is_file()
        calls.append((cmd, cwd))
        temp = cwd / "temp"
        temp.mkdir()
        names = ["c2g.dxf", "c3g.dxf", "dotknolls.dxf", "vegetation.png", "vegetation.pgw"]
        for name in names + (["out2.dxf"] if contours else []):
            (temp / name).write_text("0\nEOF\n", encoding="utf-8")
        (cwd / "pullautus.png").write_bytes(b"png")
        (cwd / "pullautus.pgw").write_text("0.42\n", encoding="utf-8")
        (temp / "xyz2.hmap").write_bytes(b"big")
        log.write_text("ok", encoding="utf-8")
        return "ok"

    run.calls = calls  # type: ignore[attr-defined]
    return run


def test_run_pullauta(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake_pullauta()
    monkeypatch.setattr(pullauta, "run_logged", fake)
    ws = Workspace("t", cache_root=tmp_path / "cache")
    laz = tmp_path / "points.laz"
    laz.write_bytes(b"LASF")
    ini = tmp_path / "sprint.ini"
    ini.write_text("contour_interval=2.5\n", encoding="utf-8")

    out = run_pullauta(laz, ws, Path("pullauta"), ini)
    assert set(out.dxf) == {"contours", "cliffs_small", "cliffs_large", "dotknolls"}
    assert set(out.png) == {"vegetation", "pullautus"}
    assert set(out.pgw) == {"vegetation", "pullautus"}
    assert (out.workdir / "pullauta.ini").read_text(encoding="utf-8") == "contour_interval=2.5\n"
    assert out.workdir == ws.cache("terrain") / "pullauta"  # products copied back
    assert fake.calls[0][1] != out.workdir  # pullauta ran in a scratch folder
    assert not (out.workdir / "temp" / "xyz2.hmap").exists()  # intermediates left behind
    assert fake.calls[0][0] == ["pullauta", str(laz.resolve())]

    run_pullauta(laz, ws, Path("pullauta"), ini)
    assert len(fake.calls) == 1  # cached
    ini.write_text("contour_interval=5\n", encoding="utf-8")
    run_pullauta(laz, ws, Path("pullauta"), ini)
    assert len(fake.calls) == 2  # ini changed


def test_remove_temp_files_keeps_what_a_rebuild_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _fake_pullauta()
    monkeypatch.setattr(pullauta, "run_logged", fake)
    ws = Workspace("t", cache_root=tmp_path / "cache")
    laz, ini = tmp_path / "points.laz", tmp_path / "sprint.ini"
    laz.write_bytes(b"LASF")
    ini.write_text("contour_interval=2.5\n", encoding="utf-8")
    out = run_pullauta(laz, ws, Path("pullauta"), ini)
    junk = ["temp/contours03.dxf", "temp/xyztemp.xyz.bin", "greens.png", "tmpab12/temp/a.hmap"]
    for name in junk:  # tmpab12: a scratch folder left by a crash
        (out.workdir / name).parent.mkdir(parents=True, exist_ok=True)
        (out.workdir / name).write_bytes(b"12345")
    terrain = ws.cache("terrain")
    unfinished = terrain / "pullauta-dem" / "temp" / "contours03.dxf"
    unfinished.parent.mkdir(parents=True)
    unfinished.write_bytes(b"x")
    (terrain / "points.laz").write_bytes(b"x")

    assert pullauta.remove_temp_files(terrain) == 5 * len(junk)
    assert not any((out.workdir / name).exists() for name in junk)
    assert not (out.workdir / "tmpab12").exists()
    assert unfinished.exists() and (terrain / "points.laz").exists()
    assert run_pullauta(laz, ws, Path("pullauta"), ini) == out
    assert len(fake.calls) == 1  # still cached
    assert pullauta.remove_temp_files(terrain) == 0


def test_remove_temp_files_survives_a_locked_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    run = tmp_path / "pullauta"
    run.mkdir()
    (run / "run.json").write_text("{}", encoding="utf-8")
    (run / "greens.png").write_bytes(b"x")

    def locked(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "unlink", locked)
    assert pullauta.remove_temp_files(tmp_path) == 0
    assert "could not delete" in caplog.text


def test_run_pullauta_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = Workspace("t", cache_root=tmp_path / "cache")
    laz, ini = tmp_path / "p.laz", tmp_path / "p.ini"
    with pytest.raises(FileNotFoundError):
        run_pullauta(laz, ws, Path("pullauta"), ini)
    laz.write_bytes(b"x")
    with pytest.raises(FileNotFoundError):
        run_pullauta(laz, ws, Path("pullauta"), ini)
    ini.write_text("x=1\n", encoding="utf-8")
    monkeypatch.setattr(pullauta, "run_logged", _fake_pullauta(contours=False))
    with pytest.raises(ToolError, match="no contours"):
        run_pullauta(laz, ws, Path("pullauta"), ini)


def test_sprint_ini_has_required_keys() -> None:
    ini = CONFIG_DIR / "pullauta-sprint.ini"
    keys = dict(
        line.split("=", 1)
        for line in ini.read_text(encoding="utf-8").splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    )
    keys = {k.strip(): v.strip() for k, v in keys.items()}
    for required in ("processes", "savetempfiles", "savetempfolders", "batch"):
        assert required in keys
    assert keys["contour_interval"] == "2.5"
    assert keys["output_dxf"] == "1"
    assert keys["buildingsclass"] == "6" and keys["waterclass"] == "9"
    assert 0 <= float(keys["cliffthin"]) <= 1


# --- DXF ---------------------------------------------------------------------


def _pullauta_dxf(path: Path, body: list[str]) -> Path:
    """Write a DXF the way pullauta does: CRLF, HEADER + ENTITIES, no TABLES."""
    head = ["0", "SECTION", "2", "HEADER", "9", "$EXTMIN", "10", "0", "20", "0", "0", "ENDSEC"]
    ents = ["0", "SECTION", "2", "ENTITIES", *body, "0", "ENDSEC", "0", "EOF"]
    path.write_bytes("\r\n".join(head + ents).encode() + b"\r\n")
    return path


def _polyline(layer: str, pts: list[tuple[float, float]], elev: float | None) -> list[str]:
    tags = ["0", "POLYLINE", "66", "1", "8", layer]
    if elev is not None:
        tags += ["38", str(elev)]
    for x, y in pts:
        tags += ["0", "VERTEX", "8", layer, "10", str(x), "20", str(y), "30", "0"]
    return [*tags, "0", "SEQEND"]


def _point(layer: str, x: float, y: float) -> list[str]:
    return ["0", "POINT", "8", layer, "10", str(x), "20", str(y), "50", "0"]


def _ticks(layer: str, x0: float, y0: float, n: int, step: float = 1.0) -> list[str]:
    """n cliff ticks across a wall running east from (x0, y0)."""
    body: list[str] = []
    for i in range(n):
        x = x0 + i * step
        body += _polyline(layer, [(x, y0), (x, y0 - 2.9)], None)
    return body


@pytest.fixture
def pullauta_run(tmp_path: Path) -> PullautaOutputs:
    temp = tmp_path / "run" / "temp"
    temp.mkdir(parents=True)
    _pullauta_dxf(
        temp / "out2.dxf",
        _polyline("contour_index", [(X0, Y0), (X0 + 50, Y0 + 5)], 12.5)
        + _polyline("depression", [(X0, Y0 + 20), (X0 + 10, Y0 + 20)], 0)
        # runs far outside the buffered bbox: must be clipped
        + _polyline("contour", [(X0, Y0 + 40), (X0 + 5000, Y0 + 40)], 15.0),
    )
    _pullauta_dxf(
        temp / "formlines.dxf", _polyline("formline", [(X0, Y0 + 60), (X0 + 9, Y0 + 61)], None)
    )
    _pullauta_dxf(temp / "c2g.dxf", _ticks("cliff2", X0, Y0 + 100, 5))
    _pullauta_dxf(
        temp / "c3g.dxf",
        _ticks("cliff3", X0, Y0 + 200, 100)
        + _ticks("cliff4", X0 + 100, Y0 + 200, 3)
        + _ticks("cliff3", X0, Y0 + 300, 1),  # lone tick: dropped
    )
    _pullauta_dxf(
        temp / "dotknolls.dxf",
        _point("dotknoll", X0 + 1, Y0 + 1) + _point("uglyudepression", X0 + 2, Y0 + 2),
    )
    return collect_outputs(tmp_path / "run")


def test_read_contours_pullauta_format(pullauta_run: PullautaOutputs) -> None:
    gdf = read_contours([("contours", pullauta_run.dxf["contours"])])
    assert list(gdf["layer"]) == ["contour_index", "depression", "contour"]
    assert list(gdf["kind"]) == ["index", "contour", "contour"]
    assert list(gdf["elevation"]) == [12.5, 0.0, 15.0]  # 0 m is a real height
    assert list(gdf["depression"]) == [False, True, False]
    assert gdf.crs.to_epsg() == 2193
    assert gdf.geometry.iloc[0].coords[0] == (X0, Y0)


def test_read_contours_from_ezdxf_file(tmp_path: Path) -> None:
    """A standard DXF (ezdxf-written, with TABLES/BLOCKS) also reads."""
    doc = new_dxf()
    msp = doc.modelspace()
    msp.add_polyline2d(
        [(X0, Y0), (X0 + 5, Y0)], dxfattribs={"layer": "contour", "elevation": (0, 0, 7.5)}
    )
    msp.add_polyline3d([(X0, Y0, 5.0), (X0 + 5, Y0, 5.0)], dxfattribs={"layer": "contour_intermed"})
    msp.add_line((X0, Y0), (X0 + 1, Y0 + 1), dxfattribs={"layer": "formline"})
    msp.add_circle((X0, Y0), 1.0)  # ignored
    path = tmp_path / "std.dxf"
    doc.saveas(path)
    gdf = read_contours([("contours", path)])
    assert list(gdf["kind"]) == ["contour", "intermediate", "formline"]
    assert gdf["elevation"].iloc[0] == 7.5 and gdf["elevation"].iloc[1] == 5.0
    assert math.isnan(gdf["elevation"].iloc[2])


def test_read_knolls(pullauta_run: PullautaOutputs) -> None:
    gdf = read_knolls(pullauta_run.dxf["dotknolls"])
    assert list(gdf["kind"]) == ["knoll", "depression"]
    assert list(gdf["ugly"]) == [False, True]
    assert gdf.geometry.iloc[0].x == X0 + 1 and gdf.geometry.iloc[0].y == Y0 + 1
    assert math.isnan(gdf["elevation"].iloc[0])
    assert read_knolls(None).empty


def test_cluster_cliffs_rebuilds_lines() -> None:
    ticks = gpd.GeoDataFrame(
        {"layer": ["cliff3"] * 100 + ["cliff4"] * 3 + ["cliff2"] * 2},
        geometry=[LineString([(i, 0), (i, -2.9)]) for i in range(100)]
        + [LineString([(100 + i, 0), (100 + i, -2.9)]) for i in range(3)]
        + [LineString([(0, 50), (0, 47)]), LineString([(1, 50), (1, 47)])],
        crs="EPSG:2193",
    )
    cliffs = cluster_cliffs(ticks)
    # One 102 m wall in pieces of at most 40 m; the 2-tick cliff2 group is noise.
    assert set(cliffs["layer"]) == {"cliff4"}
    assert cliffs["cluster"].nunique() == 1
    assert len(cliffs) == 3
    assert cliffs["length_m"].max() <= 40.0
    assert 95 < cliffs["length_m"].sum() <= 102.0
    assert all(abs(y + 1.45) < 1e-6 for g in cliffs.geometry for _, y in g.coords)
    assert cluster_cliffs(ticks.iloc[:0]).empty


def test_cluster_single_tick_group() -> None:
    ticks = gpd.GeoDataFrame(
        {"layer": ["cliff2"]}, geometry=[LineString([(0, 0), (0, -3)])], crs="EPSG:2193"
    )
    assert cluster_cliffs(ticks, min_ticks=1).empty  # a tick has no length along the wall
    assert dxf.cluster_labels(
        ticks.geometry.centroid.get_coordinates().to_numpy(), 2.0
    ).tolist() == [0]


def test_cluster_labels_match_comparing_every_pair() -> None:
    rng = np.random.default_rng(1)
    points = rng.uniform(0, 60, (700, 2))
    points[:200] = points[0] + rng.normal(0, 0.5, (200, 2))  # a dense patch
    near = np.hypot(*(points[:, None] - points[None]).transpose(2, 0, 1)) <= 2.0
    expected = np.arange(len(points))
    for _ in points:
        expected = np.where(near, expected, len(points)).min(axis=1)
    labels = dxf.cluster_labels(points, 2.0)
    assert labels.tolist() == np.unique(expected, return_inverse=True)[1].tolist()
    assert 3 < labels.max() < 400


def test_dense_cliffs_do_not_compare_every_pair() -> None:
    # Waikouaiti: 15 GB of pairs. These 200,000 ticks would make 40 billion.
    points = np.random.default_rng(1).uniform(0, 1.0, (200_000, 2))
    assert dxf.cluster_labels(points, 2.0).max() == 0


def test_read_terrain_writes_gpkg(pullauta_run: PullautaOutputs, tmp_path: Path) -> None:
    ws = Workspace("t", cache_root=tmp_path / "cache")
    path = read_terrain(pullauta_run, AREA, ws)
    assert path == ws.cache("terrain") / "terrain.gpkg"
    layers = dict(pyogrio.list_layers(path))
    assert layers == {
        "contour": "LineString",
        "cliff": "LineString",
        "knoll": "Point",
        "cliff_tick": "LineString",
    }
    minx, _, maxx, _ = AREA.buffered_bbox
    contours = gpd.read_file(path, layer="contour")
    assert len(contours) == 4 and set(contours["source"]) == {"contours", "formlines"}
    b = contours.total_bounds
    assert b[0] >= minx and b[2] <= maxx  # long contour clipped
    cliffs = gpd.read_file(path, layer="cliff")
    assert set(cliffs.columns) >= {"layer", "kind", "length_m", "ticks", "cluster"}
    assert set(cliffs["kind"]) == {"small", "large_steep"}
    assert len(gpd.read_file(path, layer="cliff_tick")) == 5 + 100 + 3 + 1
    assert len(gpd.read_file(path, layer="knoll")) == 2

    read_terrain(pullauta_run, AREA, ws)  # overwrites cleanly
    with pytest.raises(FileNotFoundError):
        read_terrain(PullautaOutputs(tmp_path), AREA, ws)


def test_vegetation_height_bands(tmp_path: Path) -> None:
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin

    from mapgen.terrain.landcover import BUILDING, OTHER
    from mapgen.terrain.rasters import BUILDING_GREY, HEIGHT_BANDS, vegetation_height

    def write(name: str, data: np.ndarray, nodata: float) -> Path:
        with rasterio.open(
            tmp_path / name, "w", driver="GTiff", width=data.shape[1], height=data.shape[0],
            count=1, dtype=data.dtype.name, crs="EPSG:2193", nodata=nodata,
            transform=from_origin(1407000, 4917000, 1, 1),
        ) as dst:  # fmt: skip
            dst.write(data, 1)
        return tmp_path / name

    heights = np.array([[0.1, 0.5, 2.0, 5.0, 20.0, 6.0, -9999.0]], dtype=np.float32)
    classes = np.full(heights.shape, OTHER, dtype=np.uint8)
    classes[0, 5] = BUILDING
    out = vegetation_height(
        write("ndsm.tif", heights, -9999.0), write("lc.tif", classes, 0), tmp_path / "t" / "h.tif"
    )
    with rasterio.open(out) as src:
        assert src.read(1).tolist() == [[1, 2, 3, 4, 5, 6, 0]]
        assert src.colormap(1)[2] == HEIGHT_BANDS[1][1]
        assert src.colormap(1)[6] == BUILDING_GREY
        assert src.crs.to_epsg() == 2193

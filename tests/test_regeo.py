from __future__ import annotations

import base64
import json
import math
import struct
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import rasterio
from lxml import etree
from rasterio.transform import from_origin
from shapely.geometry import LineString, Point, box
from test_calibrate import FIXTURE, Pt, _ocd
from typer.testing import CliRunner

from mapgen.area import Area
from mapgen.calibrate import read_map
from mapgen.calibrate.ocd_reader import parameter_strings, read_georef
from mapgen.cli import app
from mapgen.features.model import MapFeature
from mapgen.omap.georef import georef_for_area
from mapgen.omap.symbols import NSMAP, load_symbol_set
from mapgen.omap.writer import write_omap
from mapgen.regeo.contours import check_contours
from mapgen.regeo.drawing import Sheet, open_drawing
from mapgen.regeo.layout import is_layout, turn_at
from mapgen.regeo.match import Lines, held_out_error, matched, sample_lines, targets
from mapgen.regeo.report import Report, Section, to_html, to_markdown
from mapgen.regeo.result import GEOREF_ONLY
from mapgen.regeo.run import Options, georeference
from mapgen.regeo.warp import XY, ShiftGrid, Warp, similarity
from mapgen.web import georef as web_georef
from mapgen.web.picker import PickerHandler, make_server

E0, N0 = 1399000.0, 5124000.0  # NZTM, Tekapo
MID = np.array([E0 + 750, N0 + 750])
AREA = Area(
    name="t", bbox=(E0, N0, E0 + 1500, N0 + 1500), map="forest", scale=10000,
    contour_interval_m=5, declination_deg=24.75,
)  # fmt: skip


def _ground() -> list[tuple[str, XY]]:
    """Winding tracks and some buildings over 1.5 km, the same on both maps."""
    rng = np.random.default_rng(4)
    out = []
    for i in range(9):
        t = np.linspace(0, 1500, 60)
        wave = 60 * np.sin(t / (90 + 17 * i) + i) + 25 * np.sin(t / 41 + 2 * i)
        across = 90 + 165 * i + wave
        xy = np.column_stack([t, across] if i % 2 else [across, t])
        out.append(("506", xy + np.array([E0, N0])))
    for x, y in rng.uniform(100, 1400, (25, 2)):
        ring = np.array([[0, 0], [14, 0], [14, 9], [0, 9], [0, 0]]) + np.array([E0 + x, N0 + y])
        out.append(("521", ring))
    return out


def _reference(path: Path) -> Path:
    feats = [
        MapFeature(code, LineString(xy) if code == "506" else box(*xy.min(axis=0), *xy.max(axis=0)))
        for code, xy in _ground()
    ]
    write_omap(path, feats, load_symbol_set(FIXTURE), georef_for_area(AREA))
    return path


def _wrong(
    xy: XY, turn: float = 1.1, scale: float = 0.996, shift: tuple[float, float] = (6, -9)
) -> XY:
    """Where the old map puts a true position."""
    t = math.radians(-turn)
    m = scale * np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
    out: XY = (xy - MID) @ m.T + MID + shift
    return out


OLD_SHEET = Sheet(0.15, 22.9, E0 + 700, N0 + 700)  # 1:15000
PARAMS = f"\tm15000\tx{E0 + 700}\ty{N0 + 700}\ta22.9\ti19000"


def _paper(xy: XY) -> list[Pt]:
    return [(int(x), int(y), 0, 0) for x, y in np.rint(OLD_SHEET.to_paper(xy))]


def _old_ocd(params: str = PARAMS, version: int = 12) -> bytes:
    objects = [(506000 if c == "506" else 521000, 2 if c == "506" else 3, _paper(_wrong(xy)))
               for c, xy in _ground()]  # fmt: skip
    objects.append((417000, 1, _paper(_wrong(MID[None]))))
    objects.append((601002, 2, [(0, -4000, 0, 0), (0, 4000, 0, 0)]))  # a north line
    return _ocd(objects, version=version, params=params)


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    old = tmp_path / "old.ocd"
    old.write_bytes(_old_ocd())
    return old, _reference(tmp_path / "t.omap")


def _off(path: Path) -> float:
    """Largest distance of the corrected track points from the truth."""
    tracks = [o.geometry for o in read_map(path).objects if o.code == "506"]
    truth = [xy for code, xy in _ground() if code == "506"]
    assert len(tracks) == len(truth)
    gaps = [
        np.hypot(*(np.array(g.coords) - xy).T).max() for g, xy in zip(tracks, truth, strict=True)
    ]
    return float(max(gaps))


# --- warp ---------------------------------------------------------------------------------------


def test_similarity_and_sheet_round_trip() -> None:
    src = np.array([[0.0, 0], [100, 0], [40, 80]])
    t = math.radians(10)
    m = 1.02 * np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
    got, b = similarity(src, src @ m.T + (5, 6))
    assert np.allclose(got, m) and np.allclose(b, (5, 6))
    warp = Warp((0.0, 0.0), got, b)
    assert warp.rotation_deg == pytest.approx(10) and warp.scale == pytest.approx(1.02)
    assert similarity(src[:1], src[:1] + 3)[1].tolist() == [3, 3]  # one point: a shift
    rigid, _ = similarity(src, src @ m.T, scale=False)
    assert np.linalg.det(rigid) == pytest.approx(1)
    assert np.allclose(OLD_SHEET.to_ground(OLD_SHEET.to_paper(src + MID)), src + MID)


def test_local_shifts_hold_outside_the_grid_and_folds_are_seen() -> None:
    shifts = np.zeros((2, 2, 2))
    shifts[:, 1, 0] = 10.0  # east edge moves 10 m east
    warp = Warp((0.0, 0.0), np.eye(2), np.zeros(2), ShiftGrid(0, 0, 100, shifts))
    assert warp(np.array([[50.0, 50], [5000, 50], [-900, 0]]))[:, 0].tolist() == [55, 5010, -900]
    assert warp.max_local_shift == 10 and not warp.folds()
    shifts = shifts * -12
    assert Warp((0.0, 0.0), np.eye(2), np.zeros(2), ShiftGrid(0, 0, 100, shifts)).folds()


def test_layout_codes_and_turn() -> None:
    assert is_layout(601) and is_layout(801) and not is_layout(709) and not is_layout(506)
    t = math.radians(7)
    m = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
    assert turn_at(lambda p: p @ m.T, np.array([50.0, 9.0])) == pytest.approx(t)


# --- fitting ------------------------------------------------------------------------------------


def test_reshape_puts_the_old_map_right(files: tuple[Path, Path], tmp_path: Path) -> None:
    old, ref = files
    before = old.read_bytes()
    r = georeference(old, AREA, reference=ref, out_dir=tmp_path / "out")
    assert old.read_bytes() == before
    assert r.warp.rotation_deg == pytest.approx(1.1, abs=0.02)
    assert r.warp.scale == pytest.approx(1 / 0.996, abs=3e-4)
    assert r.model == "similarity"  # nothing gained by a freer fit
    assert _off(r.path) < 0.5
    assert r.before["tracks"].median_m > 5 and r.after["tracks"].median_m < 0.5
    # Magnetic north up at today's declination; the north line keeps its place on the paper.
    assert read_georef(r.path.read_bytes()).angle_deg == pytest.approx(23.0, abs=0.1)
    assert (r.counts.moved, r.counts.layout) == (len(_ground()) + 1, 1)
    text = r.report.read_text(encoding="utf-8")
    assert "| tracks |" in text and "1.10° anticlockwise" in text
    page = r.html.read_text(encoding="utf-8")
    assert "1.10° anticlockwise" in page and '<th scope="row">tracks</th>' in page
    assert page.count("<path d=") == 3 and "http" not in page  # nothing loaded from elsewhere


@pytest.mark.parametrize("version", [11, 2018])
def test_other_ocad_versions(files: tuple[Path, Path], tmp_path: Path, version: int) -> None:
    files[0].write_bytes(_old_ocd(version=version))
    opts = Options(model="similarity")
    r = georeference(files[0], AREA, opts, reference=files[1], out_dir=tmp_path / "out")
    assert _off(r.path) < 0.5


def test_georeferencing_only_keeps_the_drawing(files: tuple[Path, Path], tmp_path: Path) -> None:
    old, ref = files
    opts = Options(reshape=False)
    r = georeference(old, AREA, opts, reference=ref, out_dir=tmp_path / "out")
    assert r.model == GEOREF_ONLY and "drawing is unchanged" in r.report.read_text(encoding="utf-8")
    a, b = open_drawing(old), open_drawing(r.path)
    assert b.sheet.angle_deg == pytest.approx(22.9 - 1.1, abs=0.03)
    for x, y in zip(a.data.objects, b.data.objects, strict=True):
        assert x.geometry.length == pytest.approx(y.geometry.length, abs=1e-3)
    assert 1 < _off(r.path) < 6  # the wrong scale stays


def test_map_without_coordinates_is_found(files: tuple[Path, Path], tmp_path: Path) -> None:
    old, ref = files
    old.write_bytes(_old_ocd("\tm15000\tx0\ty0\ta0\ti0"))  # no grid, not turned
    r = georeference(old, AREA, reference=ref, out_dir=tmp_path / "out")
    assert _off(r.path) < 0.5 and any("NZTM" in n for n in r.notes)


def test_marked_points(files: tuple[Path, Path], tmp_path: Path) -> None:
    old, ref = files
    truth = np.array([[E0, N0], [E0 + 1500, N0 + 200], [E0 + 300, N0 + 1400]])
    pairs = tuple(
        ((float(a[0]), float(a[1])), (float(b[0]), float(b[1])))
        for a, b in zip(_wrong(truth), truth, strict=True)
    )
    out = tmp_path / "out"
    r = georeference(old, AREA, Options(points=pairs, points_only=True), reference=ref, out_dir=out)
    assert r.model == "points" and _off(r.path) < 0.5
    with pytest.raises(ValueError, match="two matching points"):
        opts = Options(points=pairs[:1], points_only=True)
        georeference(old, AREA, opts, reference=ref, out_dir=out)
    bad = ((pairs[0][0], pairs[1][1]), (pairs[1][0], pairs[1][1]))
    with pytest.raises(ValueError, match="don't fit together"):
        opts = Options(points=bad, points_only=True)
        georeference(old, AREA, opts, reference=ref, out_dir=out)


def test_bad_input(files: tuple[Path, Path], tmp_path: Path) -> None:
    old, ref = files
    with pytest.raises(ValueError, match="mapgen build t"):
        georeference(old, AREA, reference=tmp_path / "none.omap")
    with pytest.raises(ValueError, match="model must be"):
        georeference(old, AREA, Options(model="magic"), reference=ref)
    old.write_bytes(_ocd([(417000, 1, [(0, 0, 0, 0)])], params=PARAMS))
    with pytest.raises(ValueError, match=r"by hand|share no"):
        georeference(old, AREA, reference=ref, out_dir=tmp_path / "out")
    with pytest.raises(ValueError, match=r"\.ocd"):
        open_drawing(tmp_path / "x.pdf")


def test_local_fit_follows_a_bent_map() -> None:
    def lines(bend: float) -> dict[str, Lines]:
        pts, ways = [], []
        for code, xy in _ground():
            if code == "506":
                fine = np.array(LineString(xy).segmentize(5).coords)
                fine[:, 0] += bend * np.sin((fine[:, 1] - N0) / 500)
                d = np.diff(fine, axis=0)
                pts.append((fine[1:] + fine[:-1]) / 2)
                ways.append(d / np.hypot(*d.T)[:, None])
        return {"tracks": Lines(np.vstack(pts), np.vstack(ways))}

    old, ref = lines(7.0), targets(lines(0.0))
    start = Warp.identity((float(MID[0]), float(MID[1])))
    linear, local = (held_out_error(old, ref, start, m) for m in ("similarity", "local"))
    assert local < 0.6 * linear


# --- files --------------------------------------------------------------------------------------


def test_ocad_edit_keeps_curves_angles_and_backgrounds(tmp_path: Path) -> None:
    from mapgen.regeo.ocd_edit import edit_ocd

    curve: list[Pt] = [(0, 0, 0, 0), (100, 50, 1, 0), (200, 50, 2, 0), (300, 0, 0, 2)]
    data = bytearray(_ocd([(506000, 2, curve), (526000, 1, [(100, 0, 0, 0)])], params=PARAMS))
    strings = struct.unpack_from("<I", data, 32)[0]
    text = b"photo.jpg\tx10\ty0\ta21\tb21\tu0.02\tv0.02\0"
    struct.pack_into("<iiii", data, strings + 4 + 16, len(data), len(text), 8, 0)
    data += text
    index = struct.unpack_from("<I", data, 12)[0]
    point = struct.unpack_from("<i", data, index + 4 + 40 + 16)[0]
    struct.pack_into("<h", data, point + 6, 450)  # turned 45 degrees
    quarter = np.array([[0.0, -1.0], [1.0, 0.0]])
    out, counts = edit_ocd(
        bytes(data),
        lambda p: p @ quarter.T + (7, 0),
        (quarter, np.array([7.0, 0.0])),
        1.5,
        2.5,
        23.0,
    )
    raw = np.frombuffer(
        out, "<i4", 8, struct.unpack_from("<i", out, index + 4 + 16)[0] + 56
    ).reshape(4, 2)
    assert (raw >> 8).tolist() == [[7, 0], [-43, 100], [-43, 200], [7, 300]]
    assert (raw & 255).tolist() == [[0, 0], [1, 0], [2, 0], [0, 2]]
    assert struct.unpack_from("<h", out, point + 6)[0] == 1350
    photo = parameter_strings(out, 8)[0]
    assert photo["_first"] == "photo.jpg" and float(photo["a"]) == 111
    assert (float(photo["x"]), float(photo["y"])) == pytest.approx((0.07, 10))
    assert counts.backgrounds == 1 and counts.moved == 2
    g = read_georef(out)
    assert (g.scale, g.easting, g.northing, g.angle_deg, g.grid_id) == (15000, 1.5, 2.5, 23, 19000)
    with pytest.raises(ValueError, match="OCAD 10"):
        edit_ocd(b"nope", lambda p: p, None, 0, 0, 0)


def test_mapper_file(files: tuple[Path, Path], tmp_path: Path) -> None:
    """An old .omap, with a map reference point off the origin."""
    good = georef_for_area(AREA)
    feats = [MapFeature(c, LineString(_wrong(xy))) for c, xy in _ground() if c == "506"]
    feats.append(MapFeature("417", Point(*MID)))
    old = tmp_path / "old.omap"
    write_omap(old, feats, load_symbol_set(FIXTURE), good)
    root = etree.parse(str(old)).getroot()
    g = root.find("o:georeferencing", NSMAP)
    assert g is not None
    ref = etree.SubElement(g, f"{{{NSMAP['o']}}}ref_point")
    ref.set("x", "1000")
    ref.set("y", "-2000")
    e, n = good.to_ground(1000, -2000)
    crs_ref = g.find("o:projected_crs/o:ref_point", NSMAP)
    assert crs_ref is not None
    crs_ref.set("x", f"{e:.3f}")
    crs_ref.set("y", f"{n:.3f}")
    old.write_bytes(etree.tostring(root))
    r = georeference(old, AREA, reference=files[1], out_dir=tmp_path / "out")
    assert _off(r.path) < 0.5
    assert r.counts.moved == len(feats)
    # A "Local" map names no grid.
    proj = g.find("o:projected_crs", NSMAP)
    assert proj is not None
    proj.set("id", "Local")
    for child in list(proj):
        if not child.tag.endswith("ref_point"):
            proj.remove(child)
    old.write_bytes(etree.tostring(root))
    assert "NZTM" in open_drawing(old).note


def test_contours_are_checked_against_heights(tmp_path: Path) -> None:
    dem = tmp_path / "dem.tif"
    z = np.tile(np.arange(400, dtype="float32") / 10, (400, 1))  # rises 1 m in 10 m eastward
    with rasterio.open(
        dem, "w", driver="GTiff", width=400, height=400, count=1, dtype="float32",
        crs="EPSG:2193", transform=from_origin(0, 400, 1, 1),
    ) as ds:  # fmt: skip
        ds.write(z, 1)
    t = math.radians(5)  # drawn 5 degrees out: should run north
    line = [(200 + s * math.sin(t), 200 + s * math.cos(t)) for s in (-150, 150)]
    path = tmp_path / "c.ocd"
    pts = [(round(x * 10), round(y * 10), 0, 0) for x, y in line]
    path.write_bytes(_ocd([(101000, 2, pts)], params="\tm1000\tx0\ty0\ta0\ti19000"))
    data = read_map(path)
    # 1:1000: 1/100 mm is 1 cm, so the line above is in metres / 10.
    scale = Warp((0.0, 0.0), np.eye(2) * 10, np.zeros(2))
    assert check_contours(data, dem, scale, scale) is None  # too short as drawn
    path.write_bytes(_ocd([(101000, 2, pts)], params="\tm10000\tx0\ty0\ta0\ti19000"))
    data = read_map(path)
    turn = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
    fixed = Warp((200.0, 200.0), turn, np.zeros(2))
    got = check_contours(data, dem, Warp.identity((0.0, 0.0)), fixed)
    assert got is not None and got.before_m > 0.5 and got.after_m < 0.02
    assert check_contours(data, tmp_path / "none.tif", fixed, fixed) is None


# --- command and web page -----------------------------------------------------------------------


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "areas").mkdir()
    (tmp_path / "areas" / "t.yaml").write_text(
        f"name: t\nmap: forest\nscale: 10000\ncontour_interval_m: 5\n"
        f"bbox: [{E0}, {N0}, {E0 + 1500}, {N0 + 1500}]\ndeclination_deg: 24.75\n",
        encoding="utf-8",
    )
    _reference(tmp_path / "output" / "t" / "t.omap")
    (tmp_path / "old.ocd").write_bytes(_old_ocd())
    return tmp_path


def test_command(project: Path) -> None:
    run = CliRunner().invoke(app, ["georef", "old.ocd", "--area", "t", "--model", "similarity"])
    assert run.exit_code == 0, run.output
    assert "anticlockwise" in run.output
    assert _off(project / "output" / "t" / "georef" / "old_georef.ocd") < 0.5
    bad = CliRunner().invoke(app, ["georef", "old.ocd", "--area", "t", "--model", "x"])
    assert bad.exit_code == 1


@pytest.fixture
def server(project: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setattr(PickerHandler, "areas_dir", project / "areas")
    srv = make_server(0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def _call(url: str, body: dict[str, Any] | None = None) -> tuple[int, bytes]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def test_web_tab(server: str, project: Path) -> None:
    assert b"Fix an old map" in _call(server + "/")[1]
    for path in ("/georef", "/style.css", "/common.js"):
        assert _call(server + path)[0] == 200
    assert json.loads(_call(server + "/api/georef/areas")[1]) == {"areas": ["t"]}
    old = {"area": "t", "filename": "my old map.ocd",
           "data": base64.b64encode((project / "old.ocd").read_bytes()).decode()}  # fmt: skip
    code, raw = _call(server + "/api/georef/preview", old)
    shown = json.loads(raw)
    assert code == 200 and len(shown["before"]) == len(_ground()) and not shown["notes"]
    lat, lon = shown["before"][0][0]
    assert -45 < lat < -43 and 170 < lon < 171
    code, raw = _call(server + "/api/georef/fit", {**old, "model": "similarity"})
    got = json.loads(raw)
    assert code == 200 and got["file"] == "my old map_georef.ocd" and not got["weak"]
    query = urllib.parse.urlencode({"folder": got["folder"], "name": got["file"]})
    code, raw = _call(f"{server}/api/georef/file?{query}")
    assert code == 200 and raw == (project / got["path"]).read_bytes()
    query = urllib.parse.urlencode({"folder": "t", "name": got["report"]})
    code, raw = _call(f"{server}/api/georef/file?{query}")
    assert code == 200 and b"<h1>Georeferencing: my old map.ocd</h1>" in raw


def test_web_tab_far_map_with_marked_points(server: str, project: Path) -> None:
    """Points marked on a map shown out of place are taken back to where it really is."""
    data = base64.b64encode(_old_ocd("\tm15000\tx0\ty0\ta22.9\ti19000")).decode()
    old = {"area": "t", "filename": "far.ocd", "data": data}
    shown = json.loads(_call(server + "/api/georef/preview", old)[1])
    assert "far from the new one" in shown["notes"][0]
    ref = shown["reference"]
    pairs = [[shown["before"][i][0], ref[i][0]] for i in (0, 3, 6)]
    body = {**old, "points": pairs, "points_only": True}
    code, raw = _call(server + "/api/georef/fit", body)
    assert code == 200, raw
    assert _off(project / "output" / "t" / "georef" / "far_georef.ocd") < 2


def test_preview_waits_for_a_running_fit_before_saving(project: Path) -> None:
    """A preview must not overwrite the upload a running fit is reading: it saves
    the file only once the fit has finished (the fit holds _busy)."""
    first = {"area": "t", "filename": "old.ocd", "data": base64.b64encode(_old_ocd()).decode()}
    web_georef.preview(first)
    upload = web_georef._upload_folder(first, "t", Path("output")) / "old.ocd"
    before = upload.read_bytes()
    other = _old_ocd("\tm15000\tx0\ty0\ta22.9\ti19000")
    assert other != before
    second = {**first, "data": base64.b64encode(other).decode()}
    with web_georef._busy:  # a fit is running
        worker = threading.Thread(target=web_georef.preview, args=(second,))
        worker.start()
        worker.join(0.5)
        assert worker.is_alive() and upload.read_bytes() == before
    worker.join(30)
    assert upload.read_bytes() == other


def test_web_tab_refuses_bad_requests(server: str) -> None:
    good = {"area": "t", "filename": "a.ocd", "data": "AAAA"}
    for change in ({"area": "../x"}, {"filename": "a.exe"}, {"data": "%%"}, {"data": ""}, {}):
        code, raw = _call(server + "/api/georef/preview", {**good, **change})
        assert code == 400 and json.loads(raw)["error"]
    for name in ("../../areas/t.yaml", "none.ocd"):
        query = urllib.parse.urlencode({"folder": "t", "name": name})
        assert _call(f"{server}/api/georef/file?{query}")[0] == 404


def test_report_page_escapes_names() -> None:
    doc = Report(
        "<b>.ocd", "a & b", ["x < y"], [Section("S", rows=[("<i>", "1")], header=("", "n"))]
    )
    page = to_html(doc)
    assert "&lt;b&gt;.ocd" in page and "a &amp; b" in page and "<i>" not in page
    assert "| <i> | 1 |" in to_markdown(doc)


def test_matched_counts_only_shared_lines(files: tuple[Path, Path]) -> None:
    ref = sample_lines(read_map(files[1]), 2.0)
    good, share = matched(ref, targets(ref), Warp.identity((0.0, 0.0)))
    assert share == 1 and good == sum(len(v.xy) for v in ref.values())
    assert matched({}, targets(ref), Warp.identity((0.0, 0.0))) == (0, 0.0)

from __future__ import annotations

import json
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import requests
import yaml
from shapely.geometry import Polygon

from mapgen.area import area_from_dict
from mapgen.fetch.declination import parse_declination
from mapgen.omap.georef import georef_for_area
from mapgen.omap.surround import frame_polygon
from mapgen.web import picker
from mapgen.web.picker import BuildJob, PickerHandler, area_yaml, fit_for, frame_for, make_server

CAMPUS = {"lat": -45.8665, "lon": 170.5135, "scale": 4000, "paper": "A3", "declination": 26.41}


def test_frame_matches_build_frame() -> None:
    f = frame_for(CAMPUS)
    assert f["frame_mm"] == [400.0, 261.0] and f["ground_m"] == [1600, 1044]
    area = area_from_dict({"name": "x", "bbox": f["bbox"], "declination_deg": 26.41})
    built = frame_polygon(area, georef_for_area(area))
    picked = Polygon([picker._TO_NZTM.transform(lon, lat) for lat, lon in f["ring"]])
    assert built.symmetric_difference(picked).area < 0.002 * picked.area


def test_frame_custom_size_and_bad_paper() -> None:
    f = frame_for({**CAMPUS, "landscape": False, "width_mm": 100, "height_mm": 999})
    assert f["frame_mm"] == [100.0, 384.0]  # height capped: 420 - 2x10 margin - 2x8 text
    with pytest.raises(ValueError, match="paper"):
        frame_for({**CAMPUS, "paper": "B5"})


def test_area_yaml_round_trip() -> None:
    text = area_yaml(
        {
            "name": "queenstown-cbd",
            "title": "Queenstown",
            "bbox": [1, 2, 300, 400],
            "declination": 25.123,
            "lidar_dataset": "NZ21_Otago",
            "council": "dcc",
            "private_land": False,
        }
    )
    data = yaml.safe_load(text)
    area = area_from_dict(data)
    assert area.declination_deg == 25.12 and area.lidar.dataset == "NZ21_Otago"
    assert area.council == "dcc" and area.private_land is False
    assert yaml.safe_load(area_yaml({"name": "ab", "bbox": [0, 0, 1, 1], "declination": 1}))[
        "lidar"
    ] == {"source": "none"}
    with pytest.raises(ValueError, match="name"):
        area_yaml({"name": "Bad Name", "bbox": [0, 0, 1, 1], "declination": 0})
    with pytest.raises(ValueError):
        area_yaml({"name": "ok-name", "bbox": [5, 0, 1, 1], "declination": 0})


def test_parse_declination() -> None:
    data = {"geomagnetic-field-model-result": {"field-value": {"declination": {"value": 25.4}}}}
    assert parse_declination(data) == 25.4
    assert parse_declination({"x": [{"declination": 3}]}) == 3.0
    with pytest.raises(ValueError):
        parse_declination({"x": 1})


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    areas = tmp_path / "areas"
    areas.mkdir()
    (areas / "a.yaml").write_text(
        "name: a\nbbox: [1406486, 4917206, 1407809, 4918360]\n", encoding="utf-8"
    )
    (areas / "broken.yaml").write_text("name: b\nbbox: [5, 0, 1, 1]\n", encoding="utf-8")
    monkeypatch.setattr(PickerHandler, "areas_dir", areas)
    monkeypatch.setattr(picker, "declination", lambda lat, lon: 26.4)
    monkeypatch.setattr(picker, "lidar_options", lambda bbox, http: [{"dataset": "NZ21_Dunedin"}])
    srv = make_server(0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def _call(url: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as resp:
            raw = resp.read()
            ctype = resp.headers["Content-Type"]
            return resp.status, json.loads(raw) if "json" in ctype else raw.decode()
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def test_server_endpoints(server: str, tmp_path: Path) -> None:
    code, page = _call(server + "/")
    assert code == 200 and "leaflet" in page
    code, data = _call(server + "/api/areas")
    assert [a["name"] for a in data["areas"]] == ["a"] and "dcc" in data["councils"]
    assert _call(server + "/api/declination", {"lat": -45, "lon": 170})[1] == {"declination": 26.4}
    code, fitted = _call(server + "/api/fit", DRAWN)
    assert code == 200 and len(fitted["ring"]) == 4 and "Draw rectangle" in page
    code, frame = _call(server + "/api/frame", CAMPUS)
    assert code == 200 and len(frame["ring"]) == 4
    assert _call(server + "/api/lidar", {"bbox": frame["bbox"]})[1]["datasets"][0]["dataset"]
    body = {"name": "new-area", "bbox": frame["bbox"], "declination": 26.41}
    code, _ = _call(server + "/api/save", body)
    assert code == 200 and (tmp_path / "areas" / "new-area.yaml").exists()
    code, err = _call(server + "/api/save", body)
    assert code == 400 and "overwrite" in err["error"]
    assert _call(server + "/api/save", {**body, "overwrite": True})[0] == 200
    assert _call(server + "/api/frame", {"lat": 1})[0] == 400
    assert _call(server + "/nope")[0] == 404 and _call(server + "/api/nope", {})[0] == 404
    assert _call(server + "/api/build")[1] == {"state": "idle"}


def test_page_is_never_cached_and_missing_key_is_named(
    server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with urllib.request.urlopen(server + "/") as resp:
        assert resp.headers["Cache-Control"] == "no-store"
    monkeypatch.setattr(picker, "get_key", lambda var: "")
    with pytest.raises(urllib.error.HTTPError) as info:
        urllib.request.urlopen(server + "/tiles/aerial/6/62/40")
    assert info.value.code == 404 and info.value.headers["X-Mapgen-No-Key"] == "1"
    assert "mapgen keys set basemaps" in info.value.read().decode()


@pytest.mark.parametrize("bottom", ["╰────╯", "└────┘", "+----+", "\x1b[31m╰────╯\x1b[0m"])
def test_error_text_is_the_last_error(bottom: str) -> None:
    log = [
        "INFO x",
        "╭─ Traceback ─╮",
        "│ code │",
        bottom,
        "\x1b[1;31mRuntimeError: \x1b[0mservers down; ",
        "try again",
    ]
    assert picker._error_text(log) == "RuntimeError: servers down; try again"
    assert picker._error_text(["killed"]) == ""


def test_build_job(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    job = BuildJob()
    with pytest.raises(ValueError, match="name"):
        job.start("../../etc", lidar=False)
    with pytest.raises(ValueError, match="name"):
        job.start("--help", lidar=False)
    with pytest.raises(ValueError, match="save it first"):
        job.start("nowhere", lidar=False)
    (tmp_path / "areas").mkdir()
    (tmp_path / "areas" / "nowhere.yaml").write_text(
        "name: nowhere\n", encoding="utf-8"
    )  # invalid area
    # Python must not import a library from the maps folder.
    (tmp_path / "yaml.py").write_text("raise SystemExit('planted')\n", encoding="utf-8")
    job.start("nowhere", lidar=False)  # a build of a bad area fails quickly
    assert job.proc is not None
    job.proc.wait(timeout=120)
    status = job.status()
    assert status["state"] == "failed" and status["area"] == "nowhere"
    assert "bbox" in status["error"]


SAVE: dict[str, Any] = {"name": "ab", "bbox": [0, 0, 1, 1], "declination": 1}
DRAWN: dict[str, Any] = {
    "corners": [[-45.870, 170.505], [-45.863, 170.520]],
    "declination": 26.41,
}


def _nztm(points: list[list[float]]) -> Polygon:
    return Polygon([picker._TO_NZTM.transform(lon, lat) for lat, lon in points])


@pytest.mark.parametrize(
    ("map_type", "scale"), [("sprint", 3000), ("sprint", 4000), ("forest", 15000)]
)
def test_drawn_rectangle_is_the_mapped_rectangle(map_type: str, scale: int) -> None:
    # A 3 x 2 km rectangle turned to magnetic north: far bigger than A3 at 1:4000.
    req = {"lat": -45.8665, "lon": 170.5135, "declination": 26.41}
    e, n = picker._TO_NZTM.transform(req["lon"], req["lat"])
    probe = area_from_dict({"name": "p", "bbox": [e - 1, n - 1, e + 1, n + 1], "scale": 4000})
    g = georef_for_area(probe, declination_deg=26.41)
    um = [[-375_000, 250_000], [-375_000, -250_000], [375_000, -250_000], [375_000, 250_000]]
    drawn = picker._lonlat([(float(x), float(y)) for x, y in g.to_ground_array(um)])

    body = {"map": map_type, "scale": scale, "declination": 26.41}
    for a, b in ((0, 2), (2, 0), (1, 3)):  # any two opposite corners, in any order
        f = fit_for({**body, "corners": [drawn[a], drawn[b]]})
        assert f["frame_m"] == [3000, 2000]
        text = area_yaml({**body, "name": "big", "bbox": f["bbox"], "frame_m": f["frame_m"]})
        assert "paper" not in yaml.safe_load(text)
        area = area_from_dict(yaml.safe_load(text))
        built = frame_polygon(area, georef_for_area(area))
        assert built.symmetric_difference(_nztm(drawn)).area < 0.001 * built.area
        assert built.hausdorff_distance(_nztm(drawn)) < 1.5  # metres
        assert built.hausdorff_distance(_nztm(f["ring"])) < 0.1


def test_fit_bad_input() -> None:
    with pytest.raises(ValueError, match="rectangle"):
        fit_for({**DRAWN, "corners": [DRAWN["corners"][0]] * 2})
    with pytest.raises(ValueError, match="corners"):
        fit_for({**DRAWN, "corners": DRAWN["corners"][:1]})


def test_existing_areas_show_what_is_mapped(tmp_path: Path) -> None:
    f = fit_for(DRAWN)
    text = area_yaml({**SAVE, "bbox": f["bbox"], "frame_m": f["frame_m"], "declination": 26.41})
    (tmp_path / "ab.yaml").write_text(text, encoding="utf-8")
    ring = picker.existing_areas(tmp_path)[0]["ring"]
    assert _nztm(ring).hausdorff_distance(_nztm(f["ring"])) < 0.1


def test_server_rejects_cross_site_requests(server: str) -> None:
    """Other web pages must not drive the API (CSRF / DNS rebinding)."""
    body = json.dumps({"name": "evil", "bbox": [0, 0, 1, 1], "declination": 0}).encode()

    def post(headers: dict[str, str]) -> int:
        req = urllib.request.Request(server + "/api/save", data=body, headers=headers)
        try:
            with urllib.request.urlopen(req) as resp:
                return int(resp.status)
        except urllib.error.HTTPError as err:
            return err.code

    assert post({"Content-Type": "application/json", "Origin": "https://evil.example"}) == 403
    assert post({"Content-Type": "text/plain"}) == 400  # a plain cross-site form
    port = server.rsplit(":", 1)[1]
    assert post({"Content-Type": "application/json", "Host": f"evil.example:{port}"}) == 403


def test_yaml_text_cannot_inject_keys() -> None:
    text = area_yaml({**SAVE, "title": "x\ncouncil: evil", "frame_note": "a\nprivate_land: false"})
    data = yaml.safe_load(text)
    assert "evil" not in str(data.get("council")) and data["private_land"] is True
    with pytest.raises(ValueError, match="name"):
        area_yaml({**SAVE, "name": "abc\n"})


def test_tile_error_hides_key(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "k" * 24
    monkeypatch.setenv("LINZ_BASEMAPS_KEY", secret)

    class Boom:
        def get(self, url: str, params: dict[str, str], timeout: int) -> None:
            raise requests.ConnectionError(f"failed: {url}?api={params['api']}")

    sent: list[tuple[int, bytes]] = []
    handler = PickerHandler.__new__(PickerHandler)
    handler.http = Boom()  # type: ignore[assignment]
    monkeypatch.setattr(handler, "_send", lambda code, body, *args: sent.append((code, body)))
    handler._tile("15", "1", "2")
    assert sent[0][0] == 502 and secret.encode() not in sent[0][1]
    assert secret not in caplog.text


def test_map_type_sets_scales_contours_and_saved_map() -> None:
    data = yaml.safe_load(area_yaml({**SAVE, "map": "forest"}))
    assert (data["map"], data["scale"], data["contour_interval_m"]) == ("forest", 15000, 5.0)
    data = yaml.safe_load(
        area_yaml({**SAVE, "map": "forest", "scale": 10000, "contour_interval_m": 2.5})
    )
    assert (data["scale"], data["contour_interval_m"]) == (10000, 2.5)
    data = yaml.safe_load(area_yaml(SAVE))
    assert (data["map"], data["scale"], data["contour_interval_m"]) == ("sprint", 4000, 2.5)
    with pytest.raises(ValueError, match="use map: forest"):
        area_yaml({**SAVE, "scale": 10000})
    with pytest.raises(ValueError, match="map must be one of"):
        area_yaml({**SAVE, "map": "trail"})
    with pytest.raises(ValueError, match="use map: sprint"):
        frame_for({**CAMPUS, "map": "forest"})  # CAMPUS is 1:4000
    f = frame_for({**CAMPUS, "map": "forest", "scale": 10000, "paper": "A4"})
    assert f["ground_m"][0] > 2000  # 1:10000 on A4


@pytest.mark.parametrize("decl", [None, "", "  ", "nan", float("inf"), 400])
def test_declination_is_required(decl: Any) -> None:
    def without(req: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in req.items() if k != "declination"}
        return out if decl is None else {**out, "declination": decl}

    with pytest.raises(ValueError, match="declination"):
        area_yaml(without(SAVE))
    with pytest.raises(ValueError, match="declination"):
        fit_for(without(DRAWN))
    with pytest.raises(ValueError, match="declination"):
        frame_for(without(CAMPUS))


def test_paper_and_lidar_dataset_validated() -> None:
    with pytest.raises(ValueError, match="paper must be one of"):
        area_yaml({**SAVE, "paper": "A5"})
    assert yaml.safe_load(area_yaml({**SAVE, "paper": "a4"}))["paper"] == "A4"
    with pytest.raises(ValueError, match="not an OpenTopography dataset"):
        area_yaml({**SAVE, "lidar_dataset": "checking OpenTopography…"})
    assert yaml.safe_load(area_yaml({**SAVE, "lidar_dataset": ""}))["lidar"] == {"source": "none"}


def test_page_escapes_remote_text_and_waits_for_lidar() -> None:
    page = picker.PAGE.read_text(encoding="utf-8")
    assert "new Option(`${r.dataset} ${r.dates}`, r.dataset)" in page
    assert 'new Option("checking OpenTopography…", "")' in page
    assert ".bindTooltip(esc(a.title || a.name))" in page  # Leaflet takes HTML
    assert "lidarBusy > 0" in page and "declFor = null" in page
    assert 'map: $("maptype").value' in page


@pytest.mark.parametrize("kept", [False, True])
def test_build_status_names_the_map_it_wrote(tmp_path: Path, kept: bool) -> None:
    """A build beside an edited map must not be reported as output/<area>/<area>.omap."""
    name = "output/a/a-new.omap" if kept else "output/a/a.omap"
    text = "kept your edits:   output/a/a.omap (--force ...)\n" if kept else ""
    log_path = tmp_path / "build.log"
    log_path.write_text(f"{text}map:               {name}\n", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-c", ""])
    proc.wait(timeout=60)
    status = picker.BuildJob(proc=proc, log_path=log_path, area="a").status()
    assert (status["state"], status["map"], status["kept"]) == ("done", name, kept)

from __future__ import annotations

import json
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
    code, fitted = _call(server + "/api/fit", {**DRAWN, "paper": "A3"})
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
    job.start("nowhere", lidar=False)  # a build of a bad area fails quickly
    assert job.proc is not None
    job.proc.wait(timeout=120)
    status = job.status()
    assert status["state"] == "failed" and status["area"] == "nowhere"


SAVE: dict[str, Any] = {"name": "ab", "bbox": [0, 0, 1, 1], "declination": 1}
DRAWN = {"south": -45.870, "west": 170.505, "north": -45.863, "east": 170.520, "declination": 26.41}


def test_fit_drawn_rectangle_matches_build() -> None:
    f = fit_for({**DRAWN, "scale": 4000, "paper": "A3"})
    w, h = f["size_m"]
    assert 1100 < w < 1250 and 700 < h < 850  # ~0.015 deg lon x 0.007 deg lat at 45.9 S
    area = area_from_dict({"name": "x", "bbox": f["bbox"], "declination_deg": 26.41})
    built = frame_polygon(area, georef_for_area(area))
    shown = Polygon([picker._TO_NZTM.transform(lon, lat) for lat, lon in f["ring"]])
    assert built.symmetric_difference(shown).area < 0.002 * built.area
    # A rotated ~1.2 x 0.8 km box needs more than A3 at 1:4000; A2 fits. Only
    # sprint scales are offered, so A4 has none; a forest map fits it at 1:10000.
    assert f["fits"] is False and f["needed_scale"] > 4000
    assert f["scale_for_paper"]["A2"] == 4000 and f["scale_for_paper"]["A4"] is None
    forest = fit_for({**DRAWN, "map": "forest", "scale": 10000, "paper": "A4"})
    assert forest["fits"] is True and forest["scale_for_paper"]["A4"] == 10000


def test_fit_small_area_fits_and_bad_input() -> None:
    small = {**DRAWN, "north": -45.8685, "east": 170.508}
    f = fit_for({**small, "scale": 4000, "paper": "A4"})
    assert f["fits"] is True and f["scale_for_paper"]["A4"] == 3000
    with pytest.raises(ValueError, match="rectangle"):
        fit_for({**DRAWN, "north": DRAWN["south"]})
    with pytest.raises(ValueError, match="paper"):
        fit_for({**DRAWN, "paper": "B5"})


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
    handler._send = lambda code, body, ctype="application/json": sent.append((code, body))  # type: ignore[method-assign]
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
    assert "lidarBusy > 0" in page and "declFor = null" in page
    assert 'map: $("maptype").value' in page

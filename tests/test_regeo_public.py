"""Fitting an old map without a built map: public data, with the downloads faked."""

from __future__ import annotations

import base64
import json
import urllib.parse
from pathlib import Path

import geopandas as gpd
import pytest
from pyproj import Transformer
from shapely.geometry import LineString, Polygon
from test_regeo import E0, N0, _call, _ground, _off, _old_ocd, project, server  # noqa: F401
from typer.testing import CliRunner

from mapgen.area import NZTM, Area
from mapgen.cache import Workspace
from mapgen.cli import app
from mapgen.features.model import MapFeature
from mapgen.fetch.council import Council
from mapgen.fetch.lds import LdsFetch
from mapgen.regeo import public
from mapgen.regeo.drawing import open_drawing
from mapgen.regeo.run import georeference

LOCAL = "\tm15000\tx0\ty0\ta22.9\ti0"  # turned as it should be, but no grid or place
LAT_LON = Transformer.from_crs(NZTM, "EPSG:4326").transform(N0 + 700, E0 + 800)


def _fake_osm(area: Area, ws: Workspace) -> Path:
    """The true tracks, one of them running on far outside the area."""
    lines = [LineString(xy) for code, xy in _ground() if code == "506"]
    far = LineString([(E0 + 100, N0 + 100), (E0 + 90_000, N0 + 100)])
    tags = [{"highway": "path", "power": None}] * len(lines) + [{"highway": None, "power": "line"}]
    out = ws.cache("osm") / "osm.gpkg"
    gpd.GeoDataFrame(tags, geometry=[*lines, far], crs=NZTM).to_file(out, layer="lines")
    return out


def _fake_lds(area: Area, ws: Workspace, extra: object = ()) -> LdsFetch:
    walls = [Polygon(xy) for code, xy in _ground() if code == "521"]
    out = ws.cache("lds") / "lds.gpkg"
    gpd.GeoDataFrame({"use": ["x"] * len(walls)}, geometry=walls, crs=NZTM).to_file(
        out, layer="buildings"
    )
    return LdsFetch(out, [])


def _fail(*args: object, **kwargs: object) -> None:
    raise RuntimeError("server down")


@pytest.fixture
def online(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(public, "fetch_osm", _fake_osm)
    monkeypatch.setattr(public, "fetch_lds", _fake_lds)
    monkeypatch.setattr(public, "district_at", lambda lat, lon: None)
    monkeypatch.setattr(public, "fetch_dem", _fail)
    monkeypatch.setattr(public, "declination", lambda lat, lon: 24.75)
    (tmp_path / "Old Map.ocd").write_bytes(_old_ocd())
    return tmp_path


def test_fit_without_a_built_map(online: Path) -> None:
    r = georeference(online / "Old Map.ocd")
    assert r.path == Path("output/old-maps/old-map/Old Map_georef.ocd")
    assert _off(r.path) < 0.5 and r.sheet.angle_deg == pytest.approx(23.0, abs=0.1)
    assert r.beyond < 0.1 and r.contours is None and not r.notes
    page = r.html.read_text(encoding="utf-8")
    assert "OpenStreetMap contributors (ODbL)" in page and "LINZ (CC BY 4.0)" in page
    bounds = r.reference.bounds
    assert bounds is not None and bounds[2] < E0 + 2500  # the long power line was cut


def test_map_without_a_place_needs_one(online: Path) -> None:
    (online / "lost.ocd").write_bytes(_old_ocd(LOCAL))
    run = CliRunner().invoke(app, ["georef", "lost.ocd"])
    assert run.exit_code == 1 and "say where its middle is" in run.output
    at = f"{LAT_LON[0]:.4f},{LAT_LON[1]:.4f}"
    run = CliRunner().invoke(app, ["georef", "lost.ocd", "--at", at])
    assert run.exit_code == 0, run.output
    assert _off(Path("output/old-maps/lost/lost_georef.ocd")) < 0.5


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--at", "51.5,-0.1"], "not in New Zealand"),
        (["--at", "here"], "latitude,longitude"),
        (["--at", "-44,170", "--area", "t"], "without --area"),
        (["--area", "nowhere"], "no area file"),
    ],
)
def test_command_refuses(online: Path, args: list[str], message: str) -> None:
    run = CliRunner().invoke(app, ["georef", "Old Map.ocd", *args])
    assert run.exit_code == 1 and message in run.output


def test_one_source_down_is_reported(online: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(public, "fetch_lds", _fail)
    r = georeference(online / "Old Map.ocd")
    assert _off(r.path) < 0.5 and "LINZ data could not be fetched: server down" in r.notes
    monkeypatch.setattr(public, "fetch_osm", _fail)
    with pytest.raises(RuntimeError, match="no data to fit"):
        georeference(online / "Old Map.ocd")


def test_no_declination_stops(online: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(public, "declination", _fail)
    with pytest.raises(RuntimeError, match="declination"):
        georeference(online / "Old Map.ocd")


def test_council_data_is_used_where_known(online: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def fetch(
        area: Area, ws: Workspace, councils: list[Council]
    ) -> tuple[None, list[str], list[str]]:
        asked.extend(c.name for c in councils)
        return None, ["Council credit"], []

    monkeypatch.setattr(public, "district_at", lambda lat, lon: "Mackenzie District")
    monkeypatch.setattr(public, "fetch_councils", fetch)
    ref = public.public_reference(open_drawing(online / "Old Map.ocd"))
    assert asked and "Council credit" in ref.source


def test_topo50_lines_only_when_little_else() -> None:
    def line(source: str, y: float, length: float) -> MapFeature:
        return MapFeature("504", LineString([(0, y), (length, y)]), tags={"source": source})

    topo = line("lds", 500, 900)
    assert public.precise_lines([line("osm", 0, 5000), topo]) == ([line("osm", 0, 5000)], False)
    used, rough = public.precise_lines([line("osm", 0, 200), topo])
    assert rough and topo in used


def test_too_large_a_map(online: Path) -> None:
    (online / "big.ocd").write_bytes(_old_ocd(f"\tm300000\tx{E0}\ty{N0}\ta0\ti19000"))
    with pytest.raises(ValueError, match="too large"):
        georeference(online / "big.ocd")


def test_web_tab_without_a_built_map(online: Path, server: str) -> None:  # noqa: F811
    def body(name: str, data: bytes) -> dict[str, object]:
        return {"area": "", "filename": name, "data": base64.b64encode(data).decode()}

    old = body("Old Map.ocd", _old_ocd())
    shown = json.loads(_call(server + "/api/georef/preview", old)[1])
    assert len(shown["before"]) == len(_ground()) and shown["reference"]
    got = json.loads(_call(server + "/api/georef/fit", old)[1])
    assert got["folder"] == "old-maps/old-map" and _off(Path(got["path"])) < 0.5
    for name in (got["file"], got["report"]):
        query = urllib.parse.urlencode({"folder": got["folder"], "name": name})
        assert _call(f"{server}/api/georef/file?{query}")[0] == 200
    query = urllib.parse.urlencode({"folder": "old-maps/..", "name": got["file"]})
    assert _call(f"{server}/api/georef/file?{query}")[0] == 404

    lost = body("lost.ocd", _old_ocd(LOCAL))
    assert json.loads(_call(server + "/api/georef/preview", lost)[1])["needs_place"]
    lost["at"] = list(LAT_LON)
    shown = json.loads(_call(server + "/api/georef/preview", lost)[1])
    assert abs(shown["before"][0][0][0] - LAT_LON[0]) < 0.02
    assert shown["reference"] and not shown["needs_place"]
    got = json.loads(_call(server + "/api/georef/fit", lost)[1])
    assert _off(Path(got["path"])) < 0.5

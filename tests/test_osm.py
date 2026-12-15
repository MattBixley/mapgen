from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import geopandas as gpd
import pytest
import requests

from mapgen.area import area_from_dict
from mapgen.cache import Workspace
from mapgen.fetch import osm

FIXTURE = Path(__file__).parent / "fixtures" / "fetch" / "overpass.json"


@pytest.fixture(autouse=True)
def _fixture_is_fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    """Freeze "now" a day after the fixture's timestamp_osm_base (2026-12-08):
    with the real clock the fixture went stale after 7 days and every fetch
    fell through all the mirrors."""
    import datetime as real_dt
    from types import SimpleNamespace

    from mapgen.fetch import osm

    class _Clock(real_dt.datetime):
        @classmethod
        def now(cls, tz: real_dt.tzinfo | None = None) -> _Clock:
            return cls(2026, 12, 9, tzinfo=real_dt.UTC)

    monkeypatch.setattr(osm, "dt", SimpleNamespace(datetime=_Clock, UTC=real_dt.UTC))


AREA = area_from_dict({"name": "t", "bbox": [1406486, 4917206, 1407809, 4918360]})

Handler = Callable[[str, str, dict[str, Any]], tuple[int, bytes, dict[str, str]]]


class FakeSession(requests.Session):
    def __init__(self, handler: Handler) -> None:
        super().__init__()
        self.handler = handler
        self.calls: list[str] = []

    def request(self, method: str | bytes, url: str | bytes, **kwargs: Any) -> requests.Response:  # type: ignore[override]
        self.calls.append(str(url))
        status, body, headers = self.handler(str(method), str(url), kwargs)
        resp = requests.Response()
        resp.status_code = status
        resp._content = body
        resp.headers.update(headers)
        return resp


def _ok(_m: str, _u: str, _k: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
    return 200, FIXTURE.read_bytes(), {}


def test_query_has_bbox_in_south_west_north_east_order() -> None:
    q = osm.overpass_query((170.5, -45.9, 170.6, -45.8))
    assert "(-45.9000000,170.5000000,-45.8000000,170.6000000)" in q
    assert q.endswith("out geom;")


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        ({"building": "yes"}, True),
        ({"barrier": "fence"}, False),
        ({"barrier": "hedge", "area": "yes"}, True),
        ({"highway": "pedestrian"}, False),
        ({"highway": "rest_area"}, True),
        ({"natural": "tree_row"}, False),
        ({"natural": "wood"}, True),
        ({"building": "no"}, False),
        ({"landuse": "grass", "area": "no"}, False),
        ({}, False),
    ],
)
def test_is_area(tags: dict[str, str], expected: bool) -> None:
    assert osm.is_area(tags) is expected


def test_fetch_builds_layers_and_columns(tmp_path: Path) -> None:
    ws = Workspace("t", cache_root=tmp_path)
    http = FakeSession(_ok)
    out = osm.fetch_osm(AREA, ws, http=http, sleep=lambda _s: None)
    assert out == tmp_path / "t" / "osm" / "osm.gpkg"

    points = gpd.read_file(out, layer="points")
    lines = gpd.read_file(out, layer="lines")
    polygons = gpd.read_file(out, layer="polygons")
    assert points.crs.to_epsg() == 2193
    assert list(points.osm_id) == [1]
    assert points.natural[0] == "tree"
    # Open steps + closed fence + closed footway without area=yes are lines.
    assert sorted(lines.osm_id) == [10, 12, 14]
    steps = lines[lines.osm_id == 10].iloc[0]
    assert steps.highway == "steps" and steps.surface == "concrete"
    assert json.loads(steps.tags) == {"highway": "steps", "surface": "concrete"}
    assert {"area_highway", "barrier", "layer", "access"} <= set(lines.columns)
    # Building, pedestrian area, multipolygon with a hole; old-style relation skipped.
    assert sorted(zip(polygons.osm_type, polygons.osm_id, strict=True)) == [
        ("relation", 100),
        ("way", 11),
        ("way", 13),
    ]
    grass = polygons[polygons.osm_id == 100].geometry.iloc[0]
    building = polygons[polygons.osm_id == 11].geometry.iloc[0]
    # 3x3 cells minus a 1x1 hole, in NZTM metres (~78 m x 111 m per 0.001 deg).
    assert grass.area == pytest.approx(8 * building.area, rel=0.02)
    assert 1406000 < building.centroid.x < 1409000
    assert 4917000 < building.centroid.y < 4919000

    # Second call reuses the cached JSON.
    osm.fetch_osm(AREA, ws, http=http)
    assert len(http.calls) == 1


def test_falls_back_to_next_endpoint_at_once(tmp_path: Path) -> None:
    sleeps: list[float] = []

    def handler(_m: str, url: str, _k: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
        if url == osm.ENDPOINTS[0]:
            return 504, b"busy", {}
        return 200, FIXTURE.read_bytes(), {}

    http = FakeSession(handler)
    osm.fetch_osm(AREA, Workspace("t", cache_root=tmp_path), http=http, sleep=sleeps.append)
    assert http.calls == [osm.ENDPOINTS[0], osm.ENDPOINTS[1]]
    assert sleeps == []


def test_html_error_page_and_rounds(tmp_path: Path) -> None:
    sleeps: list[float] = []
    state = {"n": 0}
    html = b"<html>Error: runtime error: open64: 2 No such file</html>"

    def handler(_m: str, url: str, _k: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
        state["n"] += 1
        if state["n"] <= len(osm.ENDPOINTS):  # whole first round fails
            return 200, html, {}
        return 200, FIXTURE.read_bytes(), {}

    http = FakeSession(handler)
    osm.fetch_osm(AREA, Workspace("t", cache_root=tmp_path), http=http, sleep=sleeps.append)
    assert sleeps == [10.0] and len(http.calls) == len(osm.ENDPOINTS) + 1


def test_stale_mirror_used_only_as_fallback(tmp_path: Path) -> None:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    old = {**data, "osm3s": {"timestamp_osm_base": "2020-01-01T00:00:00Z"}}

    def handler(_m: str, url: str, _k: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
        if url == osm.ENDPOINTS[1]:
            return 200, json.dumps(old).encode(), {}
        return 503, b"", {}

    http = FakeSession(handler)
    out = osm.fetch_osm(AREA, Workspace("t", cache_root=tmp_path), http=http, sleep=lambda s: None)
    assert out.exists() and len(http.calls) == len(osm.ENDPOINTS)  # one round, then stale copy


def test_runtime_error_remark_is_skipped() -> None:
    bad = json.dumps({"elements": [], "remark": "runtime error: timeout"}).encode()
    http = FakeSession(lambda _m, _u, _k: (200, bad, {}))
    with pytest.raises(RuntimeError, match="runtime error: timeout"):
        osm._run_overpass("q", http, lambda s: None)


def test_retry_after_and_runtime_error_remark(tmp_path: Path) -> None:
    sleeps: list[float] = []
    state = {"n": 0}

    def handler(_m: str, url: str, _k: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
        state["n"] += 1
        if state["n"] == 1:
            return 429, b"", {"Retry-After": "7"}
        return 200, FIXTURE.read_bytes(), {}

    http = FakeSession(handler)
    osm.fetch_osm(AREA, Workspace("t", cache_root=tmp_path), http=http, sleep=sleeps.append)
    # Overpass endpoints get one attempt each: no point waiting for Retry-After
    # when no retry follows, so the next endpoint is tried at once.
    assert sleeps == []
    assert http.calls[-1] == osm.ENDPOINTS[1]


def test_retry_after_only_waits_before_another_attempt() -> None:
    sleeps: list[float] = []
    http = FakeSession(lambda _m, _u, _k: (429, b"", {"Retry-After": "30"}))
    with pytest.raises(RuntimeError, match="HTTP 429"):
        osm.request_with_retry(
            http, "GET", "https://x/", what="thing", retries=2, sleep=sleeps.append
        )
    assert sleeps == [30.0, 30.0]  # two retries, no wait after the last attempt
    assert len(http.calls) == 3


def test_spiky_closed_way_keeps_only_its_polygon() -> None:
    # A closed ring with a spike out and back: make_valid gives Polygon + LineString.
    pts = [
        (170.0, -45.0),
        (170.001, -45.0),
        (170.002, -45.0),
        (170.001, -45.0),
        (170.001, -45.001),
        (170.0, -45.001),
        (170.0, -45.0),
    ]
    element = {
        "type": "way",
        "nodes": [1, 2, 3, 2, 4, 5, 1],
        "tags": {"landuse": "grass"},
        "geometry": [{"lon": x, "lat": y} for x, y in pts],
    }
    got = osm.element_geometry(element)
    assert got is not None
    layer, shape = got
    assert layer == "polygons"
    assert shape.geom_type in ("Polygon", "MultiPolygon")
    assert shape.area > 0


def test_all_endpoints_fail(tmp_path: Path) -> None:
    def handler(_m: str, _u: str, _k: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
        raise requests.ConnectionError("no network")

    with pytest.raises(RuntimeError, match="all Overpass endpoints failed"):
        osm.fetch_osm(
            AREA,
            Workspace("t", cache_root=tmp_path),
            http=FakeSession(handler),
            sleep=lambda _s: None,
        )
    assert not (tmp_path / "t" / "osm" / "overpass.json").exists()


def test_non_retryable_status_fails_fast() -> None:
    sleeps: list[float] = []
    http = FakeSession(lambda _m, _u, _k: (403, b"", {}))
    with pytest.raises(RuntimeError, match="HTTP 403"):
        osm.request_with_retry(
            http, "GET", "https://x/?key=SECRET", what="thing", sleep=sleeps.append
        )
    assert sleeps == []


def test_error_message_hides_url() -> None:
    http = FakeSession(lambda _m, _u, _k: (500, b"", {}))
    with pytest.raises(RuntimeError) as err:
        osm.request_with_retry(
            http, "GET", "https://x/;key=SECRET/wfs", what="LDS", sleep=lambda _s: None
        )
    assert "SECRET" not in str(err.value)


def test_retry_after_is_capped() -> None:
    sleeps: list[float] = []
    replies = iter([(503, b"", {"Retry-After": "3600"}), (200, b"{}", {})])
    http = FakeSession(lambda _m, _u, _k: next(replies))
    osm.request_with_retry(http, "GET", "https://x/", what="thing", sleep=sleeps.append)
    assert sleeps == [osm.MAX_RETRY_AFTER_S]

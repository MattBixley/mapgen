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


def test_retries_then_falls_back_to_second_endpoint(tmp_path: Path) -> None:
    sleeps: list[float] = []

    def handler(_m: str, url: str, _k: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
        if url == osm.ENDPOINTS[0]:
            return 504, b"busy", {}
        return 200, FIXTURE.read_bytes(), {}

    http = FakeSession(handler)
    osm.fetch_osm(AREA, Workspace("t", cache_root=tmp_path), http=http, sleep=sleeps.append)
    assert http.calls.count(osm.ENDPOINTS[0]) == 5
    assert sleeps == [5.0, 15.0, 45.0, 135.0]
    assert http.calls[-1] == osm.ENDPOINTS[1]


def test_retry_after_and_runtime_error_remark(tmp_path: Path) -> None:
    sleeps: list[float] = []
    state = {"n": 0}

    def handler(_m: str, url: str, _k: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
        state["n"] += 1
        if state["n"] == 1:
            return 429, b"", {"Retry-After": "7"}
        if url == osm.ENDPOINTS[0]:
            return (
                200,
                json.dumps({"elements": [], "remark": "runtime error: timeout"}).encode(),
                {},
            )
        return 200, FIXTURE.read_bytes(), {}

    http = FakeSession(handler)
    osm.fetch_osm(AREA, Workspace("t", cache_root=tmp_path), http=http, sleep=sleeps.append)
    assert sleeps == [7.0]
    assert http.calls[-1] == osm.ENDPOINTS[1]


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

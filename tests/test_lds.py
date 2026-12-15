from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import geopandas as gpd
import pytest
import requests

from mapgen.area import area_from_dict
from mapgen.cache import Workspace
from mapgen.fetch import lds

FIXTURE = Path(__file__).parent / "fixtures" / "fetch" / "lds_buildings.json"
AREA = area_from_dict({"name": "t", "bbox": [1406486, 4917206, 1407809, 4918360]})
KEY = "not-a-real-key-123"


class FakeSession(requests.Session):
    def __init__(self, pages: list[tuple[int, bytes]]) -> None:
        super().__init__()
        self.pages = pages
        self.calls: list[tuple[str, dict[str, str]]] = []

    def request(self, method: str | bytes, url: str | bytes, **kwargs: Any) -> requests.Response:  # type: ignore[override]
        self.calls.append((str(url), dict(kwargs.get("params") or {})))
        status, body = self.pages.pop(0)
        resp = requests.Response()
        resp.status_code = status
        resp._content = body
        return resp


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # no real .env
    monkeypatch.setenv(lds.KEY_VAR, KEY)


def _page(features: list[dict[str, Any]]) -> bytes:
    return json.dumps({"type": "FeatureCollection", "features": features}).encode()


def test_params_use_northing_easting_bbox() -> None:
    p = lds.wfs_params(101290, (1.0, 2.0, 3.0, 4.0), 0)
    assert p["typeNames"] == "layer-101290"
    assert p["bbox"] == "2.0,1.0,4.0,3.0,urn:ogc:def:crs:EPSG::2193"
    assert p["srsName"] == "EPSG:2193"


def test_fetch_buildings_pages_and_writes_gpkg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lds, "PAGE_SIZE", 2)
    features = json.loads(FIXTURE.read_text(encoding="utf-8"))["features"]
    pages = [features[:2], features[2:], []]
    http = FakeSession([(200, _page(p)) for p in pages])
    ws = Workspace("t", cache_root=tmp_path / "cache")
    out = lds.fetch_buildings(AREA, ws, http=http, sleep=lambda _s: None)

    assert [c[1]["startIndex"] for c in http.calls] == ["0", "2", "4"]
    assert http.calls[0][0] == f"https://data.linz.govt.nz/services;key={KEY}/wfs"
    frame = gpd.read_file(out, layer="buildings")
    assert len(frame) == 3  # the feature without geometry is dropped
    assert frame.crs.to_epsg() == 2193
    assert list(frame.columns) == [*lds.BUILDING_COLUMNS, "geometry"]
    assert "territorial_authority" not in frame.columns
    # The key never reaches the cache.
    for path in (tmp_path / "cache").rglob("*"):
        assert KEY not in path.name
        if path.suffix == ".geojson":
            assert KEY not in path.read_text(encoding="utf-8")

    # Cached: no more HTTP.
    lds.fetch_buildings(AREA, ws, http=http)
    assert len(http.calls) == 3


def test_generic_layer_keeps_all_columns_and_empty_result(tmp_path: Path) -> None:
    ws = Workspace("t", cache_root=tmp_path / "cache")
    features = json.loads(FIXTURE.read_text(encoding="utf-8"))["features"][:1]
    out = lds.fetch_lds_layer(AREA, ws, 50248, "trees", http=FakeSession([(200, _page(features))]))
    frame = gpd.read_file(out, layer="trees")
    assert "territorial_authority" in frame.columns

    out = lds.fetch_lds_layer(AREA, ws, 50000, "nothing", http=FakeSession([(200, _page([]))]))
    assert len(gpd.read_file(out, layer="nothing")) == 0
    assert len(gpd.read_file(out, layer="trees")) == 1  # other layers are kept


def test_errors_never_show_the_key(tmp_path: Path) -> None:
    ws = Workspace("t", cache_root=tmp_path / "cache")
    with pytest.raises(RuntimeError) as err:
        lds.fetch_buildings(AREA, ws, http=FakeSession([(401, b"denied")]))
    assert "HTTP 401" in str(err.value)
    assert KEY not in str(err.value)

    xml = b"<ows:ExceptionReport>bad</ows:ExceptionReport>"
    with pytest.raises(RuntimeError, match="not GeoJSON") as err:
        lds.fetch_buildings(AREA, ws, http=FakeSession([(200, xml)]))
    assert KEY not in str(err.value)


def test_missing_key(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(lds.KEY_VAR)
    with pytest.raises(RuntimeError, match="LINZ_LDS_KEY is not set"):
        lds.fetch_buildings(AREA, Workspace("t", cache_root=tmp_path), http=FakeSession([]))


def test_fetch_lds_builds_a_fresh_gpkg(tmp_path: Path) -> None:
    import pyogrio

    ws = Workspace("t", cache_root=tmp_path / "cache")
    folder = ws.cache("lds")
    stale = gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs="EPSG:2193")
    stale.to_file(folder / "lds.gpkg", layer="removed_layer", driver="GPKG")
    features = json.loads(FIXTURE.read_text(encoding="utf-8"))["features"][:2]
    http = FakeSession([(200, _page(features)), (200, _page(features[:1])), (403, b"no")])
    result = lds.fetch_lds(
        AREA,
        ws,
        [(50248, "trees", None), (99999, "broken", ["name"])],
        http=http,
        sleep=lambda _s: None,
    )
    assert result.gpkg == folder / "lds.gpkg"
    layers = sorted(str(name) for name, _ in pyogrio.list_layers(result.gpkg))
    assert layers == ["buildings", "trees"]  # no stale layer, no failed layer
    assert len(result.skipped) == 1 and "LINZ layer 99999 (broken) skipped" in result.skipped[0]
    assert KEY not in result.skipped[0]
    assert not (folder / "lds.part.gpkg").exists()


def test_paging_follows_number_matched(tmp_path: Path) -> None:
    """A server page cap below PAGE_SIZE must not end paging early when the
    server says how many features match."""
    features = [
        f for f in json.loads(FIXTURE.read_text(encoding="utf-8"))["features"] if f.get("geometry")
    ]

    def page(batch: list[dict[str, Any]]) -> bytes:
        return json.dumps({"features": batch, "numberMatched": len(features)}).encode()

    http = FakeSession([(200, page(features[:2])), (200, page(features[2:]))])
    ws = Workspace("t", cache_root=tmp_path / "cache")
    lds.fetch_lds_layer(AREA, ws, 1, "x", http=http, sleep=lambda _s: None)
    assert [c[1]["startIndex"] for c in http.calls] == ["0", "2"]


def test_paging_stops_on_a_repeated_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lds, "PAGE_SIZE", 2)
    features = json.loads(FIXTURE.read_text(encoding="utf-8"))["features"][:2]
    http = FakeSession([(200, _page(features))] * 5)
    ws = Workspace("t", cache_root=tmp_path / "cache")
    lds.fetch_lds_layer(AREA, ws, 1, "x", http=http, sleep=lambda _s: None)
    assert len(http.calls) == 2  # same page twice: offset ignored, stop

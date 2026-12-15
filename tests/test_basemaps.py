from __future__ import annotations

import warnings
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import rasterio
import requests
from rasterio.errors import NotGeoreferencedWarning
from rasterio.io import MemoryFile

from mapgen.area import area_from_dict
from mapgen.cache import Workspace
from mapgen.fetch import basemaps

CAPS = (Path(__file__).parent / "fixtures" / "fetch" / "wmts_caps.xml").read_bytes()
KEY = "not-a-real-basemaps-key"
# Fixture matrices: top-left (E 1400000, N 4920000); zoom 0 = 10 m/px, zoom 1 = 5 m/px.
AREA = area_from_dict({"name": "t", "bbox": [1400100, 4917000, 1400900, 4919900], "buffer_m": 0})


@pytest.fixture(autouse=True)
def _quiet() -> None:
    warnings.simplefilter("ignore", NotGeoreferencedWarning)  # PNG tiles have no georef


def _png(value: int, bands: int = 3) -> bytes:
    data = np.full((bands, 256, 256), value, dtype=np.uint8)
    with MemoryFile() as mem:
        with mem.open(driver="PNG", width=256, height=256, count=bands, dtype="uint8") as dst:
            dst.write(data)
        return bytes(mem.read())


class FakeSession(requests.Session):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, dict[str, str]]] = []

    def request(self, method: str | bytes, url: str | bytes, **kwargs: Any) -> requests.Response:  # type: ignore[override]
        url = str(url)
        self.calls.append((url, dict(kwargs.get("params") or {})))
        resp = requests.Response()
        resp.status_code = 200
        if url.endswith("WMTSCapabilities.xml"):
            resp._content = CAPS
        elif url.endswith("/1/0/2.jpeg"):
            resp.status_code = 404  # no imagery here
            resp._content = b""
        else:
            row = int(url.rsplit("/", 1)[1].split(".")[0])
            resp._content = _png(50 + 50 * row, bands=1 if row == 1 else 3)
        return resp


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(basemaps.KEY_VAR, KEY)


def test_parse_tile_matrices_swaps_northing_easting() -> None:
    matrices = basemaps.parse_tile_matrices(CAPS)
    assert [m.zoom for m in matrices] == ["0", "1"]
    assert matrices[0].resolution == pytest.approx(10.0)
    assert (matrices[0].left, matrices[0].top) == (1400000.0, 4920000.0)
    assert matrices[1].tile_span == pytest.approx(1280.0)
    with pytest.raises(ValueError, match="not in EPSG:2193"):
        basemaps.parse_tile_matrices(CAPS, "WebMercatorQuad")
    with pytest.raises(ValueError, match="not found"):
        basemaps.parse_tile_matrices(CAPS, "Nope")


def test_choose_matrix() -> None:
    matrices = basemaps.parse_tile_matrices(CAPS)
    assert basemaps.choose_matrix(matrices, 0.3).zoom == "1"  # finest available
    assert basemaps.choose_matrix(matrices, 6.0).zoom == "1"
    assert basemaps.choose_matrix(matrices, 10.0).zoom == "0"


def test_tile_range_clamps_to_matrix() -> None:
    tm = basemaps.parse_tile_matrices(CAPS)[1]
    cols, rows = basemaps.tile_range(tm, (1399000, 4917000, 1400900, 4919900))
    assert (cols, rows) == (range(0, 1), range(0, 3))


def test_fetch_aerial(tmp_path: Path) -> None:
    ws = Workspace("t", cache_root=tmp_path / "cache")
    http = FakeSession()
    out = basemaps.fetch_aerial(AREA, ws, target_res=5.0, http=http, sleep=lambda _s: None)
    assert out.name == "aerial.tif"
    with rasterio.open(out) as src:
        assert src.crs.to_epsg() == 2193
        assert src.count == 3
        assert src.res == pytest.approx((5.0, 5.0))
        assert src.bounds.left == pytest.approx(1400100)
        assert src.bounds.right == pytest.approx(1400900)
        assert src.bounds.top == pytest.approx(4919900)
        assert src.bounds.bottom == pytest.approx(4917000)
        data = src.read()
    # Row 0 tile = 50, row 1 (grey, expanded to RGB) = 100, row 2 missing = 0.
    assert abs(int(data[:, 5, 5].mean()) - 50) <= 3
    assert abs(int(data[:, 300, 5].mean()) - 100) <= 3
    assert int(data[:, -5, 5].max()) <= 3
    tfw = out.with_suffix(".tfw").read_text(encoding="utf-8").split()
    assert float(tfw[0]) == pytest.approx(5.0)
    assert float(tfw[4]) == pytest.approx(1400102.5)

    # Every request sent the key as a parameter; it is in no cached file name or file.
    assert all(params == {"api": KEY} for _, params in http.calls)
    for path in (tmp_path / "cache").rglob("*"):
        assert KEY not in path.name
        if path.suffix == ".json":
            assert KEY not in path.read_text(encoding="utf-8")
    assert (ws.cache("basemaps") / "tiles" / "1" / "0" / "2.jpeg").stat().st_size == 0

    # Cached output; with force, tiles and matrices come from the cache.
    n = len(http.calls)
    basemaps.fetch_aerial(AREA, ws, target_res=5.0, http=http)
    basemaps.fetch_aerial(AREA, ws, target_res=5.0, http=http, force=True)
    assert len(http.calls) == n


def test_server_error_does_not_leak_key(tmp_path: Path) -> None:
    class Down(requests.Session):
        def request(  # type: ignore[override]
            self, method: str | bytes, url: str | bytes, **kwargs: Any
        ) -> requests.Response:
            resp = requests.Response()
            resp.status_code = 500
            return resp

    with pytest.raises(RuntimeError) as err:
        basemaps.fetch_aerial(
            AREA, Workspace("t", cache_root=tmp_path), http=Down(), sleep=lambda _s: None
        )
    assert KEY not in str(err.value)


def test_aerial_resolution_scales_with_the_map() -> None:
    assert basemaps.aerial_resolution(4000) == pytest.approx(0.31, abs=0.01)
    assert basemaps.aerial_resolution(3000) == basemaps.TARGET_RES_M
    assert basemaps.aerial_resolution(10000) == pytest.approx(0.77, abs=0.01)
    assert basemaps.aerial_resolution(15000) == basemaps.MAX_RES_M
    # Capped by pixel count: a 10 x 10 km extent at 0.3 m is 1.1 G pixels.
    big = (0.0, 0.0, 10_000.0, 10_000.0)
    res = basemaps.capped_resolution(0.3, big)
    assert 100e6 < (10_000 / res) ** 2 <= basemaps.MAX_PIXELS * 1.0001
    assert basemaps.capped_resolution(0.3, (0.0, 0.0, 100.0, 100.0)) == 0.3


def test_fetch_aerial_caps_the_mosaic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Zoom 1 needs 3 tiles (196608 px); with room for 2 tiles, zoom 0 is used.
    monkeypatch.setattr(basemaps, "MAX_PIXELS", 2 * 256 * 256)
    ws = Workspace("t", cache_root=tmp_path / "cache")
    out = basemaps.fetch_aerial(AREA, ws, target_res=5.0, http=FakeSession(), sleep=lambda _s: None)
    with rasterio.open(out) as src:
        assert src.res == pytest.approx((10.0, 10.0))

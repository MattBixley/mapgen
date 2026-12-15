from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import rasterio
import requests
from pyproj import Transformer
from rasterio.transform import from_origin

from mapgen.area import area_from_dict
from mapgen.cache import Workspace
from mapgen.fetch import elevation
from mapgen.terrain import rasters

ROOT = elevation.CATALOG_URL.rsplit("/", 1)[0] + "/"
# 100 m x 100 m inside Topo50 tile CE17_10000_0303 (University of Otago).
AREA = area_from_dict({"name": "t", "bbox": [1407000, 4917500, 1407100, 4917600], "buffer_m": 0})
TO_LL = Transformer.from_crs("EPSG:2193", "EPSG:4326", always_xy=True)


def _ll(minx: float, miny: float, maxx: float, maxy: float) -> list[float]:
    lon0, lat0 = TO_LL.transform(minx, miny)
    lon1, lat1 = TO_LL.transform(maxx, maxy)
    return [lon0, lat0, lon1, lat1]


def _tif(path: Path, left: float, top: float, w: int, h: int, value: float) -> Path:
    data = np.full((h, w), value, dtype=np.float32)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=w,
        height=h,
        count=1,
        dtype="float32",
        crs="EPSG:2193",
        transform=from_origin(left, top, 1, 1),
        nodata=-9999,
    ) as dst:
        dst.write(data, 1)
    return path


class Stac(requests.Session):
    """Serves a tiny fake STAC tree from a dict of URL -> JSON."""

    def __init__(self, docs: dict[str, dict[str, Any]]) -> None:
        super().__init__()
        self.docs = docs
        self.calls: list[str] = []

    def request(self, method: str | bytes, url: str | bytes, **kwargs: Any) -> requests.Response:  # type: ignore[override]
        self.calls.append(str(url))
        resp = requests.Response()
        resp.url = str(url)
        if str(url) in self.docs:
            resp.status_code = 200
            resp._content = json.dumps(self.docs[str(url)]).encode()
        else:
            resp.status_code = 404
        return resp


def _stac(tmp_path: Path) -> dict[str, dict[str, Any]]:
    docs: dict[str, dict[str, Any]] = {}
    tiles = tmp_path / "tiles"
    tiles.mkdir()

    def collection(
        path: str, title: str, end: str, bbox: list[float], items: dict[str, Path]
    ) -> str:
        url = ROOT + path + "collection.json"
        docs[url] = {
            "title": title,
            "extent": {"spatial": {"bbox": [bbox]}, "temporal": {"interval": [[None, end]]}},
            "providers": [{"name": "Council", "roles": ["licensor"]}],
            "links": [{"rel": "item", "href": f"./{name}.json"} for name in items],
        }
        for name, tif in items.items():
            with rasterio.open(tif) as src:
                b = src.bounds
            docs[ROOT + path + name + ".json"] = {
                "bbox": _ll(b.left, b.bottom, b.right, b.top),
                "assets": {"visual": {"href": tif.name, "type": "image/tiff; application=geotiff"}},
            }
        return path + "collection.json"

    near = _ll(1406000, 4916000, 1408000, 4919000)
    big = _ll(1300000, 4800000, 1500000, 5000000)
    far = _ll(1700000, 5400000, 1710000, 5410000)
    # Newest survey covers only the west half; the older one covers it all.
    west = _tif(tiles / "new.tiff", 1406990, 4917610, 60, 120, 10.0)
    whole = _tif(tiles / "old.tiff", 1406990, 4917610, 120, 120, 5.0)
    other = _tif(tiles / "other.tiff", 1407500, 4919000, 10, 10, 99.0)
    nat = _tif(tiles / "nat.tiff", 1406990, 4917610, 120, 120, 1.0)
    children = [
        collection(
            "otago/new_2022/dem_1m/2193/",
            "New",
            "2022-03-01",
            near,
            {"CE17_10000_0303": west, "CE17_10000_0101": other},
        ),
        collection("otago/region_2022/dem_1m/2193/", "Regional", "2022-09-01", big, {}),
        collection(
            "otago/old_2016/dem_1m/2193/", "Old", "2016-01-01", near, {"CE17_10000_0303": whole}
        ),
        collection(
            "new-zealand/new-zealand/dem_1m/2193/",
            "National",
            "2025-01-01",
            big,
            {"CE17_10000_0303": nat},
        ),
        collection("wellington/far_2023/dem_1m/2193/", "Far", "2023-01-01", far, {}),
        collection(
            "otago/new_2022/dsm_1m/2193/", "New DSM", "2022-03-01", near, {"CE17_10000_0303": west}
        ),
    ]
    docs[elevation.CATALOG_URL] = {
        "links": [{"rel": "child", "href": "./" + c} for c in children] + [{"rel": "root"}]
    }
    return docs


@pytest.fixture
def local_cogs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        elevation, "raster_path", lambda url: str(tmp_path / "tiles" / url.rsplit("/", 1)[1])
    )


def test_tile_names_match_linz_grid() -> None:
    assert elevation.sheet_code(36, 17) == "CE17"
    assert elevation.tile_names(10000, AREA.bbox) == {("CE17", 3, 3)}
    # 1:500 tiles are 240 m x 360 m: a bbox across a corner touches four.
    assert len(elevation.tile_names(500, (1407230, 4917500, 1407250, 4917510))) <= 4
    assert elevation.parse_tile_name("CE17_10000_0303") == (10000, ("CE17", 3, 3))
    assert elevation.parse_tile_name("BQ31_500_012034") == (500, ("BQ31", 12, 34))
    assert elevation.parse_tile_name("CE17_10000_030") is None
    assert elevation.parse_tile_name("odd-name") is None
    assert elevation.raster_path("https://x/y.tiff") == "/vsicurl/https://x/y.tiff"


def test_candidate_items_falls_back_to_all_for_unknown_names() -> None:
    c = elevation.Collection("u", "t", (0, 0, 1, 1), "2020", False, (), ("a/x.json", "a/y.json"))
    assert elevation.candidate_items(c, AREA.bbox) == ["a/x.json", "a/y.json"]


@pytest.mark.usefixtures("local_cogs")
def test_fetch_dem_mosaics_newest_first(tmp_path: Path) -> None:
    ws = Workspace("t", cache_root=tmp_path / "cache")
    http = Stac(_stac(tmp_path))
    out = elevation.fetch_dem(AREA, ws, http=http)
    with rasterio.open(out) as src:
        assert src.crs.to_epsg() == 2193
        assert src.res == (1.0, 1.0)
        assert tuple(src.bounds) == AREA.bbox
        dem = src.read(1)
    assert set(np.unique(dem[:, :50])) == {10.0}  # newest survey (x < 1407050)
    assert set(np.unique(dem[:, 50:])) == {5.0}  # filled from the 2016 survey
    meta = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
    assert [s["title"] for s in meta["sources"]] == ["New", "Old"]
    assert meta["missing"] == 0
    assert meta["sources"][0]["providers"] == ["Council (licensor)"]
    # Item named for another tile was never fetched; the far collection's items weren't either.
    assert not any("CE17_10000_0101" in c for c in http.calls)

    # Cached output; a forced re-run needs no HTTP (STAC JSON is cached on disk).
    n = len(http.calls)
    elevation.fetch_dem(AREA, ws, http=http)
    elevation.fetch_dem(AREA, ws, http=http, force=True)
    assert len(http.calls) == n


@pytest.mark.usefixtures("local_cogs")
def test_fetch_dsm_and_gaps(tmp_path: Path) -> None:
    ws = Workspace("t", cache_root=tmp_path / "cache")
    out = elevation.fetch_dem(AREA, ws, kind="dsm", http=Stac(_stac(tmp_path)))
    assert out.name == "dsm.tif"
    meta = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
    assert meta["missing"] == 100 * 50  # east half has no DSM
    with pytest.raises(ValueError, match="kind"):
        elevation.fetch_dem(AREA, ws, kind="chm")


def test_no_coverage(tmp_path: Path) -> None:
    docs: dict[str, dict[str, Any]] = {elevation.CATALOG_URL: {"links": []}}
    with pytest.raises(RuntimeError, match="no nz-elevation dem"):
        elevation.fetch_dem(AREA, Workspace("t", cache_root=tmp_path), http=Stac(docs))


def test_truncated_stac_cache_is_fetched_again(tmp_path: Path) -> None:
    docs: dict[str, dict[str, Any]] = {elevation.CATALOG_URL: {"links": []}}
    http = Stac(docs)
    (tmp_path / "stac").mkdir()
    (tmp_path / "stac" / "catalog.json").write_text(
        '{"links": [', encoding="utf-8"
    )  # interrupted write
    get = elevation._json_getter(tmp_path, http)
    assert get(elevation.CATALOG_URL) == {"links": []}
    assert http.calls == [elevation.CATALOG_URL]
    assert json.loads((tmp_path / "stac" / "catalog.json").read_text(encoding="utf-8")) == {
        "links": []
    }
    assert not list(tmp_path.rglob("*.part"))


# terrain/rasters.py


def _ramp(path: Path, crs: str = "EPSG:2193") -> Path:
    """Surface rising 1 m per metre to the east (faces west, 45 degree slope)."""
    x = np.arange(20, dtype=np.float32)
    data = np.tile(x, (10, 1))
    data[0, 0] = -9999
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=20,
        height=10,
        count=1,
        dtype="float32",
        crs=crs,
        transform=from_origin(1400000, 4900010, 1, 1),
        nodata=-9999,
    ) as dst:
        dst.write(data, 1)
    return path


def test_slope_of_ramp(tmp_path: Path) -> None:
    out = rasters.slope(_ramp(tmp_path / "dem.tif"), tmp_path / "t" / "slope.tif")
    with rasterio.open(out) as src:
        s = src.read(1)
        assert src.crs.to_epsg() == 2193
    assert s[0, 0] == -9999
    assert s[5, 10] == pytest.approx(45.0)


def test_hillshade_lights_slopes_facing_the_sun(tmp_path: Path) -> None:
    dem = _ramp(tmp_path / "dem.tif")
    west = rasters.hillshade(dem, tmp_path / "w.tif", azimuth=270)
    east = rasters.hillshade(dem, tmp_path / "e.tif", azimuth=90)
    with rasterio.open(west) as w, rasterio.open(east) as e:
        assert w.dtypes[0] == "uint8"
        assert w.nodata == 0
        wv, ev = w.read(1), e.read(1)
    assert wv[0, 0] == 0
    assert wv[5, 10] == 255  # sun at 45 deg straight onto a 45 deg slope
    assert ev[5, 10] == 1  # sun just grazing the back of the slope


def test_hillshade_flat_and_wrong_crs(tmp_path: Path) -> None:
    flat = _tif(tmp_path / "flat.tif", 1400000, 4900000, 5, 5, 3.0)
    with rasterio.open(rasters.hillshade(flat, tmp_path / "h.tif")) as src:
        assert int(src.read(1)[2, 2]) == 1 + round(np.sin(np.radians(45)) * 254)
    tiny = _tif(tmp_path / "tiny.tif", 1400000, 4900000, 1, 1, 3.0)
    rasters.slope(tiny, tmp_path / "s.tif")
    with pytest.raises(ValueError, match="EPSG:2193"):
        rasters.hillshade(_ramp(tmp_path / "wgs.tif", crs="EPSG:3857"), tmp_path / "x.tif")


@pytest.mark.parametrize(
    ("rise_per_m", "grey"),
    [(0.1, 255), (0.4, 200), (0.8, 120), (3.0, 30)],  # 5.7°, 21.8°, 38.7°, 71.6°
)
def test_steepness_bands(tmp_path: Path, rise_per_m: float, grey: int) -> None:
    from mapgen.terrain.rasters import steepness

    z = np.tile(np.arange(7, dtype="float32") * rise_per_m, (7, 1))
    dem = tmp_path / "dem.tif"
    with rasterio.open(
        dem,
        "w",
        driver="GTiff",
        height=7,
        width=7,
        count=1,
        dtype="float32",
        crs="EPSG:2193",
        transform=from_origin(0, 7, 1, 1),
        nodata=-9999,
    ) as dst:
        dst.write(z, 1)
    with rasterio.open(steepness(dem, tmp_path / "s.tif")) as src:
        assert int(src.read(1)[3, 3]) == grey


def test_local_relief_mound_and_pit(tmp_path: Path) -> None:
    from mapgen.terrain.rasters import local_relief

    z = np.full((21, 21), 100.0, dtype="float32")
    z[5, 5] = 101.0  # mound
    z[15, 15] = 99.0  # pit
    z[0, 20] = -9999  # no data
    dem = tmp_path / "dem.tif"
    with rasterio.open(
        dem,
        "w",
        driver="GTiff",
        height=21,
        width=21,
        count=1,
        dtype="float32",
        crs="EPSG:2193",
        transform=from_origin(0, 21, 1, 1),
        nodata=-9999,
    ) as dst:
        dst.write(z, 1)
    with rasterio.open(local_relief(dem, tmp_path / "lrm.tif", radius_m=3)) as src:
        g = src.read(1)
    assert g[5, 5] > 240 and g[15, 15] < 16 and g[10, 10] == 128 and g[0, 20] == 0


def test_stac_listing_refetched_when_old_items_kept(tmp_path: Path) -> None:
    """catalog.json gains surveys LINZ publishes later: refetch it once it is
    older than STAC_MAX_AGE_S. Item JSONs never change and stay cached."""
    import os

    item = "https://nz-elevation.s3.ap-southeast-2.amazonaws.com/x/dem_1m/2193/A_1.json"
    docs: dict[str, dict[str, Any]] = {elevation.CATALOG_URL: {"links": ["new"]}, item: {"i": 2}}
    http = Stac(docs)
    stac = tmp_path / "stac"
    (stac / "x/dem_1m/2193").mkdir(parents=True)
    (stac / "catalog.json").write_text('{"links": ["old"]}', encoding="utf-8")
    (stac / "x/dem_1m/2193/A_1.json").write_text('{"i": 1}', encoding="utf-8")
    get = elevation._json_getter(tmp_path, http, sleep=lambda _s: None)
    assert get(elevation.CATALOG_URL) == {"links": ["old"]}  # fresh: cached
    week_ago = os.path.getmtime(stac / "catalog.json") - elevation.STAC_MAX_AGE_S - 60
    for path in (stac / "catalog.json", stac / "x/dem_1m/2193/A_1.json"):
        os.utime(path, (week_ago, week_ago))
    assert get(elevation.CATALOG_URL) == {"links": ["new"]}
    assert get(item) == {"i": 1}  # items never change in place
    assert http.calls == [elevation.CATALOG_URL]


def test_stac_offline_uses_old_listing_and_retries(tmp_path: Path) -> None:
    import os

    class Down(requests.Session):
        calls = 0

        def request(  # type: ignore[override]
            self, method: str | bytes, url: str | bytes, **kwargs: Any
        ) -> requests.Response:
            Down.calls += 1
            raise requests.ConnectionError("offline")

    (tmp_path / "stac").mkdir()
    old = tmp_path / "stac" / "catalog.json"
    old.write_text('{"links": []}', encoding="utf-8")
    os.utime(old, (0, 0))
    sleeps: list[float] = []
    get = elevation._json_getter(tmp_path, Down(), sleep=sleeps.append)
    assert get(elevation.CATALOG_URL) == {"links": []}  # stale copy beats no build
    assert Down.calls == 3 and len(sleeps) == 2  # retried, not one bare GET
    old.unlink()
    with pytest.raises(RuntimeError, match="ConnectionError"):
        get(elevation.CATALOG_URL)

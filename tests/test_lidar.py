from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

import geopandas as gpd
import pytest
from shapely.geometry import box

from mapgen.area import area_from_dict
from mapgen.cache import Workspace
from mapgen.fetch import lidar
from mapgen.fetch.lidar import (
    choose_dataset,
    dataset_metadata,
    fetch_lidar,
    query_catalog,
    select_tiles,
)

CAMPUS: dict[str, Any] = {
    "name": "t",
    "bbox": [1406486, 4917206, 1407809, 4918360],
    "buffer_m": 100,
}


def _ds(name: str, year: str, area_km2: str) -> dict[str, Any]:
    return {
        "name": f"{name} &amp; co",
        "alternateName": name,
        "identifier": {"value": f"OT.{name}"},
        "url": f"https://doi.org/10.5069/{name}",
        "temporalCoverage": year,
        "citation": "Toit&#363; Te Whenua LINZ",
        "spatialCoverage": {"variableMeasured": [{"name": "Area", "value": f"{area_km2} km2"}]},
    }


CATALOG = {
    "Datasets": [
        {"Dataset": _ds("NZ21_OtagoCC", "2021-06-25 / 2021-10-01", "4270.62")},
        {"Dataset": _ds("NZ21_Dunedin", "2021-06-24", "52.07")},
        {"Dataset": _ds("NZ16_Old", "2016-01-01", "10")},
    ]
}


class FakeResponse:
    def __init__(self, body: bytes = b"", payload: Any = None, status: int = 200) -> None:
        self.body = body
        self.payload = payload
        self.status_code = status
        self.headers: dict[str, str] = {}

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    def json(self) -> Any:
        return self.payload

    def iter_content(self, chunk_size: int) -> list[bytes]:
        return [self.body]


class FakeSession:
    def __init__(self, files: dict[str, bytes], catalog_status: int = 200) -> None:
        self.files = files
        self.calls: list[str] = []
        self.catalog_status = catalog_status

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append(url)
        if url == lidar.CATALOG_URL:
            assert kwargs["params"]["productFormat"] == "PointCloud"
            return FakeResponse(payload=CATALOG, status=self.catalog_status)
        return FakeResponse(body=self.files[url])

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        assert method == "GET"
        return self.get(url, **kwargs)


def _tile_index(tmp: Path, name: str) -> bytes:
    """A zipped shapefile tile index: 3 tiles, 2 of which touch the campus."""
    base = f"{lidar.BULK_URL}/{name}"
    gdf = gpd.GeoDataFrame(
        {
            "file_name": ["a.laz", "b.laz", "far.laz"],
            "URL": [f"{base}/a.laz", f"{base}/b.laz", f"{base}/far.laz"],
        },
        geometry=[
            box(1406080, 4917840, 1406560, 4918560),
            box(1407520, 4917120, 1408000, 4917840),
            box(1300000, 4800000, 1300480, 4800720),
        ],
        crs="EPSG:2193",
    )
    shp_dir = tmp / "shp"
    shp_dir.mkdir()
    gdf.to_file(shp_dir / f"{name}_TileIndex.shp")
    zpath = tmp / "index.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        for f in shp_dir.iterdir():
            zf.write(f, f.name)
    return zpath.read_bytes()


def test_choose_dataset_prefers_newest_then_smallest() -> None:
    sets = [item["Dataset"] for item in CATALOG["Datasets"]]
    assert choose_dataset(sets)["alternateName"] == "NZ21_Dunedin"
    assert choose_dataset(sets, "NZ16_Old")["alternateName"] == "NZ16_Old"
    assert choose_dataset(sets, "NZ99_Unknown") == {"alternateName": "NZ99_Unknown"}
    with pytest.raises(LookupError):
        choose_dataset([])


def test_choose_dataset_tolerates_missing_fields() -> None:
    sets = [{"alternateName": "A"}, {"alternateName": "B", "temporalCoverage": "2020"}]
    assert choose_dataset(sets)["alternateName"] == "B"


def test_dataset_metadata_decodes_entities() -> None:
    meta = dataset_metadata(_ds("NZ21_Dunedin", "2021-06-24", "52"))
    assert meta["name"] == "NZ21_Dunedin & co"
    assert meta["citation"] == "Toitū Te Whenua LINZ"
    assert meta["doi"].endswith("NZ21_Dunedin")
    assert meta["opentopo_id"] == "OT.NZ21_Dunedin"
    assert meta["licence"] == "CC BY 4.0"


def test_query_catalog_unwraps_datasets() -> None:
    http = FakeSession({})
    found = query_catalog((170.5, -45.9, 170.6, -45.8), http=http)  # type: ignore[arg-type]
    assert [d["alternateName"] for d in found] == ["NZ21_OtagoCC", "NZ21_Dunedin", "NZ16_Old"]


def test_select_tiles_reprojects(tmp_path: Path) -> None:
    gdf = gpd.GeoDataFrame(
        {"URL": ["u1"]}, geometry=[box(1406080, 4917840, 1406560, 4918560)], crs="EPSG:2193"
    ).to_crs("EPSG:4326")
    assert select_tiles(gdf, (1406400, 4917900, 1406500, 4918000)) == ["u1"]
    assert select_tiles(gdf, (0, 0, 1, 1)) == []


def test_fetch_lidar_downloads_intersecting_tiles(tmp_path: Path) -> None:
    name = "NZ21_Dunedin"
    base = f"{lidar.BULK_URL}/{name}"
    files = {
        f"{base}/{name}_TileIndex.zip": _tile_index(tmp_path, name),
        f"{base}/a.laz": b"A",
        f"{base}/b.laz": b"B",
    }
    http = FakeSession(files)
    area = area_from_dict(CAMPUS)
    ws = Workspace("t", cache_root=tmp_path / "cache")

    result = fetch_lidar(area, ws, http=http)  # type: ignore[arg-type]

    assert result.dataset == name
    assert [p.name for p in result.tiles] == ["a.laz", "b.laz"]
    assert result.tiles[0].read_bytes() == b"A"
    meta = json.loads(result.metadata.read_text())
    assert meta["dataset"] == name and meta["tiles"] == ["a.laz", "b.laz"]
    assert f"{base}/far.laz" not in http.calls


def test_fetch_lidar_no_tiles(tmp_path: Path) -> None:
    name = "NZ21_Dunedin"
    base = f"{lidar.BULK_URL}/{name}"
    http = FakeSession({f"{base}/{name}_TileIndex.zip": _tile_index(tmp_path, name)})
    area = area_from_dict({**CAMPUS, "bbox": [1000000, 4000000, 1000100, 4000100]})
    with pytest.raises(LookupError):
        fetch_lidar(area, Workspace("t", cache_root=tmp_path / "c"), http=http)  # type: ignore[arg-type]


def test_fetch_lidar_rejects_other_sources(tmp_path: Path) -> None:
    area = area_from_dict({**CAMPUS, "lidar": {"source": "elsewhere"}})
    with pytest.raises(ValueError):
        fetch_lidar(area, Workspace("t", cache_root=tmp_path), http=FakeSession({}))  # type: ignore[arg-type]


def _files(tmp_path: Path, name: str) -> dict[str, bytes]:
    base = f"{lidar.BULK_URL}/{name}"
    return {
        f"{base}/{name}_TileIndex.zip": _tile_index(tmp_path, name),
        f"{base}/a.laz": b"A",
        f"{base}/b.laz": b"B",
    }


def _no_sleep(_s: float) -> None:
    return None


def test_named_dataset_with_cached_metadata_skips_catalogue(tmp_path: Path) -> None:
    name = "NZ21_Dunedin"
    area = area_from_dict({**CAMPUS, "lidar": {"dataset": name}})
    ws = Workspace("t", cache_root=tmp_path / "cache")
    fetch_lidar(area, ws, http=FakeSession(_files(tmp_path, name)))  # type: ignore[arg-type]
    offline = FakeSession({}, catalog_status=503)
    result = fetch_lidar(area, ws, http=offline, sleep=_no_sleep)  # type: ignore[arg-type]
    assert lidar.CATALOG_URL not in offline.calls  # tiles and metadata cached: no network
    assert json.loads(result.metadata.read_text())["name"] == "NZ21_Dunedin & co"


def test_catalogue_down_keeps_good_metadata(tmp_path: Path) -> None:
    name = "NZ21_Dunedin"
    area = area_from_dict({**CAMPUS, "lidar": {"dataset": name}})
    ws = Workspace("t", cache_root=tmp_path / "cache")
    fetch_lidar(area, ws, http=FakeSession(_files(tmp_path, name)))  # type: ignore[arg-type]
    down = FakeSession({}, catalog_status=503)
    cached = json.loads((ws.cache("lidar") / lidar.METADATA_FILE).read_text())
    # refresh asks the catalogue again; it is down, so the cached citation is kept.
    meta = lidar.resolve_dataset(area, cached, http=down, refresh=True, sleep=_no_sleep)  # type: ignore[arg-type]
    assert meta["citation"] == "Toitū Te Whenua LINZ"
    assert down.calls.count(lidar.CATALOG_URL) == 4  # 1 try + 3 retries


def test_catalogue_down_stub_for_named_and_error_for_unnamed(tmp_path: Path) -> None:
    down = FakeSession({}, catalog_status=503)
    named = area_from_dict({**CAMPUS, "lidar": {"dataset": "NZ21_Dunedin"}})
    meta = lidar.resolve_dataset(named, None, http=down, sleep=_no_sleep)  # type: ignore[arg-type]
    assert meta["dataset"] == "NZ21_Dunedin" and meta["name"] == ""
    with pytest.raises(RuntimeError, match="OpenTopography catalogue"):
        lidar.resolve_dataset(area_from_dict(CAMPUS), None, http=down, sleep=_no_sleep)  # type: ignore[arg-type]

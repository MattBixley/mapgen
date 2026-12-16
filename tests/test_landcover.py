"""Land cover from synthetic DEM / DSM / aerial / NIR rasters."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import Point, box

from mapgen.area import Area
from mapgen.cache import Workspace
from mapgen.terrain import landcover as lc

LEFT, TOP = 1_400_000.0, 4_900_040.0
N = 40  # 40 x 40 m scene on a 1 m grid
TF = from_origin(LEFT, TOP, 1.0, 1.0)

GREEN = (60, 140, 50)
GREY = (128, 128, 128)
SOIL = (170, 100, 50)
ROOF = (180, 60, 60)


def scene() -> tuple[np.ndarray[Any, Any], np.ndarray[Any, Any]]:
    """(height above ground, RGB colour per 1 m cell)."""
    h = np.zeros((N, N), dtype=np.float32)
    rgb = np.zeros((3, N, N), dtype=np.uint8)
    rgb[:, :20, :] = np.array(GREEN)[:, None, None]  # north half: grass
    rgb[:, 20:, :20] = np.array(GREY)[:, None, None]  # south-west: paved
    rgb[:, 20:, 20:] = np.array(SOIL)[:, None, None]  # south-east: bare soil
    h[2:8, 2:8] = 6.0  # 36 m² tree -> 417
    h[12:15, 12:15] = 4.0  # 9 m² tree -> 418
    h[17, 3] = 5.0  # 1 m² speck -> sieved
    h[2:17, 22:37] = 10.0  # 225 m² canopy -> 405
    h[22:30, 22:30] = 1.2  # 64 m² shrub -> 408
    rgb[:, 22:30, 22:30] = np.array(GREEN)[:, None, None]
    h[24:30, 4:10] = 8.0  # building (also in the outlines)
    rgb[:, 24:30, 4:10] = np.array(ROOF)[:, None, None]
    return h, rgb


def write(path: Path, data: np.ndarray[Any, Any], transform: Any, nodata: float | None) -> Path:
    data = data if data.ndim == 3 else data[None]
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=data.shape[2],
        height=data.shape[1],
        count=data.shape[0],
        dtype=data.dtype.name,
        crs="EPSG:2193",
        transform=transform,
        nodata=nodata,
    ) as dst:
        dst.write(data)
    return path


@pytest.fixture
def inputs(tmp_path: Path) -> dict[str, Path]:
    h, rgb = scene()
    dem = np.full((N, N), 100.0, dtype=np.float32)
    dem[0, 0] = -9999.0  # one no-data cell
    out = {
        "dem": write(tmp_path / "dem.tif", dem, TF, -9999.0),
        "dsm": write(tmp_path / "dsm.tif", (100.0 + h).astype(np.float32), TF, -9999.0),
        # 0.5 m aerial: each 1 m cell is averaged from 4 pixels.
        "aerial": write(
            tmp_path / "aerial.tif",
            rgb.repeat(2, axis=1).repeat(2, axis=2),
            from_origin(LEFT, TOP, 0.5, 0.5),
            None,
        ),
    }
    (tmp_path / "dsm.json").write_text(
        json.dumps({"sources": [{"end": "2021-06-01"}]}), encoding="utf-8"
    )
    bld = gpd.GeoDataFrame(geometry=[box(LEFT + 4, TOP - 30, LEFT + 10, TOP - 24)], crs=2193)
    bld.to_file(tmp_path / "lds.gpkg", layer="buildings")
    out["buildings"] = tmp_path / "lds.gpkg"
    return out


@pytest.fixture
def area() -> Area:
    return Area(name="t", bbox=(LEFT, TOP - N, LEFT + N, TOP), buffer_m=0.0)


def run(
    area: Area, tmp_path: Path, inputs: dict[str, Path], **kw: Any
) -> tuple[lc.LandcoverResult, np.ndarray[Any, Any]]:
    ws = Workspace("t", cache_root=tmp_path / "cache")
    res = lc.derive_landcover(
        area, ws, inputs["dem"], inputs["dsm"], inputs["aerial"], inputs["buildings"], **kw
    )
    with rasterio.open(res.classes) as src:
        return res, src.read(1)


def test_rgb_scene_classes_and_symbols(area: Area, tmp_path: Path, inputs: dict[str, Path]) -> None:
    res, cls = run(area, tmp_path, inputs, use_nir=False)
    assert res.greenness_source.startswith("RGB")
    assert res.nir_fraction == 0.0
    assert cls[0, 0] == lc.NODATA
    assert cls[4, 4] == lc.CANOPY
    assert cls[13, 13] == lc.CANOPY
    assert cls[17, 3] == lc.GRASS  # speck sieved away
    assert cls[8, 28] == lc.CANOPY
    assert cls[25, 25] == lc.SHRUB
    assert cls[26, 6] == lc.BUILDING
    assert cls[23, 6] == lc.BUILDING  # 1 m dilation
    assert cls[35, 10] == lc.PAVED
    assert cls[35, 35] == lc.OTHER
    by = Counter(f.symbol for f in res.features)
    assert by["417"] == 1 and by["418"] == 1 and by["405"] == 1
    assert by["408"] == 1 and by["501.5"] == 1 and by["401"] >= 1
    assert res.counts == dict(by)
    big = next(f for f in res.features if f.symbol == "417")
    assert big.geometry.distance(Point(LEFT + 5, TOP - 5)) < 0.01
    assert big.tags["source"] == "landcover" and big.tags["height_m"] == "6.0"
    forest = next(f for f in res.features if f.symbol == "405")
    assert forest.flags == [lc.FLAG_CANOPY] and forest.geometry.area == pytest.approx(225)
    assert next(f for f in res.features if f.symbol == "501.5").flags == [lc.FLAG_PAVED]
    assert next(f for f in res.features if f.symbol == "408").flags == [lc.FLAG_SHRUB]
    assert sum(res.fractions.values()) == pytest.approx(1.0)
    with rasterio.open(res.ndsm) as src:
        nd = src.read(1)
        assert src.nodata == -9999.0 and nd[0, 0] == -9999.0 and nd.max() == pytest.approx(10.0)
    with rasterio.open(res.classes) as src:
        assert src.colormap(1)[lc.CANOPY][:3] == lc.PALETTE[lc.CANOPY][:3]


def nir_catalog(tmp_path: Path, area: Area, nir_value: np.ndarray[Any, Any]) -> Path:
    """A static STAC catalogue with one RGBNIR collection of one 0.25 m COG."""
    root = tmp_path / "stac"
    coll_dir = root / "reg" / "s1" / "rgbnir" / "2193"
    coll_dir.mkdir(parents=True)
    _, rgb = scene()
    img = np.zeros((5, N, N), dtype=np.uint8)
    img[:3] = rgb
    img[3] = nir_value
    img[4] = 255
    img[4, :, 30:] = 0  # east strip transparent: falls back to RGB there
    write(
        coll_dir / "img.tif",
        img.repeat(4, axis=1).repeat(4, axis=2),
        from_origin(LEFT, TOP, 0.25, 0.25),
        None,
    )
    bb = list(area.bbox_wgs84())
    (coll_dir / "item.json").write_text(
        json.dumps({"bbox": bb, "assets": {"visual": {"href": "./img.tif", "type": "image/tiff"}}}),
        encoding="utf-8",
    )
    coll = {
        "title": "Test 0.25m Near-Infrared",
        "gsd": 0.25,
        "extent": {"spatial": {"bbox": [bb]}, "temporal": {"interval": [["2019-01-01", None]]}},
        "links": [{"rel": "item", "href": "./item.json"}],
    }
    (coll_dir / "collection.json").write_text(json.dumps(coll), encoding="utf-8")
    links = [
        {"rel": "child", "href": "./reg/s1/rgbnir/2193/collection.json"},
        {"rel": "child", "href": "./reg/s1/rgb/2193/collection.json"},  # RGB only: never read
    ]
    (root / "catalog.json").write_text(json.dumps({"links": links}), encoding="utf-8")
    return root / "catalog.json"


def file_get(url: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(Path(url).read_text(encoding="utf-8"))
    return data


def local_url(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, catalog: Path) -> str:
    """Catalogue path relative to tmp_path, with forward slashes.

    urljoin resolves STAC links against URLs; it cannot join Windows paths (C:\\...).
    """
    monkeypatch.chdir(tmp_path)
    return catalog.relative_to(tmp_path).as_posix()


def test_nir_scene(
    area: Area, tmp_path: Path, inputs: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, rgb = scene()
    green = (rgb[1] > rgb[0]) & (rgb[1] > 100)
    # NDVI ~0.5 on vegetation, ~0.05 elsewhere (asphalt, roofs: not water).
    nir_value = np.where(green, 200, np.clip(rgb[0] * 1.1 + 2, 0, 255)).astype(np.uint8)
    catalog = local_url(monkeypatch, tmp_path, nir_catalog(tmp_path, area, nir_value))
    res, cls = run(area, tmp_path, inputs, nir_getter=file_get, nir_catalog_url=catalog)
    assert res.greenness_source.startswith("NDVI (Test 0.25m Near-Infrared)")
    assert "RGB excess green for 25% of cells" in res.greenness_source
    assert res.nir_fraction == pytest.approx(0.75)
    assert cls[4, 4] == lc.CANOPY and cls[25, 25] == lc.SHRUB and cls[35, 10] == lc.PAVED
    assert cls[8, 34] == lc.CANOPY  # in the RGB-only strip
    # Second call reads the cached nir.tif (getter is never used).
    res2, _ = run(area, tmp_path, inputs, nir_getter=_boom, nir_catalog_url=catalog)
    assert res2.nir_fraction == pytest.approx(0.75)


def _boom(url: str) -> dict[str, Any]:
    raise OSError("offline")


def test_nir_unavailable_falls_back_to_rgb(
    area: Area, tmp_path: Path, inputs: dict[str, Path]
) -> None:
    res, _ = run(area, tmp_path, inputs, nir_getter=_boom)
    assert res.greenness_source.startswith("RGB")


def test_no_nir_collection_over_area(area: Area, tmp_path: Path) -> None:
    (tmp_path / "catalog.json").write_text(json.dumps({"links": []}), encoding="utf-8")
    ws = Workspace("t", cache_root=tmp_path / "cache")
    grid = lc.Grid(TF, (N, N))
    got = lc.fetch_nir(area, ws, grid, get=file_get, catalog_url=str(tmp_path / "catalog.json"))
    assert got is None


def test_find_nir_collections_order(tmp_path: Path) -> None:
    def coll(title: str, end: str, gsd: float) -> dict[str, Any]:
        return {
            "title": title,
            "gsd": gsd,
            "extent": {"spatial": {"bbox": [[0, 0, 2, 2]]}, "temporal": {"interval": [[end, end]]}},
            "links": [],
        }

    docs = {
        "c.json": {"links": [{"rel": "child", "href": f"./{n}/rgbnir/c.json"} for n in "abcd"]},
        "a/rgbnir/c.json": coll("2024 coarse", "2024-01-01", 0.3),
        "b/rgbnir/c.json": coll("2024 fine", "2024-01-01", 0.1),
        "c/rgbnir/c.json": coll("2019", "2019-01-01", 0.3),
        "d/rgbnir/c.json": coll("2026 Draft", "2026-01-01", 0.1),
    }

    def get(url: str) -> dict[str, Any]:
        return docs[url.removeprefix("/x/")]

    newest = lc.find_nir_collections(get, (1, 1, 1.5, 1.5), catalog_url="/x/c.json")
    assert [c.title for c in newest] == ["2024 fine", "2024 coarse", "2019"]
    near = lc.find_nir_collections(get, (1, 1, 1.5, 1.5), catalog_url="/x/c.json", ref_year=2021)
    assert near[0].title == "2019"


def test_classify_shadow_slope_and_bands() -> None:
    ndsm = np.array([[0.0, 0.0, 0.4, 1.0, 3.0, 3.0, np.nan]], dtype=np.float32)
    ndsm = np.repeat(ndsm, 3, axis=0)
    ndsm[0, 5] = 0.0  # make cell (1, 5) rough
    shape = ndsm.shape
    slope = np.zeros(shape, dtype=np.float32)
    slope[:, 1] = 30.0
    green = np.zeros(shape, dtype=bool)
    green[:, 2:4] = True
    bright = np.full(shape, 150.0, dtype=np.float32)
    bright[:, 5] = 20.0  # shadow
    spec = lc.Spectral(
        green, bright, np.full(shape, 0.05, dtype=np.float32), np.ones(shape, bool), "t"
    )
    out = lc.classify(ndsm, slope, spec, np.zeros(shape, dtype=bool))
    assert out[1].tolist() == [
        lc.PAVED,  # flat, grey
        lc.OTHER,  # too steep for paved
        lc.OTHER,  # 0.3-0.5 m green: between bands
        lc.SHRUB,
        lc.OTHER,  # tall, not green, lit
        lc.CANOPY,  # tall, rough, in shadow
        lc.NODATA,
    ]


def test_indices() -> None:
    rgb = np.array([[[100.0]], [[100.0]], [[100.0]]], dtype=np.float32)
    assert lc.excess_green(rgb)[0, 0] == pytest.approx(0.0)
    assert np.isnan(lc.excess_green(np.zeros((3, 1, 1), dtype=np.float32))[0, 0])
    red = np.array([[50.0, 0.0]], dtype=np.float32)
    nir = np.array([[150.0, 0.0]], dtype=np.float32)
    v = lc.ndvi(red, nir)
    assert v[0, 0] == pytest.approx(0.5) and np.isnan(v[0, 1])


def test_slope_and_helpers(tmp_path: Path) -> None:
    grid = lc.Grid(TF, (3, 3))
    ramp = np.array([[0, 1, 2]] * 3, dtype=np.float32)
    assert lc.slope_deg(ramp, grid)[1, 1] == pytest.approx(45.0)
    assert lc.slope_deg(np.ones((1, 3), dtype=np.float32), grid).max() == 0.0
    assert lc.slope_deg(np.full((2, 2), np.nan, dtype=np.float32), grid).max() == 0.0
    assert grid.cell_m2 == 1.0 and grid.bounds == (LEFT, TOP - 3, LEFT + 3, TOP)
    assert not lc.building_mask(None, grid).any()
    empty = gpd.GeoDataFrame(geometry=[], crs=2193)
    empty.to_file(tmp_path / "e.gpkg", layer="buildings")
    assert not lc.building_mask(tmp_path / "e.gpkg", grid).any()
    wgs = gpd.GeoDataFrame(geometry=[box(LEFT, TOP - 1, LEFT + 1, TOP)], crs=2193).to_crs(4326)
    wgs.to_file(tmp_path / "w.gpkg", layer="buildings")
    assert lc.building_mask(tmp_path / "w.gpkg", grid)[0, 0]
    assert lc._dsm_year(tmp_path / "nothing.tif") is None


def test_clean_sieves_by_class() -> None:
    cls = np.full((12, 12), lc.GRASS, dtype=np.uint8)
    cls[1:3, 1:3] = lc.CANOPY  # 4 m²: kept
    cls[5, 5] = lc.CANOPY  # 1 m²: dropped
    cls[8:10, 8:11] = lc.PAVED  # 6 m² paved: dropped (< 10)
    cls[0, 11] = lc.NODATA
    out = lc.clean(cls)
    assert (out[1:3, 1:3] == lc.CANOPY).all()
    assert out[5, 5] == lc.GRASS
    assert (out[8:10, 8:11] == lc.GRASS).all()
    assert out[0, 11] == lc.NODATA


def test_to_features_thresholds() -> None:
    polys = {
        lc.CANOPY: [box(0, 0, 4, 4), box(0, 0, 10, 10), box(0, 0, 13, 13)],
        lc.SHRUB: [box(0, 0, 4, 4), box(0, 0, 5, 5)],
        lc.GRASS: [box(0, 0, 5, 5), box(0, 0, 6, 6)],
        lc.PAVED: [box(0, 0, 5, 5), box(0, 0, 6, 6)],
    }
    feats = lc.to_features(polys)
    assert [f.symbol for f in feats] == ["418", "417", "405", "408", "401", "501.5"]
    assert "height_m" not in feats[0].tags
    assert feats[0].geometry.equals(Point(2, 2))
    grid = lc.Grid(TF, (2, 2))
    nd = np.array([[np.nan, 1.0], [1.0, 1.0]], dtype=np.float32)
    assert lc._height_at(nd, grid, Point(LEFT + 0.5, TOP - 0.5)) == 0.0
    assert lc._height_at(nd, grid, Point(LEFT - 5, TOP)) == 0.0


def test_classify_water_from_ndvi_and_lidar_mask() -> None:
    shape = (3, 4)
    ndsm = np.zeros(shape, dtype=np.float32)
    ndsm[:, 3] = np.nan  # DEM/DSM gap over the sea
    index = np.full(shape, 0.05, dtype=np.float32)  # asphalt: not water
    index[:, 1] = -0.15  # dry asphalt and gravel: not water either
    index[:, 0] = -0.4  # water absorbs NIR
    grey = np.full(shape, 0.05, dtype=np.float32)
    spec = lc.Spectral(
        np.zeros(shape, bool), np.full(shape, 70.0, np.float32), grey, np.ones(shape, bool),
        "t", 1.0, index,
    )  # fmt: skip
    lidar = np.zeros(shape, dtype=bool)
    lidar[:, 2:] = True
    buildings = np.zeros(shape, dtype=bool)
    buildings[0, 2] = True
    out = lc.classify(ndsm, np.zeros(shape, np.float32), spec, buildings, lidar)
    assert out[1].tolist() == [lc.PAVED, lc.PAVED, lc.WATER, lc.WATER]  # the lidar mask decides
    alone = lc.classify(ndsm, np.zeros(shape, np.float32), spec, buildings)
    assert alone[1].tolist() == [lc.WATER, lc.PAVED, lc.PAVED, lc.NODATA]
    spec.brightness[:] = 35.0  # tree shade has a low NDVI too
    assert lc.classify(ndsm, np.zeros(shape, np.float32), spec, buildings)[1, 0] != lc.WATER
    assert out[0, 2] == lc.BUILDING
    feats = lc.to_features({lc.WATER: [box(0, 0, 10, 10), box(0, 0, 5, 5)]})
    assert [f.symbol for f in feats] == ["301"] and feats[0].flags == [lc.FLAG_WATER]
    assert lc.CLASS_SYMBOLS[lc.WATER] == "301" and lc.CLASS_SYMBOLS[lc.PAVED] == "501.5"


def test_derive_landcover_reads_water_mask(
    area: Area, tmp_path: Path, inputs: dict[str, Path]
) -> None:
    wet = np.zeros((1, N, N), dtype=np.uint8)
    wet[0, 32:, :18] = 1  # over the paved corner
    mask = write(tmp_path / "water.tif", wet, TF, 255)
    res, cls = run(area, tmp_path, inputs, use_nir=False, water=mask)
    assert cls[35, 10] == lc.WATER
    assert any(f.symbol == "301" for f in res.features)


def test_building_mask_picks_buildings_layer(tmp_path: Path) -> None:
    grid = lc.Grid(TF, (3, 3))
    path = tmp_path / "lds.gpkg"
    gpd.GeoDataFrame(geometry=[box(LEFT + 50, TOP - 51, LEFT + 51, TOP - 50)], crs=2193).to_file(
        path, layer="parcels"
    )
    gpd.GeoDataFrame(geometry=[box(LEFT, TOP - 1, LEFT + 1, TOP)], crs=2193).to_file(
        path, layer="buildings"
    )
    assert lc.building_mask(path, grid)[0, 0]


def test_landcover_nir_fetches_ahead(
    area: Area, tmp_path: Path, inputs: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """B3: the pipeline fetches NIR before the water mask; derive_landcover reuses it."""
    _, rgb = scene()
    nir = nir_catalog(tmp_path, area, np.full(rgb.shape[1:], 200, np.uint8))
    catalog = local_url(monkeypatch, tmp_path, nir)
    ws = Workspace("t", cache_root=tmp_path / "cache")
    got = lc.landcover_nir(
        area, ws, inputs["dem"], inputs["dsm"], get=file_get, catalog_url=catalog
    )
    assert got == ws.cache("landcover") / "nir.tif" and got.exists()
    assert lc.landcover_nir(area, ws, inputs["dem"], inputs["dsm"], get=_boom) == got  # cached
    offline = Workspace("u", cache_root=tmp_path / "cache2")
    assert lc.landcover_nir(area, offline, inputs["dem"], inputs["dsm"], get=_boom) is None


def test_docstring_paved_slope_matches_code() -> None:
    """B14: the class table states the slope limit the code uses."""
    assert f"slope < {lc.PAVED_MAX_SLOPE_DEG:g} degrees" in (lc.__doc__ or "")

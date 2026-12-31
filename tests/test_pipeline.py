from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pytest
import requests
from rasterio.errors import RasterioIOError
from shapely.geometry import LineString, box

from mapgen import pipeline
from mapgen.features.rules import RuleReport, rules_from_list
from mapgen.omap.writer import WriteReport
from mapgen.pipeline import Sources, classify_sources, on_interval
from mapgen.resources import RULES_DIR
from mapgen.tools import ToolStatus


def test_on_interval_drops_half_interval_contours() -> None:
    df = gpd.GeoDataFrame(
        {"elevation": [2.5, 3.75, 5.0, float("nan")]},
        geometry=[LineString([(0, 0), (1, 1)])] * 4,
    )
    assert list(on_interval(df, 2.5).elevation.fillna(-1)) == [2.5, 5.0, -1]
    assert on_interval(df.drop(columns="elevation"), 2.5).shape[0] == 4


def test_classify_sources_reads_layers_and_explodes(tmp_path: Path) -> None:
    terrain = tmp_path / "terrain.gpkg"
    line = LineString([(0, 0), (100, 0)])
    gpd.GeoDataFrame(
        {"kind": ["contour", "contour"], "elevation": [2.5, 3.75]},
        geometry=[line, line],
        crs="EPSG:2193",
    ).to_file(terrain, layer="contour")
    gpd.GeoDataFrame({"kind": ["x"]}, geometry=[line], crs="EPSG:2193").to_file(
        terrain, layer="cliff_tick"
    )
    osm = tmp_path / "osm.gpkg"
    gpd.GeoDataFrame(
        {"osm_id": ["1"], "tags": [json.dumps({"building": "yes"})]},
        geometry=[box(0, 0, 5, 5).union(box(10, 0, 15, 5))],
        crs="EPSG:2193",
    ).to_file(osm, layer="polygons")
    rules = rules_from_list(
        [
            {"source": "terrain", "layer": "contour", "symbol": "101"},
            {"source": "terrain", "layer": "*", "symbol": "999"},
            {"source": "osm", "layer": "polygons", "symbol": "521"},
        ]
    )
    feats, report = classify_sources(Sources(osm=osm, terrain=terrain), rules)
    assert sorted(f.symbol for f in feats) == ["101", "521", "521"]  # tick layer skipped
    assert all(f.geometry.geom_type in ("LineString", "Polygon") for f in feats)
    assert report.mapped["521"] == 1


def test_uses_lidar_and_dem_credit(tmp_path: Path) -> None:
    from mapgen.area import area_from_dict
    from mapgen.pipeline import _dem_credit, uses_lidar

    laz = area_from_dict({"name": "a", "bbox": [0, 0, 1, 1]})
    none = area_from_dict({"name": "b", "bbox": [0, 0, 1, 1], "lidar": {"source": "none"}})
    assert uses_lidar(laz, True) and not uses_lidar(laz, False) and not uses_lidar(none, True)

    dem = tmp_path / "dem.tif"
    assert _dem_credit(dem) == "Elevation: Toitū Te Whenua LINZ (CC BY 4.0)"
    providers = ["AAM NZ (producer)", "Otago Regional Council (licensor)"]
    dem.with_suffix(".json").write_text(
        json.dumps({"sources": [{"end": "2023-01-08T11:00:00Z", "providers": providers}]}),
        encoding="utf-8",
    )
    assert _dem_credit(dem) == (
        "Elevation 2023: Otago Regional Council, Toitū Te Whenua LINZ (CC BY 4.0)"
    )


DUNEDIN = {
    "name": "c",
    "bbox": [1407000, 4917000, 1407600, 4917900],
    "declination_deg": 26.4,
}


def _fake_fetchers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, list[Any]]:
    """Fake every fetcher in the pipeline; record the area each one was given."""
    import mapgen.pipeline as pl
    from mapgen.fetch.lds import LdsFetch

    seen: dict[str, list[Any]] = {}

    def rec(name: str, result: Any) -> Any:
        def fake(a: Any, *args: Any, **kwargs: Any) -> Any:
            seen.setdefault(name, []).append(a)
            return result

        return fake

    monkeypatch.setattr(pl, "fetch_osm", rec("osm", tmp_path / "osm.gpkg"))
    monkeypatch.setattr(pl, "fetch_lds", rec("lds", LdsFetch(tmp_path / "lds.gpkg", [])))
    monkeypatch.setattr(pl, "fetch_doc", rec("doc", (None, [])))
    monkeypatch.setattr(pl, "fetch_aerial", rec("aerial", tmp_path / "aerial.tif"))
    monkeypatch.setattr(pl, "load_lds_layers", lambda: [])

    def no_dem(a: Any, *args: Any, **kwargs: Any) -> Path:
        seen.setdefault("dem", []).append(a)
        raise RuntimeError("no nz-elevation dem covers area c")

    monkeypatch.setattr(pl, "fetch_dem", no_dem)
    return seen


def test_fetch_all_without_elevation_skips_terrain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mapgen.pipeline as pl
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace

    area = area_from_dict({**DUNEDIN, "lidar": {"source": "none"}})
    ws = Workspace("c", tmp_path / "cache", tmp_path / "out")
    _fake_fetchers(monkeypatch, tmp_path)
    src = pl.fetch_all(area, ws, lidar=False)
    assert src.terrain is None and src.hillshade is None and src.osm is not None
    assert src.skipped == ["LINZ 1 m DEM skipped: no nz-elevation dem covers area c"]


def test_fetch_all_covers_the_frame(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import mapgen.pipeline as pl
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace
    from mapgen.extent import data_extent
    from mapgen.omap.georef import georef_for_area
    from mapgen.omap.surround import frame_polygon

    area = area_from_dict({**DUNEDIN, "lidar": {"source": "none"}})
    ws = Workspace("c", tmp_path / "cache", tmp_path / "out")
    seen = _fake_fetchers(monkeypatch, tmp_path)
    src = pl.fetch_all(area, ws)
    g = georef_for_area(area)
    assert src.extent == data_extent(area, g)
    for name in ("osm", "lds", "aerial", "dem"):
        (given,) = seen[name]
        assert given.buffered_bbox == src.extent, name
        assert box(*given.buffered_bbox).contains(frame_polygon(area, g))
    manifest = json.loads((ws.cache("osm") / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["extent"] == [round(v, 1) for v in src.extent]


def test_fetch_all_needs_declination(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import mapgen.pipeline as pl
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace

    def offline(lat: float, lon: float) -> float:
        raise requests.ConnectionError("offline")

    monkeypatch.setattr("mapgen.fetch.declination.declination", offline)
    area = area_from_dict({"name": "c", "bbox": DUNEDIN["bbox"]})
    with pytest.raises(RuntimeError, match="set declination_deg"):
        pl.fetch_all(area, Workspace("c", tmp_path / "cache", tmp_path / "out"))


def test_lidar_area_builds_without_dem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from shapely.geometry import box

    import mapgen.pipeline as pl
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace
    from mapgen.fetch.lidar import LidarFetch
    from mapgen.terrain.pullauta import PullautaOutputs

    area = area_from_dict({**DUNEDIN, "lidar": {"dataset": "NZ21_Dunedin"}})
    ws = Workspace("c", tmp_path / "cache", tmp_path / "out")
    seen = _fake_fetchers(monkeypatch, tmp_path)
    meta = tmp_path / "dataset.json"
    meta.write_text(
        json.dumps({"temporal_coverage": "2021", "citation": "LINZ (x)"}), encoding="utf-8"
    )
    monkeypatch.setattr(pl, "_tool", lambda name: tmp_path / name)
    monkeypatch.setattr(
        pl,
        "fetch_lidar",
        lambda a, w: LidarFetch([tmp_path / "t.laz"], "NZ21_Dunedin", meta, box(0, 0, 1, 1)),
    )

    class Points:
        laz = tmp_path / "points.laz"

    monkeypatch.setattr(pl, "prepare_points", lambda *a, **k: Points())
    gridded: list[Path] = []
    monkeypatch.setattr(pl, "_lidar_grid", lambda pts, w, src: gridded.append(pts))
    ran: list[Path] = []

    def fake_pullauta(laz: Path, w: object, exe: Path, ini: Path) -> PullautaOutputs:
        ran.append(ini)
        return PullautaOutputs(tmp_path, {}, {}, {}, None)

    monkeypatch.setattr(pl, "run_pullauta", fake_pullauta)
    monkeypatch.setattr(pl, "read_terrain", lambda o, a, w: tmp_path / "terrain.gpkg")
    src = pl.fetch_all(area, ws)
    assert src.terrain == tmp_path / "terrain.gpkg"  # contours from the point cloud
    assert src.hillshade is None and "dem" in seen
    assert src.skipped[0] == "LINZ 1 m DEM skipped: no nz-elevation dem covers area c"
    assert src.skipped[1].startswith("lidar NZ21_Dunedin covers at most 0% of the map")
    assert src.credits[0].startswith("Lidar 2021: LINZ")
    assert ran and "contour_interval=2.5" in ran[0].read_text(encoding="utf-8")
    assert gridded == [tmp_path / "points.laz"]  # one lidar grid feeds water, greens and rock


def test_landcover_failure_is_logged_and_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import mapgen.pipeline as pl
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace

    area = area_from_dict(DUNEDIN)
    ws = Workspace("c", tmp_path / "cache", tmp_path / "out")
    monkeypatch.setattr(pl, "fetch_dem", lambda *a, **k: tmp_path / "dsm.tif")
    monkeypatch.setattr(pl, "landcover_nir", lambda *a: None)

    def bug(*_a: object, **_k: object) -> None:
        raise TypeError("bad argument")

    monkeypatch.setattr(pl, "derive_landcover", bug)
    src = pl.Sources(aerial=tmp_path / "aerial.tif")
    pl._landcover(area, ws, tmp_path / "dem.tif", src)
    assert src.skipped == ["landcover skipped: TypeError: bad argument"]
    record = next(r for r in caplog.records if "landcover skipped" in r.getMessage())
    assert record.exc_info is not None  # unexpected: traceback logged

    caplog.clear()
    src = pl.Sources()  # no aerial: an expected skip, a plain warning
    pl._landcover(area, ws, tmp_path / "dem.tif", src)
    assert src.skipped == ["landcover skipped: RuntimeError: no aerial imagery"]
    assert all(r.exc_info is None for r in caplog.records)


def test_report_lists_skipped_sources(tmp_path: Path) -> None:
    from collections import Counter

    from mapgen.area import area_from_dict
    from mapgen.features.rules import RuleReport
    from mapgen.omap.writer import WriteReport
    from mapgen.pipeline import write_report

    path = tmp_path / "report.md"
    write_report(
        path,
        area_from_dict(DUNEDIN),
        WriteReport(path),
        RuleReport(),
        [],
        Counter(),
        skipped=["landcover skipped: RuntimeError: no DSM"],
    )
    text = path.read_text(encoding="utf-8")
    assert "## Skipped or incomplete sources" in text
    assert "- landcover skipped: RuntimeError: no DSM" in text


def test_pullauta_ini_uses_area_interval(tmp_path: Path) -> None:
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace
    from mapgen.pipeline import DEFAULT_PULLAUTA_INI, pullauta_ini

    ws = Workspace("c", tmp_path / "cache", tmp_path / "out")
    two = pullauta_ini(area_from_dict({**DUNEDIN, "contour_interval_m": 2.0}), ws)
    text = two.read_text(encoding="utf-8")
    assert "\ncontour_interval=2\n" in text and "\nindexcontours=10\n" in text
    assert "contour_interval=2.5" not in text
    # Unchanged text is not rewritten (pullauta's cache stays valid).
    stamp = two.stat().st_mtime_ns
    assert pullauta_ini(area_from_dict({**DUNEDIN, "contour_interval_m": 2.0}), ws) == two
    assert two.stat().st_mtime_ns == stamp
    default = pullauta_ini(area_from_dict(DUNEDIN), ws).read_text(encoding="utf-8")
    assert "contour_interval=2.5" in default and "indexcontours=12.5" in default
    assert len(default.splitlines()) == len(
        DEFAULT_PULLAUTA_INI.read_text(encoding="utf-8").splitlines()
    )
    with pytest.raises(ValueError, match="contour_interval_m"):
        pullauta_ini(area_from_dict({**DUNEDIN, "contour_interval_m": 0}), ws)
    bare = tmp_path / "bare.ini"
    bare.write_text("formline=0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no contour_interval= line"):
        pullauta_ini(area_from_dict(DUNEDIN), ws, bare)


def test_scale_kw_only_for_functions_that_take_scale() -> None:
    from mapgen.pipeline import _scale_kw

    def with_scale(x: int, *, scale: int = 4000) -> int:
        return scale

    def without(x: int) -> int:
        return x

    assert with_scale(1, **_scale_kw(with_scale, 10000)) == 10000
    assert _scale_kw(without, 10000) == {}
    assert _scale_kw(print, 4000) in ({}, {"scale": 4000})  # builtins may lack a signature


def test_build_checks_settings_before_fetching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mapgen.pipeline as pl
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace

    def never(*_a: object, **_k: object) -> None:
        raise AssertionError("fetched before the settings were checked")

    monkeypatch.setattr(pl, "fetch_all", never)

    def offline(lat: float, lon: float) -> float:
        raise requests.ConnectionError("offline")

    monkeypatch.setattr("mapgen.fetch.declination.declination", offline)
    ws = Workspace("c", tmp_path / "cache", tmp_path / "out")
    with pytest.raises(RuntimeError, match="set declination_deg"):
        pl.build(area_from_dict({"name": "c", "bbox": DUNEDIN["bbox"]}), ws)
    with pytest.raises(ValueError, match="unknown paper"):
        pl.build(area_from_dict({**DUNEDIN, "paper": "A5"}), ws)


def test_copy_template_copies_sidecars_atomically(tmp_path: Path) -> None:
    from mapgen.pipeline import _copy_template

    src = tmp_path / "src"
    src.mkdir()
    (src / "aerial.tif").write_bytes(b"tif")
    (src / "aerial.tfw").write_text("1\n", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    assert _copy_template(src / "aerial.tif", out) == out / "aerial.tif"
    assert sorted(p.name for p in out.iterdir()) == ["aerial.tfw", "aerial.tif"]
    assert _copy_template(src / "missing.tif", out) is None
    assert _copy_template(None, out) is None


def test_load_lds_layers(tmp_path: Path) -> None:
    from mapgen.pipeline import LdsLayer, load_lds_layers

    assert load_lds_layers(tmp_path / "none.yaml") == []
    cfg = tmp_path / "l.yaml"
    cfg.write_text(
        "layers:\n  - {id: 50306, name: native_forest, columns: [name]}\n", encoding="utf-8"
    )
    assert load_lds_layers(cfg) == [LdsLayer(50306, "native_forest", ("name",))]
    cfg.write_text("layers:\n  - {id: 1, name: buildings}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_lds_layers(cfg)
    assert isinstance(load_lds_layers(), list)  # repo config parses


def test_isom_lines_recodes_hedge_lines_only() -> None:
    from shapely.geometry import LineString, box

    from mapgen.features.model import MapFeature
    from mapgen.pipeline import isom_lines

    line = MapFeature("410.1", LineString([(0, 0), (5, 0)]))
    area = MapFeature("410.1", box(0, 0, 1, 1))
    out = isom_lines([line, area, MapFeature("405", box(0, 0, 2, 2))])
    assert [f.symbol for f in out] == ["410.4", "410.1", "405"]


def test_lidar_grid_failure_is_reported(tmp_path: Path) -> None:
    from mapgen.cache import Workspace
    from mapgen.pipeline import Sources, _lidar_grid

    src = Sources()
    _lidar_grid(tmp_path / "missing.laz", Workspace("c", tmp_path / "c", tmp_path / "o"), src)
    assert src.grid is None and src.skipped[0].startswith("lidar grid skipped:")


def test_pullauta_ini_forest_settings(tmp_path: Path) -> None:
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace
    from mapgen.pipeline import FOREST_PULLAUTA, pullauta_ini

    ws = Workspace("c", tmp_path / "cache", tmp_path / "out")
    forest = {**DUNEDIN, "map": "forest", "scale": 10000, "contour_interval_m": 5}
    text = pullauta_ini(area_from_dict(forest), ws).read_text(encoding="utf-8")
    lines = text.splitlines()
    for key, value in FOREST_PULLAUTA.items():  # each set once, none left at the sprint value
        assert [ln for ln in lines if ln.startswith(f"{key}=")] == [f"{key}={value}"]
    assert "contour_interval=5" in lines
    sprint = pullauta_ini(area_from_dict(DUNEDIN), ws).read_text(encoding="utf-8")
    assert "greenshades=0.27|0.81|1.89" in sprint and "\ncliff1=1.5\n" in sprint


def test_dem_network_error_does_not_abort_the_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dropped connection or failed COG read while fetching the DEM is a
    skipped source in report.md, not a crashed build."""


def test_forest_maps_get_form_lines(tmp_path: Path) -> None:
    """B1: forest inis turn pullauta's form lines on; the 103 rule then matches."""
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace
    from mapgen.features.rules import load_rules
    from mapgen.pipeline import pullauta_ini

    ws = Workspace("c", tmp_path / "cache", tmp_path / "out")
    forest = {**DUNEDIN, "map": "forest", "scale": 10000, "contour_interval_m": 5}
    assert "\nformline=2\n" in pullauta_ini(area_from_dict(forest), ws).read_text(encoding="utf-8")
    assert "\nformline=0\n" in pullauta_ini(area_from_dict(DUNEDIN), ws).read_text(encoding="utf-8")

    # Form lines sit at half intervals; on_interval keeps them, the contour goes.
    terrain = tmp_path / "terrain.gpkg"
    line = LineString([(0, 0), (100, 0)])
    gpd.GeoDataFrame(
        {"kind": ["contour", "formline", "intermediate"], "elevation": [5.0, 7.5, 7.5]},
        geometry=[line, line, line],
        crs="EPSG:2193",
    ).to_file(terrain, layer="contour")
    feats, _ = classify_sources(
        Sources(terrain=terrain), load_rules(RULES_DIR / "isom2017.yaml"), 5.0
    )
    assert sorted(f.symbol for f in feats) == ["101", "103"]


def test_water_mask_uses_this_builds_nir_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B3: the water mask never reads a nir.tif an earlier build left behind, and
    landcover's own NIR fetch runs before it, so every build gets the same water."""

    import mapgen.pipeline as pl
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace

    area = area_from_dict({**DUNEDIN, "lidar": {"source": "none"}})
    _fake_fetchers(monkeypatch, tmp_path)
    for err in (requests.ConnectionError("reset"), RasterioIOError("COG read failed")):

        def broken(a: Any, *args: Any, _err: Exception = err, **kwargs: Any) -> Path:
            raise _err

        monkeypatch.setattr(pl, "fetch_dem", broken)
        ws = Workspace("c", tmp_path / "cache", tmp_path / "out")
        src = pl.fetch_all(area, ws, lidar=False)
        assert src.terrain is None and len(src.skipped) == 1
        assert src.skipped[0].startswith("LINZ 1 m DEM skipped:")


def test_failed_council_config_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import mapgen.pipeline as pl
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace

    area = area_from_dict({**DUNEDIN, "lidar": {"source": "none"}, "council": ["dcc", "uoo"]})
    _fake_fetchers(monkeypatch, tmp_path)
    monkeypatch.setattr(pl, "load_council", lambda name: name)
    monkeypatch.setattr(
        pl,
        "fetch_councils",
        lambda *a, **k: (tmp_path / "c.gpkg", ["UoO"], ["council data (dcc) skipped: down"]),
    )
    src = pl.fetch_all(area, Workspace("c", tmp_path / "cache", tmp_path / "out"), lidar=False)
    assert "council data (dcc) skipped: down" in src.skipped
    assert "UoO" in src.credits
    ws = Workspace("c", tmp_path / "cache", tmp_path / "out")
    (ws.cache("landcover") / "nir.tif").write_text("stale", encoding="utf-8")
    seen: list[object] = []
    monkeypatch.setattr(pl, "sunlit_ndvi", lambda path, t, s: f"ndvi of {Path(path).name}")

    def mask(_grid: object, ndvi: object) -> Any:
        seen.append(ndvi)
        return np.zeros((1, 1))

    monkeypatch.setattr(pl, "water_mask", mask)
    monkeypatch.setattr(pl, "write_water_mask", lambda m, t, path: path)

    class Grid:
        transform = None
        returns = np.zeros((1, 1))

    grid: Any = Grid()
    src = pl.Sources(grid=grid)
    pl._water(ws, src)  # no landcover in this build: no NDVI, whatever is cached
    pl._water(ws, src)  # once per build
    assert seen == [None]

    # With landcover: NIR is fetched first and the water mask built before landcover.
    nir = tmp_path / "nir.tif"
    order: list[str] = []
    monkeypatch.setattr(pl, "fetch_dem", lambda *a, **k: tmp_path / "dsm.tif")

    def fetch_nir(*_a: object) -> Path:
        order.append("nir")
        return nir

    monkeypatch.setattr(pl, "landcover_nir", fetch_nir)

    def derive(*_a: object, **kw: Any) -> None:
        order.append(f"landcover water={kw['water'].name} use_nir={kw['use_nir']}")
        raise ValueError("stop here")

    monkeypatch.setattr(pl, "derive_landcover", derive)
    src = pl.Sources(grid=grid, aerial=tmp_path / "aerial.tif")
    pl._landcover(area_from_dict(DUNEDIN), ws, tmp_path / "dem.tif", src)
    assert order == ["nir", "landcover water=water.tif use_nir=True"]
    assert seen[-1] == "ndvi of nir.tif" and src.nir == nir


def test_paper_sizes_use_the_standards_m_per_mm() -> None:
    """B8: one m-per-mm for every stage, the same as the compliance tables."""
    from mapgen.area import STANDARDS
    from mapgen.features.compliance import TABLES

    for map_type, std in STANDARDS.items():
        for scale in std.scales:
            assert std.m_per_mm(scale) == TABLES[map_type].m_per_mm(scale)
    assert STANDARDS["forest"].m_per_mm(10000) == 15.0
    assert STANDARDS["sprint"].m_per_mm(3000) == 4.0  # ISSprOM 3.1: enlarged to 133 %


def test_report_names_the_maps_standard(tmp_path: Path) -> None:
    """B9: forest reports say ISOM 2017-2 and give the 1:10000 gap (0.4 mm = 6 m)."""
    from collections import Counter

    from mapgen.area import area_from_dict
    from mapgen.features.compliance import ComplianceReport
    from mapgen.features.rules import RuleReport
    from mapgen.omap.writer import WriteReport
    from mapgen.pipeline import write_report

    path = tmp_path / "report.md"
    forest = area_from_dict({**DUNEDIN, "map": "forest", "scale": 10000})
    write_report(
        path, forest, WriteReport(path), RuleReport(), [], Counter(), None, ComplianceReport(10000)
    )
    text = path.read_text(encoding="utf-8")
    assert "## Compliance (ISOM 2017-2 minimum sizes)" in text and "ISSprOM" not in text
    assert "## Narrow passages (< 6 m)" in text and "0.4 mm" not in text


def test_shelterbelts_never_hide_greens(monkeypatch: pytest.MonkeyPatch) -> None:
    """B12: belts (405, white) are found before the greens, so add_greens cuts them."""
    import mapgen.pipeline as pl
    from mapgen.features.model import MapFeature
    from mapgen.features.symbols import FOREST_CODES

    belt = MapFeature("405", box(0, 0, 100, 10), {"kind": "shelterbelt"}, ["belt"])
    monkeypatch.setattr(pl, "detect_shelterbelts", lambda grid, mapped: [belt])
    green = MapFeature("406", box(0, 0, 50, 10), {"source": "lidar"}, [])
    grid: Any = object()
    out = pl._greens_and_belts([], [green], grid, codes=FOREST_CODES, scale=15000)
    kept = next(f for f in out if f.symbol == "405")
    assert kept.geometry.equals(box(50, 0, 100, 10)) and kept.flags == ["belt"]
    assert any(f.symbol == "406" for f in out)


@pytest.mark.parametrize("dem_ok", [True, False])
def test_contours_from_the_dem_with_lidar_greens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dem_ok: bool
) -> None:
    """`contours: dem` runs pullauta on both; without a DEM it falls back to the lidar."""
    from shapely.geometry import box

    import mapgen.pipeline as pl
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace
    from mapgen.fetch.lidar import LidarFetch
    from mapgen.terrain.pullauta import PullautaOutputs

    area = area_from_dict({**DUNEDIN, "contours": "dem", "lidar": {"dataset": "NZ21_Dunedin"}})
    ws = Workspace("c", tmp_path / "cache", tmp_path / "out")
    _fake_fetchers(monkeypatch, tmp_path)
    if dem_ok:
        monkeypatch.setattr(pl, "fetch_dem", lambda *a, **k: tmp_path / "dem.tif")
    for name in ("hillshade", "steepness", "local_relief"):
        monkeypatch.setattr(pl, name, lambda dem, out: out)
    monkeypatch.setattr(pl, "dem_share", lambda *a: 1.0)
    monkeypatch.setattr(pl, "dem_to_xyz", lambda dem, out: out)
    monkeypatch.setattr(pl, "_landcover", lambda *a: None)
    monkeypatch.setattr(pl, "_lidar_grid", lambda *a: None)
    monkeypatch.setattr(pl, "_tool", lambda name: tmp_path / name)
    meta = tmp_path / "dataset.json"
    meta.write_text(json.dumps({"temporal_coverage": "2021"}), encoding="utf-8")
    monkeypatch.setattr(
        pl,
        "fetch_lidar",
        lambda a, w: LidarFetch([tmp_path / "t.laz"], "NZ21_Dunedin", meta, box(0, 0, 1, 1)),
    )

    class Points:
        laz = tmp_path / "points.laz"

    monkeypatch.setattr(pl, "prepare_points", lambda *a, **k: Points())

    def fake_pullauta(
        points: Path, w: object, exe: Path, ini: Path, folder: str = "pullauta"
    ) -> PullautaOutputs:
        run = tmp_path / folder
        return PullautaOutputs(run, {}, {"vegetation": run / f"{points.stem}.png"}, {}, run)

    monkeypatch.setattr(pl, "run_pullauta", fake_pullauta)
    monkeypatch.setattr(pl, "read_terrain", lambda o, a, w: o.workdir)
    src = pl.fetch_all(area, ws)
    assert src.vegetation == tmp_path / "pullauta" / "points.png"  # greens: always the lidar
    assert src.dem_contours is dem_ok
    assert src.terrain == tmp_path / ("pullauta-dem" if dem_ok else "pullauta")
    assert any(c.startswith("Elevation") for c in src.credits) is dem_ok
    assert any(c.startswith("Lidar 2021") for c in src.credits)


@pytest.mark.parametrize(("interval", "noted"), [(2.5, True), (5.0, False)])
def test_forest_report_and_map_state_the_contour_interval(
    tmp_path: Path, interval: float, noted: bool
) -> None:
    """ISOM 2.10 (2.5 m only on flat maps) and 2.13 (scale and interval on the map)."""
    import mapgen.pipeline as pl
    from mapgen.area import area_from_dict
    from mapgen.features.compliance import ComplianceReport

    area = area_from_dict(
        {"name": "f", "bbox": [0, 0, 1, 1], "map": "forest", "contour_interval_m": interval}
    )
    assert pl._map_facts(area) == f"ISOM 2017-2, 1:15000, contours {interval:g} m. "
    out = tmp_path / "report.md"
    pl.write_report(
        out, area, WriteReport(path=out), RuleReport(), [], Counter(),
        compliance=ComplianceReport(15000),
    )  # fmt: skip
    assert ("ISOM 2.10" in out.read_text(encoding="utf-8")) is noted


def test_missing_tool_error_says_what_to_do(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline, "locate", lambda spec: ToolStatus(spec, None, "missing"))
    with pytest.raises(RuntimeError, match="run `mapgen setup`, or set MAPGEN_LAS2LAS"):
        pipeline._tool("las2las")


def test_missing_lastools_stops_before_the_lidar_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace

    _fake_fetchers(monkeypatch, tmp_path)
    fetched: list[str] = []
    monkeypatch.setattr(pipeline, "fetch_lidar", lambda *a: fetched.append("lidar"))
    monkeypatch.setattr(
        pipeline,
        "locate",
        lambda spec: ToolStatus(spec, None if spec.name == "lasinfo" else tmp_path, "PATH"),
    )
    monkeypatch.setattr("mapgen.tools.lastools_gap", lambda: "macOS")
    area = area_from_dict({**DUNEDIN, "lidar": {"dataset": "NZ21_Dunedin"}})
    with pytest.raises(RuntimeError, match="maps from lidar do not work on macOS"):
        pipeline.fetch_all(area, Workspace("c", tmp_path / "cache", tmp_path / "out"))
    assert fetched == []

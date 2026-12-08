from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import LineString, box

from mapgen.features.rules import rules_from_list
from mapgen.pipeline import Sources, classify_sources, on_interval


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
        json.dumps({"sources": [{"end": "2023-01-08T11:00:00Z", "providers": providers}]})
    )
    assert _dem_credit(dem) == (
        "Elevation 2023: Otago Regional Council, Toitū Te Whenua LINZ (CC BY 4.0)"
    )


def test_fetch_all_without_elevation_skips_terrain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mapgen.pipeline as pl
    from mapgen.area import area_from_dict
    from mapgen.cache import Workspace

    area = area_from_dict({"name": "c", "bbox": [0, 0, 1, 1], "lidar": {"source": "none"}})
    ws = Workspace("c", tmp_path / "cache", tmp_path / "out")
    monkeypatch.setattr(pl, "fetch_osm", lambda a, w: tmp_path / "osm.gpkg")
    monkeypatch.setattr(pl, "fetch_buildings", lambda a, w: tmp_path / "lds.gpkg")
    monkeypatch.setattr(pl, "fetch_aerial", lambda a, w: tmp_path / "aerial.tif")

    def no_dem(a: object, w: object) -> Path:
        raise RuntimeError("no nz-elevation dem covers area c")

    monkeypatch.setattr(pl, "fetch_dem", no_dem)
    src = pl.fetch_all(area, ws, lidar=False)
    assert src.terrain is None and src.hillshade is None and src.osm is not None
    with pytest.raises(RuntimeError):  # lidar areas still need the DEM
        pl.fetch_all(area_from_dict({"name": "d", "bbox": [0, 0, 1, 1]}), ws)


def test_load_lds_layers(tmp_path: Path) -> None:
    from mapgen.pipeline import LdsLayer, load_lds_layers

    assert load_lds_layers(tmp_path / "none.yaml") == []
    cfg = tmp_path / "l.yaml"
    cfg.write_text("layers:\n  - {id: 50306, name: native_forest, columns: [name]}\n")
    assert load_lds_layers(cfg) == [LdsLayer(50306, "native_forest", ("name",))]
    cfg.write_text("layers:\n  - {id: 1, name: buildings}\n")
    with pytest.raises(ValueError):
        load_lds_layers(cfg)
    assert isinstance(load_lds_layers(), list)  # repo config parses

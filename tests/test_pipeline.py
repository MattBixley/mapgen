from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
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

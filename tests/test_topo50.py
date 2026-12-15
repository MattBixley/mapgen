from __future__ import annotations

from pathlib import Path
from typing import Any

import geopandas as gpd

from mapgen.area import area_from_dict
from mapgen.cache import Workspace
from mapgen.fetch.topo50 import export_topo50, load_topo50_layers

AREA = area_from_dict({"name": "t", "bbox": [0, 0, 100, 100], "buffer_m": 0})


def _feat(geom: dict[str, Any], **props: Any) -> dict[str, Any]:
    return {"type": "Feature", "properties": props, "geometry": geom}


DATA = {
    1: [  # road crossing the edge: clipped
        _feat({"type": "LineString", "coordinates": [[50, 50], [150, 50]]}, name="Main St")
    ],
    2: [],  # empty layer: no file
    3: [_feat({"type": "Point", "coordinates": [10, 10]}), _feat(None)],  # type: ignore[arg-type]
}


def test_export_topo50_writes_shapefiles(tmp_path: Path) -> None:
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    calls: list[tuple[int, tuple[float, ...]]] = []

    def fetcher(layer_id: int, bbox: tuple[float, float, float, float]) -> list[dict[str, Any]]:
        calls.append((layer_id, bbox))
        return DATA[layer_id]

    res = export_topo50(AREA, ws, {"roads": 1, "lakes": 2, "trees": 3}, fetcher=fetcher)
    assert res.counts == {"roads": 1, "trees": 1}
    assert sorted(p.name for p in res.folder.glob("*.shp")) == ["roads.shp", "trees.shp"]
    roads = gpd.read_file(res.folder / "roads.shp")
    assert roads.geometry[0].length == 50 and roads.crs.to_epsg() == 2193
    assert res.gpkg is not None and len(gpd.read_file(res.gpkg, layer="trees")) == 1
    assert calls[0][1] == (0.0, 0.0, 100.0, 100.0)


def test_mixed_geometry_split_and_nothing_found(tmp_path: Path) -> None:
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    mixed = [
        _feat({"type": "Point", "coordinates": [1, 1]}),
        _feat({"type": "LineString", "coordinates": [[1, 1], [2, 2]]}),
    ]
    res = export_topo50(AREA, ws, {"misc": 9}, fetcher=lambda i, b: mixed)
    assert sorted(p.name for p in res.folder.glob("*.shp")) == [
        "misc_linestring.shp",
        "misc_point.shp",
    ]
    none = export_topo50(AREA, ws, {"x": 1}, fetcher=lambda i, b: [])
    assert none.counts == {} and none.gpkg is None


def test_repo_layer_list() -> None:
    layers = load_topo50_layers()
    assert layers["road_centrelines"] == 50329 and len(layers) > 100


def test_failed_fetch_keeps_the_previous_export(tmp_path: Path) -> None:
    import pytest

    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    first = export_topo50(AREA, ws, {"roads": 1}, fetcher=lambda i, b: DATA[i])

    def down(layer_id: int, bbox: tuple[float, float, float, float]) -> list[dict[str, Any]]:
        raise RuntimeError("LDS WFS layer 1 failed: ConnectionError")

    with pytest.raises(RuntimeError):
        export_topo50(AREA, ws, {"roads": 1}, fetcher=down)
    assert (first.folder / "roads.shp").exists() and first.gpkg is not None and first.gpkg.exists()

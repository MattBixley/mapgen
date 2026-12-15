from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
from shapely.geometry import box

from mapgen.features.private import private_land

CRS = "EPSG:2193"


def _lds(tmp_path: Path, lots: list[tuple[str, str, object]]) -> Path:
    path = tmp_path / "lds.gpkg"
    gpd.GeoDataFrame(
        {"source": [s for s, _, _ in lots], "title_type": [t for _, t, _ in lots]},
        geometry=[g for _, _, g in lots],
        crs=CRS,
    ).to_file(path, layer="property")
    gpd.GeoDataFrame({"name": ["Park"]}, geometry=[box(200, 0, 230, 30)], crs=CRS).to_file(
        path, layer="reserves"
    )
    return path


def _osm(tmp_path: Path, polys: list[tuple[dict[str, str], object]]) -> Path:
    path = tmp_path / "osm.gpkg"
    gpd.GeoDataFrame(
        {"tags": [json.dumps(t) for t, _ in polys]}, geometry=[g for _, g in polys], crs=CRS
    ).to_file(path, layer="polygons")
    return path


LOTS = [
    ("NZ Unit of Property", "Freehold", box(0, 0, 20, 30)),  # house lot
    ("NZ Unit of Property", "Unit", box(20, 0, 40, 30)),  # neighbour: merges
    ("NZ Primary Parcels - Road", "Freehold", box(0, 30, 100, 40)),  # road
    ("NZ Unit of Property", None, box(50, 0, 70, 30)),  # no title
    ("NZ Unit of Property", "Freehold", box(100, 0, 200, 100)),  # 10 000 m2: too big
    ("NZ Unit of Property", "Freehold", box(205, 5, 225, 25)),  # inside a reserve
    ("NZ Unit of Property", "Freehold", box(300, 0, 320, 30)),  # not residential
]


def test_private_lots_become_merged_520(tmp_path: Path) -> None:
    osm = _osm(
        tmp_path,
        [
            ({"landuse": "residential"}, box(-10, -10, 260, 50)),
            ({"amenity": "school"}, box(0, 0, 1, 1)),
        ],
    )
    feats = private_land(_lds(tmp_path, LOTS), osm)  # type: ignore[arg-type]
    assert [f.symbol for f in feats] == ["520"]
    assert feats[0].geometry.equals(box(0, 0, 40, 30))
    assert feats[0].tags == {"source": "property"}


def test_without_residential_landuse_size_and_title_decide(tmp_path: Path) -> None:
    osm = _osm(tmp_path, [({"leisure": "park"}, box(290, -5, 330, 35))])
    feats = private_land(_lds(tmp_path, LOTS), osm)  # type: ignore[arg-type]
    assert sorted(round(f.geometry.area) for f in feats) == [1200]  # park lot excluded


def test_public_land_masks_and_share(tmp_path: Path) -> None:
    lots = [
        ("NZ Unit of Property", "Freehold", box(0, 0, 20, 30)),  # 10 % facility: kept
        ("NZ Unit of Property", "Freehold", box(100, 0, 120, 30)),  # 50 % OSM school: out
        ("NZ Primary Parcels - Hydro", "Freehold", box(200, 0, 220, 30)),  # hydro parcel
    ]
    lds = _lds(tmp_path, lots)
    gpd.GeoDataFrame({"name": ["Hall"]}, geometry=[box(0, 0, 2, 30)], crs=CRS).to_file(
        lds, layer="facilities"
    )
    osm = _osm(tmp_path, [({"amenity": "school"}, box(110, 0, 130, 30))])
    feats = private_land(lds, osm)
    assert [round(f.geometry.area) for f in feats] == [600]
    assert private_land(lds, osm, max_lot_m2=500) == []  # 600 m2 lots are too big


def test_lot_merge_gap_scales_with_the_map(tmp_path: Path) -> None:
    lots = [
        ("NZ Unit of Property", "Freehold", box(0, 0, 20, 30)),
        ("NZ Unit of Property", "Freehold", box(20.5, 0, 40, 30)),  # 0.5 m apart
    ]
    lds = _lds(tmp_path, lots)
    assert len(private_land(lds, None)) == 1  # 0.15 mm = 0.6 m at 1:4000: merged
    assert len(private_land(lds, None, scale=3000)) == 2  # 0.45 m at 1:3000: separate


def test_no_property_layer(tmp_path: Path) -> None:
    assert private_land(None, None) == []
    path = tmp_path / "lds.gpkg"
    gpd.GeoDataFrame({"x": [1]}, geometry=[box(0, 0, 1, 1)], crs=CRS).to_file(
        path, layer="buildings"
    )
    assert private_land(path, None) == []


def test_multi_part_titles_are_judged_per_part(tmp_path: Path) -> None:
    """B6: a title with a house-lot part in the map and a big part far away."""
    from shapely.geometry import MultiPolygon

    far_farm = box(1e6, 1e6, 1e6 + 1000, 1e6 + 1000)  # 100 ha, far outside the map
    title = MultiPolygon([box(0, 0, 20, 30), far_farm])
    lds = _lds(tmp_path, [("NZ Unit of Property", "Freehold", title)])
    feats = private_land(lds, None, extent=(-50.0, -50.0, 100.0, 100.0))
    assert len(feats) == 1 and feats[0].geometry.equals(box(0, 0, 20, 30))
    # Without an extent, the far part is a separate (too big) parcel; the lot stays.
    assert [f.geometry.area for f in private_land(lds, None)] == [600.0]


def test_private_land_defaults_off_on_forest_maps() -> None:
    from mapgen.area import area_from_dict

    base = {"name": "a", "bbox": [0, 0, 1, 1]}
    assert area_from_dict(base).private_land
    assert not area_from_dict({**base, "map": "forest"}).private_land
    assert area_from_dict({**base, "map": "forest", "private_land": True}).private_land

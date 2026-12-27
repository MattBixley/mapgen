from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import rasterio
from shapely.geometry import box

from mapgen.aids import AccessNote, access_notes, property_template


def _gpkg(tmp_path: Path) -> Path:
    path = tmp_path / "lds.gpkg"
    gpd.GeoDataFrame(
        {"source": ["NZ Property", "NZ Primary Parcels - Road"]},
        geometry=[box(10, 10, 20, 20), box(0, 0, 100, 5)],
        crs="EPSG:2193",
    ).to_file(path, layer="property")
    gpd.GeoDataFrame(
        {"name": ["Cromwell College", "Far School"], "use": ["School", "School"]},
        geometry=[box(0, 0, 30, 30), box(500, 500, 510, 510)],
        crs="EPSG:2193",
    ).to_file(path, layer="facilities")
    gpd.GeoDataFrame(
        {
            "name": ["Anderson Park"],
            "type": ["Recreation Reserve"],
            "reserve_purpose": [float("nan")],
        },
        geometry=[box(5, 5, 15, 15)],
        crs="EPSG:2193",
    ).to_file(path, layer="reserves")
    return path


def test_property_template_draws_private_boundaries_only(tmp_path: Path) -> None:
    out = property_template(_gpkg(tmp_path), (0, 0, 40, 40), tmp_path / "p.tif", 1.0)
    assert out is not None
    with rasterio.open(out) as src:
        assert src.count == 4 and src.crs.to_epsg() == 2193
        alpha = src.read(4)
    assert alpha[40 - 15, 10] == 255  # west edge of the private parcel
    assert alpha[40 - 15, 15] == 0  # inside it: transparent
    assert alpha[40 - 2, 50 % 40] == 0  # road parcel not drawn


def test_property_template_without_layer(tmp_path: Path) -> None:
    assert property_template(None, (0, 0, 1, 1), tmp_path / "p.tif") is None
    empty = tmp_path / "e.gpkg"
    gpd.GeoDataFrame({"x": [1]}, geometry=[box(0, 0, 1, 1)], crs="EPSG:2193").to_file(
        empty, layer="buildings"
    )
    assert property_template(empty, (0, 0, 1, 1), tmp_path / "p.tif") is None


def test_access_notes_inside_frame(tmp_path: Path) -> None:
    notes = access_notes(_gpkg(tmp_path), box(0, 0, 50, 50))
    assert notes == [
        AccessNote("facility", "Cromwell College", "School"),
        AccessNote("reserve", "Anderson Park", "Recreation Reserve"),
    ]
    assert access_notes(None, box(0, 0, 1, 1)) == []


def test_access_notes_crown_land(tmp_path: Path) -> None:
    path = tmp_path / "lds.gpkg"
    gpd.GeoDataFrame(
        {
            "land_use": ["Production Land", "Parks / Recreational", "Production Land"],
            "administered_under": ["Pastoral Legislation", "Land Act", "Land Act"],
            "purpose": [None, "Riverbed", "None"],
        },
        geometry=[box(0, 0, 10, 10), box(20, 20, 30, 30), box(900, 900, 910, 910)],
        crs="EPSG:2193",
    ).to_file(path, layer="crown_land")
    unnamed = "LINZ-managed Crown property (ask LINZ)"
    assert access_notes(path, box(0, 0, 50, 50)) == [
        AccessNote("Crown land", unnamed, "Parks / Recreational, Land Act, Riverbed"),
        AccessNote(
            "Crown land",
            unnamed,
            "Production Land, Pastoral Legislation, "
            "pastoral lease: permission from LINZ and the lessee",
        ),
    ]


def test_access_notes_quarries_and_rifle_ranges(tmp_path: Path) -> None:
    path = tmp_path / "lds.gpkg"
    here = [box(0, 0, 10, 10)]
    gpd.GeoDataFrame(
        {"name": [None], "status": ["disused"], "substance": ["gold"]},
        geometry=here,
        crs="EPSG:2193",
    ).to_file(path, layer="quarries")
    gpd.GeoDataFrame({"t50_fid": [1]}, geometry=here, crs="EPSG:2193").to_file(
        path, layer="rifle_ranges"
    )
    assert access_notes(path, box(0, 0, 50, 50)) == [
        AccessNote("quarry", "(unnamed)", "disused, gold"),
        AccessNote("rifle range (danger)", "closed when in use: ask the range", ""),
    ]

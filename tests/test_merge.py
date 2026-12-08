from __future__ import annotations

from shapely.geometry import LineString, Point, box

from mapgen.features.merge import add_greens, merge_landcover
from mapgen.features.model import MapFeature


def lc(symbol: str, geom: object, area: float = 0) -> MapFeature:
    return MapFeature(symbol, geom, {"source": "landcover", "area_m2": str(area)})


def test_landcover_areas_fill_only_gaps() -> None:
    mapped = [MapFeature("401", box(0, 0, 10, 10)), MapFeature("900", box(-50, -50, 50, 50))]
    grass = lc("501.5", box(5, 0, 20, 10))  # half covered by the mapped lawn
    sliver = lc("401", box(9, 0, 11, 10))  # 10 m2 left after cutting: dropped
    out = merge_landcover(mapped, [grass, sliver])
    added = out[len(mapped) :]
    assert len(added) == 1 and added[0].geometry.area == 100
    assert added[0].tags["source"] == "landcover"


def test_trees_thinned() -> None:
    mapped = [
        MapFeature("521", box(0, 0, 10, 10)),
        MapFeature("417", Point(50, 50), {"source": "council"}),
    ]
    trees = [
        lc("418", Point(30, 30), 15),  # small tree: dropped
        lc("417", Point(31, 31), 30),  # canopy too small
        lc("417", Point(5, 5), 80),  # inside a building
        lc("417", Point(52, 50), 80),  # duplicates council tree
        lc("417", Point(80, 80), 80),  # kept
    ]
    out = merge_landcover(mapped, trees)
    assert [f.geometry for f in out[2:]] == [Point(80, 80)]


def test_no_mapped_features_and_other_geometries() -> None:
    line = lc("306", LineString([(0, 0), (1, 1)]))
    out = merge_landcover([], [lc("405", box(0, 0, 20, 20)), lc("417", Point(0, 0), 60), line])
    assert [f.symbol for f in out] == ["405", "417", "306"]


def test_greens_cut_out_of_buildings_and_paved() -> None:
    mapped = [
        MapFeature("521", box(0, 0, 10, 10)),
        MapFeature("501.5", box(10, 0, 20, 10)),
        MapFeature("401", box(20, 0, 30, 10)),  # open land: green may overlap
    ]
    green = MapFeature("408", box(0, 0, 30, 10), {"source": "pullauta"}, ["f"])
    out = add_greens(mapped, [green])
    assert len(out) == 4 and out[3].geometry.equals(box(20, 0, 30, 10))
    assert out[3].flags == ["f"] and add_greens([], [green])[0].geometry.area == 300

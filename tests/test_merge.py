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


def test_greens_overlap_private_land() -> None:
    lot = MapFeature("520", box(0, 0, 10, 10))
    green = MapFeature("406", box(0, 0, 10, 10), {"source": "pullauta"})
    out = add_greens([lot], [green])
    assert [x.symbol for x in out] == ["520", "406"] and out[1].geometry.area == 100


def test_greens_never_cover_sand_rock_marsh_or_water() -> None:
    """features.md #13: GREEN_BLOCKERS includes 213, 214 and 308."""
    for symbol in ("213", "214", "308", "301", "210"):
        out = add_greens([MapFeature(symbol, box(0, 0, 10, 10))], [lc("406", box(0, 0, 20, 10))])
        assert out[1].geometry.equals(box(10, 0, 20, 10)), symbol


def test_fill_minimum_scales_with_the_map() -> None:
    piece = lc("401", box(0, 0, 4, 5))  # 20 m2: below 25 m2 at 1:4000, above 14 m2 at 1:3000
    assert merge_landcover([], [piece]) == []
    assert len(merge_landcover([], [piece], scale=3000)) == 1
    assert add_greens([], [lc("406", box(0, 0, 4, 5))]) == []
    assert len(add_greens([], [lc("406", box(0, 0, 4, 5))], scale=3000)) == 1


def test_forest_cut_where_green() -> None:
    forest = MapFeature("405", box(0, 0, 30, 10), {"source": "osm"})
    green = MapFeature("408", box(0, 0, 10, 10), {"source": "pullauta"})
    out = add_greens([forest], [green])
    assert [x.symbol for x in out] == ["405", "408"]
    assert out[0].geometry.equals(box(10, 0, 30, 10)) and out[1].geometry.area == 100

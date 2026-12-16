from __future__ import annotations

import json

import pytest
from shapely.geometry import LineString, Point, box

from mapgen.features.merge import merge_landcover
from mapgen.features.model import MapFeature
from mapgen.features.rules import classify, load_rules
from mapgen.features.water import add_sea, sea_polygon
from mapgen.resources import RULES_DIR

EXTENT = (0.0, 0.0, 100.0, 100.0)
# West to east along y=40: the sea (right-hand side) is to the south.
COAST = LineString([(-10, 40), (110, 40)])


def coast(geom: LineString) -> MapFeature:
    return MapFeature("301", geom, {"source": "osm", "natural": "coastline"})


def test_sea_is_on_the_right_of_the_coastline() -> None:
    sea = sea_polygon([COAST], EXTENT)
    assert sea.area == pytest.approx(4000)
    assert sea.contains(Point(50, 10)) and not sea.contains(Point(50, 90))
    flipped = sea_polygon([LineString(COAST.coords[::-1])], EXTENT)
    assert flipped.contains(Point(50, 90)) and flipped.area == pytest.approx(6000)


def test_sea_from_several_ways_and_a_bay() -> None:
    # Two ways meeting at (50, 40); together they cut a bay into the land.
    ways = [
        LineString([(-10, 20), (30, 20), (30, 60), (50, 60), (50, 40)]),
        LineString([(50, 40), (70, 40), (70, 20), (110, 20)]),
    ]
    sea = sea_polygon(ways, box(*EXTENT))
    assert sea.contains(Point(50, 5)) and sea.contains(Point(40, 50))
    assert not sea.contains(Point(10, 50)) and not sea.contains(Point(50, 90))


def test_no_sea_without_coastline_or_from_a_dangling_line() -> None:
    assert sea_polygon([], EXTENT).is_empty
    # Incomplete data: a coastline ending inside the extent does not flood it.
    assert sea_polygon([LineString([(-10, 40), (50, 40)])], EXTENT).is_empty


def test_island_ring_is_land() -> None:
    # OSM island coastlines run anticlockwise: the land is on the left (inside).
    island = LineString([(40, 10), (60, 10), (60, 30), (40, 30), (40, 10)])
    sea = sea_polygon([COAST, island], EXTENT)
    assert not sea.contains(Point(50, 20)) and sea.contains(Point(50, 5))
    assert sea.area == pytest.approx(4000 - 400)


def test_add_sea_replaces_coastline_lines() -> None:
    other = MapFeature("521", box(10, 60, 20, 70), {"source": "lds"})
    out = add_sea([other, coast(COAST)], EXTENT)
    assert out[0] is other
    assert [f.symbol for f in out] == ["521", "301"]
    assert out[1].geometry.geom_type == "Polygon" and out[1].flags
    assert add_sea([other], EXTENT) == [other]


def test_add_sea_keeps_coastline_without_a_sea_face() -> None:
    """B10: a dangling coastline gives no sea; the line stays, flagged."""
    from mapgen.features.water import NO_SEA_FLAG

    dangling = coast(LineString([(-10, 40), (50, 40)]))
    out = add_sea([dangling], EXTENT)
    assert [f.geometry for f in out] == [dangling.geometry]
    assert out[0].flags == [NO_SEA_FLAG] and out[0].tags == dangling.tags


def test_landcover_never_covers_the_sea() -> None:
    """review M1: bayfield's harbour came out as landcover 'paved'."""
    paved = MapFeature("501.5", box(0, 0, 100, 100), {"source": "landcover"}, ["paved?"])
    out = merge_landcover([coast(COAST)], [paved], extent=EXTENT)
    sea = [f for f in out if f.symbol == "301"]
    added = [f for f in out if f.symbol == "501.5"]
    assert len(sea) == 1 and sea[0].geometry.area == pytest.approx(4000)
    assert sum(f.geometry.area for f in added) == pytest.approx(6000)
    assert all(f.geometry.intersection(sea[0].geometry).area < 1e-6 for f in added)
    # Without an extent, the landcover's bounds are used.
    out = merge_landcover([coast(COAST)], [paved])
    assert any(f.symbol == "301" for f in out)
    assert not any(f.geometry.geom_type == "LineString" for f in out)


def test_osm_water_rules_make_sea_and_bay_water() -> None:
    rules = load_rules(RULES_DIR / "issprom2019.yaml")
    row = {"osm_id": "1", "tags": json.dumps({"natural": "coastline"})}
    feats, _ = classify(rules, "osm", "lines", [(row, COAST)])
    assert [f.symbol for f in feats] == ["301"] and feats[0].tags["natural"] == "coastline"
    sea = add_sea(feats, EXTENT)
    assert [f.geometry.geom_type for f in sea] == ["Polygon"]
    for tags in ({"natural": "bay"}, {"natural": "water"}):
        row = {"osm_id": "2", "tags": json.dumps(tags)}
        feats, _ = classify(rules, "osm", "polygons", [(row, box(0, 0, 10, 10))])
        assert [f.symbol for f in feats] == ["301"], tags

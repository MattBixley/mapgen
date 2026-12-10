from __future__ import annotations

import pytest
from shapely.geometry import LineString, MultiLineString, Point, box

from mapgen.features.clean import (
    clean,
    clip_to_extent,
    merge_touching,
    narrow_passages,
    prefer_lds_buildings,
    remove_terrain_on_structures,
)
from mapgen.features.model import MapFeature


def f(symbol: str, geom: object, source: str = "osm", flags: list[str] | None = None) -> MapFeature:
    return MapFeature(symbol, geom, {"source": source}, flags or [])


def test_clip_keeps_inside_cuts_crossing_drops_outside() -> None:
    feats = [
        f("518", LineString([(-5, 5), (5, 5)])),
        f("521", box(1, 1, 2, 2)),
        f("109", Point(50, 50)),
        f("101", MultiLineString([[(1, 1), (2, 2)], [(30, 30), (40, 40)]])),
    ]
    out = clip_to_extent(feats, (0, 0, 10, 10))
    assert [x.symbol for x in out] == ["518", "521", "101"]
    assert out[0].geometry.bounds == (0, 5, 5, 5)


def test_clip_drops_lower_dimension_slivers() -> None:
    # A polygon touching the frame only along an edge yields a line: drop it.
    out = clip_to_extent([f("521", box(10, 0, 12, 2))], (0, 0, 10, 10))
    assert out == []


def test_prefer_lds_buildings() -> None:
    feats = [
        f("521", box(0, 0, 10, 10), "lds"),
        f("521", box(1, 1, 9, 9), "osm"),  # duplicate: dropped
        f("521", box(20, 20, 25, 25), "osm"),  # OSM-only: kept
    ]
    out = prefer_lds_buildings(feats)
    assert [x.tags["source"] for x in out] == ["lds", "osm"]
    assert prefer_lds_buildings(feats[1:]) == feats[1:]


def test_merge_touching_buildings_keeps_wide_gaps() -> None:
    feats = [
        f("521", box(0, 0, 10, 10), flags=["a"]),
        f("521", box(10.3, 0, 20, 10)),  # 0.3 m gap: merged
        f("521", box(30, 0, 40, 10)),  # 10 m gap: separate
        f("401", box(0, 0, 50, 50)),
    ]
    out = merge_touching(feats, "521", 0.6)
    buildings = [x for x in out if x.symbol == "521"]
    assert len(buildings) == 2
    assert max(b.geometry.area for b in buildings) == pytest.approx(200)  # gap filled
    assert all(b.flags == ["a"] for b in buildings)
    assert any(x.symbol == "401" for x in out)
    assert merge_touching(feats[:1], "521", 0.6) == feats[:1]


def test_contours_cut_and_knolls_removed() -> None:
    feats = [
        f("521", box(4, -1, 6, 1)),
        f("501.5", box(20, 20, 30, 30)),
        f("101", LineString([(0, 0), (10, 0)])),
        f("109", Point(25, 25)),  # on paved area: removed
        f("109", Point(50, 50)),  # kept
    ]
    out = remove_terrain_on_structures(feats)
    contours = [x for x in out if x.symbol == "101"]
    assert len(contours) == 2 and all(
        not c.geometry.intersects(box(4.1, -1, 5.9, 1)) for c in contours
    )
    assert [x.geometry for x in out if x.symbol == "109"] == [Point(50, 50)]


def test_narrow_passages() -> None:
    feats = [
        f("521", box(0, 0, 10, 10)),
        f("518", LineString([(11, 0), (11, 10)])),  # 1 m from the building
        f("521", box(20, 0, 30, 10)),  # 9 m away: fine
        f("401", box(10.5, 0, 10.6, 1)),  # crossable: ignored
    ]
    found = narrow_passages(feats)
    assert len(found) == 1
    assert found[0].width_m == 1.0
    assert found[0].symbols == ("521", "518")
    assert found[0].location.x == 10.5
    assert narrow_passages(feats[:1]) == []


def test_clean_pipeline() -> None:
    feats = [
        f("521", box(0, 0, 10, 10), "lds"),
        f("521", box(0, 0, 10, 10), "osm"),
        f("521", box(11, 0, 20, 10), "lds"),
    ]
    out, problems = clean(feats, (-5, -5, 50, 50))
    assert len([x for x in out if x.symbol == "521"]) == 2
    assert len(problems) == 1 and problems[0].width_m == 1.0


def test_drop_duplicate_cliffs() -> None:
    from mapgen.features.clean import drop_duplicate_cliffs

    wall = f("515", LineString([(0, 0), (20, 0)]))
    along = MapFeature("201", LineString([(1, 1), (19, 1)]), {"source": "terrain"})
    away = MapFeature("201", LineString([(0, 10), (20, 10)]), {"source": "terrain"})
    osm_cliff = f("201", LineString([(1, 1), (19, 1)]))  # mapped by a person: kept
    out = drop_duplicate_cliffs([wall, along, away, osm_cliff])
    assert out == [wall, away, osm_cliff]
    assert drop_duplicate_cliffs([along]) == [along]


def test_simplify_no_entry() -> None:
    from mapgen.features.clean import simplify_no_entry

    garden = f("520", box(0, 0, 10, 10))
    path_inside = f("501.6", LineString([(1, 1), (9, 9)]))
    path_across = f("501.6", LineString([(-10, 5), (10, 5)]))  # half inside: kept
    bench = f("531", Point(5, 5))
    building = f("521", box(2, 2, 4, 4))
    lawn_part = f("401", box(5, 5, 15, 15))  # 25% inside: kept
    out = simplify_no_entry([garden, path_inside, path_across, bench, building, lawn_part])
    assert out == [garden, path_across, building, lawn_part]
    assert simplify_no_entry([path_inside]) == [path_inside]


def test_simplify_no_entry_keeps_edge_lines() -> None:
    from mapgen.features.clean import simplify_no_entry

    lot = f("520", box(0, 0, 10, 10))
    edge_fence = f("518", LineString([(0, 0), (10, 0)]))  # on the lot boundary: kept
    inner_fence = f("518", LineString([(2, 5), (8, 5)]))  # inside the yard: dropped
    assert simplify_no_entry([lot, edge_fence, inner_fence]) == [lot, edge_fence]


def test_repair_areas_fixes_bowtie() -> None:
    from shapely.geometry import Polygon

    from mapgen.features.clean import repair_areas

    bowtie = Polygon([(0, 0), (10, 10), (10, 0), (0, 10)])  # self-crossing
    assert not bowtie.is_valid
    line = f("518", LineString([(0, 0), (1, 1)]))
    out = repair_areas([f("521", bowtie), line, f("521", box(20, 0, 30, 10))])
    parts = [x for x in out if x.symbol == "521"]
    assert len(parts) == 3 and all(p.geometry.is_valid for p in parts)
    assert sum(p.geometry.area for p in parts[:2]) == 50 and line in out


def test_lidar_edge_lines_kept_within_two_metres() -> None:
    from mapgen.features.clean import simplify_no_entry

    lot = f("520", box(0, 0, 20, 20))
    near = MapFeature("515", LineString([(0, 1.5), (20, 1.5)]), {"source": "lidar"})
    osm_near = f("515", LineString([(0, 1.5), (20, 1.5)]))
    deep = MapFeature("515", LineString([(2, 10), (18, 10)]), {"source": "lidar"})
    assert simplify_no_entry([lot, near, osm_near, deep]) == [lot, near]


def test_simplify_no_entry_keeps_greens() -> None:
    from mapgen.features.clean import simplify_no_entry

    lot = f("520", box(0, 0, 10, 10))
    greens = [f(s, box(1, 1, 9, 9)) for s in ("406", "408", "410")]
    lawn = f("401", box(1, 1, 9, 9))
    assert simplify_no_entry([lot, *greens, lawn]) == [lot, *greens]

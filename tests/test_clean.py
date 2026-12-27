from __future__ import annotations

import pytest
from shapely.geometry import LineString, MultiLineString, Point, Polygon, box

from mapgen.features.clean import (
    clean,
    clip_to_extent,
    drop_duplicate_lines,
    merge_touching,
    narrow_passages,
    prefer_lds_buildings,
    remove_terrain_on_structures,
)
from mapgen.features.model import MapFeature
from mapgen.features.symbols import FOREST_CODES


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
    merged = max(buildings, key=lambda b: b.geometry.area)
    alone = min(buildings, key=lambda b: b.geometry.area)
    assert merged.flags == ["a"]
    assert alone is feats[2]  # touched nothing: passed through unchanged, no flag
    assert any(x.symbol == "401" for x in out)
    assert merge_touching(feats[:1], "521", 0.6) == feats[:1]


def test_merge_touching_keeps_tags_and_flags_per_part() -> None:
    """features.md #3: tags and flags of one building never spread to others."""
    a = MapFeature("521", box(0, 0, 10, 10), {"source": "lds", "building_id": "1"}, ["x"])
    b = MapFeature("521", box(10.2, 0, 20, 10), {"source": "osm", "osm_id": "7"}, [])
    far = MapFeature("521", box(100, 0, 110, 10), {"source": "lds", "building_id": "3"}, [])
    far2 = MapFeature("521", box(200, 0, 210, 10), {"source": "lds", "building_id": "4"}, ["y"])
    out = merge_touching([a, b, far, far2], "521", 0.6)
    assert far in out and far2 in out
    merged = [x for x in out if x not in (far, far2)]
    assert len(merged) == 1
    assert merged[0].flags == ["x"]
    assert merged[0].tags == {"source": "lds;osm", "building_id": "1", "osm_id": "7"}


def test_contours_cut_and_knolls_removed() -> None:
    feats = [
        f("521", box(4, -1, 6, 1)),
        f("501.5", box(20, 20, 30, 30)),
        f("101", LineString([(0, 0), (10, 0)])),
        f("109", Point(25, 25)),  # on paved area: removed
        f("109", Point(50, 50)),  # kept
    ]
    out = remove_terrain_on_structures(feats, codes=FOREST_CODES)
    contours = [x for x in out if x.symbol == "101"]
    assert len(contours) == 2 and all(
        not c.geometry.intersects(box(4.1, -1, 5.9, 1)) for c in contours
    )
    assert [x.geometry for x in out if x.symbol == "109"] == [Point(50, 50)]
    # ISSprOM 101: sprint contours run on through the building.
    sprint = remove_terrain_on_structures(feats)
    assert [x.geometry.length for x in sprint if x.symbol == "101"] == [10]
    assert [x.geometry for x in sprint if x.symbol == "109"] == [Point(50, 50)]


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


def test_lidar_rock_faces_are_lidar_lines() -> None:
    """B11: steep-rock 202 faces (source lidar-rock) along a mapped wall are duplicates."""
    from mapgen.features.clean import drop_duplicate_cliffs
    from mapgen.terrain.rock import SOURCE

    wall = f("515", LineString([(0, 0), (20, 0)]))
    face = MapFeature("202", LineString([(1, 1), (19, 1)]), {"source": SOURCE})
    assert drop_duplicate_cliffs([wall, face]) == [wall]


def test_lidar_retaining_walls_dropped_along_mapped_walls() -> None:
    """features.md #1: a 202 converted to 513.2 near a building still duplicates a 515."""
    from mapgen.features.clean import drop_duplicate_cliffs
    from mapgen.terrain.barriers import cliffs_to_retaining_walls

    house = f("521", box(0, 5, 10, 15), "lds")
    wall = f("515", LineString([(0, 0), (20, 0)]))
    step = MapFeature("202", LineString([(1, 0.5), (19, 0.5)]), {"source": "terrain"})
    out = drop_duplicate_cliffs(cliffs_to_retaining_walls([house, wall, step]))
    assert [x.symbol for x in out] == ["521", "515"]


def test_lidar_retaining_wall_never_suppresses_a_real_cliff() -> None:
    from mapgen.features.clean import drop_duplicate_cliffs

    retained = MapFeature("513.2", LineString([(0, 0), (20, 0)]), {"source": "terrain"})
    cliff = MapFeature("201", LineString([(0, 1), (20, 1)]), {"source": "terrain"})
    assert drop_duplicate_cliffs([retained, cliff]) == [retained, cliff]
    detected = MapFeature("515", LineString([(0, 0), (20, 0)]), {"source": "lidar"})
    assert drop_duplicate_cliffs([detected, cliff]) == [detected, cliff]


def test_narrow_passage_between_touching_features() -> None:
    """features.md #9: a fence touching a building at one end, 1 m off it further on."""
    building = f("521", box(0, 0, 10, 20))
    fence = f("518", LineString([(10, 0), (11, 0), (11, 20)]))
    found = narrow_passages([building, fence])
    assert len(found) == 1
    assert found[0].width_m == 1.0 and found[0].location.y > 1
    corner = f("518", LineString([(10, 5), (20, 5)]))  # meets the wall square on
    assert narrow_passages([building, corner]) == []


def test_each_pinch_is_reported() -> None:
    a = f("520", box(0, 0, 50, 10))
    b = f(
        "520",
        Polygon([(0, 11), (10, 11), (12, 20), (30, 20), (32, 11), (50, 11), (50, 30), (0, 30)]),
    )
    found = narrow_passages([a, b])
    assert len(found) == 2 and all(p.width_m == 1.0 for p in found)


def test_passage_width_scales_with_map_scale() -> None:
    feats = [f("521", box(0, 0, 10, 10)), f("521", box(11.4, 0, 20, 10))]  # 1.4 m
    assert len(narrow_passages(feats)) == 1  # 0.4 mm at 1:4000 = 1.6 m
    assert narrow_passages(feats, scale=3000) == []  # 1.2 m at 1:3000
    out, _ = clean([f("521", box(0, 0, 10, 10)), f("521", box(10.5, 0, 20, 10))], (-5, -5, 50, 50))
    assert len([x for x in out if x.symbol == "521"]) == 1  # 0.5 m < 0.6 m: merged
    out, _ = clean(
        [f("521", box(0, 0, 10, 10)), f("521", box(10.5, 0, 20, 10))], (-5, -5, 50, 50), scale=3000
    )
    assert len([x for x in out if x.symbol == "521"]) == 2  # 0.45 m at 1:3000: kept apart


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


def test_terrain_lines_get_the_lidar_edge_tolerance() -> None:
    """features.md #7: pullauta 202/513.2 are lidar lines too."""
    from mapgen.features.clean import simplify_no_entry

    lot = f("520", box(0, 0, 20, 20))
    near = MapFeature("513.2", LineString([(0, 1.5), (20, 1.5)]), {"source": "terrain"})
    deep = MapFeature("513.2", LineString([(2, 10), (18, 10)]), {"source": "terrain"})
    assert simplify_no_entry([lot, near, deep]) == [lot, near]


def test_simplify_no_entry_keeps_greens() -> None:
    from mapgen.features.clean import simplify_no_entry

    lot = f("520", box(0, 0, 10, 10))
    greens = [f(s, box(1, 1, 9, 9)) for s in ("406", "408", "410")]
    lawn = f("401", box(1, 1, 9, 9))
    assert simplify_no_entry([lot, *greens, lawn]) == [lot, *greens]


def test_drop_duplicate_lines() -> None:
    osm_track = f("505", LineString([(0, 0), (200, 0)]))
    near = f("504", LineString([(0, 10), (200, 10)]), "lds")  # 10 m off: duplicate
    far = f("504", LineString([(0, 60), (200, 60)]), "lds")  # 60 m off: kept
    partly = f("504", LineString([(150, 10), (400, 10)]), "lds")  # 50 of 250 m near: kept
    out = drop_duplicate_lines([osm_track, near, far, partly])
    assert out == [osm_track, far, partly]


def test_drop_duplicate_lines_by_group_and_source() -> None:
    line = LineString([(0, 0), (100, 0)])
    beside = LineString([(0, 5), (100, 5)])
    stream = f("305", beside, "lds")
    assert drop_duplicate_lines([f("305", line), stream]) == [f("305", line)]
    # a fence never removes a stream; LINZ lines never remove each other
    assert stream in drop_duplicate_lines([f("516", line), stream])
    assert stream in drop_duplicate_lines([f("305", line, "lds"), stream])
    # drains (306) use 15 m: a council drain 20 m away is another drain
    drain = f("306", LineString([(0, 20), (100, 20)]), "lds")
    assert drain in drop_duplicate_lines([f("306", line, "council"), drain])
    fence = f("516", beside, "lds")
    assert drop_duplicate_lines([f("513", line), fence]) == [f("513", line)]
    power = f("511", beside, "lds")
    assert drop_duplicate_lines([f("510", line), power]) == [f("510", line)]
    # railways are not paths
    track = f("504", beside, "lds")
    assert track in drop_duplicate_lines([f("509", line), track])


def test_clean_drops_topo50_duplicates() -> None:
    feats = [
        f("505", LineString([(0, 0), (40, 0)])),
        f("504", LineString([(0, 3), (40, 3)]), "lds"),
    ]
    out, _ = clean(feats, (-5, -5, 50, 50))
    assert [x.symbol for x in out] == ["505"]

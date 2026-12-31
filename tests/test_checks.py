"""Red rings for the objects to check in the field."""

from __future__ import annotations

from shapely.geometry import LineString, Point, Polygon, box

from mapgen.features.checks import CHECK_CODE, MERGE_MM, check_marks
from mapgen.features.model import MapFeature

M_PER_MM = 4.0  # 1:4000


def _wall(x: float, flag: str = "wall: passable?") -> MapFeature:
    return MapFeature("515", LineString([(x, 0), (x, 10)]), flags=[flag])


def test_only_flagged_objects_get_a_ring_on_the_object() -> None:
    bent = Polygon([(500, 0), (600, 0), (600, 10), (510, 10), (510, 100), (500, 100)])
    marks = check_marks(
        [_wall(0), MapFeature("401", box(0, 0, 9, 9)), MapFeature("501.5", bent, flags=["paved?"])],
        M_PER_MM,
    )
    assert [m.symbol for m in marks] == [CHECK_CODE] * 2
    assert marks[0].geometry.equals(Point(0, 5)) and marks[0].flags == ["wall: passable?"]
    assert bent.contains(marks[1].geometry)


def test_neighbours_share_a_ring_that_lists_each_reason_once() -> None:
    reach = MERGE_MM * M_PER_MM
    walls = [_wall(0), _wall(reach - 1), _wall(reach - 1, "gate: locked?"), _wall(reach + 1)]
    marks = check_marks(walls, M_PER_MM)
    assert [m.flags for m in marks] == [["wall: passable?", "gate: locked?"], ["wall: passable?"]]


def test_flags_that_every_object_of_a_kind_has_stay_in_the_report() -> None:
    green = MapFeature("406", box(0, 0, 50, 50), flags=["green from lidar density; runnability?"])
    tree = MapFeature("417", Point(200, 0), flags=["tree from lidar canopy; prominent?"])
    assert check_marks([green, tree], M_PER_MM) == []

"""Contours and courtyards around buildings and stairs (features/built.py)."""

from __future__ import annotations

import pytest
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry

from mapgen.features.built import (
    COURTYARD_FILLED,
    COURTYARD_OPEN,
    crop_contours,
    fill_courtyards,
    straighten_inside,
)
from mapgen.features.model import MapFeature


def f(symbol: str, geom: BaseGeometry) -> MapFeature:
    return MapFeature(symbol, geom, {"source": "test"}, [])


def test_wiggle_inside_a_building_is_straightened() -> None:
    line = LineString([(-10, 0), (0, 0), (5, 4), (10, 0), (20, 0)])
    (out,) = straighten_inside(line, box(0, -5, 10, 5))
    assert out.length == pytest.approx(30)
    assert out.coords[0] == (-10, 0) and out.coords[-1] == (20, 0)


def test_contour_ending_or_lying_in_a_building() -> None:
    house = box(0, -5, 10, 5)
    (out,) = straighten_inside(LineString([(-10, 0), (5, 0)]), house)
    assert out.length == pytest.approx(10)
    assert straighten_inside(LineString([(1, 0), (9, 0)]), house) == []


def test_straight_line_never_leaves_an_l_shaped_building() -> None:
    ell = box(0, 0, 30, 5).union(box(25, 0, 30, 30))
    line = LineString([(-5, 2), (27, 2), (27, 35)])
    (out,) = straighten_inside(line, ell)
    assert out.equals(line)


def test_closed_contour_stays_closed() -> None:
    ring = LineString([(0, 0), (20, 0), (20, 20), (0, 20), (0, 0)])
    for house in (box(15, 5, 25, 15), box(-5, -5, 5, 5)):  # away from, and over, its start
        (out,) = straighten_inside(ring, house)
        assert out.is_closed and out.is_simple


def test_contours_are_cut_at_stairs_and_small_landforms() -> None:
    contour = f("101", LineString([(0, 0), (60, 0)]))
    stairs = f("532.6", LineString([(20, -5), (20, 5)]))
    knoll = f("109", Point(45, 0))
    out = [x for x in crop_contours([contour, stairs, knoll], 4000) if x.symbol == "101"]
    assert len(out) == 3
    # 0.3 mm stairs + 0.105 mm contour + 0.15 mm gap = 2.22 m; knoll 0.375 mm: 2.52 m.
    assert out[0].geometry.length == pytest.approx(20 - 2.22)
    assert out[2].geometry.length == pytest.approx(15 - 2.52, abs=0.05)


def _block() -> Polygon:
    return Polygon(box(0, 0, 40, 40).exterior, [box(10, 10, 30, 30).exterior])


def test_closed_courtyard_is_part_of_the_building() -> None:
    lawn, shed = f("401", box(12, 12, 20, 20)), f("521", box(22, 22, 25, 25))
    contour = f("101", LineString([(12, 15), (28, 15)]))
    out = fill_courtyards([f("521", _block()), lawn, shed, contour])
    assert [x.symbol for x in out] == ["521", "101"]
    assert out[0].geometry.equals(box(0, 0, 40, 40)) and out[0].flags == [COURTYARD_FILLED]


def test_courtyard_with_a_mapped_way_in_stays_open() -> None:
    way = f("501.6", LineString([(-5, 20), (20, 20)]))
    out = fill_courtyards([f("521", _block()), way])
    assert out[0].geometry.equals(_block()) and out[0].flags == [COURTYARD_OPEN]
    # A path wholly inside shows no way in.
    inner = f("501.6", LineString([(12, 20), (20, 20)]))
    assert fill_courtyards([f("521", _block()), inner])[0].flags == [COURTYARD_FILLED]

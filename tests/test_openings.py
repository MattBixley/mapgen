"""Gates and openings in barriers (features/openings.py)."""

from __future__ import annotations

import pytest
from shapely.geometry import LineString, Point, box
from shapely.geometry.base import BaseGeometry

from mapgen.features.model import MapFeature
from mapgen.features.openings import narrow_openings, place_crossings


def f(symbol: str, geom: BaseGeometry, source: str = "osm") -> MapFeature:
    return MapFeature(symbol, geom, {"source": source}, [])


def test_gate_turns_along_its_fence() -> None:
    fence = f("518", LineString([(0, 0), (0, 20)]))
    out = place_crossings([fence, f("519", Point(0, 10))])
    assert abs(out[1].rotation_deg) == pytest.approx(90)


def test_osm_gate_without_a_fence_is_dropped_council_gate_kept() -> None:
    assert place_crossings([f("519", Point(0, 0))]) == []
    council = f("519", Point(0, 0), "council")
    assert place_crossings([council]) == [council]


def test_narrow_openings() -> None:
    left = f("518", LineString([(0, 0), (10, 0)]))
    right = f("516", LineString([(13, 0), (30, 0)]))  # 3 m: 0.75 mm at 1:4000
    (gap,) = narrow_openings([left, right])
    assert gap.width_m == 3.0 and gap.symbols == ("518", "516")
    assert gap.location.equals(Point(11.5, 0))
    # An end on a building is no opening, and 4 m is wide enough.
    assert narrow_openings([left, right, f("521", box(10, -5, 12, 5))]) == []
    assert narrow_openings([left, f("516", LineString([(14.1, 0), (30, 0)]))]) == []

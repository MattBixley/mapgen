"""ISOM 2017-2 minimum sizes for forest maps (features/compliance.py)."""

from __future__ import annotations

from collections import Counter
from itertools import pairwise

import pytest
from shapely.geometry import LineString, box
from shapely.geometry.base import BaseGeometry

from mapgen.features.compliance import (
    ISOM_AREA_RULES,
    ISOM_LENGTH_RULES,
    TABLES,
    check_compliance,
)
from mapgen.features.model import MapFeature


def f(symbol: str, geom: BaseGeometry) -> MapFeature:
    return MapFeature(symbol, geom, {"source": "test"}, [])


def test_isom_tables_are_consistent() -> None:
    for code, rule in ISOM_AREA_RULES.items():
        assert rule.min_area_mm2 > 0, code
        assert (rule.action == "convert") == (rule.to is not None), code
    for code, line in ISOM_LENGTH_RULES.items():
        assert line.min_length_mm > 0, code
        assert (line.action == "convert") == (line.to is not None), code


@pytest.mark.parametrize("scale", [10000, 15000])
def test_isom_footprint_is_the_same_at_both_scales(scale: int) -> None:
    # 1:10000 enlarges symbols to 150 %, so 1 spec mm is 15 m on the ground at both.
    assert TABLES["forest"].m_per_mm(scale) == 15.0
    # Building minimum 0.5 x 0.5 mm = 7.5 x 7.5 m.
    out, report = check_compliance([f("521", box(0, 0, 7, 7))], scale, map_type="forest")
    assert out[0].symbol == "521.1" and report.converted == Counter({"521 -> 521.1": 1})
    out, _ = check_compliance([f("521", box(0, 0, 8, 8))], scale, map_type="forest")
    assert out[0].symbol == "521"


def test_sprint_tables_by_default_and_for_3000() -> None:
    assert TABLES["sprint"].m_per_mm(3000) == 4.0  # enlarged to 133 %
    # 401: ISSprOM drops below 0.5 mm² (8 m² at 1:4000); ISOM below 0.55 x 0.55 mm (68 m²).
    patch = box(0, 0, 5, 5)  # 25 m²
    assert check_compliance([f("401", patch)], 4000)[0] != []
    assert check_compliance([f("401", patch)], 15000, map_type="forest")[0] == []


def test_isom_paths_and_fences() -> None:
    short_path = LineString([(0, 0), (60, 0)])  # 505 needs 4.25 mm = 64 m when isolated
    out, report = check_compliance([f("505", short_path)], 15000, map_type="forest")
    assert out == [] and report.dropped == Counter({"505": 1})
    # A short impassable fence is kept and flagged, with the ISOM name in the flag.
    out, report = check_compliance(
        [f("518", LineString([(0, 0), (10, 0)]))], 10000, map_type="forest"
    )
    assert report.flagged == Counter({"518": 1})
    assert out[0].flags == ["compliance: isolated line below ISOM minimum length"]
    # A short fence touching a wall is not isolated.
    out, _ = check_compliance(
        [f("516", LineString([(0, 0), (5, 0)])), f("515", LineString([(5, 0), (5, 100)]))],
        15000,
        map_type="forest",
    )
    assert [x.symbol for x in out] == ["516", "515"]


def _chain(symbol: str, lengths: list[float]) -> list[MapFeature]:
    ends = [sum(lengths[:i]) for i in range(len(lengths) + 1)]
    return [f(symbol, LineString([(a, 0), (b, 0)])) for a, b in pairwise(ends)]


@pytest.mark.parametrize(
    ("symbol", "lengths"),
    [("505", [60, 60, 60]), ("504", [90, 5, 90]), ("305", [14] * 10), ("509", [50, 50])],
)
def test_split_lines_are_measured_as_one(symbol: str, lengths: list[float]) -> None:
    """OSM splits ways at junctions; each piece alone is under the minimum."""
    out, report = check_compliance(_chain(symbol, lengths), 10000, map_type="forest")
    assert len(out) == len(lengths) and not report.dropped


def test_short_networks_and_unrelated_neighbours_are_still_isolated() -> None:
    out, _ = check_compliance(_chain("505", [20, 20]), 10000, map_type="forest")
    assert out == []  # 40 m in all: under the 64 m minimum
    # A stream crossing a path does not join it.
    stream = f("305", LineString([(10, -100), (10, 100)]))
    out, _ = check_compliance([*_chain("505", [20]), stream], 10000, map_type="forest")
    assert [x.symbol for x in out] == ["305"]


def test_short_path_joining_mid_line_or_paved_area_is_kept() -> None:
    spur = f("505", LineString([(50, 0), (50, 20)]))
    track = f("504", LineString([(0, 0), (200, 0)]))
    paved = f("501.1", box(0, -50, 200, 0))
    for other in (track, paved):
        out, _ = check_compliance([spur, other], 10000, map_type="forest")
        assert [x.symbol for x in out] == ["505", other.symbol]


def test_isom_short_cliff_becomes_point() -> None:
    out, report = check_compliance(
        [f("201", LineString([(0, 0), (5, 0)]))], 15000, map_type="forest"
    )
    assert out[0].symbol == "201.1" and out[0].geometry.geom_type == "Point"
    assert report.converted == Counter({"201 -> 201.1": 1})


def test_unknown_map_type() -> None:
    with pytest.raises(KeyError):
        check_compliance([], 4000, map_type="trail")


# --- ISOM 2017-2 Revision 6 (docs/research/isom2017-2-review.md) ---------------


def test_rev6_minimum_sizes() -> None:
    assert ISOM_AREA_RULES["709"].min_area_mm2 == 9.0 and ISOM_AREA_RULES["709"].min_width_mm == 3.0
    assert ISOM_AREA_RULES["522"].min_width_mm == 0.4
    assert ISOM_AREA_RULES["307"].min_width_mm == 0.8
    assert ISOM_LENGTH_RULES["108"].min_length_mm == 0.7
    # A 40 x 40 m closed area is under 3 x 3 mm (45 m), a 50 x 50 m one is not.
    for side, flagged in ((40, True), (50, False)):
        out, _ = check_compliance([f("709", box(0, 0, side, side))], 15000, map_type="forest")
        assert bool(out[0].flags) is flagged
    ruin, _ = check_compliance([f("523", box(0, 0, 11, 11))], 15000, map_type="forest")
    assert ruin[0].symbol == "523.1"
    wall, _ = check_compliance([f("106", LineString([(0, 0), (50, 0)]))], 15000, map_type="forest")
    assert wall[0].symbol == "105"


def test_open_form_lines_need_two_dashes() -> None:
    """103: two dashes (4.2 mm = 63 m) when open, 1.1 mm (16.5 m) when closed."""
    lines = [f("103", LineString([(0, y), (n, y)])) for y, n in ((0, 60), (50, 64))]
    ring = f("103", LineString(box(0, 100, 15, 115).exterior.coords))
    out, report = check_compliance([*lines, ring], 10000, map_type="forest")
    assert [x.geometry.length for x in out] == [64, 60]
    assert report.dropped == Counter({"103": 1})


def _ring(symbol: str, w: float, h: float, x: float = 0, **tags: str) -> MapFeature:
    return MapFeature(symbol, LineString(box(x, 0, x + w, h).exterior.coords), tags, [])


def test_small_contour_rings_are_dropped_and_counted() -> None:
    """101: knolls are at least 13.5 x 9 m outside the line, depressions 16.5 x 10.5 m."""
    knoll = _ring("101", 12, 8)
    small = _ring("101", 8, 6, x=100)
    narrow = _ring("102", 14, 5, x=200)
    pit = _ring("101", 12, 8, x=300, depression="True")
    big_pit = _ring("101", 15, 9, x=400, depression="True")
    rings = [knoll, small, narrow, pit, big_pit]
    out, report = check_compliance(rings, 15000, map_type="forest")
    assert [x.geometry.bounds[0] for x in out] == [0, 400]
    assert sum(report.dropped.values()) == 3
    assert "109/110" in "\n".join(report.markdown())
    # ISSprOM has no such rule.
    assert len(check_compliance(rings, 4000)[0]) == 5

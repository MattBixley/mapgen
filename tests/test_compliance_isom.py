"""ISOM 2017-2 minimum sizes for forest maps (features/compliance.py)."""

from __future__ import annotations

from collections import Counter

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
    assert TABLES["sprint"].m_per_mm(3000) == 3.0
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


def test_isom_short_cliff_becomes_point() -> None:
    out, report = check_compliance(
        [f("201", LineString([(0, 0), (5, 0)]))], 15000, map_type="forest"
    )
    assert out[0].symbol == "201.1" and out[0].geometry.geom_type == "Point"
    assert report.converted == Counter({"201 -> 201.1": 1})


def test_unknown_map_type() -> None:
    with pytest.raises(KeyError):
        check_compliance([], 4000, map_type="trail")

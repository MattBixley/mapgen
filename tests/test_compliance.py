from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
from shapely.geometry import LineString, MultiPolygon, Point, box
from shapely.geometry.base import BaseGeometry

from mapgen.area import Area
from mapgen.features.compliance import (
    AREA_RULES,
    FLAG_AREA,
    FLAG_LENGTH,
    FLAG_STAIRS,
    FLAG_UNDERPASS,
    FLAG_WIDTH,
    LENGTH_RULES,
    ComplianceReport,
    check_compliance,
)
from mapgen.features.model import MapFeature
from mapgen.features.rules import RuleReport
from mapgen.omap.writer import WriteReport
from mapgen.pipeline import write_report

SCALE = 4000  # 1 mm = 4 m, 1 mm² = 16 m²


def f(symbol: str, geom: BaseGeometry, flags: list[str] | None = None) -> MapFeature:
    return MapFeature(symbol, geom, {"source": "test"}, flags or [])


def run(*feats: MapFeature) -> tuple[list[MapFeature], ComplianceReport]:
    return check_compliance(list(feats), SCALE)


def test_rule_tables_are_consistent() -> None:
    for code, rule in AREA_RULES.items():
        assert rule.min_area_mm2 > 0, code
        assert (rule.action == "convert") == (rule.to is not None), code
    for code, line in LENGTH_RULES.items():
        assert line.min_length_mm > 0, code
        assert (line.action == "convert") == (line.to is not None), code


def test_small_building_becomes_minimum_size_point() -> None:
    small = box(0, 0, 3, 1)  # 3 m² < 4 m²
    out, report = check_compliance([f("521", small)], SCALE)
    assert len(out) == 1
    assert out[0].symbol == "521.1"
    assert out[0].geometry.geom_type == "Point"
    assert out[0].geometry.equals(small.centroid)
    assert out[0].rotation_deg in (0.0, 180.0, -180.0)  # along the long (x) side
    assert out[0].tags["mapgen:compliance"] == "from 521"
    assert report.converted == Counter({"521 -> 521.1": 1})


def test_large_building_kept_narrow_one_flagged() -> None:
    ok = box(0, 0, 5, 5)
    thin = box(10, 0, 11.5, 20)  # 30 m² but only 1.5 m wide (< 2 m)
    out, report = run(f("521", ok), f("521", thin))
    assert [x.symbol for x in out] == ["521", "521"]
    assert out[0].flags == []
    assert out[1].flags == [FLAG_WIDTH]
    assert report.flagged == Counter({"521": 1})


def test_small_open_land_dropped_and_large_kept() -> None:
    out, report = run(f("401", box(0, 0, 2, 3)), f("401", box(10, 10, 13, 13)))
    assert len(out) == 1 and out[0].geometry.area == 9
    assert report.dropped == Counter({"401": 1})
    assert report.features_in == 2 and report.features_out == 1


def test_small_no_entry_sliver_dropped() -> None:
    out, report = run(f("520", box(0, 0, 1, 1), ["existing"]))
    assert out == [] and report.dropped == Counter({"520": 1})


def test_small_impassable_vegetation_is_kept_and_flagged() -> None:
    out, report = run(f("410", box(0, 0, 1, 1), ["existing"]))
    assert out[0].symbol == "410"
    assert out[0].flags == ["existing", FLAG_AREA]
    assert report.flagged == Counter({"410": 1})


def test_multipolygon_parts_checked_separately() -> None:
    geom = MultiPolygon([box(0, 0, 10, 10), box(20, 20, 21, 21)])
    out, report = run(f("408", geom))
    assert len(out) == 1 and out[0].geometry.area == 100
    assert report.dropped == Counter({"408": 1})


def test_short_impassable_fence_becomes_wall_unless_joined() -> None:
    out, report = run(f("518", LineString([(0, 0), (10, 0)])))  # 10 m < 12 m
    assert out[0].symbol == "515"
    assert out[0].geometry.length == 10
    assert report.converted == Counter({"518 -> 515": 1})
    # One OSM fence split into two short ways stays 518 throughout.
    a = f("518", LineString([(0, 0), (10, 0)]))
    b = f("518", LineString([(10, 0), (20, 0)]))
    paved = f("501.5", box(-5, -5, 30, 5))  # paved edges don't count as joins
    out, _ = run(a, b)
    assert [x.symbol for x in out] == ["518", "518"]
    out, _ = run(f("518", LineString([(0, 0), (10, 0)])), paved)
    assert out[0].symbol == "515"


def test_short_cliff_becomes_minimum_size_point_with_tags_kept_right() -> None:
    out, report = run(f("201", LineString([(0, 0), (0, 3)])))  # 3 m < 3.6 m, drawn north
    assert out[0].symbol == "201.1"
    assert out[0].geometry.equals(Point(0, 1.5))
    assert out[0].rotation_deg == pytest.approx(270.0)
    assert report.converted == Counter({"201 -> 201.1": 1})


def test_isolated_short_fence_dropped_connected_kept() -> None:
    building = f("521", box(0, 0, 10, 10))
    joined = f("516", LineString([(10.3, 5), (15, 5)]))  # 4.7 m, ends 0.3 m from the building
    lonely = f("516", LineString([(50, 50), (55, 50)]))
    out, report = run(building, joined, lonely)
    assert [x.symbol for x in out] == ["521", "516"]
    assert out[1].geometry.coords[0] == (10.3, 5)
    assert report.dropped == Counter({"516": 1})


def test_isolated_short_impassable_line_flagged() -> None:
    out, report = run(f("529", LineString([(0, 0), (5, 0)])))
    assert out[0].flags == [FLAG_LENGTH]
    assert report.flagged == Counter({"529": 1})


def test_features_on_frame_edge_and_unruled_symbols_untouched() -> None:
    frame = box(0, 0, 100, 100)
    edge = f("401", box(0, 0, 1, 1))  # tiny, but cut by the frame
    tree = f("417", Point(50, 50))
    path = f("501.6", LineString([(50, 50), (51, 50)]))
    out, report = check_compliance([edge, tree, path], SCALE, frame)
    assert out == [edge, tree, path]
    assert sum(report.dropped.values()) == 0


def test_1_3000_keeps_the_1_4000_footprints() -> None:
    """ISSprOM 3.1: 1:3000 is the 1:4000 map enlarged, so 0.5 mm² stays 8 m²."""
    for scale in (3000, 4000):
        assert check_compliance([f("401", box(0, 0, 2, 3))], scale)[0] == []
        assert len(check_compliance([f("401", box(0, 0, 3, 3))], scale)[0]) == 1


def test_report_markdown_and_write_report(tmp_path: Path) -> None:
    _, report = run(f("521", box(0, 0, 1, 1)), f("401", box(5, 5, 6, 6)))
    md = "\n".join(report.markdown())
    assert "Features 2 -> 1" in md
    assert "521 -> 521.1: 1" in md
    assert "Narrow passages" in md
    path = tmp_path / "report.md"
    area = Area(name="t", bbox=(0, 0, 100, 100))
    write_report(
        path, area, WriteReport(tmp_path / "x.omap"), RuleReport(), [], Counter(), None, report
    )
    text = path.read_text(encoding="utf-8")
    assert "## Compliance (ISSprOM 2019-2 minimum sizes)" in text
    assert "## Printing" in text
    assert "150 lpi" in text and "75 %" in text and "PrintTech" in text


def test_scattered_trees_too_small_become_the_plain_area() -> None:
    """402, 404 and 501.3 below 100 m² or too thin: shown as 401, 403 and 501."""
    for code, plain in (("402", "401"), ("404", "403"), ("501.3", "501.5")):
        for patch in (box(0, 0, 9, 9), box(0, 0, 5, 40)):  # 81 m²; 200 m² but 5 m wide
            out, report = run(f(code, patch))
            assert [x.symbol for x in out] == [plain]
            assert out[0].geometry.equals(patch)
            assert report.converted == Counter({f"{code} -> {plain}": 1})
        assert run(f(code, box(0, 0, 12, 12)))[0][0].symbol == code
    # The plain area has a minimum of its own.
    assert run(f("404", box(0, 0, 3, 3)))[0] == []


def test_thin_ground_cover_dropped_but_barriers_and_paving_flagged() -> None:
    assert run(f("401", box(0, 0, 1, 40)))[0] == []  # 1.0 m < 0.3 mm (1.2 m)
    assert run(f("403", box(0, 0, 1.5, 40)))[0] == []  # Rev 6: 0.4 mm (1.6 m)
    for code, width in (("501.5", 1.2), ("301", 1.0), ("520", 0.9), ("411", 1.5), ("410", 0.9)):
        out, _ = run(f(code, box(0, 0, width, 40)))
        assert [x.symbol for x in out] == [code] and out[0].flags == [FLAG_WIDTH], code


def test_revision_6_lengths() -> None:
    def symbols(code: str, metres: float) -> list[str]:
        return [x.symbol for x in run(f(code, LineString([(0, 0), (metres, 0)])))[0]]

    assert symbols("201", 4.0) == ["201.1"] and symbols("201", 4.5) == ["201"]  # 1.1 mm
    assert symbols("202", 4.0) == [] and symbols("202", 4.5) == ["202"]
    assert symbols("513.2", 5.0) == [] and symbols("513.2", 6.0) == ["513.2"]  # 1.4 mm
    assert symbols("509.1", 15.0) == [] and symbols("510", 14.0) == []


def test_short_stream_piece_in_a_network_is_kept() -> None:
    """OSM cuts streams at culverts and tag changes: a 3 m piece is not a 3 m stream."""
    long = f("305", LineString([(0, 0), (50, 0)]))
    piece = f("305", LineString([(50, 0), (53, 0)]))
    assert len(run(long, piece)[0]) == 2
    assert run(piece)[0] == []


def test_short_stairs_and_underpasses_are_flagged() -> None:
    line = LineString([(0, 0), (2, 0)])
    assert run(f("532.6", line))[0][0].flags == [FLAG_STAIRS]
    assert run(f("512.2", line))[0][0].flags == [FLAG_UNDERPASS]
    assert run(f("532.6", LineString([(0, 0), (5, 0)])))[0][0].flags == []


def test_gigantic_boulder_minimum() -> None:
    assert run(f("206", box(0, 0, 3, 3)))[0][0].symbol == "205"  # 9 m² < 12 m²
    assert run(f("206", box(0, 0, 4, 4)))[0][0].symbol == "206"

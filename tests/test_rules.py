from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from shapely.geometry import LineString, MultiLineString, Point, box

from mapgen.features.rules import classify, load_rules, row_properties, rules_from_list
from mapgen.resources import RULES_DIR

RULES = rules_from_list(
    [
        {
            "source": "osm",
            "layer": "lines",
            "when": {"barrier": "fence"},
            "symbol": "518",
            "flags": ["fence?"],
        },
        {
            "source": "osm",
            "layer": "lines",
            "when": {"highway": ["footway", "path"], "surface": "!asphalt"},
            "symbol": "505.1",
        },
        {
            "source": "osm",
            "layer": "lines",
            "when": {"highway": "*"},
            "symbol": "501.6",
            "min_length_m": 2,
        },
        {
            "source": "osm",
            "layer": "lines",
            "when": {"railway": None, "power": "line"},
            "symbol": "511",
        },
        {"source": "osm", "layer": "points", "when": {"amenity": "bench"}, "symbol": None},
        {"source": "lds", "layer": "*", "symbol": "521", "min_area_m2": 2, "keep_tags": ["use"]},
        {"source": "osm", "layer": "lines", "when": {"oneway": True}, "symbol": "999"},
    ]
)

LINE = LineString([(0, 0), (10, 0)])


def osm(tags: dict[str, str], **cols: Any) -> dict[str, Any]:
    return {"osm_id": "1", "tags": json.dumps(tags), **cols}


def run(source: str, layer: str, rows: list[tuple[dict[str, Any], Any]]) -> Any:
    return classify(RULES, source, layer, rows)


def test_first_match_wins_and_flags_copied() -> None:
    feats, rep = run("osm", "lines", [(osm({"barrier": "fence", "highway": "x"}), LINE)])
    assert feats[0].symbol == "518"
    assert feats[0].flags == ["fence?"]
    assert feats[0].tags == {"source": "osm", "osm_id": "1"}
    assert rep.mapped["518"] == 1


@pytest.mark.parametrize(
    ("tags", "symbol"),
    [
        ({"highway": "path"}, "505.1"),  # "!asphalt" matches an absent tag
        ({"highway": "path", "surface": "asphalt"}, "501.6"),
        ({"highway": "service"}, "501.6"),  # "*" = any value
        ({"power": "line"}, "511"),  # null = absent
        ({"oneway": "yes"}, "999"),  # YAML true becomes "yes"
    ],
)
def test_conditions(tags: dict[str, str], symbol: str) -> None:
    feats, _ = run("osm", "lines", [(osm(tags), LINE)])
    assert [f.symbol for f in feats] == [symbol]


def test_absent_condition_rejects_present_tag() -> None:
    feats, rep = run("osm", "lines", [(osm({"power": "line", "railway": "rail"}), LINE)])
    assert feats == []
    assert rep.unmapped["osm/lines railway=rail"] == 1


def test_drop_unmapped_and_size_limits() -> None:
    rows = [
        (osm({"amenity": "bench"}), Point(0, 0)),
        (osm({"shop": "x"}), Point(0, 0)),
        (osm({"amenity": "bench"}), Point()),  # empty geometry ignored
    ]
    feats, rep = run("osm", "points", rows)
    assert feats == []
    assert rep.dropped["osm/points amenity=bench"] == 1
    assert rep.unmapped["osm/points shop=x"] == 1
    feats, rep = run("osm", "lines", [(osm({"highway": "service"}), LineString([(0, 0), (1, 0)]))])
    assert feats == [] and rep.dropped["501.6 below 2.0 m"] == 1


def test_lds_columns_and_min_area() -> None:
    rows: list[tuple[dict[str, Any], Any]] = [
        ({"building_id": 7, "use": "Unknown", "x": float("nan")}, box(0, 0, 3, 3)),
        ({"building_id": 8}, box(0, 0, 1, 1)),
    ]
    feats, rep = run("lds", "buildings", rows)
    assert [f.tags for f in feats] == [{"source": "lds", "building_id": "7", "use": "Unknown"}]
    assert rep.dropped["521 below 2.0 m2"] == 1


def test_row_properties_merges_tags_over_columns() -> None:
    props = row_properties({"highway": "a", "tags": json.dumps({"highway": "b"}), "n": None})
    assert props == {"highway": "b"}


def test_report_merge() -> None:
    _, a = run("osm", "lines", [(osm({"barrier": "fence"}), LINE)])
    _, b = run("osm", "lines", [(osm({"barrier": "fence"}), LINE)])
    a.merge(b)
    assert a.mapped["518"] == 2


def test_bad_rules_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="rule 0"):
        rules_from_list([{"source": "osm", "layer": "x"}])
    p = tmp_path / "r.yaml"
    p.write_text("- 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="rules"):
        load_rules(p)


def test_repo_rules_file_loads_and_covers_core_symbols() -> None:
    rules = load_rules(RULES_DIR / "issprom2019.yaml")
    symbols = {r.symbol for r in rules}
    assert {"521", "518", "515", "532.6", "501.5", "401", "301"} <= symbols
    cases = [
        ("lines", {"highway": "steps"}, "532.6"),
        ("lines", {"barrier": "wall"}, "515"),
        ("polygons", {"amenity": "parking"}, "501.5"),
        ("polygons", {"landuse": "residential"}, None),
        ("points", {"amenity": "bench"}, None),
    ]
    for layer, tags, expected in cases:
        geom = {"lines": LINE, "polygons": box(0, 0, 10, 10), "points": Point(0, 0)}[layer]
        feats, _ = classify(rules, "osm", layer, [(osm(tags), geom)])
        assert [f.symbol for f in feats] == ([expected] if expected else []), tags


@pytest.mark.parametrize(
    ("height", "expected"),
    [("15.0", ["417"]), ("25", ["417"]), ("4.0", []), ("", []), ("tall", [])],
)
def test_numeric_conditions(height: str, expected: list[str]) -> None:
    rules = rules_from_list(
        [
            {"source": "c", "layer": "t", "when": {"HEIGHT": ">=15"}, "symbol": "417"},
            {"source": "c", "layer": "t", "when": {"HEIGHT": "<0"}, "symbol": "x"},
            {"source": "c", "layer": "t", "when": {"HEIGHT": ">100"}, "symbol": "y"},
            {"source": "c", "layer": "t", "when": {"HEIGHT": "<=-1"}, "symbol": "z"},
        ]
    )
    row = {"HEIGHT": height} if height else {}
    feats, _ = classify(rules, "c", "t", [(row, Point(0, 0))])
    assert [f.symbol for f in feats] == expected


def test_continue_rules_add_flags_and_report_catch_alls() -> None:
    rules = rules_from_list(
        [
            {
                "source": "o",
                "layer": "l",
                "when": {"access": "private"},
                "continue": True,
                "flags": ["private?"],
            },
            {
                "source": "o",
                "layer": "l",
                "when": {"bridge": "yes"},
                "continue": True,
                "flags": ["bridge?"],
            },
            {
                "source": "o",
                "layer": "l",
                "when": {"highway": "path"},
                "symbol": "505.1",
                "flags": ["path"],
            },
            {"source": "o", "layer": "l", "when": {"highway": "x"}, "symbol": None},
            {"source": "o", "layer": "l", "symbol": None, "report": True},
        ]
    )
    row = {"highway": "path", "access": "private", "bridge": "yes"}
    feats, _ = classify(rules, "o", "l", [(row, LINE)])
    assert feats[0].flags == ["path", "private?", "bridge?"]
    feats, rep = classify(rules, "o", "l", [({"highway": "x"}, LINE), ({"natural": "y"}, LINE)])
    assert feats == []
    assert rep.dropped == {"o/l highway=x": 1}  # explicit drop: on purpose
    assert rep.unmapped == {"o/l natural=y": 1}  # catch-all with report: a rule gap
    # Only continue rules match: unmapped, and their flags go nowhere.
    _, rep = classify(rules[:2], "o", "l", [({"access": "private"}, LINE)])
    assert rep.unmapped == {"o/l (no main tag)": 1}


def test_size_limits_apply_per_part() -> None:
    """features.md #18: a short part of a multi-line is dropped on its own."""
    rules = rules_from_list([{"source": "t", "layer": "c", "symbol": "202", "min_length_m": 2}])
    multi = MultiLineString([[(0, 0), (10, 0)], [(0, 5), (1, 5)]])
    feats, rep = classify(rules, "t", "c", [({}, multi)])
    assert [f.geometry.length for f in feats] == [10]
    assert rep.dropped["202 below 2.0 m"] == 1


def _repo(layer: str, tags: dict[str, str], geom: Any = None) -> list[Any]:
    rules = load_rules(RULES_DIR / "issprom2019.yaml")
    if geom is None:
        geom = {"lines": LINE, "polygons": box(0, 0, 10, 10), "points": Point(0, 0)}[layer]
    feats, _ = classify(rules, "osm", layer, [(osm(tags), geom)])
    return feats


def test_area_with_barrier_keeps_its_barrier_line() -> None:
    """features.md #14: a fenced pitch tagged on one closed way keeps its fence."""
    square = box(0, 0, 20, 20)
    feats = _repo("polygons", {"leisure": "pitch", "barrier": "fence"}, square)
    assert sorted(f.symbol for f in feats) == ["401", "518"]
    fence = next(f for f in feats if f.symbol == "518")
    assert fence.geometry.geom_type == "LineString" and fence.geometry.length == 80
    assert fence.tags == {"source": "osm", "osm_id": "1"}
    # A bare fenced area (area=yes) is still a fence.
    feats = _repo("polygons", {"barrier": "fence", "area": "yes"}, square)
    assert [f.symbol for f in feats] == ["518"]
    # A hedge area is 411 itself; a building's outline is the building edge.
    assert [f.symbol for f in _repo("polygons", {"barrier": "hedge", "area": "yes"})] == ["411"]
    assert [f.symbol for f in _repo("polygons", {"building": "yes", "barrier": "wall"})] == ["521"]


REPO_CASES: list[tuple[str, dict[str, str], str | None, str]] = [
    # (layer, tags, symbol, text expected in one of the flags, or "")
    # features.md #5 / M7: tracks are 2 m whatever their surface
    ("lines", {"highway": "track", "surface": "gravel"}, "505.2", ""),
    ("lines", {"highway": "track"}, "505.2", ""),
    ("lines", {"highway": "track", "surface": "asphalt"}, "501.7", ""),
    ("lines", {"highway": "path", "surface": "gravel"}, "505.1", ""),
    ("lines", {"highway": "footway"}, "501.6", ""),
    # features.md #6 / M8: indoor, other levels, tunnels
    ("lines", {"highway": "corridor"}, None, ""),
    ("lines", {"highway": "footway", "indoor": "yes"}, None, ""),
    ("lines", {"highway": "footway", "level": "1"}, None, ""),
    ("lines", {"highway": "footway", "level": "-1"}, None, ""),
    ("lines", {"highway": "footway", "level": "0"}, "501.6", ""),
    ("lines", {"highway": "steps", "tunnel": "yes"}, "512.2", "underpass"),
    ("lines", {"highway": "residential", "tunnel": "yes"}, None, ""),
    ("lines", {"highway": "footway", "tunnel": "building_passage"}, "501.6", "building"),
    ("lines", {"highway": "footway", "bridge": "yes"}, "501.6", "bridge"),
    # M9: sidewalks, crossings, driveways, private access, culverts
    ("lines", {"highway": "footway", "footway": "sidewalk"}, None, ""),
    ("lines", {"highway": "footway", "footway": "crossing"}, None, ""),
    ("lines", {"highway": "cycleway", "cycleway": "sidewalk"}, None, ""),
    ("lines", {"highway": "service", "service": "driveway"}, "501.8", "driveway"),
    ("lines", {"highway": "footway", "access": "private"}, "501.6", "private"),
    ("lines", {"waterway": "drain", "tunnel": "culvert"}, None, ""),
    ("lines", {"waterway": "stream", "tunnel": "yes"}, None, ""),
    ("lines", {"waterway": "drain"}, "306", ""),
    # new rules (review section 4)
    ("lines", {"waterway": "weir"}, "515", "weir"),
    ("lines", {"man_made": "embankment"}, "104", "bank"),
    ("lines", {"natural": "tree_row"}, "410.1", "tree row"),
    ("lines", {"man_made": "pier"}, "501.7", "pier"),
    ("lines", {"man_made": "pipeline", "location": "overground"}, "529", "pipeline"),
    ("lines", {"man_made": "pipeline", "location": "overhead"}, "528", "pipeline"),
    ("lines", {"man_made": "pipeline"}, None, ""),
    ("lines", {"natural": "coastline"}, "301", ""),
    ("lines", {"highway": "motorway"}, "501.19", ""),
    ("points", {"leisure": "picnic_table"}, "531", "picnic"),
    ("points", {"natural": "shrub"}, "418", "bush"),
    ("points", {"power": "pole"}, None, ""),
    ("polygons", {"man_made": "bridge"}, "501.5", "bridge"),
    ("polygons", {"man_made": "pier"}, "501.5", "pier"),
    ("polygons", {"natural": "shingle"}, "210", "shingle"),
    ("polygons", {"man_made": "planter"}, "520", ""),
    ("polygons", {"natural": "shrubbery"}, "520", "shrubbery"),
    ("polygons", {"golf": "green"}, "401", ""),
    ("polygons", {"natural": "bay"}, "301", ""),
    ("polygons", {"natural": "water"}, "301", "crossable"),
    ("polygons", {"water": "pond"}, "301", "crossable"),
    ("polygons", {"leisure": "swimming_pool"}, "301", "pool"),
    ("polygons", {"leisure": "swimming_pool", "indoor": "yes"}, None, ""),
    # M3: site boundaries are not map features; pitches and lawns are
    ("polygons", {"leisure": "park"}, None, ""),
    ("polygons", {"leisure": "common"}, None, ""),
    ("polygons", {"leisure": "recreation_ground"}, None, ""),
    ("polygons", {"landuse": "recreation_ground"}, None, ""),
    ("polygons", {"leisure": "pitch"}, "401", ""),
    ("polygons", {"landuse": "grass"}, "401", ""),
    # features.md #10: playground matches the council rule
    ("polygons", {"leisure": "playground"}, "501.5", "playground"),
    ("polygons", {"leisure": "garden"}, "520", ""),
    # ISSprOM 2019-2 Rev 6 review
    ("points", {"barrier": "gate"}, "519", "open on race day"),
    ("points", {"barrier": "gate", "locked": "yes"}, None, ""),
    ("points", {"barrier": "gate", "access": "private"}, None, ""),
    ("points", {"barrier": "kissing_gate"}, "519", "opening"),
    ("points", {"barrier": "bollard"}, None, ""),
    ("points", {"historic": "memorial", "memorial": "plaque"}, None, ""),
    ("points", {"historic": "memorial"}, "526", ""),
    ("points", {"tourism": "artwork", "artwork_type": "mural"}, None, ""),
    ("points", {"tourism": "artwork", "artwork_type": "statue"}, "526", "sculpture"),
    ("points", {"tourism": "artwork"}, "531", "artwork"),
    ("lines", {"highway": "steps", "step_count": "2"}, None, ""),
    ("lines", {"highway": "steps", "step_count": "12", "width": "3"}, "532.8", "stairs"),
    ("lines", {"highway": "steps", "width": "4"}, "532.9", "stairs"),
    ("lines", {"highway": "steps", "width": "about 4"}, "532.6", "stairs"),
    ("lines", {"highway": "footway", "width": "2"}, "501.7", ""),
    ("lines", {"highway": "cycleway", "width": "3"}, "501.8", ""),
    ("lines", {"highway": "footway", "width": "1.5"}, "501.6", ""),
    ("lines", {"highway": "path", "width": "0.5"}, "506", ""),
    ("lines", {"highway": "path", "surface": "gravel", "width": "2"}, "505.2", ""),
    ("lines", {"highway": "path", "surface": "asphalt", "width": "3"}, "501.8", ""),
    ("lines", {"highway": "path", "trail_visibility": "bad"}, "507", "less distinct"),
    ("lines", {"barrier": "wall", "height": "2"}, "515", "1.5 m"),
    ("lines", {"barrier": "wall", "height": "0.8"}, "513.1", "low wall"),
    ("lines", {"barrier": "wall"}, "515", "513.1"),
    ("lines", {"barrier": "retaining_wall", "height": "2.5"}, "515", "1.5 m"),
    ("lines", {"barrier": "retaining_wall", "height": "0.4"}, "501.1", ""),
    ("lines", {"barrier": "retaining_wall", "height": "1"}, "513.2", "passable"),
    ("polygons", {"amenity": "fountain"}, "301", "fountain"),
    ("polygons", {"man_made": "storage_tank"}, "521", ""),
    ("polygons", {"railway": "platform"}, "501.5", "platform"),
    ("polygons", {"landuse": "orchard"}, "413", "rows"),
    ("polygons", {"landuse": "vineyard"}, "414", "rows"),
]


@pytest.mark.parametrize(("layer", "tags", "symbol", "flag"), REPO_CASES)
def test_repo_rules_table(layer: str, tags: dict[str, str], symbol: str | None, flag: str) -> None:
    feats = _repo(layer, tags)
    assert [f.symbol for f in feats] == ([symbol] if symbol else [])
    if flag:
        assert any(flag in x for x in feats[0].flags), feats[0].flags


def test_playground_symbol_and_flag_match_council() -> None:
    rules = load_rules(RULES_DIR / "issprom2019.yaml")
    o = _repo("polygons", {"leisure": "playground"})
    c, _ = classify(rules, "council", "x", [({"cls": "playground"}, box(0, 0, 9, 9))])
    assert (o[0].symbol, o[0].flags) == (c[0].symbol, c[0].flags)


def test_repo_catch_alls_report_rule_gaps() -> None:
    """W8: rows only a catch-all reaches show under "Unmapped source features"."""
    rules = load_rules(RULES_DIR / "issprom2019.yaml")
    sq = box(0, 0, 9, 9)
    rows = [(osm({"man_made": "thing"}), sq), (osm({"leisure": "x"}), sq)]
    _, rep = classify(rules, "osm", "polygons", rows)
    assert rep.unmapped == {"osm/polygons man_made=thing": 1, "osm/polygons leisure=x": 1}
    _, rep = classify(rules, "osm", "polygons", [(osm({"landuse": "residential"}), sq)])
    assert rep.dropped["osm/polygons landuse=residential"] == 1


def test_yaml_yes_inside_a_list_means_yes(tmp_path: Path) -> None:
    """A bare `yes` in a YAML list is a bool; it must still match the OSM value "yes"."""
    p = tmp_path / "r.yaml"
    p.write_text(
        "rules:\n  - {source: o, layer: l, when: {tunnel: [yes, culvert]}, symbol: x}\n",
        encoding="utf-8",
    )
    feats, _ = classify(load_rules(p), "o", "l", [({"tunnel": "yes"}, LINE)])
    assert [f.symbol for f in feats] == ["x"]

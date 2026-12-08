from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from shapely.geometry import LineString, Point, box

from mapgen.features.rules import classify, load_rules, row_properties, rules_from_list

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
    assert rep.unmapped["osm/lines (no main tag)"] == 1


def test_drop_unmapped_and_size_limits() -> None:
    rows = [
        (osm({"amenity": "bench"}), Point(0, 0)),
        (osm({"shop": "x"}), Point(0, 0)),
        (osm({"amenity": "bench"}), Point()),  # empty geometry ignored
    ]
    feats, rep = run("osm", "points", rows)
    assert feats == []
    assert rep.dropped["osm/points amenity=bench"] == 1
    assert rep.unmapped["osm/points (no main tag)"] == 1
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
    p.write_text("- 1\n")
    with pytest.raises(ValueError, match="rules"):
        load_rules(p)


def test_repo_rules_file_loads_and_covers_core_symbols() -> None:
    rules = load_rules(Path("rules/issprom2019.yaml"))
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

"""Forest-map rules (rules/isom2017.yaml): OSM tag cases, mirroring the sprint table."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from shapely.geometry import LineString, Point, box

from mapgen.features.rules import classify, load_rules

RULES = load_rules(Path("rules/isom2017.yaml"))
LINE = LineString([(0, 0), (10, 0)])


def _osm(tags: dict[str, str]) -> dict[str, Any]:
    return {"osm_id": "1", "tags": json.dumps(tags)}


def _repo(layer: str, tags: dict[str, str], geom: Any = None) -> list[Any]:
    if geom is None:
        geom = {"lines": LINE, "polygons": box(0, 0, 10, 10), "points": Point(0, 0)}[layer]
    feats, _ = classify(RULES, "osm", layer, [(_osm(tags), geom)])
    return feats


ISOM_CASES: list[tuple[str, dict[str, str], str | None, str]] = [
    # (layer, tags, symbol, text expected in one of the flags, or "")
    # tracks are vehicle tracks whatever their surface; sealed ones are roads
    ("lines", {"highway": "track", "surface": "gravel"}, "504", ""),
    ("lines", {"highway": "track"}, "504", ""),
    ("lines", {"highway": "track", "surface": "asphalt"}, "503", ""),
    ("lines", {"highway": "path", "surface": "gravel"}, "505", ""),
    ("lines", {"highway": "path"}, "506", "distinctness"),
    ("lines", {"highway": "footway"}, "505", ""),
    # indoor, other levels, tunnels
    ("lines", {"highway": "corridor"}, None, ""),
    ("lines", {"highway": "footway", "indoor": "yes"}, None, ""),
    ("lines", {"highway": "footway", "level": "1"}, None, ""),
    ("lines", {"highway": "footway", "level": "-1"}, None, ""),
    ("lines", {"highway": "footway", "level": "0"}, "505", ""),
    ("lines", {"highway": "steps", "tunnel": "yes"}, "512", "underpass"),
    ("lines", {"highway": "residential", "tunnel": "yes"}, None, ""),
    ("lines", {"highway": "footway", "tunnel": "building_passage"}, "505", "building"),
    ("lines", {"highway": "footway", "bridge": "yes"}, "505", "bridge"),
    ("lines", {"highway": "footway", "covered": "yes"}, "505", "canopy"),
    # sidewalks, crossings, driveways, private access, culverts
    ("lines", {"highway": "footway", "footway": "sidewalk"}, None, ""),
    ("lines", {"highway": "footway", "footway": "crossing"}, None, ""),
    ("lines", {"highway": "cycleway", "cycleway": "sidewalk"}, None, ""),
    ("lines", {"highway": "service", "service": "driveway"}, "503", "driveway"),
    ("lines", {"highway": "footway", "access": "private"}, "505", "private"),
    ("lines", {"highway": "path", "foot": "no"}, "506", "foot=no"),
    ("lines", {"waterway": "drain", "tunnel": "culvert"}, None, ""),
    ("lines", {"waterway": "stream", "tunnel": "yes"}, None, ""),
    ("lines", {"waterway": "stream", "location": "underground"}, None, ""),
    ("lines", {"waterway": "drain"}, "306", ""),
    ("lines", {"waterway": "river"}, None, ""),
    # new tags
    ("lines", {"waterway": "weir"}, "515", "weir"),
    ("lines", {"waterway": "dam"}, "515", "dam"),
    ("lines", {"man_made": "embankment"}, "104", "bank"),
    ("lines", {"natural": "earth_bank"}, "104", "bank"),
    ("lines", {"natural": "tree_row"}, "410.4", "tree row"),
    ("lines", {"man_made": "pier"}, "505", "pier"),
    ("lines", {"man_made": "breakwater"}, "515", "breakwater"),
    ("lines", {"man_made": "pipeline", "location": "overground"}, "529", "pipeline"),
    ("lines", {"man_made": "pipeline", "location": "overhead"}, "528", "pipeline"),
    ("lines", {"man_made": "pipeline"}, None, ""),
    ("lines", {"natural": "coastline"}, "301", ""),
    ("lines", {"highway": "motorway"}, "502", ""),
    ("lines", {"highway": "steps"}, "532", "stairs"),
    ("lines", {"barrier": "hedge"}, "410.4", "hedge"),
    ("points", {"leisure": "picnic_table"}, "531", "picnic"),
    ("points", {"natural": "shrub"}, "418", "bush"),
    ("points", {"amenity": "fountain"}, "311", ""),
    ("points", {"amenity": "restaurant"}, None, ""),
    ("points", {"playground": "swing"}, None, ""),
    ("points", {"power": "pole"}, None, ""),
    ("polygons", {"man_made": "bridge"}, "501.1", "bridge"),
    ("polygons", {"man_made": "pier"}, "501.1", "pier"),
    ("polygons", {"natural": "shingle"}, "210", "shingle"),
    ("polygons", {"man_made": "planter"}, "520", ""),
    ("polygons", {"natural": "shrubbery"}, "520", "shrubbery"),
    ("polygons", {"golf": "green"}, "401", ""),
    ("polygons", {"golf": "fairway"}, "401", ""),
    ("polygons", {"golf": "bunker"}, "213", ""),
    ("polygons", {"natural": "bay"}, "301", ""),
    ("polygons", {"natural": "water"}, "301", "crossable"),
    ("polygons", {"water": "pond"}, "301", "crossable"),
    ("polygons", {"leisure": "swimming_pool"}, "301", "pool"),
    ("polygons", {"leisure": "swimming_pool", "indoor": "yes"}, None, ""),
    ("polygons", {"indoor": "room"}, None, ""),
    # site boundaries are not map features; pitches and lawns are
    ("polygons", {"leisure": "park"}, None, ""),
    ("polygons", {"leisure": "common"}, None, ""),
    ("polygons", {"leisure": "recreation_ground"}, None, ""),
    ("polygons", {"landuse": "recreation_ground"}, None, ""),
    ("polygons", {"leisure": "pitch"}, "401", ""),
    ("polygons", {"landuse": "grass"}, "401", ""),
    ("polygons", {"landuse": "meadow"}, "403", "meadow"),
    # playground matches the council rule
    ("polygons", {"leisure": "playground"}, "501.1", "playground"),
    ("polygons", {"leisure": "garden"}, "520", ""),
]


@pytest.mark.parametrize(("layer", "tags", "symbol", "flag"), ISOM_CASES)
def test_isom_rules_table(layer: str, tags: dict[str, str], symbol: str | None, flag: str) -> None:
    feats = _repo(layer, tags)
    assert [f.symbol for f in feats] == ([symbol] if symbol else [])
    if flag:
        assert any(flag in x for x in feats[0].flags), feats[0].flags


def test_isom_playground_symbol_and_flag_match_council() -> None:
    o = _repo("polygons", {"leisure": "playground"})
    c, _ = classify(RULES, "council", "x", [({"cls": "playground"}, box(0, 0, 9, 9))])
    assert (o[0].symbol, o[0].flags) == (c[0].symbol, c[0].flags)


def test_isom_area_with_barrier_keeps_its_barrier_line() -> None:
    """A fenced pitch tagged on one closed way keeps its fence (516 on forest maps)."""
    feats = _repo("polygons", {"leisure": "pitch", "barrier": "fence"}, box(0, 0, 20, 20))
    assert sorted(f.symbol for f in feats) == ["401", "516"]
    fence = next(f for f in feats if f.symbol == "516")
    assert fence.geometry.geom_type == "LineString" and fence.geometry.length == 80


def test_isom_catch_alls_report_rule_gaps() -> None:
    sq = box(0, 0, 9, 9)
    rows = [(_osm({"man_made": "thing"}), sq), (_osm({"leisure": "x"}), sq)]
    _, rep = classify(RULES, "osm", "polygons", rows)
    assert rep.unmapped == {"osm/polygons man_made=thing": 1, "osm/polygons leisure=x": 1}
    _, rep = classify(RULES, "osm", "polygons", [(_osm({"landuse": "residential"}), sq)])
    assert rep.dropped["osm/polygons landuse=residential"] == 1
    _, rep = classify(RULES, "osm", "lines", [(_osm({"highway": "busway"}), LINE)])
    assert rep.unmapped == {"osm/lines highway=busway": 1}
    _, rep = classify(RULES, "osm", "points", [(_osm({"man_made": "thing"}), Point(0, 0))])
    assert rep.unmapped == {"osm/points man_made=thing": 1}

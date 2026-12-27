"""Forest-map rules (rules/isom2017.yaml): OSM tag cases, mirroring the sprint table."""

from __future__ import annotations

import json
from typing import Any

import pytest
from shapely.geometry import LineString, Point, box

from mapgen.features.rules import classify, load_rules
from mapgen.resources import RULES_DIR

RULES = load_rules(RULES_DIR / "isom2017.yaml")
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
    ("lines", {"highway": "track", "tracktype": "grade1"}, "503", "all-weather"),
    ("lines", {"highway": "track", "tracktype": "grade3"}, "504", ""),
    ("lines", {"highway": "path", "trail_visibility": "bad"}, "507", "hard to see"),
    ("lines", {"highway": "path", "trail_visibility": "good"}, "506", ""),
    # ISOM 2017-2 Rev. 6 review
    ("lines", {"aerialway": "chair_lift"}, "510", ""),
    ("lines", {"man_made": "cutline"}, "508", "cut line"),
    ("lines", {"man_made": "dyke"}, "105", "stopbank"),
    ("lines", {"barrier": "ditch"}, "108", "ditch"),
    ("lines", {"barrier": "retaining_wall"}, "513.2", "retaining"),
    ("points", {"natural": "cave_entrance"}, "203.1", "203.2"),
    ("points", {"natural": "sinkhole"}, "111", "steep"),
    ("points", {"man_made": "adit"}, "203.1", "203.2"),
    ("points", {"man_made": "cairn"}, "526", ""),
    ("points", {"man_made": "survey_point"}, "526", "survey"),
    ("points", {"man_made": "windpump"}, "525", "windmill"),
    ("points", {"historic": "ruins"}, "523.1", "ruin"),
    ("points", {"waterway": "waterfall"}, "313", "201"),
    ("points", {"natural": "rock"}, "204", "boulder"),
    ("points", {"barrier": "stile"}, "519", "stile"),
    ("points", {"barrier": "gate"}, None, ""),
    ("polygons", {"building": "ruins"}, "523", "ruin"),
    ("polygons", {"building": "yes", "ruins": "yes"}, "523", "ruin"),
    ("polygons", {"building": "yes", "historic": "ruins"}, "521", ""),
    ("polygons", {"natural": "scree"}, "210", "211"),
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


TOPO50 = "Topo50 1:50k position ±22 m: check"
AREA = box(0, 0, 10, 10)
LDS_CASES: list[tuple[str, dict[str, str], Any, str | None, str]] = [
    # (layer, attributes, geometry, symbol, text expected in another flag, or "")
    ("streams", {}, LINE, "305", "crossable"),
    ("river_areas", {}, AREA, "301", "302"),
    ("lakes", {}, AREA, "301", ""),
    ("ponds", {}, AREA, "302", "303"),
    ("ponds", {"pond_use": "sewage"}, AREA, "301", "520"),
    ("drains", {}, LINE, "306", "drain"),
    ("water_races", {"status": "disused"}, LINE, "306", "107"),
    ("swamps", {}, AREA, "308", "307"),
    ("springs", {}, Point(0, 0), "312", ""),
    ("waterfall_points", {"height": "10"}, Point(0, 0), "313", "201"),
    ("waterfall_lines", {}, LINE, "201", "313"),
    ("waterfall_edges", {}, LINE, "201", "313"),
    ("dams", {"name": "Clyde Dam"}, LINE, "105", "515"),
    ("weirs", {}, LINE, "513", "515"),
    ("fords", {}, Point(0, 0), None, ""),
    ("tracks", {"track_use": "vehicle"}, LINE, "504", "vehicle"),
    ("tracks", {"track_use": "foot"}, LINE, "505", "506"),
    ("tracks", {"track_use": "vehicle", "track_type": "route"}, LINE, "507", "route"),
    ("tracks", {}, LINE, "505", ""),
    ("fences", {}, LINE, "516", "518"),
    ("powerlines", {"support_ty": "pylon"}, LINE, "511", "pylons"),
    ("powerlines", {"support_ty": "pole"}, LINE, "510", "511"),
    ("pylons", {}, Point(0, 0), "524", "high tower"),
    ("tailings", {}, LINE, "105", "114"),
    ("shafts", {}, Point(0, 0), "203.1", "dangerous"),
    ("mines", {"visibility": "underground"}, Point(0, 0), "203.1", "dangerous"),
    ("caves", {}, Point(0, 0), "203.1", "203.2"),
    ("sinkholes", {}, Point(0, 0), "111", "112"),
    ("embankments", {}, LINE, "105", "104"),
    ("scree", {}, AREA, "210", "211"),
    ("shingle", {}, AREA, "210", "213"),
    ("reservoirs", {}, AREA, "301", "covered"),
    ("lagoons", {}, AREA, "301", "302"),
    ("canals", {}, LINE, "304", "301"),
    ("canal_areas", {}, AREA, "301", "302"),
    ("cableways", {}, LINE, "510", "still there"),
    ("ski_lifts", {}, LINE, "510", "still there"),
    ("ski_tows", {}, LINE, "510", "summer"),
    ("trigs", {"name": "A"}, Point(0, 0), "526", "beacon"),
    ("monuments", {}, Point(0, 0), "526", "530"),
    ("tanks", {}, Point(0, 0), "311", "521"),
    ("windmills", {}, Point(0, 0), "525", "524"),
    ("masts", {}, Point(0, 0), "524", "525"),
    ("towers", {}, Point(0, 0), "524", "525"),
    ("quarries", {"status": "disused"}, AREA, None, ""),
    ("rifle_ranges", {}, AREA, None, ""),
    ("crown_land", {"land_use": "Production Land"}, AREA, None, ""),
]


@pytest.mark.parametrize(("layer", "attrs", "geom", "symbol", "flag"), LDS_CASES)
def test_isom_topo50_rules(
    layer: str, attrs: dict[str, str], geom: Any, symbol: str | None, flag: str
) -> None:
    feats, rep = classify(RULES, "lds", layer, [(attrs, geom)])
    assert [f.symbol for f in feats] == ([symbol] if symbol else [])
    assert not rep.unmapped
    if symbol:
        assert TOPO50 in feats[0].flags and feats[0].tags["source"] == "lds"
    if flag:
        assert any(flag in x for x in feats[0].flags if x != TOPO50), feats[0].flags


def test_short_cliffs_become_minimum_size_points() -> None:
    """B5: a 5 m lidar cliff passes the rules and compliance makes it 201.1/202.1."""
    from mapgen.features.compliance import check_compliance

    short = LineString([(0, 0), (5, 0)])
    feats = []
    for kind in ("large_steep", "large", "small"):
        got, _ = classify(RULES, "terrain", "cliff", [({"kind": kind}, short)])
        feats += got
    assert [f.symbol for f in feats] == ["201", "202", "202"]
    out, _ = check_compliance(feats, 10000, map_type="forest")
    assert [f.symbol for f in out] == ["201.1", "202.1", "202.1"]
    assert all(f.geometry.geom_type == "Point" for f in out)
    noise, _ = classify(
        RULES, "terrain", "cliff", [({"kind": "small"}, LineString([(0, 0), (2, 0)]))]
    )
    assert noise == []


def test_council_retaining_walls_are_513_2() -> None:
    """ISOM 2017-2 (2022 on) has its own retaining wall symbol; from 1.5 m it is impassable."""
    for height, symbol in (("1.0", "513.2"), ("2.0", "515"), ("", "513.2")):
        row = {"cls": "retaining_wall", "height_m": height}
        feats, _ = classify(RULES, "council", "x", [(row, LINE)])
        assert [f.symbol for f in feats] == [symbol], height
    feats, _ = classify(RULES, "council", "x", [({"cls": "wall", "height_m": "1.0"}, LINE)])
    assert [f.symbol for f in feats] == ["513"]


def test_only_depression_contours_carry_the_tag() -> None:
    rows = [({"kind": "contour", "depression": d}, LINE) for d in (True, False)]
    feats, _ = classify(RULES, "terrain", "contour", rows)
    assert [f.symbol for f in feats] == ["101", "101"]
    assert feats[0].tags["depression"] == "True" and "depression" not in feats[1].tags

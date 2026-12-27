"""MTBO maps (ISMTBOM 2022): track classification, rules, overprint, symbols, build."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import geopandas as gpd
import pytest
from lxml import etree
from shapely.geometry import LineString, Point, box

from mapgen.area import STANDARDS, area_from_dict, rules_path_for
from mapgen.features.clean import drop_duplicate_lines
from mapgen.features.compliance import check_compliance
from mapgen.features.model import MapFeature
from mapgen.features.mtbo import (
    DEFAULT_FLAG,
    DOC_FLAG,
    NEAR_MISS_FLAG,
    adopt_doc_grades,
    cut_no_entry,
    near_misses,
    overprint,
    to_mtbo,
)
from mapgen.features.rideability import bike_access, osm_ride, with_ride
from mapgen.features.rules import classify, load_rules
from mapgen.fetch.doc import tracks_frame
from mapgen.omap.mtbo_symbols import LIMITATIONS, SET_ID, TRACKS, adapt_to_ismtbom
from mapgen.omap.symbols import (
    NSMAP,
    SymbolSet,
    find_symbol_set,
    load_symbol_set,
    symbol_set_for,
    symbols_dir_from_env,
)
from mapgen.resources import RULES_DIR

BASE: dict[str, Any] = {
    "name": "ride", "map": "mtbo", "bbox": [1406486, 4917206, 1407809, 4918360],
    "declination_deg": 25.0, "lidar": {"source": "none"},
}  # fmt: skip
RULES = load_rules(RULES_DIR / "ismtbom2022.yaml")
LINE = LineString([(0, 0), (200, 0)])


def rule(source: str, layer: str, row: dict[str, Any], geom: Any = LINE) -> list[MapFeature]:
    feats, report = classify(RULES, source, layer, [(with_ride(source, layer, row), geom)])
    assert not report.unmapped, report.unmapped
    return feats


def osm(tags: dict[str, str], geom: Any = LINE) -> list[MapFeature]:
    return rule("osm", "lines", {"osm_id": "1", "tags": json.dumps(tags)}, geom)


# --- area ---------------------------------------------------------------------------------------


def test_mtbo_standard() -> None:
    a = area_from_dict(BASE)
    assert (a.scale, a.contour_interval_m, a.private_land) == (15000, 5.0, False)
    assert rules_path_for(a).name == "ismtbom2022.yaml"
    std = STANDARDS["mtbo"]
    # 150 % symbols from 1:10000 up: the ground size of a spec mm falls with the scale.
    assert [std.m_per_mm(s) for s in std.scales] == [15.0, 15.0, 11.25, 7.5]
    assert [std.symbol_scale(s) for s in std.scales] == [15000, 10000, 10000, 10000]


# --- rideability --------------------------------------------------------------------------------

OSM_CASES: list[tuple[dict[str, str], str | None, str]] = [
    # (tags, symbol, text expected in a flag or "")
    ({"highway": "track", "tracktype": "grade1"}, "815", "estimated"),
    ({"highway": "track"}, "817", "default used"),
    ({"highway": "track", "tracktype": "grade5"}, "819", "estimated"),
    ({"highway": "track", "surface": "sand"}, "821", ""),
    ({"highway": "track", "width": "1.2"}, "818", ""),
    ({"highway": "path"}, "818", "default used"),
    ({"highway": "path", "surface": "asphalt"}, "816", ""),
    ({"highway": "path", "width": "1.8 m"}, "817", ""),
    ({"highway": "path", "mtb:scale": "2+"}, "820", "estimated"),
    ({"highway": "path", "mtb:scale:imba": "4"}, "822", ""),
    # the slowest evidence wins
    ({"highway": "path", "surface": "asphalt", "smoothness": "very_horrible"}, "822", ""),
    # roads: paved 502, loose surface a track
    ({"highway": "residential", "surface": "asphalt"}, "502", ""),
    ({"highway": "unclassified"}, "502", "surface not recorded"),
    ({"highway": "unclassified", "surface": "gravel"}, "817", ""),
    ({"highway": "service"}, "815", ""),
    ({"highway": "service", "service": "driveway"}, None, ""),
    # access and direction
    ({"highway": "path", "bicycle": "no"}, "818", "bikes forbidden"),
    ({"highway": "footway", "bicycle": "dismount"}, "818", "walked"),
    ({"highway": "path", "oneway:bicycle": "yes"}, "818", "one-way"),
    ({"highway": "path"}, "818", "access not recorded"),
    ({"highway": "steps"}, "532", "stairs"),
    ({"highway": "footway", "footway": "sidewalk"}, None, ""),
    ({"barrier": "fence"}, None, ""),
    ({"barrier": "hedge"}, "410", "optional"),
]


@pytest.mark.parametrize(("tags", "symbol", "flag"), OSM_CASES)
def test_osm_rules(tags: dict[str, str], symbol: str | None, flag: str) -> None:
    feats = osm(tags)
    assert [f.symbol for f in feats] == ([symbol] if symbol else [])
    if flag:
        assert any(flag in x for x in feats[0].flags), feats[0].flags


def test_basis_is_kept_as_a_tag() -> None:
    (f,) = osm({"highway": "track", "tracktype": "grade3", "surface": "gravel"})
    assert f.tags["mapgen:ride-basis"] == "tracktype=grade3, surface=gravel"
    assert osm_ride({"highway": "construction"}) == {}


@pytest.mark.parametrize(
    ("tags", "access"),
    [
        ({"access": "private"}, "no"),
        ({"access": "private", "bicycle": "yes"}, "yes"),  # the specific tag decides
        ({"access": "yes", "bicycle": "no"}, "no"),
        ({"access": "no", "vehicle": "yes"}, "unknown"),
        ({"highway": "motorway"}, "no"),
        ({}, "unknown"),
    ],
)
def test_bike_access(tags: dict[str, str], access: str) -> None:
    assert bike_access(tags) == access


def test_doc_and_topo50_tracks() -> None:
    (f,) = rule("doc", "tracks", {"category": "walking_track", "mtb_grade": "Grade 2,Grade 4"})
    assert f.symbol == "820" and f.tags["mapgen:bike"] == "yes"  # the hardest grade
    (f,) = rule("doc", "tracks", {"category": "tramping_track", "mtb_grade": ""})
    assert f.symbol == "822" and any("probably not allowed" in x for x in f.flags)
    (f,) = rule("lds", "tracks", {"track_use": "vehicle", "track_type": float("nan")})
    assert f.symbol == "817" and any("Topo50" in x for x in f.flags)
    (f,) = rule("lds", "tracks", {"track_use": "foot", "track_type": "route"})
    assert f.symbol == "822"
    assert rule("lds", "tracks", {"track_use": "foot", "track_type": "connector"}) == []


def test_doc_fetch_keeps_the_bike_grade() -> None:
    props = {"SubObjectType": "Walking Track", "CharName3": "WEB_MTB_CATEGORY"}
    geom = {"type": "LineString", "coordinates": [[0, 0], [1, 1]]}
    frame = tracks_frame([{"properties": {**props, "CharValue3": "Grade 3"}, "geometry": geom}])
    assert list(frame["mtb_grade"]) == ["Grade 3"]


def test_doc_grade_goes_to_the_osm_line() -> None:
    (plain,) = osm({"highway": "path"})
    (tagged,) = osm({"highway": "path", "surface": "sand"})
    near = LineString([(0, 10), (200, 10)])
    (doc,) = rule("doc", "tracks", {"category": "cycle_track", "mtb_grade": "Grade 5"}, near)
    a, b, _ = adopt_doc_grades([plain, tagged, doc])
    assert a.symbol == "822" and a.tags["mapgen:ride-basis"] == "DOC MTB grade 5"
    assert DOC_FLAG in a.flags and DEFAULT_FLAG not in a.flags and a.tags["mapgen:bike"] == "yes"
    assert b is tagged  # its own evidence stays
    assert [f.tags["source"] for f in drop_duplicate_lines([a, doc])] == ["osm"]


# --- shared stages ------------------------------------------------------------------------------


def test_to_mtbo_recodes_and_drops() -> None:
    sq = box(0, 0, 9, 9)
    feats = [
        MapFeature(c, g)
        for c, g in [
            ("408", sq), ("410", sq), ("501.5", sq), ("302", sq), ("410.1", LINE),
            ("202", LINE), ("513.1", LINE), ("417", Point(0, 0)), ("815", LINE),
        ]
    ]  # fmt: skip
    out, dropped = to_mtbo(feats)
    assert [f.symbol for f in out] == ["406", "406", "501", "301", "410", "815"]
    assert dropped == Counter({"202": 1, "513.1": 1, "417": 1})
    assert out[3].flags and out[4].flags


def test_no_entry_is_cut_along_tracks() -> None:
    track = MapFeature("817", LineString([(-10, 50), (110, 50)]))
    out = cut_no_entry([MapFeature("520", box(0, 0, 100, 100)), track], 15.0)
    lots = [f for f in out if f.symbol == "520"]
    assert len(lots) == 2
    assert sum(f.geometry.area for f in lots) == pytest.approx(100 * (100 - 2 * 0.45 * 15))


def test_forbidden_route_stays_off_other_tracks() -> None:
    bad = MapFeature("818", LineString([(0, 0), (400, 0)]), {"mapgen:bike": "no"})
    good = MapFeature("817", LineString([(200, -100), (200, 100)]), {"mapgen:bike": "yes"})
    marks = overprint([bad, good], 15.0)
    assert [m.symbol for m in marks] == ["716", "716"]
    assert all(m.geometry.distance(good.geometry) == pytest.approx(22.5) for m in marks)
    stub = MapFeature("818", LineString([(200, 0), (230, 0)]), {"mapgen:bike": "no"})
    (mark,) = overprint([stub, good], 15.0)
    assert mark.symbol == "718" and mark.flags
    assert overprint([good], 15.0) == []


def test_one_way_chevrons() -> None:
    way = MapFeature("818", LineString([(0, 0), (1000, 0)]), {"mapgen:oneway": "forward"})
    side = MapFeature("818", LineString([(500, 0), (500, 90)]))
    marks = overprint([way, side], 15.0)
    assert [(m.symbol, m.geometry.x, m.rotation_deg) for m in marks] == [
        ("841", 30, 0), ("841", 530, 0), ("841", 970, 0),
    ]  # fmt: skip
    way.tags["mapgen:oneway"] = "backward"
    marks = overprint([way, side], 15.0)
    assert [(m.geometry.x, m.rotation_deg) for m in marks] == [(30, 180), (470, 180), (970, 180)]


def test_near_misses() -> None:
    main = MapFeature("817", LineString([(0, 0), (500, 0)]))
    short = MapFeature("818", LineString([(100, 200), (100, 12)]))
    joined = MapFeature("818", LineString([(300, 200), (300, 0)]))
    assert near_misses([main, short, joined], 15.0) == 1
    assert short.flags == [NEAR_MISS_FLAG] and joined.flags == main.flags == []


def test_mtbo_compliance() -> None:
    lone = MapFeature("817", LineString([(0, 0), (90, 0)]))  # 6.0 mm of 6.5 at 1:15000
    out, report = check_compliance([lone], 15000, map_type="mtbo")
    assert out == [] and report.dropped == {"817": 1}
    assert check_compliance([lone], 5000, map_type="mtbo")[0]  # 12 mm at 1:5000
    joined = MapFeature("815", LineString([(90, 0), (300, 0)]))
    assert len(check_compliance([lone, joined], 15000, map_type="mtbo")[0]) == 2
    (pond,), _ = check_compliance([MapFeature("301", box(0, 0, 15, 15))], 15000, map_type="mtbo")
    assert pond.flags == ["compliance: below ISMTBOM minimum area"]


# --- symbol set (needs Mapper's ISOM 2017-2 sets) -----------------------------------------------


def _real_dir() -> Path | None:
    root = symbols_dir_from_env()
    try:
        find_symbol_set(root, 10000, "ISOM 2017-2")
        find_symbol_set(root, 15000, "ISOM 2017-2")
    except FileNotFoundError:
        return None
    return root


needs_oom = pytest.mark.skipif(_real_dir() is None, reason="OOM symbol sets not available")


def _adapted(scale: int) -> SymbolSet:
    area = area_from_dict({**BASE, "scale": scale})
    return adapt_to_ismtbom(load_symbol_set(symbol_set_for(area, _real_dir())), scale)


@needs_oom
@pytest.mark.parametrize("scale", STANDARDS["mtbo"].scales)
def test_adapted_set(scale: int) -> None:
    sset = _adapted(scale)
    assert sset.set_id == SET_ID and "draft" in SET_ID
    codes = {r.symbol for r in RULES if r.symbol} | {"716", "718", "841", "601", "201.1", "900"}
    assert sorted(c for c in codes if c not in sset.by_code) == []
    # ISOM symbols that ISMTBOM lacks can't be drawn.
    assert not {"103", "202", "302", "408", "505", "513.2", "601.3"} & set(sset.by_code)
    k = 1.0 if scale == 15000 else 1.5
    for code, (_, width, dash, _gap, _min) in TRACKS.items():
        elem = sset.symbol_element(code)
        assert elem is not None
        line = elem.find("o:line_symbol", NSMAP)
        assert line is not None and int(line.get("line_width", "0")) == width * k
        assert (line.get("dashed") == "true") == bool(dash)
    ground = 500 if scale <= 7500 else 1000
    assert sset.north_line_spacing_um() * scale / 1e6 == pytest.approx(ground, abs=0.1)


@needs_oom
def test_adapted_set_is_consistent() -> None:
    """Ids, part references and colour references stay valid after the renumbering."""
    sset = _adapted(5000)
    colors = [c.get("priority") for c in sset.colors.findall("o:color", NSMAP)]
    assert colors == [str(i) for i in range(len(colors))]
    assert sset.colors.get("count") == str(len(colors))
    symbols = sset.symbols.findall("o:symbol", NSMAP)
    assert [s.get("id") for s in symbols] == [str(i) for i in range(len(symbols))]
    assert sset.symbols.get("count") == str(len(symbols)) == str(len(sset.infos))
    for elem in sset.symbols.iter():
        for attr in ("color", "inner_color", "outer_color"):
            assert elem.get(attr, "-1") in {"-1", *colors} or int(elem.get(attr, "0")) < 0
    names = {c.get("priority"): c.get("name") for c in sset.colors}
    house = sset.symbol_element("521")
    assert house is not None
    fill = house.find("o:area_symbol", NSMAP)
    assert fill is not None and str(names[fill.get("inner_color")]).startswith("Black 60%")
    water = sset.symbol_element("301")
    assert water is not None
    parts = [int(p.get("symbol", "-1")) for p in water.iter("{*}part")]
    assert [sset.infos[i].code for i in parts] == ["301.1", "301.4"]


@needs_oom
def test_only_isom_sets_are_adapted() -> None:
    sset = load_symbol_set(find_symbol_set(_real_dir(), 15000, "ISOM 2017-2"))
    sset.set_id = "ISMTBOM"  # Mapper's own file: the 2010 specification
    with pytest.raises(ValueError, match="ISOM 2017-2"):
        adapt_to_ismtbom(sset, 15000)


# --- build --------------------------------------------------------------------------------------


@needs_oom
@pytest.mark.parametrize("scale", [15000, 5000])
def test_build_mtbo_map(tmp_path: Path, scale: int) -> None:
    from mapgen.cache import Workspace
    from mapgen.pipeline import Sources, build

    cx, cy = 1407147, 4917783
    size = [900, 900]
    ways = {
        "main": ({"highway": "track", "tracktype": "grade2"}, [(-400, 0), (400, 0)]),
        "closed": ({"highway": "path", "bicycle": "no"}, [(0, 0), (0, 300)]),
        "trail": ({"highway": "path", "oneway:bicycle": "yes"}, [(-200, 0), (-200, -300)]),
    }
    path = tmp_path / "osm.gpkg"
    gpd.GeoDataFrame(
        {"osm_id": list(ways), "tags": [json.dumps(t) for t, _ in ways.values()]},
        geometry=[LineString([(cx + x, cy + y) for x, y in g]) for _, g in ways.values()],
        crs="EPSG:2193",
    ).to_file(path, layer="lines", driver="GPKG")
    gpd.GeoDataFrame(
        {"osm_id": ["g"], "tags": [json.dumps({"leisure": "garden"})]},
        geometry=[box(cx + 100, cy - 100, cx + 300, cy + 100)],
        crs="EPSG:2193",
    ).to_file(path, layer="polygons", driver="GPKG")
    area = area_from_dict({**BASE, "scale": scale, "frame_m": size})
    ws = Workspace("ride", tmp_path / "cache", tmp_path / "out")
    result = build(area, ws, symbols_dir=_real_dir(), sources=Sources(osm=path))
    written = result.write.written
    assert result.write.skipped_total == 0
    assert (written["815"], written["818"], written["520"]) == (1, 2, 2)
    assert written["716"] == 1 and written["841"] >= 2 and written["601"] >= 1
    text = result.report_path.read_text(encoding="utf-8")
    assert "ISMTBOM 2022 DRAFT" in text and "does not fully comply" in text
    assert all(note in text for note in LIMITATIONS)
    assert "Speed estimated from tags or grades: 1 tracks" in text
    assert "drawn with a default: 2 tracks" in text
    root = etree.parse(str(result.omap)).getroot()
    symbols = root.find(".//o:symbols", NSMAP)
    assert symbols is not None and symbols.get("id") == SET_ID

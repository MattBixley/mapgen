from __future__ import annotations

import math
from pathlib import Path

import pytest
from lxml import etree
from pyproj import Transformer
from shapely.geometry import LineString, MultiPoint, Point, Polygon

from mapgen.area import Area
from mapgen.features.checks import CHECK_CODE
from mapgen.features.disagree import DISAGREE_CODE
from mapgen.features.model import MapFeature
from mapgen.omap.georef import Georef, georef_for_area, grid_factors
from mapgen.omap.surround import build_surround, fits_paper, frame_size_mm
from mapgen.omap.symbols import (
    CREDITS_TEXT_CODE,
    FRAME_CODE,
    TITLE_TEXT_CODE,
    SymbolType,
    find_symbol_set,
    load_symbol_set,
    symbols_dir_from_env,
)
from mapgen.omap.writer import TEXT_TAG, Template, write_omap

FIXTURE = Path(__file__).parent / "fixtures" / "omap" / "mini_symbols.omap"
NS = {"o": "http://openorienteering.org/apps/mapper/xml/v2"}
CENTRE = (1407150.0, 4917780.0)

AREA = Area(
    name="test",
    bbox=(CENTRE[0] - 200, CENTRE[1] - 150, CENTRE[0] + 200, CENTRE[1] + 150),
    declination_deg=26.41,
    title="Test map",
)


def _georef() -> Georef:
    return georef_for_area(AREA)


def _parse(path: Path) -> etree._Element:
    return etree.parse(str(path)).getroot()


def _objects(root: etree._Element) -> list[etree._Element]:
    return list(root.findall("o:barrier/o:parts/o:part/o:objects/o:object", NS))


def _coords(obj: etree._Element) -> list[tuple[int, int, int]]:
    text = obj.findtext("o:coords", namespaces=NS) or ""
    out = []
    for item in text.split(";"):
        if item:
            nums = [int(v) for v in item.split()]
            out.append((nums[0], nums[1], nums[2] if len(nums) > 2 else 0))
    return out


# --- symbols ----------------------------------------------------------------------------------


def test_load_symbol_set_indexes_by_position_and_code() -> None:
    sset = load_symbol_set(FIXTURE)
    assert sset.version == "9"
    assert sset.set_id == "ISSprOM 2019"
    assert sset.get("521") is not None
    building = sset.get("521")
    assert building is not None and building.index == 2
    assert building.type == SymbolType.COMBINED
    spring = sset.get("312")
    assert spring is not None and spring.rotatable and spring.type == SymbolType.POINT
    tree = sset.get("417")
    assert tree is not None and not tree.rotatable
    assert sset.get("406") is not None  # code " 406" stripped
    assert sset.north_line_spacing_um() == 30000
    assert sset.black_color_index() == 1  # below the red of the check rings
    # mapgen extras appended after the original symbols
    extras = (CHECK_CODE, DISAGREE_CODE, FRAME_CODE, TITLE_TEXT_CODE, CREDITS_TEXT_CODE)
    for i, code in enumerate(extras):
        info = sset.get(code)
        assert info is not None and info.index == 10 + i
    assert sset.symbols.get("count") == "15"
    ids = [s.get("id") for s in sset.symbols.findall("o:symbol", NS)]
    assert ids == [str(i) for i in range(15)]
    assert "| 521 | Building | combined | 2 |" in sset.table_markdown()


def test_load_without_extras_and_bad_files(tmp_path: Path) -> None:
    sset = load_symbol_set(FIXTURE, add_extras=False)
    assert len(sset.infos) == 10 and sset.get(FRAME_CODE) is None
    bad = tmp_path / "bad.omap"
    bad.write_text("<root/>", encoding="utf-8")
    with pytest.raises(ValueError, match="not an OOM map"):
        load_symbol_set(bad)
    bad.write_text(f'<map xmlns="{NS["o"]}" version="9"><notes/></map>', encoding="utf-8")
    with pytest.raises(ValueError, match="no <colors>"):
        load_symbol_set(bad)
    nocolor = FIXTURE.read_text(encoding="utf-8").replace('name="Black 100%"', 'name="Ink"')
    nocolor = nocolor.replace('k="1"', 'k="0.9"')
    bad.write_text(nocolor, encoding="utf-8")
    with pytest.raises(ValueError, match="no black"):
        load_symbol_set(bad)


def test_find_symbol_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "4000").mkdir()
    target = tmp_path / "4000" / "ISSprOM 2019_4000.omap"
    target.write_text("x", encoding="utf-8")
    assert find_symbol_set(tmp_path, 4000) == target
    other = tmp_path / "x"
    (other / "flat").mkdir(parents=True)
    (other / "flat" / "ISSprOM 2019_4000.omap").write_text("x", encoding="utf-8")
    (other / "ISSprOM 2019_3000.omap").write_text("x", encoding="utf-8")
    assert find_symbol_set(other, 4000).name == "ISSprOM 2019_4000.omap"  # any folder
    # Never another scale's set: the error lists what is there.
    with pytest.raises(FileNotFoundError, match=r"1:5000 .*ISSprOM 2019_3000\.omap"):
        find_symbol_set(other, 5000)
    with pytest.raises(FileNotFoundError, match="ISOM sets found: none"):
        find_symbol_set(tmp_path / "4000", 10000, prefix="ISOM")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MAPGEN_OOM_SYMBOLS", str(tmp_path))
    assert symbols_dir_from_env() == tmp_path
    assert find_symbol_set(None) == target
    monkeypatch.delenv("MAPGEN_OOM_SYMBOLS")
    with pytest.raises(FileNotFoundError, match="MAPGEN_OOM_SYMBOLS"):
        find_symbol_set(None)


# --- georef -----------------------------------------------------------------------------------


def test_convergence_sign_matches_numeric_true_north() -> None:
    lat, lon, convergence, k = grid_factors(*CENTRE)
    to_grid = Transformer.from_crs("EPSG:4326", "EPSG:2193", always_xy=True)
    e1, n1 = to_grid.transform(lon, lat)
    e2, n2 = to_grid.transform(lon, lat + 0.001)
    true_north_bearing = math.degrees(math.atan2(e2 - e1, n2 - n1))
    # convergence = angle from true north to grid north, clockwise positive
    assert convergence == pytest.approx(-true_north_bearing, abs=1e-3)
    assert 1.7 < convergence < 1.9  # Dunedin, west of NZTM's 173E central meridian
    assert k == pytest.approx(1.0000573, abs=1e-6)


def test_georef_transform_known_points() -> None:
    g = _georef()
    assert g.to_map(*CENTRE) == (0, 0)
    assert g.grivation_deg == pytest.approx(round(26.41 - g.convergence_deg, 2))
    # 100 m along magnetic north is straight up the paper: 25 mm / combined factor, y negative.
    gr = math.radians(g.grivation_deg)
    e = CENTRE[0] + 100 * math.sin(gr)
    n = CENTRE[1] + 100 * math.cos(gr)
    x, y = g.to_map(e, n)
    assert x == 0
    assert y == round(-25000 / g.combined_scale_factor)
    # and back
    e2, n2 = g.to_ground(x, y)
    assert (e2, n2) == pytest.approx((e, n), abs=0.005)


def test_georef_requires_declination() -> None:
    area = Area(name="x", bbox=AREA.bbox)
    with pytest.raises(ValueError, match="declination"):
        georef_for_area(area)
    assert georef_for_area(area, declination_deg=20.0).declination_deg == 20.0


def test_georef_xml() -> None:
    g = _georef()
    elem = g.to_xml()
    assert elem.get("scale") == "4000"
    assert elem.get("declination") == "26.41"
    assert float(elem.get("grivation", "")) == g.grivation_deg
    assert float(elem.get("grid_scale_factor", "")) == g.combined_scale_factor
    assert elem.get("auxiliary_scale_factor") == "1"
    assert elem.findtext("o:projected_crs/o:spec", namespaces=NS) == "+init=epsg:2193"
    assert elem.findtext("o:projected_crs/o:parameter", namespaces=NS) == "2193"
    ref = elem.find("o:projected_crs/o:ref_point", NS)
    assert ref is not None and float(ref.get("x", "")) == CENTRE[0]
    deg = elem.find("o:geographic_crs/o:ref_point_deg", NS)
    assert deg is not None and float(deg.get("lat", "")) == pytest.approx(-45.8665, abs=1e-3)


# --- writer -----------------------------------------------------------------------------------


def _features() -> list[MapFeature]:
    cx, cy = CENTRE
    shell = [(cx, cy), (cx + 40, cy), (cx + 40, cy + 30), (cx, cy + 30), (cx, cy)]
    hole = [(cx + 10, cy + 10), (cx + 20, cy + 10), (cx + 20, cy + 20), (cx + 10, cy + 10)]
    return [
        MapFeature("417", Point(cx, cy), tags={"source": "osm", "osm_id": "n1"}),
        MapFeature("312", Point(cx + 5, cy), rotation_deg=90.0),
        MapFeature("506", LineString([(cx - 50, cy), (cx - 10, cy + 20)]), flags=["gate?", "x"]),
        MapFeature("521", Polygon(shell, [hole])),
        MapFeature("102.2", Point(cx, cy - 20), tags={TEXT_TAG: "25"}),
        MapFeature("417", MultiPoint([(cx + 1, cy), (cx + 2, cy)])),
        MapFeature("999", Point(cx, cy)),  # unknown
        MapFeature("406", Point(cx, cy)),  # point on an area symbol
        MapFeature("102.2", Point(cx, cy)),  # text without text
        MapFeature("417", Point(cx + 1e7, cy)),  # far outside OOM's bounds
    ]


def test_write_round_trip(tmp_path: Path) -> None:
    sset = load_symbol_set(FIXTURE)
    g = _georef()
    out = tmp_path / "out" / "map.omap"
    (tmp_path / "out" / "templates").mkdir(parents=True)
    templates = [
        Template(tmp_path / "out" / "templates" / "aerial.tif"),
        Template(tmp_path / "out" / "templates" / "hillshade.tif", visible=False, opacity=0.5),
    ]
    report = write_omap(out, _features(), sset, g, templates, notes="hello")
    assert report.written == {"417": 3, "312": 1, "506": 1, "521": 1, "102.2": 1}
    assert report.skipped == {
        "999: unknown symbol": 1,
        "406: Point on area": 1,
        "102.2: text symbol without mapgen:text": 1,
        "417: outside OOM coordinate bounds": 1,
    }
    assert report.objects == 7 and report.skipped_total == 4
    assert "999: unknown symbol" in report.summary()

    assert out.read_text(encoding="utf-8").startswith(
        '<?xml version="1.0" encoding="UTF-8"?>\n<map '
    )
    root = _parse(out)
    assert root.get("version") == "9"
    assert [etree.QName(c).localname for c in root] == [
        "notes",
        "georeferencing",
        "colors",
        "barrier",
    ]
    barrier = root[3]
    assert barrier.get("version") == "6" and barrier.get("required") == "0.6.0"
    assert [etree.QName(c).localname for c in barrier] == [
        "symbols",
        "parts",
        "templates",
        "view",
    ]
    assert root.findtext("o:notes", namespaces=NS) == "hello"
    assert root.find("o:colors", NS).get("count") == "4"  # type: ignore[union-attr]
    objects = root.find("o:barrier/o:parts/o:part/o:objects", NS)
    assert objects is not None and objects.get("count") == "7"
    objs = _objects(root)
    assert len(objs) == 7

    tree_obj, spring, path, building, text = objs[:5]
    assert tree_obj.get("type") == "0" and tree_obj.get("symbol") == "4"
    assert tree_obj.get("rotation") is None  # not rotatable
    assert _coords(tree_obj) == [(0, 0, 0)]
    tags = {t.get("k"): t.text for t in tree_obj.findall("o:tags/o:t", NS)}
    assert tags == {"source": "osm", "osm_id": "n1"}

    assert spring.get("type") == "0"
    rot = float(spring.get("rotation", ""))
    assert rot == pytest.approx(math.radians(90 + g.grivation_deg), abs=1e-6)

    assert path.get("type") == "1" and path.get("symbol") == "3"
    assert [c[2] for c in _coords(path)] == [0, 0]
    assert path.find("o:pattern", NS) is not None
    ptags = {t.get("k"): t.text for t in path.findall("o:tags/o:t", NS)}
    assert ptags == {"mapgen:check": "gate?; x"}
    x0, y0 = g.to_map(CENTRE[0] - 50, CENTRE[1])
    assert _coords(path)[0][:2] == (x0, y0)

    coords = _coords(building)
    assert building.find("o:coords", NS).get("count") == "9"  # type: ignore[union-attr]
    assert [c[2] for c in coords] == [0, 0, 0, 0, 18, 0, 0, 0, 18]
    assert coords[0][:2] == coords[4][:2] and coords[5][:2] == coords[8][:2]

    assert text.get("type") == "4" and text.get("symbol") == "6"
    assert text.findtext("o:text", namespaces=NS) == "25"
    assert text.get("h_align") == "0" and text.get("v_align") == "1"
    assert text.find("o:tags", NS) is None  # internal tags are not written

    tmpl = root.find("o:barrier/o:templates", NS)
    assert tmpl is not None
    assert tmpl.get("count") == "2" and tmpl.get("first_front_template") == "2"
    t0 = tmpl.findall("o:template", NS)
    assert [t.get("relpath") for t in t0] == ["templates/aerial.tif", "templates/hillshade.tif"]
    assert all(t.get("georef") == "true" for t in t0)
    assert t0[0].findtext("o:crs_spec", namespaces=NS) == "+init=epsg:2193"
    refs = root.findall("o:barrier/o:view/o:map_view/o:templates/o:ref", NS)
    assert [(r.get("visible"), r.get("opacity")) for r in refs] == [
        ("true", "1"),
        ("false", "0.5"),
    ]
    geo = root.find("o:georeferencing", NS)
    assert geo is not None and geo.get("declination") == "26.41"


def test_closed_line_and_polygon_on_line_symbol(tmp_path: Path) -> None:
    sset = load_symbol_set(FIXTURE)
    cx, cy = CENTRE
    ring = [(cx, cy), (cx + 10, cy), (cx + 10, cy + 10), (cx, cy)]
    feats = [
        MapFeature("506", LineString(ring)),
        MapFeature("601", Polygon(ring)),
        MapFeature("521", LineString([(cx, cy), (cx, cy)])),  # degenerate but 2 points
        MapFeature("406", Polygon()),  # empty: nothing written, nothing skipped
    ]
    report = write_omap(tmp_path / "m.omap", feats, sset, _georef())
    objs = _objects(_parse(tmp_path / "m.omap"))
    assert [c[2] for c in _coords(objs[0])] == [0, 0, 0, 18]
    assert [c[2] for c in _coords(objs[1])] == [0, 0, 0, 18]
    assert report.objects == 3 and report.skipped_total == 0


# --- surround ---------------------------------------------------------------------------------


def test_surround(tmp_path: Path) -> None:
    sset = load_symbol_set(FIXTURE)
    g = _georef()
    feats = build_surround(AREA, g, sset, credits="Data: LINZ CC BY 4.0; OSM ODbL")
    codes = [f.symbol for f in feats]
    assert codes[0] == FRAME_CODE
    assert TITLE_TEXT_CODE in codes and CREDITS_TEXT_CODE in codes
    w, _h = frame_size_mm(AREA, g)
    assert fits_paper(AREA, g)
    north = [f for f in feats if f.symbol == "601"]
    assert len(north) == math.floor(w / 30)

    report = write_omap(tmp_path / "s.omap", [], sset, g, surround=feats)
    assert report.skipped_total == 0
    objs = _objects(_parse(tmp_path / "s.omap"))
    frame = _coords(objs[0])
    assert [c[2] for c in frame] == [0, 0, 0, 0, 18]
    xs = sorted({c[0] for c in frame})
    ys = sorted({c[1] for c in frame})
    assert len(xs) == 2 and len(ys) == 2  # paper-aligned rectangle
    assert (xs[1] - xs[0]) / 1000 == pytest.approx(w, abs=0.01)
    for obj in objs[1 : 1 + len(north)]:
        (x1, y1, _), (x2, y2, _) = _coords(obj)
        assert abs(x1 - x2) <= 1 and y2 < y1  # vertical on paper (magnetic north), northwards
    spacing = _coords(objs[2])[0][0] - _coords(objs[1])[0][0]
    assert abs(spacing - 30000) <= 1
    texts = [o for o in objs if o.get("type") == "4"]
    assert [t.findtext("o:text", namespaces=NS) for t in texts] == [
        "Test map",
        "Data: LINZ CC BY 4.0; OSM ODbL",
    ]
    for t in texts:
        assert float(t.get("rotation", "")) == pytest.approx(0.0, abs=1e-6)


def test_surround_too_big_warns(caplog: pytest.LogCaptureFixture) -> None:
    big = Area(name="big", bbox=(1400000, 4910000, 1404000, 4914000), declination_deg=26.0)
    g = georef_for_area(big)
    sset = load_symbol_set(FIXTURE, add_extras=False)
    feats = build_surround(big, g, sset, credits="c", title="")
    assert not fits_paper(big, g)
    assert "larger than A3" in caplog.text
    assert all(f.symbol == "601" for f in feats)  # no frame or text symbols without extras


# --- real ISSprOM set (needs OOM installed) ---------------------------------------------------


def _real_set() -> Path | None:
    try:
        return find_symbol_set(None, 4000)
    except FileNotFoundError:
        return None


@pytest.mark.skipif(_real_set() is None, reason="MAPGEN_OOM_SYMBOLS not available")
def test_real_issprom_set(tmp_path: Path) -> None:
    path = _real_set()
    assert path is not None
    sset = load_symbol_set(path)
    assert sset.set_id == "ISSprOM 2019"
    building = sset.get("521")
    assert building is not None and building.type == SymbolType.COMBINED
    assert sset.get("529") is not None and sset.get("406") is not None
    assert sset.north_line_spacing_um() == 30000
    g = _georef()
    feats = [
        MapFeature("521", Polygon([(1407150, 4917780), (1407170, 4917780), (1407170, 4917800)])),
        MapFeature("417", Point(1407140, 4917770)),
    ]
    report = write_omap(
        tmp_path / "r.omap", feats, sset, g, surround=build_surround(AREA, g, sset, "credits")
    )
    assert report.skipped_total == 0
    root = _parse(tmp_path / "r.omap")
    assert root.find("o:barrier/o:symbols", NS).get("count") == str(  # type: ignore[union-attr]
        len(sset.infos)
    )


def test_frame_cut_to_paper_and_polygon_matches() -> None:
    from mapgen.area import area_from_dict
    from mapgen.omap.georef import georef_for_area
    from mapgen.omap.surround import fits_paper, frame_polygon, frame_size_mm

    big = area_from_dict(
        {"name": "b", "bbox": [1406486, 4917206, 1407809, 4918360], "declination_deg": 26.41}
    )
    g = georef_for_area(big)
    assert not fits_paper(big, g)
    w, h = frame_size_mm(big, g)
    assert (w, h) == (400.0, 261.0)  # A3 landscape less margins and text bands
    poly = frame_polygon(big, g)
    assert abs(poly.area - (w * 4) * (h * 4)) / poly.area < 0.001  # 1 mm = 4 m at 1:4000
    assert poly.centroid.distance(Point(1407147.5, 4917783)) < 5  # centred on the area

    small = area_from_dict(
        {"name": "s", "bbox": [1407000, 4917700, 1407200, 4917800], "declination_deg": 26.41}
    )
    gs = georef_for_area(small)
    assert fits_paper(small, gs)
    assert frame_size_mm(small, gs)[0] < 100

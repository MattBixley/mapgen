from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import numpy as np
import pytest
from lxml import etree
from shapely.geometry import LineString, Point, Polygon, box
from typer.testing import CliRunner

from mapgen.area import Area
from mapgen.calibrate import load_classes, read_map, score
from mapgen.calibrate.classes import code_matches, parse_classes
from mapgen.calibrate.metrics import confusion, kappa
from mapgen.calibrate.model import Kind, MapData, MapObject, code_from_ocad, make_geometry
from mapgen.calibrate.ocd_reader import OcdGeoref, read_ocd
from mapgen.calibrate.omap_reader import _crs, read_omap, split_paths
from mapgen.calibrate.raster import Grid, rasterise
from mapgen.calibrate.report import to_json, to_markdown, write_report
from mapgen.calibrate.score import overlap
from mapgen.cli import app
from mapgen.features.model import MapFeature
from mapgen.omap.georef import georef_for_area
from mapgen.omap.symbols import load_symbol_set
from mapgen.omap.writer import write_omap

FIXTURE = Path(__file__).parent / "fixtures" / "omap" / "mini_symbols.omap"
E0, N0 = 1407000.0, 4917000.0  # NZTM, Dunedin
AREA = Area(
    name="cal",
    bbox=(E0, N0, E0 + 100, N0 + 100),
    declination_deg=25.0,
    scale=4000,
)
CFG = load_classes()


# --- builders ---------------------------------------------------------------------------------


def _features(shift: float = 0.0, green: bool = True) -> list[MapFeature]:
    feats = [
        MapFeature("521", box(E0 + 10, N0 + 10, E0 + 30, N0 + 30)),
        MapFeature("506", LineString([(E0 + shift, N0 + 60), (E0 + 100 + shift, N0 + 60)])),
        MapFeature("417", Point(E0 + 80, N0 + 80)),
    ]
    if green:
        outer = box(E0 + 50, N0 + 5, E0 + 95, N0 + 50)
        hole = box(E0 + 60, N0 + 15, E0 + 70, N0 + 25)
        feats.append(MapFeature("406", Polygon(outer.exterior, [hole.exterior])))
    return feats


def _omap(path: Path, **kwargs: float | bool) -> Path:
    sset = load_symbol_set(FIXTURE)
    write_omap(path, _features(**kwargs), sset, georef_for_area(AREA))  # type: ignore[arg-type]
    return path


Pt = tuple[int, int, int, int]  # x, y (1/100 mm, y up), x flags, y flags


def _ocd(
    objects: list[tuple[int, int, list[Pt]]],
    version: int = 12,
    params: str = f"\tm4000\tx{E0}\ty{N0}\ta0\ti19000",
    status: int = 1,
) -> bytes:
    """A minimal OCAD file: header, one string index block, one object index block."""
    header, n_at = (56, 44) if version >= 12 else (40, 8)
    buf = bytearray(48)
    struct.pack_into("<HBBH", buf, 0, 0x0CAD, 0, 0, version)
    strings = len(buf)
    buf += bytes(4 + 256 * 16)
    text = params.encode() + b"\0"
    struct.pack_into("<iiii", buf, strings + 4, len(buf), len(text), 1039, 0)
    buf += text
    struct.pack_into("<I", buf, 32, strings)
    index = len(buf)
    buf += bytes(4 + 256 * 40)
    struct.pack_into("<I", buf, 12, index)
    for i, (sym, otp, pts) in enumerate(objects):
        pos = len(buf)
        head = bytearray(header)
        struct.pack_into("<iB", head, 0, sym, otp)
        struct.pack_into("<I", head, n_at, len(pts))
        coords = b"".join(struct.pack("<ii", (x << 8) | xf, (y << 8) | yf) for x, y, xf, yf in pts)
        buf += head + coords
        entry = index + 4 + i * 40
        struct.pack_into("<iii", buf, entry + 16, pos, len(head) + len(coords), sym)
        buf[entry + 28] = otp
        buf[entry + 30] = status
    return bytes(buf)


def _sq(x0: int, y0: int, size: int, yflag: int = 0) -> list[Pt]:
    """A closed square in 1/100 mm; the first point carries ``yflag``."""
    pts = [(x0, y0), (x0 + size, y0), (x0 + size, y0 + size), (x0, y0 + size), (x0, y0)]
    return [(x, y, 0, yflag if i == 0 else 0) for i, (x, y) in enumerate(pts)]


# --- classes and model ------------------------------------------------------------------------


def test_code_matching_and_classify() -> None:
    assert code_from_ocad(406000) == "406"
    assert code_from_ocad(529001) == "529.1"
    assert code_matches("406.1", "406") and not code_matches("4061", "406")
    assert code_matches("214", "2??") and not code_matches("2140", "2??")
    assert CFG.classify("521").name == "building"
    assert CFG.classify("529.1").name == "impassable_line"
    assert CFG.classify("999").name == "technical"  # 6xx-9xx: frame, overprint
    assert CFG.classify("601.2").name == "technical"
    assert CFG.classify("50").name == "other"
    assert CFG.background.name == "forest"
    assert "vegetation_areas" in CFG.density_counts


def test_parse_classes_errors() -> None:
    with pytest.raises(ValueError, match="kind"):
        parse_classes({"classes": [{"name": "a", "kind": "blob"}]})
    with pytest.raises(ValueError, match="no classes"):
        parse_classes({})
    with pytest.raises(ValueError, match="unique"):
        parse_classes({"classes": [{"name": "a"}, {"name": "a"}]})
    with pytest.raises(KeyError):
        parse_classes({"classes": [{"name": "a"}], "background": "b"})


def test_make_geometry_even_odd_and_degenerate() -> None:
    outer = np.array([[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]], dtype=float)
    hole = np.array([[2, 2], [8, 2], [8, 8], [2, 8], [2, 2]], dtype=float)
    island = np.array([[4, 4], [6, 4], [6, 6], [4, 6], [4, 4]], dtype=float)
    geom = make_geometry(Kind.AREA, [outer, hole, island])
    assert geom is not None and geom.area == pytest.approx(100 - 36 + 4)
    assert make_geometry(Kind.AREA, [outer[:2]]) is None
    assert make_geometry(Kind.LINE, [outer[:1]]) is None
    assert make_geometry(Kind.POINT, []) is None
    multi = make_geometry(Kind.LINE, [outer, hole])
    assert multi is not None and multi.geom_type == "MultiLineString"


# --- OOM reader -------------------------------------------------------------------------------


def test_omap_split_paths_curves_and_holes() -> None:
    pts = np.array([[0, 0], [1, 1], [2, 1], [3, 0], [9, 9], [8, 8], [7, 7]], dtype=float)
    parts = split_paths(pts, [1, 0, 0, 16, 0, 0, 0])
    assert len(parts) == 2
    assert len(parts[0]) == 1 + 8  # start + flattened curve ending on (3, 0)
    assert parts[0][-1].tolist() == [3, 0]
    assert parts[1].tolist() == [[9, 9], [8, 8], [7, 7]]


def test_read_omap_roundtrip(tmp_path: Path) -> None:
    data = read_omap(_omap(tmp_path / "m.omap"))
    assert data.scale == 4000 and data.fmt == "omap"
    by_code = {o.code: o for o in data.objects}
    assert by_code["521"].kind is Kind.AREA
    assert by_code["521"].geometry.area == pytest.approx(400, rel=1e-3)
    assert by_code["406"].geometry.area == pytest.approx(45 * 45 - 100, rel=1e-3)
    assert by_code["506"].kind is Kind.LINE
    assert by_code["506"].geometry.length == pytest.approx(100, rel=1e-3)
    p = by_code["417"].geometry
    assert by_code["417"].kind is Kind.POINT and p.distance(Point(E0 + 80, N0 + 80)) < 0.01


def test_read_omap_old_coord_form_and_map_ref_point(tmp_path: Path) -> None:
    path = _omap(tmp_path / "m.xmap")
    root = etree.parse(str(path)).getroot()
    ns = {"o": root.nsmap[None]}
    geo = root.find("o:georeferencing", ns)
    assert geo is not None
    etree.SubElement(geo, f"{{{ns['o']}}}ref_point", x="1000", y="0")  # 1 mm right
    for coords in root.iterfind(".//o:object/o:coords", ns):
        text, coords.text = coords.text or "", None
        for item in filter(None, text.split(";")):
            nums = item.split()
            flags = nums[2] if len(nums) > 2 else "0"
            etree.SubElement(coords, f"{{{ns['o']}}}coord", x=nums[0], y=nums[1], flags=flags)
    path.write_bytes(etree.tostring(root))
    data = read_omap(path)
    tree = next(o for o in data.objects if o.code == "417").geometry
    assert tree.distance(Point(E0 + 80, N0 + 80)) == pytest.approx(4.0, abs=0.05)


def test_read_omap_errors(tmp_path: Path) -> None:
    binary = tmp_path / "b.omap"
    binary.write_bytes(b"OMAP\x00\x01")
    with pytest.raises(ValueError, match="not an XML map"):
        read_omap(binary)
    nogeo = tmp_path / "n.omap"
    nogeo.write_text(
        '<map xmlns="http://openorienteering.org/apps/mapper/xml/v2"/>', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="georeferencing"):
        read_omap(nogeo)
    with pytest.raises(ValueError, match="unsupported map format"):
        read_map(tmp_path / "x.dxf")


def test_omap_crs_forms() -> None:
    def proj(id_: str, spec: str, param: str = "") -> etree._Element:
        ns = "http://openorienteering.org/apps/mapper/xml/v2"
        e = etree.fromstring(
            f'<projected_crs xmlns="{ns}" id="{id_}"><spec>{spec}</spec></projected_crs>'
        )
        if param:
            etree.SubElement(e, f"{{{ns}}}parameter").text = param
        return e

    assert _crs(proj("EPSG", "+init=epsg:2193", "2193")) == "EPSG:2193"
    assert _crs(proj("x", "+init=epsg:27200")) == "EPSG:27200"
    assert _crs(proj("x", "+proj=tmerc +lat_0=0")).startswith("+proj")
    assert _crs(proj("", 'PROJCS["NZGD2000 / NZTM"]')).startswith("PROJCS")
    with pytest.raises(ValueError, match="unsupported"):
        _crs(proj("Local", ""))


# --- OCD reader -------------------------------------------------------------------------------


@pytest.mark.parametrize("version", [11, 12, 2018])
def test_read_ocd_objects(tmp_path: Path, version: int) -> None:
    # 1:4000: 100 (1/100 mm) = 1 mm = 4 m
    area = _sq(0, 0, 1000) + _sq(250, 250, 250, yflag=2)  # 40 m square, 10 m hole
    curve = [(0, 1500, 0, 0), (300, 1800, 1, 0), (700, 1800, 2, 0), (1000, 1500, 0, 0)]
    objs = [
        (406000, 3, area),
        (505000, 2, curve),
        (111000, 1, [(500, 2000, 0, 0)]),
        (999000, 5, [(0, 0, 0, 0)]),  # text: skipped
    ]
    path = tmp_path / "t.ocd"
    path.write_bytes(_ocd(objs, version=version))
    data = read_ocd(path)
    assert data.scale == 4000 and data.skipped == 1
    green, path_obj, knoll = data.objects
    assert green.code == "406" and green.kind is Kind.AREA
    assert green.geometry.area == pytest.approx(40 * 40 - 10 * 10)
    assert path_obj.kind is Kind.LINE and len(path_obj.geometry.coords) == 9
    assert path_obj.geometry.length > 40  # the curve bulges
    assert knoll.geometry.equals(Point(E0 + 20, N0 + 80))


def test_ocd_georef_rotation() -> None:
    g = OcdGeoref(scale=4000, easting=E0, northing=N0, angle_deg=90, grid_id=19000)
    e, n = g.to_ground(np.array([[1000.0, 0.0]]))[0]
    assert (e - E0, n - N0) == (pytest.approx(0, abs=1e-9), pytest.approx(-40))
    assert OcdGeoref(4000, 0, 0, 0, -2059).crs() == "EPSG:32759"
    with pytest.raises(ValueError, match="grid id"):
        OcdGeoref(4000, 0, 0, 0, 5).crs()


def test_read_ocd_skips_and_errors(tmp_path: Path) -> None:
    path = tmp_path / "d.ocd"
    path.write_bytes(_ocd([(406000, 3, _sq(0, 0, 100))], status=3))  # deleted
    assert read_ocd(path).objects == []
    path.write_bytes(b"not ocad" * 10)
    with pytest.raises(ValueError, match="not an OCAD"):
        read_ocd(path)
    path.write_bytes(_ocd([], version=9))
    with pytest.raises(ValueError, match="version 9"):
        read_ocd(path)
    path.write_bytes(_ocd([], params="\tm4000\tx0\ty0\ti5"))
    with pytest.raises(ValueError, match="grid id"):
        read_ocd(path)
    assert read_ocd(path, crs="EPSG:2193").objects == []


# --- rasterising and scores -------------------------------------------------------------------


def test_kappa_known_value() -> None:
    cm = np.array([[20, 5], [10, 15]])
    assert kappa(cm) == pytest.approx(0.4)
    assert math.isnan(kappa(np.zeros((2, 2), dtype=np.int64)))
    ref = np.array([[0, 1], [1, 1]], dtype=np.uint8)
    assert confusion(ref, ref, 3).tolist() == [[1, 0, 0], [0, 3, 0], [0, 0, 0]]


def test_grid_and_rasterise_priority() -> None:
    grid = Grid.over((0.2, 0.2, 9.9, 9.9), 1.0)
    assert grid.bounds == (0, 0, 10, 10) and grid.shape == (10, 10)
    data = MapData(path="x", fmt="omap", scale=4000)
    data.objects += [
        MapObject("521", Kind.AREA, box(2, 2, 4, 4)),  # building over green
        MapObject("406", Kind.AREA, box(0, 0, 5, 5)),
        MapObject("101", Kind.LINE, LineString([(0, 8), (10, 8)])),
    ]
    layers = rasterise(data, CFG, grid, 4000)
    idx = {n: CFG.by_name(n).index for n in ("building", "green1", "forest", "contour")}
    assert layers.areas[7, 3] == idx["building"]  # row 7 = y 2..3
    assert layers.areas[9, 0] == idx["green1"]
    assert layers.areas[0, 9] == idx["forest"]
    assert (layers.composite[1:3, :] == idx["contour"]).any()
    with pytest.raises(ValueError):
        Grid.over((1, 1, 1, 2), 1.0)


def test_score_identical_and_variants(tmp_path: Path) -> None:
    ref = _omap(tmp_path / "ref.omap")
    same = score(_omap(tmp_path / "same.omap"), ref, cell=1.0)
    assert same.accuracy == pytest.approx(1.0) and same.kappa == pytest.approx(1.0)
    assert same.lines["path"].f1 == pytest.approx(1.0)
    assert same.per_class["building"].f1 == pytest.approx(1.0)
    assert same.density["buildings"]["reference"] == same.density["buildings"]["built"] > 0

    near = score(_omap(tmp_path / "near.omap", shift=0.0), read_map(ref), cell=1.0)
    no_green = score(_omap(tmp_path / "ng.omap", green=False), ref, cell=1.0)
    assert near.kappa > no_green.kappa
    assert no_green.per_class["green1"].recall == pytest.approx(0.0)
    assert math.isnan(no_green.per_class["green1"].precision)


def test_line_tolerance(tmp_path: Path) -> None:
    def lines(dy: float) -> MapData:
        d = MapData(path=f"l{dy}", fmt="omap", scale=4000)
        d.objects.append(MapObject("506", Kind.LINE, LineString([(0, 50 + dy), (100, 50 + dy)])))
        d.objects.append(MapObject("405", Kind.AREA, box(0, 0, 100, 100)))
        return d

    region = (0.0, 0.0, 100.0, 100.0)
    assert score(lines(1.5), lines(0), region).lines["path"].f1 == pytest.approx(1.0)
    assert score(lines(5), lines(0), region).lines["path"].f1 == pytest.approx(0.0)
    with pytest.raises(ValueError, match="overlap"):
        score(lines(0), MapData(path="e", fmt="ocd", scale=4000))
    assert overlap(lines(0), MapData(path="e", fmt="ocd", scale=4000)) is None


def test_report(tmp_path: Path) -> None:
    ref = _omap(tmp_path / "ref.omap")
    a = score(_omap(tmp_path / "a.omap"), ref, cell=2.0)
    b = score(_omap(tmp_path / "b.omap", green=False), ref, cell=2.0)
    md = to_markdown([a, b])
    assert "Variants" in md and "Cohen's kappa" in md and "| building |" in md
    assert json.loads(to_json([b]))[0]["per_class"]["green1"]["precision"] is None
    json_path = write_report([a], tmp_path / "r" / "cal.md")
    assert json_path.exists() and (tmp_path / "r" / "cal.md").exists()


def test_cli_calibrate(tmp_path: Path) -> None:
    area_yaml = tmp_path / "cal.yaml"
    area_yaml.write_text(
        f"name: cal\nbbox: [{E0}, {N0}, {E0 + 100}, {N0 + 100}]\ndeclination_deg: 25\n",
        encoding="utf-8",
    )
    ref = _omap(tmp_path / "ref.omap")
    built = _omap(tmp_path / "b.omap", green=False)
    out = tmp_path / "cal.md"
    args = ["calibrate", str(area_yaml), "--reference", str(ref), "--built", str(built)]
    result = CliRunner().invoke(app, [*args, "--built", str(ref), "--cell", "2", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert "kappa" in result.output and out.exists() and out.with_suffix(".json").exists()
    far = tmp_path / "far.yaml"
    far.write_text("name: far\nbbox: [1300000, 5000000, 1300100, 5000100]\n", encoding="utf-8")
    result = CliRunner().invoke(
        app, ["calibrate", str(far), "--reference", str(ref), "--built", str(built)]
    )
    assert result.exit_code != 0


def test_score_counts_only_cells_inside_the_frame() -> None:
    """The built map holds nothing outside its frame: scoring those cells as
    background against the reference's real classes biases accuracy down."""
    ref = MapData(path="ref", fmt="omap", scale=4000)
    ref.objects.append(MapObject("406", Kind.AREA, box(0, 0, 100, 100)))
    built = MapData(path="built", fmt="omap", scale=4000)
    built.objects.append(MapObject("406", Kind.AREA, box(0, 0, 50, 100)))
    region = (0.0, 0.0, 100.0, 100.0)
    assert score(built, ref, region, cell=1.0).accuracy == pytest.approx(0.5)
    tilted = Polygon([(0, 0), (50, 0), (50, 100), (0, 50)])  # inside the built green
    s = score(built, ref, region, cell=1.0, within=tilted)
    assert s.accuracy == pytest.approx(1.0) and s.kappa == pytest.approx(1.0)
    assert s.km2 == pytest.approx(tilted.area / 1e6, rel=0.05)
    assert s.region[2] == 50.0  # grid cut to the frame's bounds


def test_cli_calibrate_scores_the_frame_and_takes_crs(tmp_path: Path) -> None:
    area_yaml = tmp_path / "cal.yaml"
    area_yaml.write_text(
        f"name: cal\nbbox: [{E0}, {N0}, {E0 + 100}, {N0 + 100}]\ndeclination_deg: 25\n",
        encoding="utf-8",
    )
    built = _omap(tmp_path / "b.omap")
    # An OCAD reference with an unknown grid id (no georeferencing): needs --crs.
    ocd = tmp_path / "ref.ocd"
    ocd.write_bytes(
        _ocd([(406000, 3, _sq(0, 0, 1000))], params=f"\tm4000\tx{E0}\ty{N0}\ta0\ti1000")
    )
    args = ["calibrate", str(area_yaml), "--reference", str(ocd), "--built", str(built)]
    args += ["--cell", "2", "--out", str(tmp_path / "cal.md")]
    result = CliRunner().invoke(app, args)
    assert result.exit_code != 0
    result = CliRunner().invoke(app, [*args, "--crs", "EPSG:2193"])
    assert result.exit_code == 0, result.output
    scored = json.loads((tmp_path / "cal.json").read_text(encoding="utf-8"))[0]
    frame = frame_polygon_for(AREA)
    assert scored["km2"] <= frame.intersection(box(E0, N0, E0 + 40, N0 + 40)).area / 1e6 * 1.1


def frame_polygon_for(area: Area) -> Polygon:
    from mapgen.omap.surround import frame_polygon

    return frame_polygon(area, georef_for_area(area))

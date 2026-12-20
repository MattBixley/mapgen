from __future__ import annotations

from pathlib import Path
from typing import Any

import geopandas as gpd
import pytest
from shapely.geometry import Polygon

from mapgen.area import area_from_dict
from mapgen.cache import Workspace
from mapgen.features.rules import classify, load_rules
from mapgen.fetch.council import (
    CLASSES,
    Council,
    CouncilLayer,
    centreline,
    council_for_district,
    district_at,
    fetch_council,
    fetch_councils,
    load_council,
    resolve_layer,
)
from mapgen.resources import COUNCIL_DIR, RULES_DIR
from mapgen.web.picker import council_at, councils

AREA = area_from_dict({"name": "t", "bbox": [0, 0, 100, 100], "buffer_m": 10})


def _feature(i: int) -> dict[str, Any]:
    return {
        "type": "Feature",
        "properties": {"HEIGHT": 15.0 + i},
        "geometry": {"type": "Point", "coordinates": [float(i), 1.0]},
    }


class _Resp:
    status_code = 200

    def __init__(self, data: dict[str, Any], content: bytes = b"") -> None:
        self.data = data
        self.content = content

    def json(self) -> dict[str, Any]:
        return self.data

    def raise_for_status(self) -> None:
        return None


def _wfs_caps(types: dict[str, str]) -> bytes:
    body = "".join(
        f"<FeatureType><Name>{n}</Name><Title>{t}</Title></FeatureType>" for n, t in types.items()
    )
    return f'<WFS_Capabilities xmlns="http://www.opengis.net/wfs"><FeatureTypeList>{body}</FeatureTypeList></WFS_Capabilities>'.encode()


def _layer_list(
    params: dict[str, str], layers: dict[int, str], types: dict[str, str]
) -> _Resp | None:
    """A layer-list reply (ArcGIS ?f=json, WFS GetCapabilities), or None for a data query."""
    if params.get("f") == "json":
        return _Resp({"layers": [{"id": i, "name": n} for i, n in layers.items()]})
    if params.get("request") == "GetCapabilities":
        return _Resp({}, _wfs_caps(types))
    return None


class _Http:
    """Serves 2 pages, then an empty layer; records query params. Layer-list
    requests are answered from layers/types and not recorded; without them the
    list is unavailable, so the layer check is skipped."""

    def __init__(
        self,
        pages: list[dict[str, Any]],
        layers: dict[int, str] | None = None,
        types: dict[str, str] | None = None,
    ) -> None:
        self.pages = pages
        self.params: list[dict[str, str]] = []
        self.layers = layers
        self.types = types
        self.urls: list[str] = []

    def request(self, method: str, url: str, **kw: Any) -> _Resp:
        params = kw.get("params") or kw.get("data") or {}
        if params.get("f") == "json" and self.layers is None:
            return _Resp({"error": {"code": 499, "message": "Token Required"}})
        if params.get("request") == "GetCapabilities" and self.types is None:
            raise RuntimeError("no capabilities here")
        listed = _layer_list(params, self.layers or {}, self.types or {})
        if listed is not None:
            return listed
        self.params.append(params)
        self.urls.append(url)
        return _Resp(self.pages.pop(0))


def test_fetch_council_pages_and_caches(tmp_path: Path) -> None:
    council = Council("x", "credit", (CouncilLayer("trees", "https://h/0", ("HEIGHT",)),))
    http = _Http(
        [
            {"features": [_feature(0), _feature(1)], "exceededTransferLimit": True},
            {"features": [_feature(2)]},
        ]
    )
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    out = fetch_council(AREA, ws, council, http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    df = gpd.read_file(out, layer="x_trees")
    assert len(df) == 3 and df.crs.to_epsg() == 2193
    assert http.params[0]["geometry"] == "-10.0,-10.0,110.0,110.0"
    assert http.params[0]["outFields"] == "HEIGHT" and http.params[1]["resultOffset"] == "2"
    fetch_council(AREA, ws, council, http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    assert len(http.params) == 2  # second run served from cache


def test_fetch_council_empty_and_error(tmp_path: Path) -> None:
    council = Council("x", "c", (CouncilLayer("none", "https://h/1"),))
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    out = fetch_council(AREA, ws, council, http=_Http([{"features": []}]), sleep=lambda s: None)  # type: ignore[arg-type]
    assert len(gpd.read_file(out, layer="x_none")) == 0
    with pytest.raises(RuntimeError, match="council layer none"):
        fetch_council(
            AREA,
            ws,
            council,
            http=_Http([{"error": {"code": 400}}]),  # type: ignore[arg-type]
            force=True,
            sleep=lambda s: None,
        )


def test_load_council(tmp_path: Path) -> None:
    (tmp_path / "c.yaml").write_text(
        "credit: C\nlayers:\n  - {name: a, url: 'https://h/0/', fields: [X], where: 'X>1'}\n",
        encoding="utf-8",
    )
    c = load_council("c", tmp_path)
    assert c == Council("c", "C", (CouncilLayer("a", "https://h/0", ("X",), "X>1"),))
    with pytest.raises(FileNotFoundError):
        load_council("nope", tmp_path)
    assert load_council("dcc").layers[0].name == "street_trees"  # repo config parses


def _classified(layer: CouncilLayer, rows: list[dict[str, Any]], tmp_path: Path) -> list[str]:
    """Fetch rows through a fake server, then classify them with the repo rules."""
    feats = [
        {"type": "Feature", "properties": r, "geometry": {"type": "Point", "coordinates": [i, 1.0]}}
        for i, r in enumerate(rows)
    ]
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    http = _Http([{"features": feats}])
    out = fetch_council(AREA, ws, Council("x", "c", (layer,)), http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    df = gpd.read_file(out, layer=f"x_{layer.name}")
    rules = load_rules(RULES_DIR / "issprom2019.yaml")
    pairs = [
        (r, g)
        for r, g in zip(df.drop(columns="geometry").to_dict("records"), df.geometry, strict=True)
    ]
    mapped, _ = classify(rules, "council", layer.name, pairs)
    return sorted(f.symbol for f in mapped)


def test_council_classes_drive_the_rules(tmp_path: Path) -> None:
    dcc = load_council("dcc")
    trees = dcc.layers[0]
    rows: list[dict[str, Any]] = [
        {"HEIGHT": 18.0, "MATURITY": "Young"},
        {"HEIGHT": None, "MATURITY": "Old Mature"},
        {"HEIGHT": 6.0, "MATURITY": "Mature"},
    ]
    assert _classified(trees, rows, tmp_path / "a") == ["417", "417"]
    lines = next(lr for lr in load_council("qldc").layers if lr.name == "structures")
    rows = [{"SUBTYPE": 3}, {"SUBTYPE": 5}, {"SUBTYPE": 4}]  # fence, wall, steps
    assert _classified(lines, rows, tmp_path / "b") == ["515", "518"]
    qtrees = load_council("qldc").layers[0]
    rows = [{"SIZECLASS": "Very Large Tree >20m"}, {"SIZECLASS": "Small Tree 0-6m"}]
    assert _classified(qtrees, rows, tmp_path / "c") == ["417"]


def test_layer_class_of_and_bad_class(tmp_path: Path) -> None:
    layer = CouncilLayer("a", "u", class_field="T", classes=(("Garden Bed", "garden"),))
    assert layer.class_of({"T": " garden bed "}) == "garden" and layer.class_of({"T": "x"}) is None
    (tmp_path / "c.yaml").write_text(
        "layers:\n  - {name: a, url: u, class_field: T, classes: {lawn: [x]}}\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="unknown council class"):
        load_council("c", tmp_path)


def test_council_for_district() -> None:
    assert "dcc" in council_for_district("Dunedin City")
    assert council_for_district("Queenstown-Lakes District") == ["qldc"]
    assert council_for_district("Central Otago District") == ["codc"]
    assert council_for_district("Mackenzie District") == ["mackenzie"]
    assert council_for_district("Chatham Islands Territory") == []


def test_district_at_reads_admin_level_6() -> None:
    reply = {
        "osm3s": {"timestamp_osm_base": "2099-01-01T00:00:00Z"},
        "elements": [
            {"type": "area", "tags": {"admin_level": "6", "name": "Central Otago District"}}
        ],
    }
    http = _Http([reply])
    assert district_at(-45.04, 169.19, http) == "Central Otago District"  # type: ignore[arg-type]
    assert "is_in(-45.040000,169.190000)" in http.params[0]["data"]


def test_wfs_layer_query(tmp_path: Path) -> None:
    layer = CouncilLayer(
        "notable", "https://h/ows", ("no",), typename="geonode:notable_trees", kind="notable_tree"
    )
    http = _Http([{"features": [_feature(1)]}])
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    out = fetch_council(AREA, ws, Council("x", "c", (layer,)), http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    df = gpd.read_file(out, layer="x_notable")
    assert list(df["cls"]) == ["notable_tree"]
    q = http.params[0]
    assert (
        q["typeName"] == "geonode:notable_trees"
        and q["bbox"] == "-10.0,-10.0,110.0,110.0,EPSG:2193"
    )


# ---------------------------------------------------------------- new options

RULES = RULES_DIR / "issprom2019.yaml"
LINE: dict[str, Any] = {"type": "LineString", "coordinates": [[0.0, 0.0], [10.0, 0.0]]}
SQUARE: dict[str, Any] = {
    "type": "Polygon",
    "coordinates": [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]],
}
POINT: dict[str, Any] = {"type": "Point", "coordinates": [1.0, 1.0]}
Rows = list[tuple[dict[str, Any], dict[str, Any]]]


def _run(
    layer: CouncilLayer, rows: list[tuple[dict[str, Any], dict[str, Any]]], tmp_path: Path
) -> tuple[gpd.GeoDataFrame, list[tuple[str, tuple[str, ...]]]]:
    """Fetch (props, geometry) rows through a fake server; the gpkg frame and
    the (symbol, flags) each row gets from the repo rules."""
    feats = [{"type": "Feature", "properties": p, "geometry": g} for p, g in rows]
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    http = _Http([{"features": feats}])
    out = fetch_council(AREA, ws, Council("x", "c", (layer,)), http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    df = gpd.read_file(out, layer=f"x_{layer.name}")
    records = df.drop(columns="geometry").to_dict("records")
    pairs = zip(records, df.geometry, strict=True)
    mapped, _ = classify(load_rules(RULES), "council", layer.name, pairs)
    return df, [(f.symbol, tuple(f.flags)) for f in mapped]


NEW = (
    "gate",
    "bollard",
    "steps",
    "bridge",
    "boardwalk",
    "drain",
    "watercourse",
    "tree_group",
    "softfall",
    "seawall",
    "water",
)


def test_new_classes_drive_the_rules(tmp_path: Path) -> None:
    layer = CouncilLayer(
        "assets", "https://h/0", class_field="T", classes=tuple((v, v) for v in NEW)
    )
    rows: Rows = [
        ({"T": "gate"}, POINT),
        ({"T": "gate"}, LINE),
        ({"T": "bollard"}, POINT),
        ({"T": "bollard"}, LINE),
        ({"T": "steps"}, LINE),
        ({"T": "bridge"}, LINE),
        ({"T": "bridge"}, SQUARE),
        ({"T": "boardwalk"}, LINE),
        ({"T": "boardwalk"}, SQUARE),
        ({"T": "drain"}, LINE),
        ({"T": "watercourse"}, LINE),
        ({"T": "drain"}, SQUARE),
        ({"T": "tree_group"}, SQUARE),
        ({"T": "softfall"}, SQUARE),
        ({"T": "seawall"}, LINE),
        ({"T": "water"}, SQUARE),
        ({"T": "steps"}, POINT),  # no symbol for a stairs point
    ]
    df, got = _run(layer, rows, tmp_path)
    assert list(df["shape"][:3]) == ["point", "line", "point"]
    assert [s for s, _ in got] == [
        "519",
        "516",
        "531",
        "516",
        "532.6",
        "512.1",
        "501.5",
        "501.6",
        "501.5",
        "306",
        "305",
        "302",
        "405",
        "501.5",
        "515",
        "301",
    ]


def test_wall_heights_choose_the_symbol(tmp_path: Path) -> None:
    layer = CouncilLayer(
        "walls",
        "https://h/0",
        class_field="T",
        classes=(("R", "retaining_wall"), ("W", "wall")),
        height_field="H",
    )
    rows: Rows = [
        ({"T": "R", "H": 2.0}, LINE),
        ({"T": "R", "H": 1.0}, LINE),
        ({"T": "R", "H": None}, LINE),
        ({"T": "R", "H": 0}, LINE),  # 0 = not measured
        ({"T": "W", "H": 1.5}, LINE),
        ({"T": "W", "H": 0.8}, LINE),
        ({"T": "W", "H": None}, LINE),
    ]
    df, got = _run(layer, rows, tmp_path)
    assert [s for s, _ in got] == ["515", "513.2", "513.2", "513.2", "515", "513.1", "515"]
    assert got[1][1] == () and "height unknown" in got[2][1][0]
    assert df["height_m"].isna().tolist() == [False, False, True, True, False, False, True]


def test_height_bands_for_any_class(tmp_path: Path) -> None:
    layer = CouncilLayer(
        "bands",
        "https://h/0",
        kind="retaining_wall",
        height_field="B",
        height_values=(("High", 2.0), ("Low", 0.5)),
    )
    _, got = _run(layer, [({"B": "high "}, LINE), ({"B": "Low"}, LINE)], tmp_path)
    assert [s for s, _ in got] == ["515", "513.2"]


def test_status_field_drops_removed_rows(tmp_path: Path) -> None:
    layer = CouncilLayer(
        "trees",
        "https://h/0",
        kind="tree",
        height_field="H",
        status_field="Status",
        exclude_values=("Removed", "Out of Service"),
    )
    rows: Rows = [
        ({"Status": "Current", "H": 20}, POINT),
        ({"Status": "removed", "H": 20}, POINT),
        ({"Status": "Out of Service", "H": 20}, POINT),
        ({"Status": None, "H": 20}, POINT),
    ]
    df, got = _run(layer, rows, tmp_path)
    assert len(df) == 2 and [s for s, _ in got] == ["417", "417"]
    assert layer.excluded({"Status": "REMOVED"}) and not CouncilLayer("a", "u").excluded({})


def test_coded_values_match_as_text() -> None:
    layer = CouncilLayer("a", "u", class_field="Grade", classes=(("3", "tree"), ("8", "hedge")))
    assert layer.class_of({"Grade": 3.0}) == "tree" and layer.class_of({"Grade": 8}) == "hedge"
    assert layer.class_of({"Grade": float("nan")}) is None


def test_centreline_of_thin_polygons() -> None:
    straight = Polygon([(0, 0), (20, 0), (20, 0.4), (0, 0.4)])
    line = centreline(straight)
    assert line.geom_type == "LineString" and line.length == pytest.approx(20, abs=0.01)
    assert line.coords[0][1] == pytest.approx(0.2)
    # An L-shaped wall 0.5 m thick: the centreline follows both arms.
    ell = Polygon([(0, 0), (20, 0), (20, 20), (19.5, 20), (19.5, 0.5), (0, 0.5)])
    bent = centreline(ell)
    assert bent.geom_type in ("LineString", "MultiLineString")
    assert 36 < bent.length < 41 and bent.within(ell.buffer(0.01))
    wide = Polygon([(0, 0), (30, 0), (30, 30), (0, 30)])
    assert centreline(wide).geom_type == "LinearRing"  # not thin: its outline
    assert centreline(Polygon()).is_empty


def test_as_lines_layer(tmp_path: Path) -> None:
    layer = CouncilLayer("walls", "https://h/0", kind="wall", as_lines=True, max_width_m=20)
    multi = {
        "type": "MultiPolygon",
        "coordinates": [
            [[[0, 0], [20, 0], [20, 0.4], [0, 0.4], [0, 0]]],
            [[[0, 5], [20, 5], [20, 5.4], [0, 5.4], [0, 5]]],
        ],
    }
    df, got = _run(layer, [({}, SQUARE), ({}, multi), ({}, LINE)], tmp_path)
    assert list(df["shape"]) == ["line", "line", "line"]
    assert df.geometry[1].length == pytest.approx(40, abs=0.01)
    assert [s for s, _ in got] == ["515"] * 4  # the two-part wall is two lines


def test_several_councils_share_one_gpkg(tmp_path: Path) -> None:
    a = Council("a", "credit A", (CouncilLayer("trees", "https://h/0", kind="tree"),))
    b = Council("b", "credit B", (CouncilLayer("trees", "https://h/1", kind="tree"),))
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    page = {"features": [_feature(0)]}
    out = fetch_council(AREA, ws, [a, b], http=_Http([page, page]), sleep=lambda s: None)  # type: ignore[arg-type]
    assert sorted(gpd.list_layers(out)["name"]) == ["a_trees", "b_trees"]
    out = fetch_council(AREA, ws, b, http=_Http([]), sleep=lambda s: None)  # type: ignore[arg-type]
    assert list(gpd.list_layers(out)["name"]) == ["b_trees"]  # no stale layers


def test_fetch_councils_skips_a_failing_config(tmp_path: Path) -> None:
    good = Council("good", "credit G", (CouncilLayer("t", "https://h/0", kind="tree"),))
    bad = Council("bad", "credit B", (CouncilLayer("t", "https://h/1", kind="tree"),))
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    http = _Http([{"error": {"code": 500}}, {"features": [_feature(0)]}])
    out, credits, skipped = fetch_councils(AREA, ws, [bad, good], http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    assert out is not None and list(gpd.list_layers(out)["name"]) == ["good_t"]
    assert credits == ["credit G"]
    # The failure reaches report.md through Sources.skipped, not just the log.
    assert len(skipped) == 1 and skipped[0].startswith("council data (bad) skipped:")
    ws2 = Workspace("u", tmp_path / "c2", tmp_path / "o2")
    http = _Http([{"error": {"code": 500}}])
    out, credits, skipped = fetch_councils(AREA, ws2, [bad], http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    assert out is None and credits == [] and len(skipped) == 1


def test_paging_stops_when_server_ignores_the_offset(tmp_path: Path) -> None:
    """A server that ignores resultOffset returns page 1 with the "more" flag
    forever; the fetch must stop at the repeated page, not loop."""
    page = {"features": [_feature(0), _feature(1)], "exceededTransferLimit": True}

    class _Stuck(_Http):
        def request(self, method: str, url: str, **kw: Any) -> _Resp:
            listed = _layer_list(kw.get("params") or {}, {0: "trees"}, {})
            if listed is not None:
                return listed
            self.params.append(kw.get("params") or {})
            assert len(self.params) < 10, "paging did not stop"
            return _Resp(page)

    http = _Stuck([])
    council = Council("x", "c", (CouncilLayer("trees", "https://h/0", kind="tree"),))
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    out = fetch_council(AREA, ws, council, http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    assert len(http.params) == 2
    assert len(gpd.read_file(out, layer="x_trees")) == 2


def test_paging_is_capped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import mapgen.fetch.council as council_mod

    monkeypatch.setattr(council_mod, "MAX_PAGES", 3)
    pages = [{"features": [_feature(i)], "exceededTransferLimit": True} for i in range(5)]
    http = _Http(pages)
    council = Council("x", "c", (CouncilLayer("trees", "https://h/0", kind="tree"),))
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    out = fetch_council(AREA, ws, council, http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    assert len(http.params) == 3 and len(gpd.read_file(out, layer="x_trees")) == 3


def test_query_edits_refetch_the_layer(tmp_path: Path) -> None:
    """Editing a layer's where/fields/url/typename must not reuse the cached
    GeoJSON fetched with the old query."""
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    old = CouncilLayer("trees", "https://h/0", ("A",), kind="tree")
    new = CouncilLayer("trees", "https://h/0", ("A", "HEIGHT"), where="X=1", kind="tree")
    page = {"features": [_feature(0)]}
    http = _Http([page, page])
    fetch_council(AREA, ws, Council("x", "c", (old,)), http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    fetch_council(AREA, ws, Council("x", "c", (old,)), http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    assert len(http.params) == 1  # unchanged query: cached
    fetch_council(AREA, ws, Council("x", "c", (new,)), http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    assert len(http.params) == 2
    assert http.params[1]["where"] == "X=1" and http.params[1]["outFields"] == "A,HEIGHT"
    cached = sorted(p.name for p in (tmp_path / "c" / "t" / "council").glob("*.geojson"))
    assert len(cached) == 1  # the old query's file is gone


def test_wfs_layer_pages(tmp_path: Path) -> None:
    layer = CouncilLayer("notable", "https://h/ows", typename="g:n", kind="notable_tree")
    http = _Http(
        [
            {"features": [_feature(0), _feature(1)], "numberMatched": 3},
            {"features": [_feature(2)], "numberMatched": 3},
        ]
    )
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    out = fetch_council(AREA, ws, Council("x", "c", (layer,)), http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    assert len(gpd.read_file(out, layer="x_notable")) == 3
    assert [q["startIndex"] for q in http.params] == ["0", "2"]


def test_load_council_new_options_and_errors(tmp_path: Path) -> None:
    (tmp_path / "c.yaml").write_text(
        "layers:\n  - {name: w, url: u, kind: retaining_wall, as_lines: true, max_width_m: 3,\n"
        "     height_field: H, status_field: S, exclude_values: [Removed, 4]}\n",
        encoding="utf-8",
    )
    w = load_council("c", tmp_path).layers[0]
    assert w.as_lines and w.max_width_m == 3 and w.exclude_values == ("Removed", "4")
    (tmp_path / "typo.yaml").write_text(
        "layers:\n  - {name: a, url: u, as_line: true}\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="unknown option"):
        load_council("typo", tmp_path)
    (tmp_path / "dup.yaml").write_text(
        "layers:\n  - {name: a, url: u, kind: wall}\n  - {name: a, url: v, kind: fence}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unique"):
        load_council("dup", tmp_path)
    (tmp_path / "kind.yaml").write_text(
        "layers:\n  - {name: a, url: u, kind: lawn}\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="unknown kind"):
        load_council("kind", tmp_path)


@pytest.mark.parametrize("path", sorted(COUNCIL_DIR.glob("*.yaml")), ids=lambda p: p.stem)
def test_every_repo_config_loads(path: Path) -> None:
    council = load_council(path.stem)
    assert council.layers and council.districts and council.credit
    for layer in council.layers:
        assert layer.url.startswith("https://")
        assert layer.title, f"{path.stem}/{layer.name}: title (the portal's layer name) is needed"
        assert layer.kind or (layer.class_field and layer.classes), layer.name
        used = {layer.kind} if layer.kind else {c for _, c in layer.classes}
        assert used <= CLASSES
        named = set(layer.fields)
        for f in (layer.class_field, layer.height_field, layer.status_field, layer.maturity_field):
            assert not named or f is None or f in named, f"{path.stem}/{layer.name}: {f}"


def test_every_class_has_a_rule() -> None:
    covered: set[str] = set()
    for r in load_rules(RULES):
        cond = r.when.get("cls") if r.source == "council" else None
        covered |= set(cond) if isinstance(cond, list) else {cond} if cond else set()
    assert covered == CLASSES


def test_area_council_string_or_list() -> None:
    base: dict[str, Any] = {"name": "t", "bbox": [0, 0, 100, 100]}
    assert area_from_dict(base).councils == ()
    assert area_from_dict({**base, "council": "dcc"}).councils == ("dcc",)
    assert area_from_dict({**base, "council": "dcc, uoo"}).councils == ("dcc", "uoo")
    a = area_from_dict({**base, "council": ["dcc", "uoo"]})
    assert a.council == ("dcc", "uoo") and a.councils == ("dcc", "uoo")


def test_picker_offers_every_config_for_a_district(tmp_path: Path) -> None:
    for name in ("a", "b", "c"):
        district = "Other" if name == "c" else "Shared City"
        (tmp_path / f"{name}.yaml").write_text(
            f"districts: ['{district}']\nlayers: []\n", encoding="utf-8"
        )
    reply = {"elements": [{"type": "area", "tags": {"name": "Shared City"}}]}
    got = council_at(-45.0, 170.0, _Http([reply]), tmp_path)  # type: ignore[arg-type]
    assert got == {"district": "Shared City", "council": "a,b", "councils": ["a", "b"]}
    assert councils(tmp_path) == ["a", "b", "c", "a,b"]
    none = council_at(-45.0, 170.0, _Http([{"elements": []}]), tmp_path)  # type: ignore[arg-type]
    assert none == {"district": None, "council": None, "councils": []}


def test_duplicates_scaled_heights_and_area_points(tmp_path: Path) -> None:
    layer = CouncilLayer(
        "walls",
        "https://h/0",
        class_field="T",
        classes=(("R", "retaining_wall"), ("G", "garden")),
        height_field="H",
        height_scale=0.001,
    )
    rows: Rows = [
        ({"T": "R", "H": 1940}, LINE),
        ({"T": "R", "H": 1940}, LINE),  # the same feature again: dropped
        ({"T": "R", "H": 1120}, {"type": "LineString", "coordinates": [[0.0, 5.0], [9.0, 5.0]]}),
        ({"T": "G"}, POINT),  # a garden point has no shape to draw
    ]
    df, got = _run(layer, rows, tmp_path)
    assert len(df) == 3 and list(df["height_m"][:2]) == [1.94, 1.12]
    assert [s for s, _ in got] == ["515", "513.2"]


# ------------------------------------------------------- layer-list checks


def _one_page() -> list[dict[str, Any]]:
    return [{"features": [_feature(0)]}]


def test_layer_with_matching_title_is_fetched_as_configured() -> None:
    layer = CouncilLayer("trees", "https://h/rest/MapServer/3", title="Street Trees")
    http = _Http([], layers={3: "Street_Trees", 4: "Benches"})
    got, note = resolve_layer(layer, http, lambda s: None)  # type: ignore[arg-type]
    assert got == layer and note is None


def test_renumbered_layer_is_found_by_title(tmp_path: Path) -> None:
    """The council moved Street Trees from 3 to 7: fetch 7 and say so in the report."""
    layer = CouncilLayer("trees", "https://h/rest/MapServer/3", title="Street Trees", kind="tree")
    http = _Http(_one_page(), layers={3: "Benches", 7: "Street Trees"})
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    councils = [Council("x", "c", (layer,))]
    out, credits, notes = fetch_councils(AREA, ws, councils, http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    assert http.urls == ["https://h/rest/MapServer/7/query"]
    assert credits == ["c"]
    assert len(notes) == 1 and "now layer 7, not 3" in notes[0]
    assert out is not None and len(gpd.read_file(out, layer="x_trees")) == 1


def test_missing_title_raises_instead_of_fetching_another_layer() -> None:
    layer = CouncilLayer("trees", "https://h/rest/MapServer/3", title="Street Trees")
    http = _Http([], layers={3: "Benches"})
    with pytest.raises(
        RuntimeError, match=r"no layer named 'Street Trees' \(layer 3 is now 'Benches'\)"
    ):
        resolve_layer(layer, http, lambda s: None)  # type: ignore[arg-type]
    assert http.params == []


def test_two_layers_with_the_title_is_ambiguous() -> None:
    layer = CouncilLayer("trees", "https://h/rest/MapServer/3", title="Trees")
    http = _Http([], layers={3: "Benches", 5: "Trees", 6: "trees"})
    with pytest.raises(RuntimeError, match=r"layers \[5, 6\] are all named"):
        resolve_layer(layer, http, lambda s: None)  # type: ignore[arg-type]


def test_untitled_layer_must_still_exist() -> None:
    layer = CouncilLayer("trees", "https://h/rest/MapServer/12")
    with pytest.raises(RuntimeError, match="has no layer 12"):
        resolve_layer(layer, _Http([], layers={0: "a"}), lambda s: None)  # type: ignore[arg-type]


def test_unreadable_layer_list_skips_the_check() -> None:
    class _Down(_Http):
        def request(self, method: str, url: str, **kw: Any) -> _Resp:
            if (kw.get("params") or {}).get("f") == "json":
                return _Resp({"error": {"code": 499, "message": "Token Required"}})
            return super().request(method, url, **kw)

    layer = CouncilLayer("trees", "https://h/rest/MapServer/3", title="Street Trees")
    got, note = resolve_layer(layer, _Down([]), lambda s: None)  # type: ignore[arg-type]
    assert got == layer and note is None


def test_layer_list_is_read_once_per_service() -> None:
    calls = []

    class _Count(_Http):
        def request(self, method: str, url: str, **kw: Any) -> _Resp:
            calls.append(url)
            return super().request(method, url, **kw)

    http = _Count([])
    catalogues: dict[str, Any] = {}
    for i in (0, 1, 2):
        layer = CouncilLayer("a", f"https://h/rest/MapServer/{i}")
        resolve_layer(layer, http, lambda s: None, catalogues)  # type: ignore[arg-type]
    assert calls == ["https://h/rest/MapServer"]


def test_url_without_layer_id_is_not_checked() -> None:
    layer = CouncilLayer("a", "u")
    assert resolve_layer(layer, _Http([], layers={}), lambda s: None) == (layer, None)  # type: ignore[arg-type]


def test_wfs_typename_found_with_or_without_workspace_prefix() -> None:
    http = _Http([], types={"geonode:notable_trees": "Notable Trees"})
    for typename in ("geonode:notable_trees", "notable_trees"):
        layer = CouncilLayer("t", "https://h/ows", typename=typename)
        assert resolve_layer(layer, http, lambda s: None)[1] is None  # type: ignore[arg-type]


def test_wfs_renamed_typename_found_by_title() -> None:
    http = _Http([], types={"geonode:notable_trees_2026": "Notable Trees"})
    layer = CouncilLayer(
        "t", "https://h/ows", title="Notable trees", typename="geonode:notable_trees"
    )
    got, note = resolve_layer(layer, http, lambda s: None)  # type: ignore[arg-type]
    assert got.typename == "geonode:notable_trees_2026"
    assert note and "update the typename" in note


def test_wfs_missing_typename_raises() -> None:
    http = _Http([], types={"geonode:parks": "Parks"})
    layer = CouncilLayer(
        "t", "https://h/ows", title="Notable Trees", typename="geonode:notable_trees"
    )
    with pytest.raises(RuntimeError, match="no feature type geonode:notable_trees and none titled"):
        resolve_layer(layer, http, lambda s: None)  # type: ignore[arg-type]


def test_title_option_loads(tmp_path: Path) -> None:
    (tmp_path / "c.yaml").write_text(
        "layers:\n  - {name: a, url: 'https://h/0', title: Street Trees, kind: tree}\n",
        encoding="utf-8",
    )
    assert load_council("c", tmp_path).layers[0].title == "Street Trees"

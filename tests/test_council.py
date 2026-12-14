from __future__ import annotations

from pathlib import Path
from typing import Any

import geopandas as gpd
import pytest

from mapgen.area import area_from_dict
from mapgen.cache import Workspace
from mapgen.features.rules import classify, load_rules
from mapgen.fetch.council import (
    Council,
    CouncilLayer,
    council_for_district,
    district_at,
    fetch_council,
    load_council,
)

AREA = area_from_dict({"name": "t", "bbox": [0, 0, 100, 100], "buffer_m": 10})


def _feature(i: int) -> dict[str, Any]:
    return {
        "type": "Feature",
        "properties": {"HEIGHT": 15.0 + i},
        "geometry": {"type": "Point", "coordinates": [float(i), 1.0]},
    }


class _Resp:
    status_code = 200

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def json(self) -> dict[str, Any]:
        return self.data

    def raise_for_status(self) -> None:
        return None


class _Http:
    """Serves 2 pages, then an empty layer; records query params."""

    def __init__(self, pages: list[dict[str, Any]]) -> None:
        self.pages = pages
        self.params: list[dict[str, str]] = []

    def request(self, method: str, url: str, **kw: Any) -> _Resp:
        self.params.append(kw.get("params") or kw.get("data") or {})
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
    df = gpd.read_file(out, layer="trees")
    assert len(df) == 3 and df.crs.to_epsg() == 2193
    assert http.params[0]["geometry"] == "-10.0,-10.0,110.0,110.0"
    assert http.params[0]["outFields"] == "HEIGHT" and http.params[1]["resultOffset"] == "2"
    fetch_council(AREA, ws, council, http=http, sleep=lambda s: None)  # type: ignore[arg-type]
    assert len(http.params) == 2  # second run served from cache


def test_fetch_council_empty_and_error(tmp_path: Path) -> None:
    council = Council("x", "c", (CouncilLayer("none", "https://h/1"),))
    ws = Workspace("t", tmp_path / "c", tmp_path / "o")
    out = fetch_council(AREA, ws, council, http=_Http([{"features": []}]), sleep=lambda s: None)  # type: ignore[arg-type]
    assert len(gpd.read_file(out, layer="none")) == 0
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
        "credit: C\nlayers:\n  - {name: a, url: 'https://h/0/', fields: [X], where: 'X>1'}\n"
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
    df = gpd.read_file(out, layer=layer.name)
    rules = load_rules(Path("rules/issprom2019.yaml"))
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
        "layers:\n  - {name: a, url: u, class_field: T, classes: {lawn: [x]}}\n"
    )
    with pytest.raises(ValueError, match="unknown council class"):
        load_council("c", tmp_path)


def test_council_for_district() -> None:
    assert council_for_district("Dunedin City") == "dcc"
    assert council_for_district("Queenstown-Lakes District") == "qldc"
    assert council_for_district("Central Otago District") == "codc"
    assert council_for_district("Waitaki District") is None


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
    df = gpd.read_file(out, layer="notable")
    assert list(df["cls"]) == ["notable_tree"]
    q = http.params[0]
    assert (
        q["typeName"] == "geonode:notable_trees"
        and q["bbox"] == "-10.0,-10.0,110.0,110.0,EPSG:2193"
    )

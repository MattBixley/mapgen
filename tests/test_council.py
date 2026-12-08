from __future__ import annotations

from pathlib import Path
from typing import Any

import geopandas as gpd
import pytest

from mapgen.area import area_from_dict
from mapgen.cache import Workspace
from mapgen.fetch.council import Council, CouncilLayer, fetch_council, load_council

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
        self.params.append(kw["params"])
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

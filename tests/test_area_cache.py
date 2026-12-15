from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from mapgen.area import area_from_dict, load_area
from mapgen.cache import Workspace, download, env_key

CAMPUS: dict[str, Any] = {
    "name": "t",
    "bbox": [1406486, 4917206, 1407809, 4918360],
    "buffer_m": 100,
    "lidar": {"dataset": "NZ21_Dunedin"},
}


def test_area_buffer_and_defaults() -> None:
    a = area_from_dict(CAMPUS)
    assert a.buffered_bbox == (1406386, 4917106, 1407909, 4918460)
    assert a.scale == 4000
    assert a.lidar.dataset == "NZ21_Dunedin"


def test_area_wgs84_is_dunedin() -> None:
    lon0, lat0, lon1, lat1 = area_from_dict(CAMPUS).bbox_wgs84(buffered=False)
    assert 170.50 < lon0 < lon1 < 170.53
    assert -45.88 < lat0 < lat1 < -45.85


@pytest.mark.parametrize(
    "patch",
    [{"bbox": [2, 0, 1, 1]}, {"bbox": [0, 0, 1]}, {"crs": "EPSG:4326"}],
)
def test_area_rejects_bad_input(patch: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        area_from_dict({**CAMPUS, **patch})


def test_load_area_by_name_and_path(tmp_path: Path) -> None:
    (tmp_path / "x.yaml").write_text("name: x\nbbox: [0, 0, 10, 10]\n", encoding="utf-8")
    assert load_area("x", tmp_path).name == "x"
    assert load_area(str(tmp_path / "x.yaml")).bbox == (0, 0, 10, 10)
    with pytest.raises(FileNotFoundError):
        load_area("nope", tmp_path)
    (tmp_path / "bad.yaml").write_text("- 1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_area("bad", tmp_path)


def test_repo_campus_area_loads() -> None:
    assert load_area("otago-campus").lidar.dataset == "NZ21_Dunedin"


def test_workspace_paths(tmp_path: Path) -> None:
    ws = Workspace("a", tmp_path / "c", tmp_path / "o")
    assert ws.cache("lidar") == tmp_path / "c" / "a" / "lidar"
    assert ws.cache("lidar").is_dir()
    assert ws.output.is_dir()


class _Resp:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *a: object) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    def iter_content(self, chunk_size: int) -> list[bytes]:
        return [self.body]


class _Http:
    def __init__(self) -> None:
        self.calls = 0

    def get(self, url: str, **kw: object) -> _Resp:
        self.calls += 1
        return _Resp(b"data")


def test_download_writes_then_uses_cache(tmp_path: Path) -> None:
    http = _Http()
    dest = tmp_path / "sub" / "f.bin"
    download("http://x", dest, http=http)  # type: ignore[arg-type]
    download("http://x", dest, http=http)  # type: ignore[arg-type]
    assert dest.read_bytes() == b"data"
    assert http.calls == 1
    assert not (tmp_path / "sub" / "f.bin.part").exists()


def test_env_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K", " abc ")
    assert env_key("K") == "abc"
    monkeypatch.delenv("K")
    with pytest.raises(RuntimeError, match="K is not set"):
        env_key("K")

"""Cache folders remember the extent they were fetched for; writes are atomic."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mapgen import cache
from mapgen.cache import (
    Workspace,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    read_manifest,
)


def test_atomic_writes_leave_no_part_file(tmp_path: Path) -> None:
    atomic_write_json(tmp_path / "a" / "x.json", {"k": "Toitū"}, indent=1)
    assert json.loads((tmp_path / "a" / "x.json").read_text(encoding="utf-8")) == {"k": "Toitū"}
    atomic_write_text(tmp_path / "t.txt", "hi")
    atomic_write_bytes(tmp_path / "b.bin", b"\x00")
    assert (tmp_path / "t.txt").read_text(encoding="utf-8") == "hi"
    assert not list(tmp_path.rglob("*.part"))


def test_interrupted_write_keeps_old_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "x.json"
    atomic_write_json(path, {"good": 1})

    def boom(_src: object, _dst: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("mapgen.cache.os.replace", boom)
    with pytest.raises(KeyboardInterrupt):
        atomic_write_json(path, {"good": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"good": 1}


def test_cache_for_refetches_on_extent_change(tmp_path: Path) -> None:
    ws = Workspace("a", tmp_path / "c", tmp_path / "o")
    folder = ws.cache("osm")
    (folder / "overpass.json").write_text("{}", encoding="utf-8")
    # No manifest (a cache from before manifests): emptied once.
    assert ws.cache_for("osm", {"extent": (0.0, 0.0, 10.0, 10.0)})
    assert not (folder / "overpass.json").exists()
    assert read_manifest(folder) == {"extent": [0.0, 0.0, 10.0, 10.0]}
    (folder / "overpass.json").write_text("{}", encoding="utf-8")
    # Same stamp (tuples or lists): kept.
    assert not ws.cache_for("osm", {"extent": [0.0, 0.0, 10.0, 10.0]})
    assert (folder / "overpass.json").exists()
    # Moved area: emptied.
    assert ws.cache_for("osm", {"extent": [5.0, 0.0, 15.0, 10.0]})
    assert not (folder / "overpass.json").exists()


def test_cache_for_keep_patterns_and_refresh(tmp_path: Path) -> None:
    ws = Workspace("a", tmp_path / "c", tmp_path / "o")
    folder = ws.cache("lidar")
    stamp = {"extent": [0, 0, 1, 1], "dataset": "NZ21_X"}
    ws.cache_for("lidar", stamp)
    for name in ("a.laz", "NZ21_X_TileIndex.zip", "dataset.json"):
        (folder / name).write_text("x", encoding="utf-8")
    (folder / "sub").mkdir()
    (folder / "sub" / "f").write_text("x", encoding="utf-8")
    keep = ("*_TileIndex.zip", "dataset.json")
    assert ws.cache_for(
        "lidar", {**stamp, "extent": [0, 0, 2, 2]}, keep=keep, keep_on_refresh=("*.laz",)
    )
    assert sorted(p.name for p in folder.iterdir()) == [
        "NZ21_X_TileIndex.zip",
        "a.laz",
        "dataset.json",
        "manifest.json",
    ]
    # refresh: only keep_on_refresh survives, even with the same stamp.
    assert ws.cache_for(
        "lidar",
        {**stamp, "extent": [0, 0, 2, 2]},
        refresh=True,
        keep=keep,
        keep_on_refresh=("*.laz",),
    )
    assert sorted(p.name for p in folder.iterdir()) == ["a.laz", "manifest.json"]


def test_unreadable_manifest_counts_as_stale(tmp_path: Path) -> None:
    ws = Workspace("a", tmp_path / "c", tmp_path / "o")
    (ws.cache("osm") / cache.MANIFEST).write_text("{trunc", encoding="utf-8")
    assert read_manifest(ws.cache("osm")) is None
    assert ws.cache_for("osm", {"extent": [1, 2, 3, 4]})


def test_workspace_cannot_empty_folders_outside_the_cache(tmp_path: Path) -> None:
    """An area file named after another folder had that folder's files deleted."""
    victim = tmp_path / "victim" / "osm" / "keep.txt"
    victim.parent.mkdir(parents=True)
    victim.write_text("x", encoding="utf-8")
    for name in ("../victim", str(tmp_path / "victim")):
        with pytest.raises(ValueError, match="area name"):
            Workspace(name, tmp_path / "c", tmp_path / "o").cache_for("osm", {"a": 1})
    assert victim.exists()

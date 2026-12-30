"""Rebuilds keep edited maps (mapgen.omap.keep)."""

from __future__ import annotations

from pathlib import Path

import pytest

from mapgen.omap.keep import RECORD, choose_target, is_edited, record_built


def _build(folder: Path, text: str, *, force: bool = False) -> Path:
    target = choose_target(folder / "a.omap", force=force)
    target.path.write_text(text, encoding="utf-8")
    record_built(target.path)
    return target.path


def test_unedited_map_is_replaced(tmp_path: Path) -> None:
    assert _build(tmp_path, "one").name == "a.omap"
    assert _build(tmp_path, "two").name == "a.omap"
    assert _build(tmp_path, "three", force=True).name == "a.omap"
    assert sorted(p.name for p in tmp_path.glob("*.omap")) == ["a.omap"]  # no needless backup


def test_edited_map_is_kept(tmp_path: Path) -> None:
    mine = _build(tmp_path, "one")
    mine.write_text("my edits", encoding="utf-8")
    assert choose_target(mine).kept == mine
    new = _build(tmp_path, "two")
    assert new.name == "a-new.omap"
    assert _build(tmp_path, "three") == new  # the unedited new map is replaced
    new.write_text("edits here too", encoding="utf-8")
    assert _build(tmp_path, "four").name == "a-new-2.omap"
    assert mine.read_text(encoding="utf-8") == "my edits"
    assert new.read_text(encoding="utf-8") == "edits here too"


def test_force_never_overwrites_a_backup(tmp_path: Path) -> None:
    mine = _build(tmp_path, "one")
    for n, name in enumerate(["a-backup.omap", "a-backup-2.omap"]):
        mine.write_text(f"edit {n}", encoding="utf-8")
        assert _build(tmp_path, "new", force=True) == mine
        assert (tmp_path / name).read_text(encoding="utf-8") == f"edit {n}"
    assert (tmp_path / "a-backup.omap").read_text(encoding="utf-8") == "edit 0"


@pytest.mark.parametrize("record", [None, "not json", "[]"])
def test_map_without_a_usable_record_counts_as_edited(tmp_path: Path, record: str | None) -> None:
    path = tmp_path / "a.omap"
    assert not is_edited(path)
    path.write_text("from an older mapgen", encoding="utf-8")
    if record is not None:
        (tmp_path / RECORD).write_text(record, encoding="utf-8")
    assert is_edited(path)

"""Automatic declination for areas without declination_deg."""

from __future__ import annotations

from pathlib import Path

import pytest

import mapgen.fetch.declination as decl
from mapgen.area import Area
from mapgen.cache import Workspace

AREA = Area(name="d", bbox=(1407000, 4917000, 1407600, 4917900))


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[float, float]]:
    seen: list[tuple[float, float]] = []

    def fake(lat: float, lon: float) -> float:
        seen.append((lat, lon))
        return 26.0 + len(seen) + 0.004

    monkeypatch.setattr(decl, "declination", fake)
    return seen


def test_looked_up_once_then_cached(tmp_path: Path, calls: list[tuple[float, float]]) -> None:
    ws = Workspace("d", tmp_path)
    assert decl.with_declination(AREA, ws, online=False).declination_deg is None
    assert decl.with_declination(AREA, ws).declination_deg == 27.0
    assert decl.with_declination(AREA, ws).declination_deg == 27.0
    assert decl.with_declination(AREA, ws, online=False).declination_deg == 27.0
    assert len(calls) == 1
    lat, lon = calls[0]
    assert lat == pytest.approx(-45.87, abs=0.02) and lon == pytest.approx(170.51, abs=0.02)
    assert decl.with_declination(AREA, ws, refresh=True).declination_deg == 28.0
    moved = Area(name="d", bbox=(1408000, 4917000, 1408600, 4917900))
    assert decl.with_declination(moved, ws).declination_deg == 29.0


def test_area_file_wins_and_bad_cache_is_refetched(
    tmp_path: Path, calls: list[tuple[float, float]]
) -> None:
    ws = Workspace("d", tmp_path)
    given = Area(name="d", bbox=AREA.bbox, declination_deg=25.0)
    assert decl.with_declination(given, ws) is given and not calls
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "declination.json").write_text("broken", encoding="utf-8")
    assert decl.with_declination(AREA, ws).declination_deg == 27.0

"""Shared test setup."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolated_user_dirs(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the developer's own config.toml, downloaded tools and Mapper out of every test."""
    root: Path = tmp_path_factory.mktemp("user")
    monkeypatch.setenv("MAPGEN_CONFIG", str(root / "config"))
    monkeypatch.setenv("MAPGEN_DATA", str(root / "data"))
    monkeypatch.setattr("mapgen.tools.mapper_symbol_sets", lambda: None)

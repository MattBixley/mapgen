"""CLI wiring: --refresh reaches the pipeline."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from mapgen.cli import app

runner = CliRunner()


def _area(tmp_path: Path) -> Path:
    path = tmp_path / "t.yaml"
    path.write_text(
        "name: t\nbbox: [1407000, 4917000, 1407600, 4917900]\ndeclination_deg: 26.4\n",
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize("args, refresh", [([], False), (["--refresh"], True)])
def test_build_passes_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: list[str], refresh: bool
) -> None:
    import mapgen.pipeline as pl
    from mapgen.features.rules import RuleReport
    from mapgen.omap.writer import WriteReport

    seen: dict[str, Any] = {}

    def fake_build(area: Any, ws: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return pl.BuildResult(
            omap=tmp_path / "t.omap",
            report_path=tmp_path / "report.md",
            write=WriteReport(tmp_path / "t.omap"),
            rules=RuleReport(),
            passages=[],
            flags=Counter(),
        )

    monkeypatch.setattr(pl, "build", fake_build)
    result = runner.invoke(app, ["build", str(_area(tmp_path)), *args])
    assert result.exit_code == 0, result.output
    assert seen["refresh"] is refresh


def test_fetch_passes_refresh_and_lists_skips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mapgen.pipeline as pl

    seen: dict[str, Any] = {}

    def fake_fetch_all(area: Any, ws: Any, **kwargs: Any) -> pl.Sources:
        seen.update(kwargs)
        return pl.Sources(skipped=["landcover skipped: RuntimeError: no DSM"])

    monkeypatch.setattr(pl, "fetch_all", fake_fetch_all)
    result = runner.invoke(app, ["fetch", str(_area(tmp_path)), "--refresh"])
    assert result.exit_code == 0, result.output
    assert seen["refresh"] is True
    assert "landcover skipped: RuntimeError: no DSM" in result.output

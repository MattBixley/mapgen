from __future__ import annotations

import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from mapgen import __version__
from mapgen.cli import app
from mapgen.tools import TOOLS, ToolSpec, locate, locate_all

runner = CliRunner()

EXE = ToolSpec(name="demo", env_var="DEMO_BIN", path_names=("demo64", "demo"), purpose="test")
DIR = ToolSpec(name="dir", env_var="DEMO_DIR", path_names=(), purpose="test", is_dir=True)


def _make_exe(path: Path) -> Path:
    if sys.platform == "win32":
        path = path.with_name(path.name + ".exe")  # shutil.which needs a PATHEXT suffix
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_env_var_wins_over_path(tmp_path: Path) -> None:
    on_path = _make_exe(tmp_path / "demo")
    configured = _make_exe(tmp_path / "configured")
    status = locate(EXE, {"DEMO_BIN": str(configured), "PATH": str(on_path.parent)})
    assert status.found
    assert status.path == configured
    assert status.source == "env"


def test_env_var_pointing_nowhere_is_missing(tmp_path: Path) -> None:
    status = locate(EXE, {"DEMO_BIN": str(tmp_path / "nope"), "PATH": ""})
    assert not status.found
    assert status.source == "missing"


def test_path_lookup_tries_names_in_order(tmp_path: Path) -> None:
    _make_exe(tmp_path / "demo")
    first = _make_exe(tmp_path / "demo64")
    status = locate(EXE, {"PATH": str(tmp_path)})
    assert status.path == first
    assert status.source == "PATH"


def test_directory_tool_needs_a_directory(tmp_path: Path) -> None:
    assert locate(DIR, {"DEMO_DIR": str(tmp_path)}).found
    a_file = tmp_path / "f"
    a_file.write_text("", encoding="utf-8")
    assert not locate(DIR, {"DEMO_DIR": str(a_file)}).found


def test_locate_all_covers_every_tool() -> None:
    assert [s.spec for s in locate_all({"PATH": ""})] == list(TOOLS)


def test_version_command() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_doctor_fails_when_tools_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mp = monkeypatch
    mp.chdir(tmp_path)  # keep a developer's own .env out of the test
    mp.setenv("PATH", "")
    for spec in TOOLS:
        mp.delenv(spec.env_var, raising=False)
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1
    assert "MISSING" in result.output


def test_doctor_passes_when_all_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mp = monkeypatch
    for spec in TOOLS:
        target = tmp_path / spec.env_var
        if spec.is_dir:
            target.mkdir()
        else:
            target = _make_exe(target)
        mp.setenv(spec.env_var, str(target))
    mp.setenv("LINZ_LDS_KEY", "lds-0123456789")
    mp.setenv("LINZ_BASEMAPS_KEY", "bm-0123456789")
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0
    assert "MISSING" not in result.output
    assert "0123456789" not in result.output  # keys are masked
    assert "https://github.com/karttapullautin/karttapullautin (GPL-3.0)" in result.output


def test_version_option() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"mapgen {__version__}"


def test_python_dash_m_runs_cli() -> None:
    import subprocess
    import sys

    out = subprocess.run(
        [sys.executable, "-m", "mapgen", "--version"], capture_output=True, text=True, check=True
    )
    assert __version__ in out.stdout


def test_doctor_names_a_configured_path_that_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mp = monkeypatch
    mp.chdir(tmp_path)
    mp.setenv("PATH", "")
    for spec in TOOLS:
        mp.delenv(spec.env_var, raising=False)
    gone = tmp_path / "moved" / "pullauta"
    mp.setenv("MAPGEN_PULLAUTA", str(gone))
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1
    assert f"MAPGEN_PULLAUTA points to a missing path: {gone}" in result.output
    assert "set MAPGEN_LAS2LAS" in result.output
    assert "ISOM 2017-2" in result.output

from __future__ import annotations

import errno
import os
import re
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from mapgen import __version__, tools
from mapgen.area import STANDARDS
from mapgen.cli import app
from mapgen.fetch.topo50 import load_topo50_layers
from mapgen.pipeline import DEFAULT_PULLAUTA_INI, load_lds_layers
from mapgen.resources import RULES_DIR
from mapgen.tools import TOOLS, ToolSpec, ToolStatus, locate, locate_all, mapper_symbol_sets
from mapgen.web.picker import councils

runner = CliRunner()

EXE = ToolSpec(name="demo", env_var="DEMO_BIN", path_names=("demo64", "demo"), purpose="test")
SYMBOLS = next(spec for spec in TOOLS if spec.env_var == "MAPGEN_OOM_SYMBOLS")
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


def test_tools_in_the_current_folder_are_not_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Windows looks there before PATH; an empty or "." PATH entry does it anywhere."""
    maps, real = tmp_path / "maps", tmp_path / "bin"
    maps.mkdir()
    real.mkdir()
    _make_exe(maps / "demo64")
    monkeypatch.chdir(maps)
    assert not locate(EXE, {"PATH": os.pathsep.join(["", "."])}).found
    wanted = _make_exe(real / "demo")
    assert locate(EXE, {"PATH": os.pathsep.join(["", ".", str(real)])}).path == wanted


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


class _FakeServer:
    server_address = ("127.0.0.1", 1)

    def serve_forever(self) -> None:
        raise KeyboardInterrupt

    def server_close(self) -> None:
        pass


@pytest.fixture
def pick_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty current folder, no tools set, and a picker that stops at once."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("MAPGEN_DATA", str(tmp_path / "data"))
    for spec in TOOLS:
        monkeypatch.delenv(spec.env_var, raising=False)
    monkeypatch.setattr("mapgen.web.picker.make_server", lambda port: _FakeServer())
    return tmp_path


def test_pick_stops_in_a_folder_that_cannot_build(
    pick_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mapgen.cli.checkout_dir", lambda: None)  # a developer's own .env
    result = runner.invoke(app, ["pick", "--no-browser"])
    assert result.exit_code == 1
    assert "map area picker" not in result.output
    for text in (str(pick_folder), "MAPGEN_OOM_SYMBOLS", "las2las"):
        assert text in result.output
    assert "mapgen doctor" in result.output


def test_pick_points_to_the_checkout_with_the_settings(
    pick_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = pick_folder / "checkout"
    monkeypatch.setattr("mapgen.cli.checkout_dir", lambda: checkout)
    result = runner.invoke(app, ["pick", "--no-browser"])
    assert result.exit_code == 1 and f'cd "{checkout}"' in result.output


def test_shipped_files_are_found_from_any_folder(pick_folder: Path) -> None:
    for std in STANDARDS.values():
        assert (RULES_DIR / std.rules_file).is_file()
    assert load_lds_layers() and load_topo50_layers() and DEFAULT_PULLAUTA_INI.is_file()
    assert "dcc" in councils()
    assert "3 rule sets" in runner.invoke(app, ["doctor"]).output


def test_pick_only_warns_about_lidar_tools(
    pick_folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (pick_folder / "symbols").mkdir()
    monkeypatch.setenv("MAPGEN_OOM_SYMBOLS", str(pick_folder / "symbols"))
    result = runner.invoke(app, ["pick", "--no-browser"])
    assert result.exit_code == 0
    assert "map area picker" in result.output
    assert "lidar builds will fail" in result.output and "las2las" in result.output


def test_pick_explains_a_port_in_use(pick_folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (pick_folder / "symbols").mkdir()
    monkeypatch.setenv("MAPGEN_OOM_SYMBOLS", str(pick_folder / "symbols"))

    def busy(port: int) -> None:
        raise OSError(errno.EADDRINUSE, "Address already in use")

    monkeypatch.setattr("mapgen.web.picker.make_server", busy)
    result = runner.invoke(app, ["pick", "--no-browser"])
    assert result.exit_code == 1
    assert "port 8765 is in use" in result.output and "--port 8766" in result.output


# --- symbol sets of an installed Mapper ------------------------------------------


def test_newest_mapper_symbol_sets_are_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in ("ProgramFiles", "LOCALAPPDATA", "MAPGEN_OOM_SYMBOLS"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(tools, "mapper_symbol_sets", mapper_symbol_sets)  # conftest hides it
    assert tools.mapper_symbol_sets() is None
    for version in ("0.9.6", "0.10.0"):
        (tmp_path / f"OpenOrienteering Mapper {version}/symbol sets/4000").mkdir(parents=True)
    (tmp_path / "OpenOrienteering Mapper 1.0/symbol sets").mkdir(parents=True)  # no sets in it
    newest = tmp_path / "OpenOrienteering Mapper 0.10.0/symbol sets"
    status = locate(SYMBOLS, {})
    assert (status.path, status.source) == (newest, "Mapper")
    own = tmp_path / "own"
    own.mkdir()
    assert locate(SYMBOLS, {"MAPGEN_OOM_SYMBOLS": str(own)}).path == own


def test_release_smoke_check_expects_every_rule_set() -> None:
    """release.yml runs only on a tag: 0.6.0 failed there on a stale rule-set count."""
    workflow = Path(__file__).parents[1] / ".github/workflows/release.yml"
    found = re.search(r"\^data \+(\d+) rule sets", workflow.read_text(encoding="utf-8"))
    assert found is not None
    assert int(found[1]) == len(list(RULES_DIR.glob("*.yaml")))


@pytest.mark.parametrize(
    ("system", "machine", "name"),
    [("Darwin", "arm64", "macOS"), ("Linux", "aarch64", "Linux arm64"), ("Linux", "x86_64", None)],
)
def test_says_where_lidar_maps_do_not_work(
    system: str, machine: str, name: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("platform.system", lambda: system)
    monkeypatch.setattr("platform.machine", lambda: machine)
    spec = next(s for s in TOOLS if s.name == "las2las")
    why = ToolStatus(spec, None, "missing").why_missing
    if name:
        assert why == f"maps from lidar do not work on {name}: build with `--no-lidar`"
    else:
        assert why.startswith("run `mapgen setup`")
    own = ToolStatus(spec, None, "missing", configured="/nowhere").why_missing
    assert "MAPGEN_LAS2LAS points to a missing path" in own

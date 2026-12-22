from __future__ import annotations

import os
import stat
import sys
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from mapgen import settings
from mapgen.cli import app

runner = CliRunner()
LDS = "LINZ_LDS_KEY"
BASEMAPS = "LINZ_BASEMAPS_KEY"


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # no real .env
    for var in settings.KEYS.values():
        monkeypatch.delenv(var, raising=False)


def test_config_dir_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MAPGEN_CONFIG", str(tmp_path / "c"))
    assert settings.config_path() == tmp_path / "c" / "config.toml"
    monkeypatch.setenv("MAPGEN_DATA", str(tmp_path / "d"))
    assert settings.tools_dir() == tmp_path / "d" / "tools"


def test_platform_default_dirs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MAPGEN_CONFIG")
    monkeypatch.delenv("MAPGEN_DATA")
    assert "mapgen" in settings.config_dir().parts
    assert "mapgen" in settings.data_dir().parts


def test_missing_everywhere() -> None:
    kv = settings.resolve_key(LDS)
    assert (kv.found, kv.source) == (False, "missing")
    with pytest.raises(RuntimeError, match="mapgen keys set lds"):
        settings.require_key(LDS)


def test_order_env_then_config_then_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(f"{LDS}=from-dotenv\n", encoding="utf-8")
    assert settings.resolve_key(LDS) == settings.KeyValue(LDS, "from-dotenv", ".env")
    settings.write_key("lds", "from-config")
    assert settings.resolve_key(LDS) == settings.KeyValue(LDS, "from-config", "config")
    monkeypatch.setenv(LDS, "from-env")
    assert settings.resolve_key(LDS) == settings.KeyValue(LDS, "from-env", "env")
    assert settings.require_key(LDS) == "from-env"


def test_unknown_key() -> None:
    with pytest.raises(KeyError):
        settings.resolve_key("NOPE")
    with pytest.raises(KeyError):
        settings.write_key("nope", "x")


def test_write_keeps_other_keys_and_escapes() -> None:
    settings.write_key("lds", 'a"b\\c')
    path = settings.write_key("basemaps", "bm")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert data["keys"] == {"lds": 'a"b\\c', "basemaps": "bm"}
    settings.write_key("basemaps", "")
    assert tomllib.loads(path.read_text(encoding="utf-8"))["keys"] == {"lds": 'a"b\\c'}


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_config_file_is_private() -> None:
    path = settings.write_key("lds", "secret")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_bad_config_is_ignored() -> None:
    path = settings.config_path()
    path.parent.mkdir(parents=True)
    path.write_text('keys = "not a table"\n', encoding="utf-8")
    assert not settings.resolve_key(LDS).found


def test_mask() -> None:
    assert settings.mask("") == "-"
    assert settings.mask("short") == "********"
    assert settings.mask("0123456789abcdef") == "********cdef"


def test_load_dev_env_skips_keys(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings, "checkout_dir", tmp_path.resolve)
    monkeypatch.delenv("DEMO_TOOL", raising=False)
    (tmp_path / ".env").write_text(f"{LDS}=dotenv\nDEMO_TOOL=/x\nEMPTY\n", encoding="utf-8")
    assert settings.load_dev_env() == []
    assert os.environ["DEMO_TOOL"] == "/x"
    assert LDS not in os.environ
    monkeypatch.delenv("DEMO_TOOL")


def test_env_file_in_a_maps_folder_sets_nothing_but_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A shared folder's .env could name a program to run, or set LD_PRELOAD."""
    for var in ("MAPGEN_PULLAUTA", "LD_PRELOAD"):
        monkeypatch.delenv(var, raising=False)
    (tmp_path / ".env").write_text(
        f"MAPGEN_PULLAUTA=./evil\nLD_PRELOAD=./evil.so\n{LDS}=from-dotenv\n", encoding="utf-8"
    )
    result = runner.invoke(app, ["keys", "path"])
    assert result.exit_code == 0
    assert "ignored LD_PRELOAD, MAPGEN_PULLAUTA" in result.stderr
    assert result.stdout.strip() == str(settings.config_path())
    assert "MAPGEN_PULLAUTA" not in os.environ and "LD_PRELOAD" not in os.environ
    assert settings.resolve_key(LDS).value == "from-dotenv"


def test_keys_set_and_show() -> None:
    secret = "abcdef0123456789"
    result = runner.invoke(app, ["keys", "set", "lds", "--value", secret])
    assert result.exit_code == 0, result.output
    assert settings.get_key(LDS) == secret
    shown = runner.invoke(app, ["keys", "show"])
    assert shown.exit_code == 0
    assert secret not in shown.output
    assert "6789" in shown.output
    assert "MISSING" in shown.output  # basemaps still unset


def test_keys_set_prompts_without_echo() -> None:
    result = runner.invoke(app, ["keys", "set", "basemaps"], input="bm-secret-value\n")
    assert result.exit_code == 0, result.output
    assert "bm-secret-value" not in result.output
    assert settings.get_key(BASEMAPS) == "bm-secret-value"


def test_keys_set_unknown_name() -> None:
    result = runner.invoke(app, ["keys", "set", "google", "--value", "x"])
    assert result.exit_code != 0


def test_keys_path() -> None:
    result = runner.invoke(app, ["keys", "path"])
    assert result.output.strip() == str(settings.config_path())

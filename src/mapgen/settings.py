"""User settings: the LINZ API keys and the per-user folders mapgen keeps.

A key is looked up in this order:

1. an environment variable (``LINZ_LDS_KEY``, ``LINZ_BASEMAPS_KEY``);
2. ``config.toml`` in the user config folder, written by ``mapgen keys set``;
3. ``.env`` in the current folder (development checkouts only).

The config folder is ``MAPGEN_CONFIG`` if set, else the platform's user config
folder (``%LOCALAPPDATA%\\mapgen``, ``~/Library/Application Support/mapgen``,
``~/.config/mapgen``). Downloaded tools go under ``MAPGEN_DATA`` or the user data
folder. Nothing here ever logs or prints a key.
"""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values
from platformdirs import user_config_dir, user_data_dir

APP = "mapgen"
CONFIG_ENV = "MAPGEN_CONFIG"
DATA_ENV = "MAPGEN_DATA"
CONFIG_NAME = "config.toml"

# Short name used by `mapgen keys set <name>` -> environment variable.
KEYS: dict[str, str] = {
    "lds": "LINZ_LDS_KEY",
    "basemaps": "LINZ_BASEMAPS_KEY",
}
KEY_HELP: dict[str, str] = {
    "lds": "LINZ Data Service (buildings, Topo50 layers, DEM): https://data.linz.govt.nz",
    "basemaps": "LINZ Basemaps (aerial imagery): https://basemaps.linz.govt.nz",
}


def config_dir() -> Path:
    """Folder holding config.toml."""
    override = os.environ.get(CONFIG_ENV)
    return Path(override) if override else Path(user_config_dir(APP, appauthor=False))


def config_path() -> Path:
    return config_dir() / CONFIG_NAME


def data_dir() -> Path:
    """Per-user data folder (downloaded tools live in its tools/ subfolder)."""
    override = os.environ.get(DATA_ENV)
    return Path(override) if override else Path(user_data_dir(APP, appauthor=False))


def tools_dir() -> Path:
    return data_dir() / "tools"


def _read_config(path: Path) -> dict[str, str]:
    """The [keys] table of config.toml, as short name -> value."""
    if not path.is_file():
        return {}
    with path.open("rb") as f:
        data = tomllib.load(f)
    table = data.get("keys", {})
    if not isinstance(table, dict):
        return {}
    return {str(k): str(v) for k, v in table.items() if isinstance(v, str)}


def _short_name(var: str) -> str:
    for short, env in KEYS.items():
        if env == var:
            return short
    raise KeyError(f"unknown key {var!r}; known: {', '.join(KEYS.values())}")


@dataclass(frozen=True)
class KeyValue:
    """A resolved key and where it came from ("env", "config", ".env" or "missing")."""

    var: str
    value: str
    source: str

    @property
    def found(self) -> bool:
        return bool(self.value)


def resolve_key(var: str) -> KeyValue:
    """Find an API key by environment variable name, e.g. ``LINZ_LDS_KEY``."""
    short = _short_name(var)
    value = os.environ.get(var, "").strip()
    if value:
        return KeyValue(var, value, "env")
    value = _read_config(config_path()).get(short, "").strip()
    if value:
        return KeyValue(var, value, "config")
    value = (dotenv_values(Path.cwd() / ".env").get(var) or "").strip()
    if value:
        return KeyValue(var, value, ".env")
    return KeyValue(var, "", "missing")


def get_key(var: str) -> str:
    """The key's value, or "" if it is not set anywhere."""
    return resolve_key(var).value


def require_key(var: str) -> str:
    """The key's value, with a clear error naming the fix if it is missing."""
    value = get_key(var)
    if not value:
        raise RuntimeError(
            f"{var} is not set: run `mapgen keys set {_short_name(var)}` (see https://mattbixley.github.io/mapgen/INSTALL/)"
        )
    return value


def _toml_string(value: str) -> str:
    """A TOML basic string. Keys are plain ASCII tokens, but escape to be safe."""
    out = value.replace("\\", "\\\\").replace('"', '\\"')
    out = "".join(c if c.isprintable() else f"\\u{ord(c):04x}" for c in out)
    return f'"{out}"'


def write_key(short: str, value: str) -> Path:
    """Store one key in config.toml, keeping the others. Returns the file path."""
    if short not in KEYS:
        raise KeyError(f"unknown key {short!r}; known: {', '.join(KEYS)}")
    path = config_path()
    keys = _read_config(path)
    if value:
        keys[short] = value.strip()
    else:
        keys.pop(short, None)
    lines = ["# mapgen settings, written by `mapgen keys set`. Keep this file private.", ""]
    lines.append("[keys]")
    lines += [f"{k} = {_toml_string(v)}" for k, v in sorted(keys.items())]
    text = "\n".join(lines) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    # Create the file private from the start (no window where it is world readable).
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    if sys.platform != "win32":
        tmp.chmod(0o600)
    tmp.replace(path)
    return path


def mask(value: str) -> str:
    """Show only that a key is set and its last 4 characters."""
    if not value:
        return "-"
    return "*" * 8 + value[-4:] if len(value) > 8 else "*" * 8


def checkout_dir() -> Path | None:
    """The source checkout mapgen runs from (an editable install), if its .env holds settings."""
    root = Path(__file__).resolve().parents[2]
    return root if (root / ".env").is_file() else None


def load_dev_env() -> list[str]:
    """Load settings other than the keys from the checkout's own ``.env``.

    Tool paths such as MAPGEN_PULLAUTA stay overridable from a dev checkout's
    .env. Any other folder's .env is not trusted: it could name a program to run
    or set LD_PRELOAD, and maps folders are shared. Returns the names ignored
    there. Keys are skipped here so that config.toml still beats .env for them.
    """
    path = Path.cwd() / ".env"
    if not path.is_file():
        return []
    key_vars = set(KEYS.values())
    found = {k: v for k, v in dotenv_values(path).items() if v and k not in key_vars}
    if Path.cwd().resolve() != checkout_dir():
        return sorted(k for k in found if k not in os.environ)
    for name, value in found.items():
        os.environ.setdefault(name, value)
    return []

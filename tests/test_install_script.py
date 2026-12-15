"""scripts/install.sh picks the right release (curl, uv and mapgen are stubs)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "install.sh"
API = "https://api.github.com/repos/MattBixley/mapgen/releases"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="install.sh is for macOS and Linux")


def _run(tmp_path: Path, releases: dict[str, str], version: str = "") -> tuple[int, str]:
    """Run install.sh with ``releases`` (API path -> wheel name); return exit code and uv calls."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "uv.log"
    cases = "\n".join(
        f"""{API}/{path}) echo '"browser_download_url": "https://example.test/{wheel}"';;"""
        for path, wheel in releases.items()
    )
    stubs = {
        "curl": f'for url; do :; done\ncase "$url" in\n{cases}\n*) exit 22;;\nesac',
        "uv": f'echo "$*" >> "{log}"\n[ "$2" = dir ] && echo "{bin_dir}"\nexit 0',
        "mapgen": "echo mapgen stub",
    }
    for name, body in stubs.items():
        stub = bin_dir / name
        stub.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        stub.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "MAPGEN_NO_SETUP": "1",
        "MAPGEN_VERSION": version,
    }
    result = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True)
    return result.returncode, log.read_text(encoding="utf-8") if log.exists() else ""


RELEASES = {
    "latest": "mapgen-0.2.1.whl",
    "tags/v0.2.0": "mapgen-0.2.0.whl",
    "tags/v0.3.0-rc1": "mapgen-0.3.0rc1.whl",
    "tags/v0.3.0-beta2": "mapgen-0.3.0b2.whl",
    "tags/v0.3.0-alpha3": "mapgen-0.3.0a3.whl",
}


@pytest.mark.parametrize(
    ("version", "wheel"),
    [
        ("", "mapgen-0.2.1.whl"),
        ("0.2.0", "mapgen-0.2.0.whl"),
        ("v0.2.0", "mapgen-0.2.0.whl"),
        ("0.3.0-rc1", "mapgen-0.3.0rc1.whl"),
        ("0.3.0rc1", "mapgen-0.3.0rc1.whl"),
        ("0.3.0b2", "mapgen-0.3.0b2.whl"),
        ("0.3.0a3", "mapgen-0.3.0a3.whl"),
    ],
)
def test_installs_latest_unless_a_version_is_asked_for(
    tmp_path: Path, version: str, wheel: str
) -> None:
    code, uv_calls = _run(tmp_path, RELEASES, version)
    assert code == 0
    assert f"tool install --force --python 3.14 https://example.test/{wheel}\n" in uv_calls


def test_unknown_version_installs_nothing(tmp_path: Path) -> None:
    code, uv_calls = _run(tmp_path, RELEASES, "9.9.9")
    assert code != 0
    assert "tool install" not in uv_calls

"""scripts/install.ps1 runs to the end in Windows PowerShell 5.1 (uv and mapgen are stubs)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "install.ps1"
# Stands in for the GitHub API; a function wins over the cmdlet of the same name.
FAKE_API = """
function Invoke-RestMethod {
    [pscustomobject]@{ assets = @([pscustomobject]@{
        name = "mapgen-9.whl"; browser_download_url = "https://example.test/mapgen-9.whl" }) }
}
"""

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="install.ps1 is for Windows")


def test_install_reaches_setup_when_uv_writes_to_stderr(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    (bin_dir / "uv.cmd").write_text(
        f'@echo off\r\necho uv %*>>"{log}"\r\n'
        f'if "%2"=="dir" echo {bin_dir}\r\n'
        'if "%2"=="update-shell" echo Updated PATH 1>&2\r\nexit /b 0\r\n',
        encoding="utf-8",
    )
    (bin_dir / "mapgen.cmd").write_text(
        f'@echo off\r\necho mapgen %*>>"{log}"\r\n', encoding="utf-8"
    )
    script = tmp_path / "install.ps1"
    script.write_text(FAKE_API + SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("MAPGEN_")}
    env |= {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "USERPROFILE": str(tmp_path)}
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "ByPass", "-File", str(script)],
        env=env,
        capture_output=True,
        text=True,
    )
    calls = log.read_text(encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "uv tool update-shell" in calls and "mapgen setup" in calls
    assert "mapgen-install: done" in result.stdout

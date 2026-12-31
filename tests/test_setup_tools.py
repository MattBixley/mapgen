from __future__ import annotations

import hashlib
import io
import platform
import sys
import tarfile
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from mapgen import settings, setup_tools
from mapgen.cli import app
from mapgen.setup_tools import (
    PULLAUTA_SHA256,
    PULLAUTA_VERSION,
    exe_name,
    install_lastools,
    install_pullauta,
    managed_lastools,
    managed_pullauta,
    platform_tag,
)
from mapgen.tools import TOOLS, locate

runner = CliRunner()
PULLAUTA = next(spec for spec in TOOLS if spec.env_var == "MAPGEN_PULLAUTA")


@pytest.fixture(autouse=True)
def no_downloads(monkeypatch: pytest.MonkeyPatch) -> None:
    def offline(url: str) -> bytes:
        raise OSError("offline")

    monkeypatch.setattr(setup_tools, "_http_get", offline)


def _archive(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class FakeFetch:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.urls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        return self.data


@pytest.fixture
def pinned(monkeypatch: pytest.MonkeyPatch) -> tuple[str, bytes]:
    """A fake linux archive whose checksum is pinned in place of the real one."""
    tag = "x86_64-linux"
    data = _archive({"pullauta": b"#!/bin/sh\necho pullauta\n", "LICENSE": b"GPL-3.0"})
    monkeypatch.setitem(PULLAUTA_SHA256, tag, hashlib.sha256(data).hexdigest())
    return tag, data


@pytest.mark.parametrize(
    ("system", "machine", "tag"),
    [
        ("Windows", "AMD64", "x86_64-win"),
        ("Windows", "ARM64", "arm64-win"),
        ("Darwin", "arm64", "arm64-macos"),
        ("Darwin", "x86_64", "x86_64-macos"),
        ("Linux", "x86_64", "x86_64-linux"),
        ("Linux", "aarch64", "arm64-linux"),
    ],
)
def test_platform_tag(system: str, machine: str, tag: str) -> None:
    assert platform_tag(system, machine) == tag
    assert tag in PULLAUTA_SHA256
    assert len(PULLAUTA_SHA256[tag]) == 64


def test_unsupported_platform() -> None:
    with pytest.raises(RuntimeError, match="MAPGEN_PULLAUTA"):
        platform_tag("FreeBSD", "x86_64")


def test_exe_name() -> None:
    assert exe_name("x86_64-win") == "pullauta.exe"
    assert exe_name("arm64-macos") == "pullauta"


def test_install_downloads_verifies_and_unpacks(pinned: tuple[str, bytes]) -> None:
    tag, data = pinned
    fetch = FakeFetch(data)
    got = install_pullauta(tag, fetch=fetch)
    assert got.downloaded
    assert fetch.urls == [
        f"https://github.com/karttapullautin/karttapullautin/releases/download/"
        f"v{PULLAUTA_VERSION}/karttapullautin-{tag}.tar.gz"
    ]
    assert got.path == setup_tools.pullauta_dir() / "pullauta"
    assert got.path.read_bytes().startswith(b"#!/bin/sh")
    assert (got.path.parent / "LICENSE").is_file()
    if sys.platform != "win32":
        assert got.path.stat().st_mode & 0o111
    assert managed_pullauta(tag) == got.path
    # Second run is a no-op; --force downloads again.
    assert not install_pullauta(tag, fetch=fetch).downloaded
    assert install_pullauta(tag, fetch=fetch, force=True).downloaded
    assert len(fetch.urls) == 2


def test_checksum_mismatch_installs_nothing(pinned: tuple[str, bytes]) -> None:
    tag, data = pinned
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        install_pullauta(tag, fetch=FakeFetch(data + b"tampered"))
    assert managed_pullauta(tag) is None
    assert not setup_tools.pullauta_dir().exists()


def test_archive_without_binary_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    tag = "x86_64-linux"
    data = _archive({"README.md": b"x"})
    monkeypatch.setitem(PULLAUTA_SHA256, tag, hashlib.sha256(data).hexdigest())
    with pytest.raises(RuntimeError, match="has no pullauta"):
        install_pullauta(tag, fetch=FakeFetch(data))
    assert managed_pullauta(tag) is None


def test_archive_path_traversal_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    tag = "x86_64-linux"
    data = _archive({"../evil": b"x", "pullauta": b"x"})
    monkeypatch.setitem(PULLAUTA_SHA256, tag, hashlib.sha256(data).hexdigest())
    with pytest.raises(tarfile.TarError):
        install_pullauta(tag, fetch=FakeFetch(data))
    assert not (settings.tools_dir() / "pullauta" / "evil").exists()


def test_managed_pullauta_unsupported_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Plan9")
    assert managed_pullauta() is None


def _exe(path: Path) -> Path:
    if sys.platform == "win32":
        path = path.with_name(path.name + ".exe")  # shutil.which needs a PATHEXT suffix
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_discovery_order_env_managed_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pinned: tuple[str, bytes]
) -> None:
    tag, data = pinned
    monkeypatch.setattr(setup_tools, "platform_tag", lambda: tag)
    on_path = _exe(tmp_path / "bin" / "pullauta")
    env = {"PATH": str(on_path.parent)}
    assert locate(PULLAUTA, env).source == "PATH"
    managed = install_pullauta(tag, fetch=FakeFetch(data)).path
    status = locate(PULLAUTA, env)
    assert (status.source, status.path) == ("managed", managed)
    configured = _exe(tmp_path / "custom" / "pullauta")
    status = locate(PULLAUTA, {**env, "MAPGEN_PULLAUTA": str(configured)})
    assert (status.source, status.path) == ("env", configured)


def test_setup_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pinned: tuple[str, bytes]
) -> None:
    tag, data = pinned
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(setup_tools, "platform_tag", lambda: tag)
    monkeypatch.setattr(
        setup_tools.install_pullauta, "__defaults__", (None, FakeFetch(data), False)
    )
    for var in ("LINZ_LDS_KEY", "LINZ_BASEMAPS_KEY", "MAPGEN_PULLAUTA"):
        monkeypatch.delenv(var, raising=False)
    result = runner.invoke(app, ["setup"], input="lds-key-123456789\n\n")
    assert result.exit_code == 0, result.output
    assert "installed:" in result.output
    assert "lds-key-123456789" not in result.output
    assert "(managed)" in result.output  # doctor ran and found it
    again = runner.invoke(app, ["setup", "--non-interactive"])
    assert again.exit_code == 0, again.output
    assert "already installed" in again.output
    assert "mapgen keys set basemaps" in again.output


def test_setup_reports_download_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)

    def boom(url: str) -> bytes:
        raise OSError("offline")

    monkeypatch.setattr(setup_tools, "platform_tag", lambda: "x86_64-linux")
    monkeypatch.setattr(setup_tools.install_pullauta, "__defaults__", (None, boom, False))
    result = runner.invoke(app, ["setup", "--non-interactive"])
    assert result.exit_code == 0
    assert "pullauta not installed: offline" in result.output


# --- LAStools -------------------------------------------------------------------


def _zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return buf.getvalue()


def _pin(monkeypatch: pytest.MonkeyPatch, tag: str, name: str, data: bytes) -> FakeFetch:
    pin = (name, hashlib.sha256(data).hexdigest())
    monkeypatch.setitem(setup_tools.LASTOOLS_ARCHIVES, tag, pin)
    return FakeFetch(data)


@pytest.mark.parametrize(
    ("tag", "suffix", "archive", "name"),
    [
        ("x86_64-win", ".exe", _zip, "LAStools.zip"),
        ("x86_64-linux", "", _archive, "LAStools.tar.gz"),
    ],
)
def test_lastools_keeps_only_the_open_source_tools(
    monkeypatch: pytest.MonkeyPatch,
    tag: str,
    suffix: str,
    archive: Callable[[dict[str, bytes]], bytes],
    name: str,
) -> None:
    members = [f"bin/las2las64{suffix}", f"bin/lasinfo64{suffix}", f"bin/lasground64{suffix}"]
    data = archive({**dict.fromkeys(members, b"program"), "LICENSE.txt": b"LGPL", "../evil": b"x"})
    fetch = _pin(monkeypatch, tag, name, data)
    got = install_lastools(tag, fetch=fetch)
    assert got.downloaded and fetch.urls[0].endswith(f"/v{setup_tools.LASTOOLS_VERSION}/{name}")
    kept = {p.name for p in got.path.iterdir()}
    assert kept == {f"las2las64{suffix}", f"lasinfo64{suffix}", "LICENSE.txt"}
    las2las = managed_lastools("las2las", tag)
    assert las2las == got.path / f"las2las64{suffix}"
    if sys.platform != "win32":
        assert las2las.stat().st_mode & 0o111
    assert not install_lastools(tag, fetch=fetch).downloaded
    assert install_lastools(tag, fetch=fetch, force=True).downloaded


def test_lastools_bad_downloads_install_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    tag = "x86_64-win"
    fetch = _pin(monkeypatch, tag, "LAStools.zip", _zip({"bin/las2las64.exe": b"x"}))
    with pytest.raises(RuntimeError, match=r"has no lasinfo64\.exe"):
        install_lastools(tag, fetch=fetch)
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        install_lastools(tag, fetch=FakeFetch(b"tampered"))
    with pytest.raises(RuntimeError, match="lidar do not work"):
        install_lastools("arm64-macos", fetch=fetch)
    assert not setup_tools.lastools_dir().exists()


def test_setup_downloads_lastools_unless_the_user_has_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pinned: tuple[str, bytes]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(setup_tools, "platform_tag", lambda: pinned[0])
    monkeypatch.setattr(
        setup_tools.install_pullauta, "__defaults__", (None, FakeFetch(pinned[1]), False)
    )
    # Other tests may have loaded these from the checkout's .env.
    for var in ("MAPGEN_PULLAUTA", "MAPGEN_LAS2LAS", "MAPGEN_LASINFO"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    data = _archive({"bin/las2las64": b"x", "bin/lasinfo64": b"x"})
    fetch = _pin(monkeypatch, pinned[0], "LAStools.tar.gz", data)
    monkeypatch.setattr(setup_tools, "_http_get", fetch)
    result = runner.invoke(app, ["setup", "--non-interactive"])
    assert result.exit_code == 0, result.output
    assert len(fetch.urls) == 1 and result.output.count("(managed)") == 3
    for var in ("MAPGEN_LAS2LAS", "MAPGEN_LASINFO"):
        monkeypatch.setenv(var, str(_exe(tmp_path / "own" / var)))
    result = runner.invoke(app, ["setup", "--non-interactive", "--force"])
    assert "using your own" in result.output and len(fetch.urls) == 1

"""Download the external tools mapgen manages itself (``mapgen setup``).

karttapullautin (``pullauta``) is fetched from its upstream GitHub release for
this OS and CPU, checked against a SHA-256 pinned here, and unpacked into
``<user data>/tools/pullauta/<version>/``. We do not redistribute it; the
user's machine downloads it from upstream (GPL-3.0).

LAStools comes the same way from its own GitHub release. Only the open-source
``las2las`` and ``lasinfo`` (LGPL-2.1) and the licence files are kept: the
archive also holds rapidlasso's licensed tools, which mapgen never uses.
"""

from __future__ import annotations

import hashlib
import io
import logging
import platform
import shutil
import sys
import tarfile
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import requests

from mapgen.settings import tools_dir

log = logging.getLogger(__name__)

PULLAUTA_VERSION = "2.16.1"
PULLAUTA_REPO = "https://github.com/karttapullautin/karttapullautin"
PULLAUTA_URL = PULLAUTA_REPO + "/releases/download/v{version}/karttapullautin-{platform}.tar.gz"
# Asset suffix -> SHA-256, checked 2026-12-15 against GitHub's asset digests.
PULLAUTA_SHA256: dict[str, str] = {
    "x86_64-win": "ba57ea0a87c94c7ed8bffc6f922100e9ac61d8d796132b1a98f3ac2f7aa63824",
    "arm64-win": "55c13a46a7c79b055244c6768282e1a091b5605140c38feb902b735dd3c8aaef",
    "x86_64-macos": "afaebc74ac4e56b15abcd418e2bba2fa6c62a3bf30c4989747eb96857cf814e3",
    "arm64-macos": "e709f3a0d99c261df3546d7df2c72ab37b939ebe7a866adef3d881379bf35724",
    "x86_64-linux": "cace5835d8000167821534e0cb9f3ab88bd04f8bf44237e2e438faedba9c1e1c",
    "arm64-linux": "02f620a11adeab0c3fe7575f2bf5005b133ae6204da52385ef7364b11a820476",
}

LASTOOLS_VERSION = "2.0.5"
LASTOOLS_REPO = "https://github.com/LAStools/LAStools"
LASTOOLS_URL = LASTOOLS_REPO + "/releases/download/v{version}/{archive}"
# Platform -> archive and SHA-256, checked 2026-12-23 against GitHub's asset
# digests. There are no macOS or Linux arm64 builds.
LASTOOLS_ARCHIVES: dict[str, tuple[str, str]] = {
    "x86_64-win": (
        "LAStools.zip",
        "a8c628794cbe1f1a3702850b1a346350199a06755aaaee3afaeda232b6f8a3c7",
    ),
    "x86_64-linux": (
        "LAStools.tar.gz",
        "396c3027157fe9c997a851c5b1a883d285dffa928a963827914ff46ab3bd9165",
    ),
}
LASTOOLS_ARCHIVES["arm64-win"] = LASTOOLS_ARCHIVES["x86_64-win"]  # Windows on ARM emulates x64
LASTOOLS_PROGRAMS = ("las2las", "lasinfo")
LASTOOLS_LICENCES = ("LICENSE.txt", "COPYING.txt")

_OS = {"windows": "win", "darwin": "macos", "linux": "linux"}
_ARCH = {"x86_64": "x86_64", "amd64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}

Fetch = Callable[[str], bytes]


@dataclass(frozen=True)
class Installed:
    path: Path
    downloaded: bool  # False when the pinned version was already there


def platform_tag(system: str | None = None, machine: str | None = None) -> str:
    """Release asset suffix for an OS/CPU pair, e.g. ``x86_64-win``."""
    sysname = (system or platform.system()).lower()
    arch = (machine or platform.machine()).lower()
    if sysname not in _OS or arch not in _ARCH:
        raise RuntimeError(
            f"no pullauta {PULLAUTA_VERSION} build for {sysname}/{arch}; "
            "download it yourself and set MAPGEN_PULLAUTA"
        )
    return f"{_ARCH[arch]}-{_OS[sysname]}"


def lastools_gap() -> str | None:
    """This computer's name when LAStools has no build for it, e.g. ``macOS``."""
    if platform.system() == "Darwin":
        return "macOS"
    try:
        tag = platform_tag()
    except RuntimeError:
        return f"{platform.system()} {platform.machine()}"
    return None if tag in LASTOOLS_ARCHIVES else "Linux arm64"


def exe_name(tag: str) -> str:
    return "pullauta.exe" if tag.endswith("-win") else "pullauta"


def pullauta_dir(version: str = PULLAUTA_VERSION) -> Path:
    return tools_dir() / "pullauta" / version


def managed_pullauta(tag: str | None = None) -> Path | None:
    """The pullauta binary `mapgen setup` installed, if it is there."""
    try:
        name = exe_name(tag or platform_tag())
    except RuntimeError:
        return None
    path = pullauta_dir() / name
    return path if path.is_file() else None


def _http_get(url: str) -> bytes:
    resp = requests.get(url, timeout=120)
    resp.raise_for_status()
    return resp.content


def _checked(data: bytes, url: str, sha256: str) -> bytes:
    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256:
        raise RuntimeError(
            f"checksum mismatch for {url}: got {digest}, expected {sha256}; nothing was installed"
        )
    return data


def install_pullauta(
    tag: str | None = None, fetch: Fetch = _http_get, force: bool = False
) -> Installed:
    """Download, verify and unpack pullauta; a no-op if already installed."""
    tag = tag or platform_tag()
    dest = pullauta_dir()
    target = dest / exe_name(tag)
    if target.is_file() and not force:
        return Installed(target, downloaded=False)
    url = PULLAUTA_URL.format(version=PULLAUTA_VERSION, platform=tag)
    log.info("downloading %s", url)
    data = _checked(fetch(url), url, PULLAUTA_SHA256[tag])
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        archive = Path(tmp) / "pullauta.tar.gz"
        archive.write_bytes(data)
        unpacked = Path(tmp) / "unpacked"
        with tarfile.open(archive) as tar:
            tar.extractall(unpacked, filter="data")  # refuses absolute paths and ..
        if not (unpacked / exe_name(tag)).is_file():
            raise RuntimeError(f"{url} has no {exe_name(tag)}")
        if dest.exists():
            shutil.rmtree(dest)
        unpacked.replace(dest)
    if sys.platform != "win32":
        target.chmod(0o755)
    return Installed(target, downloaded=True)


def lastools_dir(version: str = LASTOOLS_VERSION) -> Path:
    return tools_dir() / "lastools" / version


def _lastools_exe(program: str, tag: str) -> str:
    return f"{program}64.exe" if tag.endswith("-win") else f"{program}64"


def managed_lastools(program: str, tag: str | None = None) -> Path | None:
    """``las2las`` or ``lasinfo`` as `mapgen setup` installed it, if it is there."""
    try:
        name = _lastools_exe(program, tag or platform_tag())
    except RuntimeError:
        return None
    path = lastools_dir() / name
    return path if path.is_file() else None


def install_lastools(
    tag: str | None = None, fetch: Fetch | None = None, force: bool = False
) -> Installed:
    """Download and verify LAStools, and keep las2las, lasinfo and the licences."""
    tag = tag or platform_tag()
    if tag not in LASTOOLS_ARCHIVES:
        raise RuntimeError(
            f"LAStools has no {tag} build, so maps from lidar do not work on this computer"
        )
    dest = lastools_dir()
    if not force and all(managed_lastools(p, tag) for p in LASTOOLS_PROGRAMS):
        return Installed(dest, downloaded=False)
    archive, sha256 = LASTOOLS_ARCHIVES[tag]
    url = LASTOOLS_URL.format(version=LASTOOLS_VERSION, archive=archive)
    log.info("downloading %s", url)
    data = _checked((fetch or _http_get)(url), url, sha256)
    programs = [_lastools_exe(p, tag) for p in LASTOOLS_PROGRAMS]
    files = _read_members(data, [f"bin/{p}" for p in programs] + list(LASTOOLS_LICENCES))
    missing = [p for p in programs if f"bin/{p}" not in files]
    if missing:
        raise RuntimeError(f"{url} has no {', '.join(missing)}")
    dest.mkdir(parents=True, exist_ok=True)
    for member, content in files.items():
        target = dest / Path(member).name
        target.write_bytes(content)
        if member.startswith("bin/") and sys.platform != "win32":
            target.chmod(0o755)
    return Installed(dest, downloaded=True)


def _read_members(data: bytes, names: list[str]) -> dict[str, bytes]:
    """The named files from a zip or tar archive; names that are not in it are left out."""
    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return {n: z.read(n) for n in names if n in z.namelist()}
    out: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for member in tar:
            name = member.name.removeprefix("./")
            if name in names and member.isfile():
                fh = tar.extractfile(member)
                if fh is not None:
                    out[name] = fh.read()
    return out

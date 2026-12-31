"""Locate the external programs and files mapgen depends on.

Each tool is found from an environment variable first, then from the copy
`mapgen setup` downloaded, then from PATH. The symbol sets are looked for in
OpenOrienteering Mapper's usual install folders.
Nothing here runs the tools; `mapgen doctor` only reports what it finds.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mapgen.setup_tools import LASTOOLS_PROGRAMS, lastools_gap, managed_lastools, managed_pullauta


@dataclass(frozen=True)
class ToolSpec:
    """An external dependency: how to find it and why it is needed."""

    name: str
    env_var: str
    path_names: tuple[str, ...]
    purpose: str
    is_dir: bool = False
    managed: Callable[[], Path | None] | None = None  # found without any setting
    managed_source: str = "managed"  # what doctor calls that copy
    remedy: str = "run `mapgen setup`"  # shown when it is missing
    source_url: str = ""  # upstream project, shown by `mapgen doctor` (see CREDITS.md)
    licence: str = ""


@dataclass(frozen=True)
class ToolStatus:
    spec: ToolSpec
    path: Path | None
    source: str  # "env", "managed", "Mapper", "PATH" or "missing"
    configured: str | None = None  # the env var's value when it points nowhere

    @property
    def found(self) -> bool:
        return self.path is not None

    @property
    def why_missing(self) -> str:
        """What to do about a tool that was not found."""
        if self.configured:
            return f"{self.spec.env_var} points to a missing path: {self.configured}"
        if self.spec.name in LASTOOLS_PROGRAMS and (system := lastools_gap()):
            return f"maps from lidar do not work on {system}: build with `--no-lidar`"
        return f"{self.spec.remedy}, or set {self.spec.env_var}"


def mapper_symbol_sets() -> Path | None:
    """The symbol sets of the newest OpenOrienteering Mapper installed here."""
    found = [p for p in _mapper_symbol_dirs() if (p / "4000").is_dir()]
    return max(found, key=_mapper_version, default=None)


def _mapper_symbol_dirs() -> list[Path]:
    if sys.platform == "win32":
        roots = [os.environ.get(v) for v in ("ProgramFiles", "ProgramFiles(x86)")]
        if local := os.environ.get("LOCALAPPDATA"):
            roots.append(str(Path(local) / "Programs"))
        return [p for r in roots if r for p in Path(r).glob("OpenOrienteering Mapper*/symbol sets")]
    if sys.platform == "darwin":
        apps = (Path("/Applications"), Path.home() / "Applications")
        return [p for a in apps for p in a.glob("*Mapper*.app/Contents/Resources/symbol sets")]
    return [
        Path(prefix) / "share/openorienteering-mapper/symbol sets"
        for prefix in ("/usr", "/usr/local")
    ]


def _mapper_version(path: Path) -> tuple[int, ...]:
    """(0, 9, 6) from ``.../OpenOrienteering Mapper 0.9.6/symbol sets``."""
    return tuple(int(n) for n in re.findall(r"\d+", path.parent.name))


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="karttapullautin",
        env_var="MAPGEN_PULLAUTA",
        path_names=("pullauta",),
        purpose="contours, cliffs, knolls and vegetation from lidar",
        managed=managed_pullauta,
        source_url="https://github.com/karttapullautin/karttapullautin",
        licence="GPL-3.0",
    ),
    ToolSpec(
        name="las2las",
        env_var="MAPGEN_LAS2LAS",
        path_names=("las2las64", "las2las"),
        managed=lambda: managed_lastools("las2las"),
        purpose="clip lidar tiles and drop noise classes (LAStools, LGPL)",
        source_url="https://github.com/LAStools/LAStools",
        licence="LGPL-2.1, open-source tools only",
    ),
    ToolSpec(
        name="lasinfo",
        env_var="MAPGEN_LASINFO",
        path_names=("lasinfo64", "lasinfo"),
        managed=lambda: managed_lastools("lasinfo"),
        purpose="point counts and classification report (LAStools, LGPL)",
        source_url="https://github.com/LAStools/LAStools",
        licence="LGPL-2.1, open-source tools only",
    ),
    ToolSpec(
        name="OOM symbol sets",
        env_var="MAPGEN_OOM_SYMBOLS",
        path_names=(),
        purpose="ISSprOM 2019 (sprint) and ISOM 2017-2 (forest, MTBO) symbol sets from OOM",
        is_dir=True,
        managed=lambda: mapper_symbol_sets(),  # looked up late, so tests can replace it
        managed_source="Mapper",
        remedy="install OpenOrienteering Mapper 0.9.6",
        source_url="https://github.com/OpenOrienteering/mapper",
        licence="GPL-3.0",
    ),
)


def _on_path(name: str, path: str) -> Path | None:
    """Find a program in PATH's absolute folders, never in the current folder.

    ``shutil.which(name)`` looks in the current folder first on Windows, so a
    las2las.exe inside a shared maps folder would run.
    """
    for folder in path.split(os.pathsep):
        if Path(folder).is_absolute():
            found = shutil.which(str(Path(folder) / name))
            if found:
                return Path(found)
    return None


def locate(spec: ToolSpec, env: dict[str, str] | None = None) -> ToolStatus:
    """Find one tool: environment variable, then the managed copy, then PATH."""
    environ = os.environ if env is None else env
    configured = environ.get(spec.env_var)
    if configured:
        path = Path(configured)
        exists = path.is_dir() if spec.is_dir else path.is_file()
        if exists:
            return ToolStatus(spec, path, "env")
        return ToolStatus(spec, None, "missing", configured=configured)
    managed = spec.managed() if spec.managed else None
    if managed is not None:
        return ToolStatus(spec, managed, spec.managed_source)
    for name in spec.path_names:
        found = _on_path(name, environ.get("PATH", os.environ.get("PATH", "")))
        if found:
            return ToolStatus(spec, found, "PATH")
    return ToolStatus(spec, None, "missing")


def locate_all(env: dict[str, str] | None = None) -> list[ToolStatus]:
    return [locate(spec, env) for spec in TOOLS]


@dataclass(frozen=True)
class BuildCheck:
    """What a build started from a folder would lack."""

    blocking: list[str]  # no build can work without these
    lidar_only: list[str]  # needed unless built with --no-lidar


def check_build(env: dict[str, str] | None = None) -> BuildCheck:
    """Find what is missing before the user picks an area and starts a build."""
    blocking: list[str] = []
    lidar_only: list[str] = []
    for status in locate_all(env):
        if status.found:
            continue
        (blocking if status.spec.is_dir else lidar_only).append(
            f"{status.spec.name} ({status.why_missing})"
        )
    return BuildCheck(blocking, lidar_only)

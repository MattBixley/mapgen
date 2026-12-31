"""Rebuilds that keep an edited map: which file a build may write.

A build records the hash of every map it writes. A map that no longer matches
its record was saved in Mapper (or comes from an older mapgen, which kept no
record), so a rebuild leaves it alone.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
from dataclasses import dataclass
from itertools import count
from pathlib import Path

from mapgen.cache import atomic_write_json

RECORD = ".mapgen-built.json"  # beside the maps: {file name: sha256 as written}

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Target:
    path: Path  # where this build writes its map
    kept: Path | None = None  # the edited map it leaves alone
    backup: Path | None = None  # copy of the edited map it replaces


def _digest(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _record(folder: Path) -> dict[str, str]:
    try:
        data = json.loads((folder / RECORD).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as err:
        # Without a record every map counts as edited: nothing is lost.
        log.warning("unreadable %s, keeping the maps beside it: %s", folder / RECORD, err)
        return {}
    return data if isinstance(data, dict) else {}


def is_edited(path: Path) -> bool:
    """Whether the map at ``path`` differs from what a build wrote there."""
    return path.exists() and _record(path.parent).get(path.name) != _digest(path)


def _numbered(path: Path, label: str) -> list[Path]:
    """``<name>-<label>.omap``, then ``-2``, up to the first that does not exist."""
    out: list[Path] = []
    for n in count(1):
        suffix = f"-{label}" if n == 1 else f"-{label}-{n}"
        out.append(path.with_name(f"{path.stem}{suffix}{path.suffix}"))
        if not out[-1].exists():
            break
    return out


def choose_target(path: Path, *, force: bool = False) -> Target:
    """Where to write the new map when ``path`` may hold the user's edits.

    An edited map stays and the new one goes to ``<name>-new.omap`` (or the
    next number, if that was edited too). ``force`` replaces it, after copying
    it to ``<name>-backup.omap``, never over an earlier backup.
    """
    if not is_edited(path):
        return Target(path)
    if force:
        backup = _numbered(path, "backup")[-1]
        tmp = backup.with_name(backup.name + ".part")
        shutil.copy2(path, tmp)
        tmp.replace(backup)
        log.info("edited map copied to %s", backup)
        return Target(path, backup=backup)
    new = next(p for p in _numbered(path, "new") if not is_edited(p))
    log.warning("%s was edited: kept, the new map goes to %s", path, new)
    return Target(new, kept=path)


def record_built(path: Path) -> None:
    """Remember the map just written, so the next build may replace it."""
    atomic_write_json(
        path.parent / RECORD, {**_record(path.parent), path.name: _digest(path)}, indent=1
    )

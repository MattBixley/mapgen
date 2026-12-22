"""On-disk cache layout and a safe HTTP download helper.

Layout:  <root>/<area name>/<kind>/...   e.g. data/cache/otago-campus/lidar/tiles/<dataset>/x.laz
Outputs: <output root>/<area name>/      e.g. output/otago-campus/map.omap
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
import os
import re
import shutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

USER_AGENT = "mapgen/0.1 (+https://github.com/MattBixley/mapgen)"
TIMEOUT_S = 60
FOLDER_NAME_RE = re.compile(r"[^\W_](?:[\w .-]*[^\W_])?")  # any script, e.g. "Ōtepoti 2"
MANIFEST = "manifest.json"
MAX_PAGES = 200  # paged downloads: far more than any area needs; stops a runaway loop

log = logging.getLogger(__name__)


def atomic_write_bytes(path: Path, data: bytes) -> Path:
    """Write data next to path as ``<name>.part``, then rename over path.

    A crash or Ctrl+C mid-write leaves the old file (or none), never a
    truncated one that a later run would take for a cached result.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return path


def atomic_write_text(path: Path, text: str) -> Path:
    """Atomic ``path.write_text`` (UTF-8)."""
    return atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: Path, data: Any, *, indent: int | None = None) -> Path:
    """Atomic JSON dump (UTF-8, non-ASCII kept)."""
    return atomic_write_text(path, json.dumps(data, indent=indent, ensure_ascii=False) + "\n")


def read_manifest(folder: Path) -> dict[str, Any] | None:
    """The settings a cache folder was made for; None when missing or unreadable."""
    path = folder / MANIFEST
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _normalise(stamp: dict[str, Any]) -> Any:
    """The stamp as it reads back from JSON (tuples become lists, and so on)."""
    return json.loads(json.dumps(stamp, sort_keys=True))


def folder_name(value: object, what: str = "name") -> str:
    """``value`` if it is safe as one folder name; ValueError if it could leave its parent.

    Area files are shared between people, and their names become folders that are
    emptied and written to: no separators, drive letters, ``..`` or absolute paths.
    """
    text = str(value)
    if not FOLDER_NAME_RE.fullmatch(text):
        raise ValueError(
            f"{what} {text!r} can't be used as a folder name: use letters, digits, "
            "spaces, dots, dashes and underscores, starting and ending with a letter or digit"
        )
    return text


@dataclass(frozen=True)
class Workspace:
    """Where one area's cached downloads, intermediates and outputs live."""

    area_name: str
    cache_root: Path = Path("data/cache")
    output_root: Path = Path("output")

    def __post_init__(self) -> None:
        folder_name(self.area_name, "area name")

    def cache(self, kind: str) -> Path:
        """Cache folder for one kind of data (lidar, osm, lds, basemaps, terrain)."""
        path = self.cache_root / self.area_name / kind
        path.mkdir(parents=True, exist_ok=True)
        return path

    def cache_for(
        self,
        kind: str,
        stamp: dict[str, Any],
        *,
        refresh: bool = False,
        keep: Iterable[str] = (),
        keep_on_refresh: Iterable[str] = (),
    ) -> bool:
        """Make sure kind's cache was made for ``stamp``; True when it was emptied.

        Each cache folder holds a ``manifest.json`` with the extent and settings
        its files were fetched for. When the stamp differs (or ``refresh``), the
        folder is emptied, except for names matching ``keep`` (on a settings
        change) or ``keep_on_refresh`` (always), and the new manifest is written
        straight away, so the fetchers' usual "use the file if it exists" logic
        then fetches everything again. A crash mid-fetch leaves missing files,
        which the next run fetches, never stale ones.
        """
        folder = self.cache(kind)
        wanted = _normalise(stamp)
        if not refresh and read_manifest(folder) == wanted:
            return False
        keep_now = list(keep_on_refresh) if refresh else [*keep, *keep_on_refresh]
        why = "refresh" if refresh else "extent or settings changed"
        log.info("cache %s: %s, refetching", kind, why)
        for item in folder.iterdir():
            if item.name == MANIFEST or any(fnmatch.fnmatch(item.name, p) for p in keep_now):
                continue
            if item.is_dir() and not item.is_symlink():
                shutil.rmtree(item)
            else:
                item.unlink()
        atomic_write_json(folder / MANIFEST, wanted, indent=1)
        return True

    @property
    def output(self) -> Path:
        path = self.output_root / self.area_name
        path.mkdir(parents=True, exist_ok=True)
        return path


def session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def download(
    url: str,
    dest: Path,
    *,
    http: requests.Session | None = None,
    params: dict[str, str] | None = None,
    force: bool = False,
) -> Path:
    """Download url to dest, skipping if dest exists. Writes atomically.

    The partial file is written next to dest and renamed only on success,
    so an interrupted download never looks like a cached one.
    """
    if dest.exists() and not force:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    client = http or session()
    with client.get(url, params=params, stream=True, timeout=TIMEOUT_S) as resp:
        resp.raise_for_status()
        with tmp.open("wb") as fh:
            for chunk in resp.iter_content(chunk_size=1 << 20):
                fh.write(chunk)
    os.replace(tmp, dest)
    return dest


def env_key(name: str) -> str:
    """Read an API key from the environment, with a clear error if missing."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is not set: add it to .env (see PLAN.md section 3)")
    return value


Page = list[dict[str, Any]]


def fetch_pages(
    get_page: Callable[[int], tuple[Page, bool]], what: str, max_pages: int = MAX_PAGES
) -> Page:
    """Every feature from ``get_page(offset) -> (features, more)``, page by page.

    Guards against servers that ignore the offset (pre-10.3 ArcGIS, hosted
    views without pagination, a WFS without startIndex): they return the same
    page with "more" set forever. A repeated page, or ``max_pages`` pages, ends
    the loop with a warning instead of growing the list until memory runs out.
    """
    features: Page = []
    previous = ""
    for _ in range(max_pages):
        page, more = get_page(len(features))
        key = hashlib.sha256(json.dumps(page, sort_keys=True).encode()).hexdigest()
        if page and key == previous:
            log.warning(
                "%s: server ignored the paging offset (same page twice); "
                "kept %d features, the layer may be incomplete",
                what,
                len(features),
            )
            return features
        features += page
        if not more or not page:
            return features
        previous = key
    log.warning(
        "%s: stopped after %d pages (%d features); the layer may be incomplete",
        what,
        max_pages,
        len(features),
    )
    return features

"""On-disk cache layout and a safe HTTP download helper.

Layout:  <root>/<area name>/<kind>/...   e.g. data/cache/otago-campus/lidar/x.laz
Outputs: <output root>/<area name>/      e.g. output/otago-campus/map.omap
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import requests

USER_AGENT = "mapgen/0.1 (+https://github.com/MattBixley/mapgen)"
TIMEOUT_S = 60


@dataclass(frozen=True)
class Workspace:
    """Where one area's cached downloads, intermediates and outputs live."""

    area_name: str
    cache_root: Path = Path("data/cache")
    output_root: Path = Path("output")

    def cache(self, kind: str) -> Path:
        """Cache folder for one kind of data (lidar, osm, lds, basemaps, terrain)."""
        path = self.cache_root / self.area_name / kind
        path.mkdir(parents=True, exist_ok=True)
        return path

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

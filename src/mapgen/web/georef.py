"""The "Fix an old map" tab of `mapgen pick`: show an old map over the new one, fit it,
and hand back the corrected file. The page sends the old file with each request, so
nothing has to be kept between them."""

from __future__ import annotations

import base64
import binascii
import re
import threading
from pathlib import Path
from typing import Any

import numpy as np
from pyproj import Transformer

from mapgen.area import NZTM, WGS84, load_area
from mapgen.calibrate.model import MapData
from mapgen.calibrate.score import overlap, read_map
from mapgen.regeo.drawing import SUFFIXES, open_drawing
from mapgen.regeo.report import ground_lines, summary
from mapgen.regeo.run import Options
from mapgen.regeo.run import georeference as run_georeference
from mapgen.regeo.warp import XY

MAX_FILE = 60 * 1024 * 1024
MAX_BODY = MAX_FILE * 4 // 3 + 65536  # base64, and the other fields
AREA_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,60}")
FILE_RE = re.compile(r"[^/\\\x00-\x1f]{1,150}")
_TO_NZTM = Transformer.from_crs(WGS84, NZTM, always_xy=True)
_TO_WGS = Transformer.from_crs(NZTM, WGS84, always_xy=True)
_busy = threading.Lock()  # one fit at a time


def _area_name(value: Any) -> str:
    name = str(value or "")
    if not AREA_RE.fullmatch(name):
        raise ValueError("choose the new map to compare with")
    return name


def built_areas(areas_dir: Path, output: Path = Path("output")) -> list[str]:
    """Saved areas that have a built map to compare with."""
    names = sorted(p.stem for p in areas_dir.glob("*.yaml"))
    return [n for n in names if (output / n / f"{n}.omap").is_file()]


def _latlon(lines: list[XY], offset: XY) -> list[list[list[float]]]:
    out = []
    for line in lines:
        lon, lat = _TO_WGS.transform(line[:, 0] + offset[0], line[:, 1] + offset[1])
        out.append(np.column_stack([lat, lon]).round(6).tolist())
    return out


def _save_upload(req: dict[str, Any], folder: Path) -> Path:
    name = Path(str(req.get("filename") or "")).name
    if not FILE_RE.fullmatch(name) or Path(name).suffix.lower() not in SUFFIXES:
        raise ValueError("choose an OCAD (.ocd) or Mapper (.omap, .xmap) file")
    try:
        data = base64.b64decode(str(req.get("data") or ""), validate=True)
    except binascii.Error:
        raise ValueError("the file did not arrive whole: choose it again") from None
    if not 0 < len(data) <= MAX_FILE:
        raise ValueError(f"the file must be under {MAX_FILE // 1024 // 1024} MB")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    return path


def _display_offset(old: MapData, new: MapData) -> XY:
    """Where to draw an old map that lies nowhere near the new one: on top of it."""
    if overlap(old, new) is not None:
        return np.zeros(2)
    mids = []
    for data in (old, new):
        b = data.bounds
        assert b is not None
        mids.append(np.array([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2]))
    out: XY = (mids[1] - mids[0]).round()
    return out


def _options(req: dict[str, Any], offset: XY) -> Options:
    points = []
    for old, true in req.get("points") or []:
        (e0, n0), (e1, n1) = (_TO_NZTM.transform(float(p[1]), float(p[0])) for p in (old, true))
        points.append(((e0 - offset[0], n0 - offset[1]), (e1, n1)))
    return Options(
        model=str(req.get("model") or "auto"),
        reshape=bool(req.get("reshape", True)),
        points=tuple(points),
        points_only=bool(req.get("points_only", False)),
    )


def preview(req: dict[str, Any], output: Path = Path("output")) -> dict[str, Any]:
    """Old and new map as they are, for the overlay."""
    area = _area_name(req.get("area"))
    old = open_drawing(_save_upload(req, output / area / "georef" / "old"))
    new = read_map(output / area / f"{area}.omap")
    offset = _display_offset(old.data, new)
    far = bool(np.abs(offset).max() > 0)
    notes = [old.note] if old.note else []
    if far:
        notes.append("The old map lies far from the new one, so it is shown on top of it.")
    return {
        "before": _latlon(ground_lines(old.data), offset),
        "reference": _latlon(ground_lines(new), np.zeros(2)),
        "notes": notes,
    }


def fit(req: dict[str, Any], areas_dir: Path, output: Path = Path("output")) -> dict[str, Any]:
    name = _area_name(req.get("area"))
    area = load_area(str(areas_dir / f"{name}.yaml"))
    if not _busy.acquire(blocking=False):
        raise RuntimeError("another old map is being fitted: wait for it to finish")
    try:
        folder = output / name / "georef"
        path = _save_upload(req, folder / "old")
        reference = output / name / f"{name}.omap"
        offset = np.zeros(2)
        if req.get("points"):
            offset = _display_offset(open_drawing(path).data, read_map(reference))
        result = run_georeference(
            path, area, _options(req, offset), reference=reference, out_dir=folder
        )
    finally:
        _busy.release()
    return {
        "after": _latlon(ground_lines(result.new), np.zeros(2)),
        "summary": summary(result),
        "weak": result.share < 0.5,
        "path": str(result.path),
        "file": result.path.name,
        "report": result.html.name,
    }


def corrected_file(area: str, name: str, output: Path = Path("output")) -> Path:
    folder = output / _area_name(area) / "georef"
    path = folder / name
    ok = FILE_RE.fullmatch(name) and path.suffix in (*SUFFIXES, ".html")
    if not ok or not path.is_file():
        raise ValueError("no such corrected map or report")
    return path

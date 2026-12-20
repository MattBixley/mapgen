"""The "Fix an old map" tab of `mapgen pick`: show an old map over the new one, or over LINZ
and OpenStreetMap lines when no new map was built, fit it, and hand back the corrected file.
The page sends the old file with each request, so nothing has to be kept between them."""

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
from mapgen.regeo import public
from mapgen.regeo.drawing import SUFFIXES, Drawing, open_drawing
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


def _area_name(value: Any) -> str | None:
    """The built area to fit to; None for LINZ and OpenStreetMap data."""
    name = str(value or "")
    if name and not AREA_RE.fullmatch(name):
        raise ValueError("choose what to fit the old map to")
    return name or None


def _upload_folder(req: dict[str, Any], area: str | None, output: Path) -> Path:
    if area:
        return output / area / "georef" / "old"
    return output / public.FOLDER / public.map_slug(Path(str(req.get("filename") or ""))) / "old"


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


def _display_offset(old: MapData, new: MapData, at: tuple[float, float] | None = None) -> XY:
    """Where to draw an old map that lies nowhere near the new one: on top of it, or where
    the user put it."""
    if at is not None:
        return np.asarray((np.array(at) - public.middle(old)).round())
    if overlap(old, new) is not None:
        return np.zeros(2)
    mids = []
    for data in (old, new):
        b = data.bounds
        assert b is not None
        mids.append(np.array([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2]))
    out: XY = (mids[1] - mids[0]).round()
    return out


def _place(req: dict[str, Any]) -> tuple[float, float] | None:
    at = req.get("at")
    return public.place(float(at[0]), float(at[1])) if at else None


def _reference_data(
    drawing: Drawing, area: str | None, at: tuple[float, float] | None, output: Path
) -> tuple[MapData, list[str]]:
    if area:
        return read_map(output / area / f"{area}.omap"), []
    ground = public.search_area(drawing, at)
    data, _, notes = public.fetch_lines(ground, public.workspace(drawing.path))
    return data, notes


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
        at=_place(req),
    )


def preview(req: dict[str, Any], output: Path = Path("output")) -> dict[str, Any]:
    """The old map and what it will be fitted to, for the overlay."""
    area, at = _area_name(req.get("area")), _place(req)
    folder = _upload_folder(req, area, output)
    try:
        # The upload path and the download cache are shared with fits: a fit reads
        # its upload again when it writes the result, so it must not change under it.
        with _busy:
            old = open_drawing(_save_upload(req, folder))
            new, notes = _reference_data(old, area, at, output)
    except public.NoPlaceError:
        return {"before": [], "reference": [], "notes": [], "needs_place": True}
    offset = _display_offset(old.data, new, at)
    if old.note:
        notes.insert(0, old.note)
    if at is None and np.abs(offset).max() > 0:
        notes.append("The old map lies far from the new one, so it is shown on top of it.")
    return {
        "before": _latlon(ground_lines(old.data), offset),
        "reference": _latlon(ground_lines(new), np.zeros(2)),
        "notes": notes,
        "needs_place": False,
    }


def fit(req: dict[str, Any], areas_dir: Path, output: Path = Path("output")) -> dict[str, Any]:
    name, at = _area_name(req.get("area")), _place(req)
    area = load_area(str(areas_dir / f"{name}.yaml")) if name else None
    if not _busy.acquire(blocking=False):
        raise RuntimeError("another old map is being fitted: wait for it to finish")
    try:
        uploads = _upload_folder(req, name, output)
        path = _save_upload(req, uploads)
        offset = np.zeros(2)
        if req.get("points"):
            old = open_drawing(path)
            offset = _display_offset(old.data, _reference_data(old, name, at, output)[0], at)
        reference = output / name / f"{name}.omap" if name else None
        result = run_georeference(
            path, area, _options(req, offset), reference=reference, out_dir=uploads.parent
        )
    finally:
        _busy.release()
    return {
        "after": _latlon(ground_lines(result.new), np.zeros(2)),
        "summary": summary(result),
        "weak": result.share < 0.5,
        "path": str(result.path),
        "folder": name or f"{public.FOLDER}/{uploads.parent.name}",
        "file": result.path.name,
        "report": result.html.name,
    }


def corrected_file(folder: str, name: str, output: Path = Path("output")) -> Path:
    """A file made by ``fit``: ``folder`` is an area name or old-maps/<map>."""
    slug = folder.removeprefix(f"{public.FOLDER}/")
    ok = AREA_RE.fullmatch(slug) and FILE_RE.fullmatch(name)
    path = output / folder / name if slug != folder else output / folder / "georef" / name
    if not ok or path.suffix not in (*SUFFIXES, ".html") or not path.is_file():
        raise ValueError("no such corrected map or report")
    return path

"""`mapgen georef`: fit an old map to the map mapgen built of the same area, or to LINZ and
OpenStreetMap data, and save a corrected copy. The old file itself is never changed."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import shapely
from shapely import MultiPoint

from mapgen.area import Area
from mapgen.cache import atomic_write_bytes, atomic_write_text
from mapgen.calibrate.model import MapData
from mapgen.calibrate.score import read_map
from mapgen.omap.georef import grid_factors
from mapgen.regeo.contours import ContourCheck, check_contours
from mapgen.regeo.drawing import Drawing, Sheet, ground_points, open_drawing
from mapgen.regeo.match import (
    MODELS,
    OLD_STEP_M,
    REF_STEP_M,
    Lines,
    Target,
    best_start,
    choose_model,
    fit_model,
    matched,
    quality,
    rough_position,
    sample_lines,
    targets,
)
from mapgen.regeo.public import Reference, built_reference, public_reference
from mapgen.regeo.report import build_report, overlay_svg, to_html, to_markdown
from mapgen.regeo.result import GEOREF_ONLY, Result
from mapgen.regeo.warp import XY, Warp, similarity

log = logging.getLogger(__name__)

MAX_POINT_MISS_M = 50.0  # a marked point this far out after the fit is a wrong pair
TRUSTED_SHARE = 0.5  # of old lines near a new one that end within 5 m of it
Pairs = list[tuple[tuple[float, float], tuple[float, float]]]


@dataclass(frozen=True)
class Options:
    model: str = "auto"  # or one of MODELS
    reshape: bool = True  # False: correct the georeferencing only, leave the drawing alone
    points: tuple[tuple[tuple[float, float], tuple[float, float]], ...] = ()  # old -> true, NZTM
    points_only: bool = False
    crs: str | None = None
    at: tuple[float, float] | None = None  # NZTM middle of an old map that is far off


def _from_points(points: Pairs, centre: tuple[float, float]) -> Warp:
    src, dst = (np.array([p[i] for p in points], dtype=float) for i in (0, 1))
    c = np.asarray(centre)
    m, b = similarity(src - c, dst - c)
    warp = Warp(centre, m, b)
    misses = np.hypot(*(warp.linear(src) - dst).T)
    if not 0.8 < warp.scale < 1.25 or misses.max() > MAX_POINT_MISS_M:
        raise ValueError("the marked points don't fit together: check that each pair matches")
    return warp


def _start(
    old: dict[str, Lines], ref: dict[str, Target], centre: tuple[float, float], points: Pairs
) -> Warp:
    if points:
        return _from_points(points, centre)
    here = Warp.identity(centre)
    try:
        warp = best_start(old, ref, [here])
        if matched(old, ref, warp)[1] >= TRUSTED_SHARE:
            return warp
    except ValueError:
        log.info("no fit from the old map's own position: searching")
    return best_start(old, ref, [here, rough_position(old, ref, centre)])


def _fit(
    old: dict[str, Lines], ref: dict[str, Target], centre: tuple[float, float], opts: Options
) -> tuple[str, Warp, dict[str, float]]:
    if opts.points_only:
        if len(opts.points) < 2:
            raise ValueError("mark at least two matching points")
        return "points", _from_points(list(opts.points), centre), {}
    start = _start(old, ref, centre, list(opts.points))
    if not opts.reshape:
        return "similarity", fit_model(old, ref, start, "similarity"), {}
    model = opts.model
    scores: dict[str, float] = {}
    if model == "auto":
        model, scores = choose_model(old, ref, start)
    warp = fit_model(old, ref, start, model)
    if warp.folds():
        raise ValueError(f"the {model} fit folds the map over: use --model similarity")
    return model, warp, scores


def _new_sheet(drawing: Drawing, warp: Warp, declination: float, reshape: bool) -> Sheet:
    """Where the corrected paper lies. Reshaped: magnetic north up at the declination of the
    new map, with the middle of the drawing where it was on the paper. Otherwise: the turn
    and shift that suit the untouched drawing best."""
    old_ground = ground_points(drawing.data)
    unit = drawing.sheet.unit
    # Paper coordinates of the drawing, through the old CRS.
    mid = old_ground.mean(axis=0)
    spread = float(np.ptp(old_ground, axis=0).max()) / unit / 2
    paper_mid = _invert(drawing, mid)
    corners = paper_mid + spread * np.array([[-1, -1], [1, -1], [1, 1], [-1, 1], [0, 0]])
    ground = warp.linear(drawing.to_old_ground(corners))
    if reshape:
        _, _, convergence, _ = grid_factors(*ground[-1])
        return Sheet.through(unit, round(declination - convergence, 2), corners[-1], ground[-1])
    m, _ = similarity(corners * unit, ground, scale=False)
    angle = -math.degrees(math.atan2(m[1, 0], m[0, 0]))
    return Sheet.through(unit, angle, corners[-1], ground[-1])


def _invert(drawing: Drawing, ground: XY) -> XY:
    """Paper coordinates of one old ground point (Newton steps through the old CRS)."""
    paper = np.zeros(2)
    for _ in range(20):
        at = drawing.to_old_ground(paper + np.array([[0, 0], [1000.0, 0], [0, 1000.0]]))
        jac = np.column_stack([at[1] - at[0], at[2] - at[0]]) / 1000.0
        step = np.linalg.solve(jac, ground - at[0])
        paper = paper + step
        if np.abs(step).max() < 0.01:
            break
    return paper


def _beyond(old: MapData, warp: Warp, ref: dict[str, Target]) -> float:
    hull = MultiPoint(np.vstack([t.lines.xy for t in ref.values()])).convex_hull
    at = warp(np.array([o.geometry.representative_point().coords[0] for o in old.objects]))
    return 1 - float(shapely.contains_xy(hull, at).mean())


def _save(drawing: Drawing, raw: bytes, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    old = drawing.path
    out = out_dir / f"{old.stem}_georef{old.suffix.lower()}"
    if out.resolve() == old.resolve():
        raise ValueError("the corrected map would replace the old one: choose another folder")
    return atomic_write_bytes(out, raw)


def _contours(old: MapData, new: MapData, dem: Path | None, here: Warp) -> ContourCheck | None:
    if dem is None:
        return None
    a, b = (check_contours(d, dem, here, here) for d in (old, new))
    return ContourCheck(a.before_m, b.before_m, b.contours) if a and b else None


def find_reference(
    drawing: Drawing, area: Area | None, opts: Options, path: Path | None = None
) -> Reference:
    """The built map of the area, or public data for the old map's ground without one."""
    return built_reference(area, path) if area else public_reference(drawing, opts.at)


def georeference(
    old_path: Path,
    area: Area | None = None,
    opts: Options | None = None,
    *,
    reference: Path | None = None,
    out_dir: Path | None = None,
) -> Result:
    """Fit the old map to the built map of ``area``, or to LINZ, OpenStreetMap and council
    data when there is no area, and write the corrected copy and its report."""
    opts = opts or Options()
    if opts.model not in ("auto", *MODELS):
        raise ValueError(f"model must be auto, {', '.join(MODELS)}")
    drawing = open_drawing(old_path, opts.crs)
    against = find_reference(drawing, area, opts, reference)
    result = fit_drawing(drawing, against, opts, out_dir or against.out_dir)
    doc = build_report(result, old_path.name)
    atomic_write_text(result.report, to_markdown(doc))
    atomic_write_text(result.html, to_html(doc, overlay_svg(result)))
    return result


def fit_drawing(drawing: Drawing, against: Reference, opts: Options, out_dir: Path) -> Result:
    old = sample_lines(drawing.data, OLD_STEP_M)
    ref = targets(sample_lines(against.data, REF_STEP_M))
    mid = ground_points(drawing.data).mean(axis=0)
    centre = (float(mid[0]), float(mid[1]))
    model, warp, scores = _fit(old, ref, centre, opts)

    sheet = _new_sheet(drawing, warp, against.declination_deg, opts.reshape)
    paper: tuple[XY, XY] | None = None

    def move(xy: XY) -> XY:
        return sheet.to_paper(warp(drawing.to_old_ground(xy))) if opts.reshape else xy

    if opts.reshape:
        at = _invert(drawing, mid) + 1000.0 * np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]])
        paper = similarity(at, sheet.to_paper(warp.linear(drawing.to_old_ground(at))))
    raw, counts = drawing.rewrite(move, paper, sheet, against.declination_deg)
    out = _save(drawing, raw, out_dir)

    # Everything reported from here on is measured on the file just written.
    new_data = read_map(out)
    new = sample_lines(new_data, OLD_STEP_M)
    here = Warp.identity(centre)
    share = matched(new, ref, here)[1]
    notes = [*([drawing.note] if drawing.note else []), *against.notes]
    if share < TRUSTED_SHARE:
        notes.append("Weak match: check the overlay, or mark matching points by hand.")
    return Result(
        path=out,
        report=out.with_suffix(".md"),
        html=out.with_suffix(".html"),
        model=model if opts.reshape else GEOREF_ONLY,
        warp=warp,
        before=quality(old, ref, here),
        after=quality(new, ref, here),
        contours=_contours(drawing.data, new_data, against.dem, here),
        held_out=scores,
        counts=counts,
        old_sheet=drawing.sheet,
        sheet=sheet,
        beyond=_beyond(drawing.data, warp, ref) if ref else 1.0,
        share=share,
        notes=tuple(notes),
        old=drawing.data,
        new=new_data,
        reference=against.data,
        label=against.label,
        source=against.source,
    )

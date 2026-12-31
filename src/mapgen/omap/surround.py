"""Map surround: frame, magnetic north lines, title and credits.

Everything is laid out on paper (OOM map coordinates, magnetic north up) and converted back
to NZTM, so the writer draws surround features like any other. The frame is the rectangle the
user drew in the picker (``frame_m``, ground metres, magnetic north up), whatever its size on
paper. An area may instead give its frame size on paper (``frame_mm``, set by the picker's
point mode). Both are centred on the bbox centre. Areas with neither (older or hand-written)
get the paper-aligned box around the bbox, which is larger than the bbox because the map is
turned to magnetic north, cut to the paper. North lines (ISSprOM 601)
are vertical on paper, i.e. along magnetic north, spaced as the symbol set's 601.1 pattern
(30 mm at 1:4000, 40 mm at 1:3000: 120 m on the ground either way).
"""

from __future__ import annotations

import logging
import math

import numpy as np
from shapely.geometry import LineString, Point, Polygon

from mapgen.area import Area
from mapgen.features.model import MapFeature
from mapgen.omap.georef import Georef
from mapgen.omap.symbols import CREDITS_TEXT_CODE, FRAME_CODE, TITLE_TEXT_CODE, SymbolSet
from mapgen.omap.writer import HALIGN_TAG, TEXT_TAG, VALIGN_TAG

log = logging.getLogger(__name__)

PAPER_MM = {"A4": (297.0, 210.0), "A3": (420.0, 297.0), "A2": (594.0, 420.0)}
PRINT_MARGIN_MM = 10.0
NORTH_LINE_CODE = "601"
TEXT_GAP_UM = 2000  # between frame and text


TEXT_BAND_MM = 8.0  # kept free above and below the frame for title and credits
ENVELOPE_TOL_M = 2.0  # a bbox this close to the frame's ground envelope was made from the frame


def _frame_mm(area: Area, georef: Georef) -> tuple[float, float] | None:
    """The explicit frame size on paper (width, height) in mm, if the area sets one."""
    if area.frame_m is not None:
        w_m, h_m = area.frame_m
        return w_m / georef.metres_per_mm, h_m / georef.metres_per_mm
    value = getattr(area, "frame_mm", None)
    if value is None:
        return None
    w, h = (float(v) for v in value)
    if not (w > 0 and h > 0 and math.isfinite(w) and math.isfinite(h)):
        raise ValueError(f"area {area.name}: frame_mm must be two positive numbers, got {value}")
    return w, h


def _bbox_rect_um(area: Area, georef: Georef, margin_mm: float) -> tuple[int, int, int, int]:
    """Paper-aligned box around the area's bbox, in map coords (1/1000 mm, y down)."""
    m = round(margin_mm * 1000)
    explicit = _frame_mm(area, georef)
    if explicit is not None:
        # Centred on the map's reference point, which is the bbox centre.
        cx, cy = georef.to_map(*_bbox_centre(area))
        w, h = round(explicit[0] * 1000), round(explicit[1] * 1000)
        return cx - w // 2 - m, cy - h // 2 - m, cx - w // 2 + w + m, cy - h // 2 + h + m
    minx, miny, maxx, maxy = area.bbox
    box = [(minx, miny), (minx, maxy), (maxx, maxy), (maxx, miny)]
    corners = georef.to_map_array(area.outline or box)
    return (
        int(corners[:, 0].min()) - m,
        int(corners[:, 1].min()) - m,
        int(corners[:, 0].max()) + m,
        int(corners[:, 1].max()) + m,
    )


def _bbox_centre(area: Area) -> tuple[float, float]:
    minx, miny, maxx, maxy = area.bbox
    return (minx + maxx) / 2, (miny + maxy) / 2


def paper_mm(area: Area) -> tuple[float, float]:
    """(long, short) side of the area's paper in mm; an unknown paper is an error."""
    try:
        return PAPER_MM[area.paper.upper()]
    except KeyError:
        known = ", ".join(PAPER_MM)
        raise ValueError(f"area {area.name}: unknown paper {area.paper!r} (use {known})") from None


def usable_paper_um(area: Area, landscape: bool) -> tuple[int, int]:
    """Largest frame (width, height) that fits the paper with print margins and text bands."""
    long_mm, short_mm = paper_mm(area)
    w, h = (long_mm, short_mm) if landscape else (short_mm, long_mm)
    w -= 2 * PRINT_MARGIN_MM
    h -= 2 * PRINT_MARGIN_MM + 2 * TEXT_BAND_MM
    return round(w * 1000), round(h * 1000)


def frame_rect_um(area: Area, georef: Georef, margin_mm: float = 0.0) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the map frame in map coords (1/1000 mm, y down).

    A drawn rectangle (``frame_m``) is the frame, whatever the paper size, and so
    is the box around a drawn ``outline``.
    Otherwise it is the box around the area's bbox (or the area's explicit
    ``frame_mm``), cut down to what fits the paper (orientation chosen to match
    the area's shape), centred on the area. Everything outside the frame is
    clipped off the map.
    """
    left, top, right, bottom = _bbox_rect_um(area, georef, margin_mm)
    if area.frame_m is not None or area.outline is not None:
        return left, top, right, bottom
    w, h = right - left, bottom - top
    max_w, max_h = usable_paper_um(area, landscape=w >= h)
    if w <= max_w and h <= max_h:
        return left, top, right, bottom
    cx, cy = (left + right) // 2, (top + bottom) // 2
    w, h = min(w, max_w), min(h, max_h)
    return cx - w // 2, cy - h // 2, cx - w // 2 + w, cy - h // 2 + h


def frame_polygon(area: Area, georef: Georef, margin_mm: float = 0.0) -> Polygon:
    """The map frame as a ground polygon in NZTM."""
    left, top, right, bottom = frame_rect_um(area, georef, margin_mm)
    ring = georef.to_ground_array([[left, top], [right, top], [right, bottom], [left, bottom]])
    return Polygon([(float(e), float(n)) for e, n in ring])


def map_polygon(area: Area, georef: Georef) -> Polygon:
    """The ground that gets mapped, in NZTM: the drawn outline, else the whole frame."""
    return Polygon(area.outline) if area.outline is not None else frame_polygon(area, georef)


def frame_size_mm(area: Area, georef: Georef, margin_mm: float = 0.0) -> tuple[float, float]:
    left, top, right, bottom = frame_rect_um(area, georef, margin_mm)
    return (right - left) / 1000.0, (bottom - top) / 1000.0


def _bbox_is_frame_envelope(area: Area, georef: Georef, margin_mm: float) -> bool:
    """Whether the bbox is the ground envelope of the (cut) frame.

    The picker's point mode saved the bbox as the envelope of the turned
    frame. Its corners lie outside the frame on purpose, so cutting them off
    loses nothing the user chose.
    """
    env = frame_polygon(area, georef, margin_mm).bounds
    return all(abs(a - b) <= ENVELOPE_TOL_M for a, b in zip(env, area.bbox, strict=True))


def fits_paper(area: Area, georef: Georef, margin_mm: float = 0.0) -> bool:
    """Whether the selected area is mapped whole, with no part cut off to fit the paper.

    A drawn rectangle (``frame_m``) or ``outline`` is never cut.
    The selected area is the explicit ``frame_mm`` when set, else the bbox. A
    bbox that is just the ground envelope of the frame (older point-mode
    areas) fits too.
    """
    if area.frame_m is not None or area.outline is not None:
        return True
    left, top, right, bottom = _bbox_rect_um(area, georef, margin_mm)
    w, h = right - left, bottom - top
    max_w, max_h = usable_paper_um(area, landscape=w >= h)
    if w <= max_w and h <= max_h:
        return True
    return area.frame_mm is None and _bbox_is_frame_envelope(area, georef, margin_mm)


def _line(georef: Georef, pts: list[tuple[int, int]]) -> LineString:
    return LineString(georef.to_ground_array(np.array(pts, dtype=float)))


def _text(
    georef: Georef, code: str, x: int, y: int, text: str, v_align: str, role: str
) -> MapFeature:
    e, n = georef.to_ground(x, y)
    return MapFeature(
        symbol=code,
        geometry=Point(e, n),
        tags={TEXT_TAG: text, HALIGN_TAG: "left", VALIGN_TAG: v_align, "mapgen:surround": role},
        rotation_deg=-georef.grivation_deg,  # horizontal on paper
    )


def build_surround(
    area: Area,
    georef: Georef,
    symbol_set: SymbolSet,
    credits: str = "",
    title: str | None = None,
    margin_mm: float = 0.0,
) -> list[MapFeature]:
    """Frame, north lines, title (above the frame) and credits (below it), in NZTM."""
    left, top, right, bottom = frame_rect_um(area, georef, margin_mm)
    if not fits_paper(area, georef, margin_mm):
        w, h = frame_size_mm(area, georef, margin_mm)
        log.warning(
            "surround: area is larger than %s at 1:%d; map cut to a %.0f x %.0f mm frame",
            area.paper,
            area.scale,
            w,
            h,
        )
    out: list[MapFeature] = []
    tag = {"mapgen:surround": "frame"}
    if symbol_set.get(FRAME_CODE) is not None:
        ring = [(left, top), (right, top), (right, bottom), (left, bottom), (left, top)]
        out.append(MapFeature(symbol=FRAME_CODE, geometry=_line(georef, ring), tags=tag))

    if symbol_set.get(NORTH_LINE_CODE) is not None:
        spacing = symbol_set.north_line_spacing_um()
        width = right - left
        count = max(1, math.floor(width / spacing))
        x0 = left + (width - (count - 1) * spacing) // 2  # centred in the frame
        for i in range(count):
            x = x0 + i * spacing
            line = _line(georef, [(x, bottom), (x, top)])  # drawn northwards
            if area.outline is not None:
                line = line.intersection(map_polygon(area, georef))
            if line.length > 0:
                out.append(
                    MapFeature(
                        symbol=NORTH_LINE_CODE,
                        geometry=line,
                        tags={"mapgen:surround": "north line"},
                    )
                )

    title_text = title if title is not None else area.title
    if title_text and symbol_set.get(TITLE_TEXT_CODE) is not None:
        out.append(
            _text(georef, TITLE_TEXT_CODE, left, top - TEXT_GAP_UM, title_text, "bottom", "title")
        )
    if credits and symbol_set.get(CREDITS_TEXT_CODE) is not None:
        out.append(
            _text(georef, CREDITS_TEXT_CODE, left, bottom + TEXT_GAP_UM, credits, "top", "credits")
        )
    return out

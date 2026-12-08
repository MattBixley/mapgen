"""Map surround: frame, magnetic north lines, title and credits.

Everything is laid out on paper (OOM map coordinates, magnetic north up) and converted back
to NZTM, so the writer draws surround features like any other. The frame is the paper-aligned
rectangle around the area bbox; because the map is turned to magnetic north, it is larger than
the bbox itself. North lines (ISSprOM 601) are vertical on paper, i.e. along magnetic north,
spaced as the symbol set's 601.1 pattern (30 mm at 1:4000).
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


def _bbox_rect_um(area: Area, georef: Georef, margin_mm: float) -> tuple[int, int, int, int]:
    """Paper-aligned box around the area's bbox, in map coords (1/1000 mm, y down)."""
    minx, miny, maxx, maxy = area.bbox
    corners = georef.to_map_array([[minx, miny], [minx, maxy], [maxx, maxy], [maxx, miny]])
    m = round(margin_mm * 1000)
    return (
        int(corners[:, 0].min()) - m,
        int(corners[:, 1].min()) - m,
        int(corners[:, 0].max()) + m,
        int(corners[:, 1].max()) + m,
    )


def usable_paper_um(area: Area, landscape: bool) -> tuple[int, int]:
    """Largest frame (width, height) that fits the paper with print margins and text bands."""
    long_mm, short_mm = PAPER_MM.get(area.paper.upper(), PAPER_MM["A3"])
    w, h = (long_mm, short_mm) if landscape else (short_mm, long_mm)
    w -= 2 * PRINT_MARGIN_MM
    h -= 2 * PRINT_MARGIN_MM + 2 * TEXT_BAND_MM
    return round(w * 1000), round(h * 1000)


def frame_rect_um(area: Area, georef: Georef, margin_mm: float = 0.0) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the map frame in map coords (1/1000 mm, y down).

    The frame is the box around the area's bbox, cut down to what fits the
    paper (orientation chosen to match the area's shape), centred on the area.
    Everything outside the frame is clipped off the map.
    """
    left, top, right, bottom = _bbox_rect_um(area, georef, margin_mm)
    w, h = right - left, bottom - top
    max_w, max_h = usable_paper_um(area, landscape=w >= h)
    if w <= max_w and h <= max_h:
        return left, top, right, bottom
    cx, cy = (left + right) // 2, (top + bottom) // 2
    w, h = min(w, max_w), min(h, max_h)
    return cx - w // 2, cy - h // 2, cx - w // 2 + w, cy - h // 2 + h


def frame_polygon(area: Area, georef: Georef, margin_mm: float = 0.0) -> Polygon:
    """The map frame as a ground polygon in NZTM, for clipping features."""
    left, top, right, bottom = frame_rect_um(area, georef, margin_mm)
    ring = georef.to_ground_array([[left, top], [right, top], [right, bottom], [left, bottom]])
    return Polygon([(float(e), float(n)) for e, n in ring])


def frame_size_mm(area: Area, georef: Georef, margin_mm: float = 0.0) -> tuple[float, float]:
    left, top, right, bottom = frame_rect_um(area, georef, margin_mm)
    return (right - left) / 1000.0, (bottom - top) / 1000.0


def fits_paper(area: Area, georef: Georef, margin_mm: float = 0.0) -> bool:
    """Whether the whole area bbox fits the paper, so no part of it is cut off."""
    left, top, right, bottom = _bbox_rect_um(area, georef, margin_mm)
    w, h = right - left, bottom - top
    max_w, max_h = usable_paper_um(area, landscape=w >= h)
    return w <= max_w and h <= max_h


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
            out.append(
                MapFeature(
                    symbol=NORTH_LINE_CODE,
                    geometry=_line(georef, [(x, bottom), (x, top)]),  # drawn northwards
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

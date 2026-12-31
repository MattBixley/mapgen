"""Symbols for mountain bike orienteering maps (ISMTBOM 2022), adapted in memory.

OpenOrienteering Mapper 0.9.6 has no ISMTBOM 2022 symbol set: its "ISMTBOM" files
are the 2010 specification, with other track codes (831-838) and dash lengths.
ISMTBOM 2022 was rebuilt on ISOM 2017-2, whose set Mapper does have, so an MTBO
map starts from that set and this module turns it into the 2022 symbols:

- tracks and paths 815-822, riding areas and lines 824-830, one-way 841 and the
  overprint symbols 716, 717, 718 are added with the dimensions of Revision 4;
- rock and man-made features become black 60 %, bank lines and north lines blue;
- ISOM symbols that ISMTBOM 2022 does not have are removed, so no stage can draw
  one by mistake, and ISOM codes with another meaning in ISMTBOM are renamed.

The result is a drafting aid, not an official symbol set. LIMITATIONS lists what
still differs; report.md repeats it (docs/research/ismtbom2022-review.md).
"""

from __future__ import annotations

import copy
import re

from lxml import etree

from mapgen.omap.symbols import (
    NSMAP,
    OOM_NS,
    SymbolSet,
    SymbolType,
    _append_symbol,
    _info_from_element,
    q,
)

SET_ID = "ISMTBOM 2022 draft (mapgen, on ISOM 2017-2)"

LIMITATIONS = (
    "Mapper has no ISMTBOM 2022 symbol set (its ISMTBOM files are the 2010 specification). "
    "This map uses Mapper's ISOM 2017-2 set, adapted by mapgen: it is not an official set.",
    "Contours, banks, water, vegetation, railways, power lines, towers and most barrier tags "
    "keep the ISOM 2017-2 drawing. Codes agree; small dimensions can differ.",
    "Symbols 501.4 and 502.1 (large unpaved areas and roads, added in 2024) are not included.",
    "Course planning symbols other than 709, 716, 717, 718 and 841 are left out: plan the "
    "course in course-setting software with ISMTBOM 2022 symbols.",
    "Dashes are not placed at junctions and bends, small bridges are not centred on a dash, "
    "and north lines are not cut around small objects: do this by hand.",
)

BLACK60 = "Black 60% (mapgen, ISMTBOM)"
BLACK25 = "Black 25% for canopies (mapgen, ISMTBOM)"
BLACK35 = "Black 35% for bare rock (mapgen, ISMTBOM)"
ORANGE = "Orange (mapgen, ISMTBOM)"

# name -> (c, m, y, k, the ISOM colour it is stacked directly below)
NEW_COLORS: dict[str, tuple[float, float, float, float, str]] = {
    BLACK60: (0, 0, 0, 0.6, "Black below lower brown 50%"),
    BLACK25: (0, 0, 0, 0.25, "Black 20%"),
    BLACK35: (0, 0, 0, 0.35, "Black 25% (Grey)"),
    ORANGE: (0, 0.6, 1, 0, "Black for open land"),
}
COLOR_ATTRS = ("color", "inner_color", "outer_color")

# ISOM 2017-2 code -> ISMTBOM 2022 code, for the symbols both standards have.
# Every ISOM symbol not listed (or not part of a listed one) is removed.
_SAME = """
101 101.1 102 102.1 104 104.1 104.2 104.3 105 107 108 109
201 201.1 201.3 201.4 204 206 210 210.1 213 214
301 301.1 301.2 301.3 301.4 304 305 306 307 307.1 307.2 308 308.1 313
401 402 402.1 403 404 404.1 405 406 407 413 413.1 414 414.1 417 418 419
501 502 509 510 511 511.1 512 512.1 512.2 513 515 516 518 519
520 520.1 521 521.1 524 525 527 528 529 530 531 532 532.1
602 603.0 603.1 709 709.1
"""
CODES: dict[str, str] = {c: c for c in _SAME.split()} | {
    "410.4": "410",  # ISMTBOM 410 is a hedge line, ISOM 410 an area
    "501.1": "501.0",  # paved area without its outline; ISMTBOM 501.1 is the edge line
    "501.2": "501.1",
    "601.3": "601",  # blue north line
    "601.4": "601.1",
}
NAMES = {
    "406": "Forest: reduced rideability and visibility",
    "407": "Vegetation: reduced off-track rideability, good visibility",
    "410": "Impassable vegetation (hedge)",
    "502": "Paved road, minimum width",
}
# Canopies and buildings have an outline at 1:7500 and 1:5000 only.
CANOPY_OUTLINED = {"522": "522", "522.1": "522.0", "522.2": "522.2"}
CANOPY_PLAIN = {"522.1": "522"}

# Codes drawn in black 60 % instead of ISOM's black (by the number before the dot).
GREY = frozenset(
    {"201", "204", "206", "210", "509", "510", "511", "512", "513", "515", "516"}
    | {"518", "519", "521", "524", "525", "527", "528", "529", "530", "531"}
)

# Main line widths (1/1000 mm at 1:15000) where ISMTBOM differs from ISOM.
LINE_WIDTHS = {
    "301.4": 250, "307.2": 250, "410": 400, "501.1": 180, "510": 180, "513": 210, "515": 250,
    "516": 210, "518": 350, "520.1": 120, "529": 350, "601": 120, "528": 210,
}  # fmt: skip

# Tracks and paths: code -> (name, width, dash, gap, minimum length), 1/1000 mm.
_W, _N = 600, 400
TRACKS: dict[str, tuple[str, int, int, int, int]] = {
    "815": ("Track: fast riding", _W, 0, 0, 0),
    "816": ("Path: fast riding", _N, 0, 0, 0),
    "817": ("Track: medium riding", _W, 3000, 500, 6500),
    "818": ("Path: medium riding", _N, 3000, 500, 6500),
    "819": ("Track: slow riding", _W, 1500, 400, 3400),
    "820": ("Path: slow riding", _N, 1500, 400, 3400),
    "821": ("Track: very slow riding", _W, 800, 300, 1900),
    "822": ("Path: very slow riding", _N, 600, 300, 1500),
}
RIDES: dict[str, tuple[str, int, int, int, int]] = {
    "827": ("Narrow ride: fast riding", 900, 0, 0, 0),
    "828": ("Narrow ride: medium riding", 900, 3000, 500, 6500),
    "829": ("Narrow ride: slow riding", 900, 1500, 400, 3400),
    "830": ("Narrow ride: very slow riding", 900, 800, 300, 1900),
}


def _color_index(sset: SymbolSet, name: str) -> int:
    for color in sset.colors.findall("o:color", NSMAP):
        if color.get("name") == name:
            return int(color.get("priority", "0"))
    raise ValueError(f"{sset.path}: no colour {name!r}; expected Mapper's ISOM 2017-2 set")


def _insert_colors(sset: SymbolSet) -> None:
    """Add NEW_COLORS, then renumber priorities and every reference to them."""
    old = list(sset.colors.findall("o:color", NSMAP))
    names = {c.get("name") for c in old}
    for *_, above in NEW_COLORS.values():
        if above not in names:
            raise ValueError(f"{sset.path}: no colour {above!r}; expected Mapper's ISOM 2017-2 set")
    order: list[etree._Element] = []
    renumber: dict[str, str] = {}
    for color in old:
        renumber[color.get("priority", "")] = str(len(order))
        order.append(color)
        for name, (c, m, y, k, above) in NEW_COLORS.items():
            if color.get("name") != above:
                continue
            new = etree.fromstring(
                f'<color xmlns="{OOM_NS}" priority="0" c="{c}" m="{m}" y="{y}" k="{k}" opacity="1">'
                '<cmyk method="custom"/>'
                f'<rgb method="cmyk" r="{(1 - c) * (1 - k):.3f}" g="{(1 - m) * (1 - k):.3f}" '
                f'b="{(1 - y) * (1 - k):.3f}"/></color>'
            )
            new.set("name", name)
            order.append(new)
    for i, color in enumerate(order):
        color.set("priority", str(i))
        for part in color.iter(q("component")):
            ref = part.get("spotcolor", "")
            part.set("spotcolor", renumber.get(ref, ref))
        sset.colors.append(color)  # moves existing elements into the new order
    sset.colors.set("count", str(len(order)))
    for elem in sset.symbols.iter():
        for attr in COLOR_ATTRS:
            if elem.get(attr) in renumber:
                elem.set(attr, renumber[elem.get(attr, "")])


def _keep_and_rename(sset: SymbolSet, codes: dict[str, str]) -> None:
    """Keep only the listed symbols (new codes) and renumber ids and part references."""
    kept: dict[str, str] = {}
    elems = sset.symbols.findall("o:symbol", NSMAP)
    for i, elem in enumerate(elems):
        code = elem.get("code", "").strip()
        if code not in codes:
            sset.symbols.remove(elem)
            continue
        kept[str(i)] = str(len(kept))
        elem.set("code", codes[code])
        elem.set("name", NAMES.get(codes[code], elem.get("name", "")))
        if elem.get("is_hidden") is not None:
            del elem.attrib["is_hidden"]
        for icon in elem.findall("o:icon", NSMAP):  # drawn for the old colours
            elem.remove(icon)
        text = elem.find("o:description", NSMAP)
        if text is not None:  # ISOM wording, with ISOM limits
            text.text = "ISOM 2017-2 symbol adapted by mapgen for ISMTBOM 2022."
    for i, elem in enumerate(sset.symbols.findall("o:symbol", NSMAP)):
        elem.set("id", str(i))
        for part in elem.iter(q("part")):
            if part.get("symbol") is not None:
                part.set("symbol", kept[part.get("symbol", "")])
    sset.symbols.set("count", str(len(kept)))
    sset.symbols.set("id", SET_ID)


def _reindex(sset: SymbolSet) -> None:
    elems = sset.symbols.findall("o:symbol", NSMAP)
    sset.infos = [_info_from_element(i, e) for i, e in enumerate(elems)]
    sset.by_code = {}
    for info in sset.infos:
        sset.by_code.setdefault(info.code, info)


def _recolor(elem: etree._Element, swap: dict[int, int]) -> None:
    for node in elem.iter():
        for attr in COLOR_ATTRS:
            value = node.get(attr)
            if value is not None and int(value) in swap:
                node.set(attr, str(swap[int(value)]))


def _restyle(sset: SymbolSet, k: float) -> None:
    """ISMTBOM colours and line widths on the ISOM symbols. ``k``: 1 or 1.5 (enlarged set)."""

    def color(name: str) -> int:
        return _color_index(sset, name)

    grey = {
        color(n): color(BLACK60) for n in ("Black 100%", "Black below purple for track symbols")
    }
    blue = {color("Black 100%"): color("Blue 100%")}
    for elem in sset.symbols.findall("o:symbol", NSMAP):
        code = elem.get("code", "")
        if code.split(".")[0] in GREY or code == "603.1":
            _recolor(elem, grey)
        elif code in ("301.4", "307.2"):
            _recolor(elem, blue)
        elif code == "301.3":
            _recolor(elem, {color("Blue 70%"): color("Blue 50%")})
        elif code == "213":
            _recolor(elem, {color("Black for open land"): color(BLACK60)})
        elif code == "214":
            _recolor(elem, {color("Black 25% (Grey)"): color(BLACK35)})
        elif code.startswith("522"):
            _recolor(elem, {color("Black 20%"): color(BLACK25), **grey})
        line = elem.find("o:line_symbol", NSMAP)
        if line is not None and code in LINE_WIDTHS:
            line.set("line_width", str(round(LINE_WIDTHS[code] * k)))
        if code == "512":  # base line and its ends
            for part in elem.iter(q("line_symbol")):
                part.set("line_width", str(round(250 * k)))
        elif code.startswith("532") and line is not None:
            line.set("color", "-1")  # no infill since February 2023
        elif code == "502":
            for border in elem.iter(q("border")):
                border.set("width", str(round(180 * k)))
                border.set("shift", str(round(90 * k)))
        elif code == "501":
            for part in elem.iter(q("line_symbol")):
                part.set("line_width", str(round(180 * k)))


def _line(
    color: int, width: float, dash: float = 0, gap: float = 0, min_length: float = 0,
    k: float = 1.0, cap: int = 0, segment: float = 4000, inner: str = "",
) -> str:  # fmt: skip
    def um(v: float) -> int:
        return round(v * k)

    dashed = ' dashed="true"' if dash else ""
    return (
        f'<line_symbol color="{color}" line_width="{um(width)}" minimum_length="{um(min_length)}" '
        f'join_style="1" cap_style="{cap}" start_offset="0" end_offset="0"{dashed} '
        f'segment_length="{um(segment)}" end_length="0" show_at_least_one_symbol="true" '
        'minimum_mid_symbol_count="0" minimum_mid_symbol_count_when_closed="0" '
        f'dash_length="{um(dash or 4000)}" break_length="{um(gap or 1000)}" dashes_in_group="1" '
        'in_group_break_length="500" mid_symbols_per_spot="1" mid_symbol_distance="0">'
        f"{inner}</line_symbol>"
    )


def _strokes(color: int, width: float, strokes: list[list[tuple[float, float]]], k: float) -> str:
    """A rotatable point symbol made of polylines (1/1000 mm, x right, y down)."""
    parts = []
    for pts in strokes:
        coords = "".join(f"{round(x * k)} {round(y * k)};" for x, y in pts)
        parts.append(
            f'<element><symbol type="2" code="">{_line(color, width, k=k)}</symbol>'
            f'<object type="1"><coords count="{len(pts)}">{coords}</coords>'
            '<pattern rotation="0"><coord x="0" y="0"/></pattern></object></element>'
        )
    return (
        '<point_symbol rotatable="true" inner_radius="1000" inner_color="-1" outer_width="0" '
        f'outer_color="-1" elements="{len(parts)}">{"".join(parts)}</point_symbol>'
    )


def _dots(dot_color: int, radius: float, spacing: float, angle: float, fill: int, k: float) -> str:
    return (
        f'<area_symbol inner_color="{fill}" min_area="0" patterns="1">'
        f'<pattern type="2" angle="{angle}" no_clipping="1" line_spacing="{round(spacing * k)}" '
        f'line_offset="0" offset_along_line="0" point_distance="{round(spacing * k)}">'
        '<symbol type="1" code="" name="Dot"><point_symbol rotatable="true" '
        f'inner_radius="{round(radius * k)}" inner_color="{dot_color}" outer_width="0" '
        'outer_color="-1" elements="0"/></symbol></pattern></area_symbol>'
    )


def _add_mtbo_symbols(sset: SymbolSet, k: float) -> None:
    black = _color_index(sset, "Black 100%")
    orange = _color_index(sset, ORANGE)
    upper = _color_index(sset, "Purple for course overprint")
    lower = _color_index(sset, "Purple for track symbols")
    white = _color_index(sset, "White over yellow")
    line, area, point = SymbolType.LINE, SymbolType.AREA, SymbolType.POINT
    for table, color in ((TRACKS, black), (RIDES, orange)):
        for code, (name, width, dash, gap, min_length) in table.items():
            _append_symbol(
                sset, code, name, line, _line(color, width, dash, gap, min_length, k=k)
            )  # fmt: skip
    _append_symbol(
        sset, "823", "Track end point", point, _strokes(black, 300, [[(0, -550), (0, 550)]], k)
    )
    _append_symbol(
        sset, "824", "Open land, permitted to ride", area,
        f'<area_symbol inner_color="{orange}" min_area="{round(2000 * k * k)}" patterns="0"/>',
    )  # fmt: skip
    for code, name, spacing in (
        ("825.1", "Forested area, permitted to ride", 900),
        ("825.2", "Small forested area, permitted to ride", 600),
    ):
        _append_symbol(sset, code, name, area, _dots(black, 175, spacing, 0.785398, -1, k))
    _append_symbol(
        sset, "826", "Rough open land, permitted to ride", area,
        _dots(white, 125, 600, 0.785398, orange, k),
    )  # fmt: skip
    # 716: a zigzag, 3.0 mm between peak and trough, 3.0 mm high over the line.
    zigzag = _strokes(upper, 600, [[(-3000, 0), (-1500, -1200), (1500, 1200), (3000, 0)]], k)
    mid = f'<mid_symbol><symbol type="1" code="" name="Mid symbol">{zigzag}</symbol></mid_symbol>'
    _append_symbol(sset, "716", "Forbidden route", line, _line(-1, 0, k=k, segment=6000, inner=mid))
    _append_symbol(
        sset, "717", "Obstacle across track, path or road", point,
        _strokes(lower, 800, [[(0, -1150), (0, 1150)]], k),
    )  # fmt: skip
    d = 884.0  # 2.5 mm strokes at 45 degrees
    cross = [[(-d, -d), (d, d)], [(-d, d), (d, -d)]]
    _append_symbol(sset, "718", "Forbidden to pass", point, _strokes(upper, 520, cross, k))
    # 841: 2.5 mm arms at 35 degrees, centred, riding direction = +x (east at rotation 0).
    chevron = [[(-1024.0, -1434.0), (1024.0, 0.0), (-1024.0, 1434.0)]]
    _append_symbol(sset, "841", "One-way compulsory", point, _strokes(lower, 450, chevron, k))


def adapt_to_ismtbom(sset: SymbolSet, scale: int) -> SymbolSet:
    """An ISMTBOM 2022 drafting set for a 1:``scale`` map, from Mapper's ISOM 2017-2 set.

    The 1:10000 ISOM set is already enlarged to 150 %, which is what ISMTBOM asks
    for at 1:10000 and larger; the added symbols get the same enlargement.
    """
    if not re.match(r"ISOM 2017", sset.set_id):
        raise ValueError(f"{sset.path}: MTBO maps start from Mapper's ISOM 2017-2 set")
    k = 1.0 if scale >= 12500 else 1.5
    out = SymbolSet(
        path=sset.path,
        version=sset.version,
        set_id=SET_ID,
        colors=copy.deepcopy(sset.colors),
        symbols=copy.deepcopy(sset.symbols),
        infos=list(sset.infos),
        grid=copy.deepcopy(sset.grid),
    )
    extras = {c: c for c in ("900", "901", "902", "950", "951")}  # frame, title, credits, checks
    canopy = CANOPY_OUTLINED if scale <= 7500 else CANOPY_PLAIN
    _insert_colors(out)
    _keep_and_rename(out, CODES | canopy | extras)
    _restyle(out, k)
    # North lines every 1000 m, or 500 m at 1:7500 and 1:5000 (Revision 3 on).
    spacing = (500 if scale <= 7500 else 1000) * 1_000_000 / scale
    _reindex(out)
    lines = out.symbol_element("601.1")
    pattern = None if lines is None else lines.find("o:area_symbol/o:pattern", NSMAP)
    if pattern is not None:
        pattern.set("line_spacing", str(round(spacing)))
        pattern.set("line_width", str(round(120 * k)))
    _add_mtbo_symbols(out, k)
    return out

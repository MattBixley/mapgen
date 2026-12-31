"""Read an OpenOrienteering Mapper symbol set (.omap) so its colours and symbols can be embedded.

Objects in an .omap reference symbols by their 0-based position in <symbols>. In OOM's own
files every <symbol> carries an ``id`` attribute equal to that position; we index by position
and check the two agree. Symbol ``code`` strings (e.g. "521", "529.1") are what the rules stage
uses; some codes in the bundled sets carry stray spaces (" 305"), so codes are stripped.

mapgen appends a few symbols of its own at the end of the list (map frame, title and credit
text), so the indices of the original symbols never change.
"""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path
from typing import TYPE_CHECKING

from lxml import etree

from mapgen.features.checks import CHECK_CODE
from mapgen.omap.sprint_symbols import CHECK_RED, add_dark_greens, enlarge, insert_color

if TYPE_CHECKING:
    from mapgen.area import Area

DISAGREE_CODE = "951"  # as in mapgen.features.disagree
OOM_NS = "http://openorienteering.org/apps/mapper/xml/v2"
NSMAP = {"o": OOM_NS}

FRAME_CODE = "900"
TITLE_TEXT_CODE = "901"
CREDITS_TEXT_CODE = "902"
CHECK_COLOR = "Red for field checks (mapgen)"
UNCROSSABLE_VEGETATION = "411"
UNCROSSABLE_HEDGE = "411.1"  # 411 at its minimum width, for hedges drawn as lines

# Some pipeline stages (surround, landcover, barriers, cleanup) emit ISSprOM codes.
# An ISOM 2017-2 set resolves those it lacks to the ISOM equivalent. Codes the
# ISOM set has with another meaning (e.g. 410.1, 601.1) are never aliased.
ISOM_ALIASES: dict[str, str] = {
    "601": "601.1",  # magnetic north line
    "501.5": "501.1",  # paved area without outline
    "513.1": "513",  # passable wall
    "513.2": "513",  # retaining wall: passable wall; the rules flag it
    "509.1": "509",  # railway
    "509.2": "509",  # tramway
    "532.6": "532",  # stairway
    "714": "709",  # temporary construction / closed area -> out-of-bounds area
}
# Renumbered in ISOM 2017-2 in 2022 (513) and 2024 (105): the rules use OOM
# 0.9.6's numbers, and a symbol set with the new ones resolves them here.
ISOM_RENUMBERED: dict[str, str] = {"105": "105.1", "513": "513.1"}


def q(tag: str) -> str:
    """Qualified tag name in the OOM namespace."""
    return f"{{{OOM_NS}}}{tag}"


class SymbolType(IntEnum):
    """OOM symbol types (src/core/symbols/symbol.h)."""

    POINT = 1
    LINE = 2
    AREA = 4
    TEXT = 8
    COMBINED = 16


@dataclass(frozen=True)
class SymbolInfo:
    index: int  # what objects reference in their ``symbol`` attribute
    code: str
    name: str
    type: SymbolType
    rotatable: bool = False  # point and text symbols only
    helper: bool = False


@dataclass
class SymbolSet:
    path: Path
    version: str  # the <map version=...> of the source file
    set_id: str  # <symbols id=...>, e.g. "ISSprOM 2019"
    colors: etree._Element  # <colors>, copied verbatim into maps
    symbols: etree._Element  # <symbols>, copied verbatim (plus mapgen extras)
    infos: list[SymbolInfo]
    grid: etree._Element | None = None  # <view><grid> of the source file
    by_code: dict[str, SymbolInfo] = field(default_factory=dict)
    # Codes this set lacks -> the code to use instead (see ISOM_ALIASES).
    aliases: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.by_code:
            for info in self.infos:
                self.by_code.setdefault(info.code, info)  # codes are "not always unique"

    def get(self, code: str) -> SymbolInfo | None:
        code = code.strip()
        info = self.by_code.get(code)
        if info is None and code in self.aliases:
            info = self.by_code.get(self.aliases[code])
        return info

    def symbol_element(self, code: str) -> etree._Element | None:
        info = self.get(code)
        return None if info is None else self.symbols[info.index]

    def north_line_spacing_um(self, default: int = 30000) -> int:
        """Spacing of the north-lines pattern in 1/1000 mm, or ``default``.

        The pattern is 601.1 in ISSprOM 2019 and 601.2 in ISOM 2017-2.
        """
        for code in ("601.1", "601.2"):
            elem = self.symbol_element(code)
            if elem is None:
                continue
            pattern = elem.find("o:area_symbol/o:pattern", NSMAP)
            if pattern is not None and pattern.get("line_spacing"):
                return int(pattern.get("line_spacing", default))
        return default

    def black_color_index(self) -> int:
        """Priority of the plain black colour (name "Black 100%", or CMYK 0/0/0/1)."""
        fallback: int | None = None
        for color in self.colors.findall("o:color", NSMAP):
            if color.get("name", "").strip().lower() == "black 100%":
                return int(color.get("priority", "0"))
            cmyk = tuple(float(color.get(k, "0")) for k in "cmyk")
            if fallback is None and cmyk == (0.0, 0.0, 0.0, 1.0):
                fallback = int(color.get("priority", "0"))
        if fallback is None:
            raise ValueError(f"{self.path}: no black colour in the symbol set")
        return fallback

    def table_markdown(self) -> str:
        """A reference table of every symbol: code, name, type, index."""
        lines = [
            "| Code | Name | Type | Index | Notes |",
            "|---|---|---|---|---|",
        ]
        for info in self.infos:
            notes = []
            if info.rotatable:
                notes.append("rotatable")
            if info.helper:
                notes.append("helper")
            name = info.name.strip().replace("|", "/")
            lines.append(
                f"| {info.code} | {name} | {info.type.name.lower()} | {info.index} "
                f"| {', '.join(notes)} |"
            )
        return "\n".join(lines) + "\n"


def _info_from_element(index: int, elem: etree._Element) -> SymbolInfo:
    stype = SymbolType(int(elem.get("type", "0")))
    rotatable = False
    child = {
        SymbolType.POINT: "point_symbol",
        SymbolType.TEXT: "text_symbol",
    }.get(stype)
    if child is not None:
        body = elem.find(f"o:{child}", NSMAP)
        rotatable = body is not None and body.get("rotatable") == "true"
    return SymbolInfo(
        index=index,
        code=elem.get("code", "").strip(),
        name=elem.get("name", "").strip(),
        type=stype,
        rotatable=rotatable,
        helper=elem.get("is_helper_symbol") == "true",
    )


def load_symbol_set(path: Path, add_extras: bool = True, enlargement: float = 1.0) -> SymbolSet:
    """Parse an OOM symbol-set file.

    ``add_extras`` appends mapgen's frame and text symbols, and 411 to an
    ISSprOM set without it. ``enlargement`` multiplies the size of the set's own
    symbols (MapStandard.symbol_enlargement), not of the frame and text.
    """
    tree = etree.parse(str(path))
    root = tree.getroot()
    if root.tag != q("map"):
        raise ValueError(f"{path}: not an OOM map file (root is {root.tag})")
    colors = root.find("o:colors", NSMAP)
    symbols = root.find("o:barrier/o:symbols", NSMAP)
    if symbols is None:
        symbols = root.find("o:symbols", NSMAP)  # very old files have no barrier
    if colors is None or symbols is None:
        raise ValueError(f"{path}: no <colors> or <symbols>")
    infos = []
    for index, elem in enumerate(symbols.findall("o:symbol", NSMAP)):
        if elem.get("id") not in (None, str(index)):
            raise ValueError(f"{path}: symbol {index} has id={elem.get('id')}, expected {index}")
        infos.append(_info_from_element(index, elem))
    grid = root.find("o:barrier/o:view/o:grid", NSMAP)
    sset = SymbolSet(
        path=Path(path),
        version=root.get("version", "9"),
        set_id=symbols.get("id", ""),
        colors=copy.deepcopy(colors),
        symbols=copy.deepcopy(symbols),
        infos=infos,
        grid=copy.deepcopy(grid) if grid is not None else None,
    )
    if sset.set_id.startswith("ISOM"):
        aliases = ISOM_ALIASES | ISOM_RENUMBERED
        sset.aliases = {k: v for k, v in aliases.items() if k not in sset.by_code}
    if add_extras and sset.set_id.startswith("ISSprOM"):
        _add_uncrossable_vegetation(sset)
    if enlargement != 1.0:
        enlarge(sset.symbols, enlargement)
    if add_extras:
        _add_mapgen_symbols(sset)
    return sset


def _append_symbol(sset: SymbolSet, code: str, name: str, stype: SymbolType, body: str) -> None:
    if sset.get(code) is not None:
        return
    index = len(sset.infos)
    xml = (
        f'<symbol xmlns="{OOM_NS}" type="{int(stype)}" id="{index}" code="{code}" name="{name}">'
        f"<description>Added by mapgen.</description>{body}</symbol>"
    )
    elem = etree.fromstring(xml)
    if len(sset.symbols):
        last = sset.symbols[-1]
        elem.tail, last.tail = last.tail, "\n"
    sset.symbols.append(elem)
    sset.symbols.set("count", str(index + 1))
    info = _info_from_element(index, elem)
    sset.infos.append(info)
    sset.by_code[info.code] = info


def _add_uncrossable_vegetation(sset: SymbolSet) -> None:
    """411 (ISSprOM 2019-2, January 2022), which OOM's ISSprOM 2019 set predates."""
    if sset.get(UNCROSSABLE_VEGETATION) is not None:
        return
    colors = add_dark_greens(sset.colors, sset.symbols)
    if colors is None:
        return
    line, area = colors
    _append_symbol(
        sset,
        UNCROSSABLE_VEGETATION,
        "Uncrossable vegetation",
        SymbolType.AREA,
        f'<area_symbol inner_color="{area}" min_area="300" patterns="0"/>',
    )
    _append_symbol(
        sset,
        UNCROSSABLE_HEDGE,
        "Uncrossable vegetation, minimum width (hedge)",
        SymbolType.LINE,
        f'<line_symbol color="{line}" line_width="400" minimum_length="0" join_style="1" '
        'cap_style="0" start_offset="0" end_offset="0" segment_length="4000" end_length="0" '
        'show_at_least_one_symbol="true" minimum_mid_symbol_count="0" '
        'minimum_mid_symbol_count_when_closed="0" dash_length="4000" break_length="1000" '
        'dashes_in_group="1" in_group_break_length="500" mid_symbols_per_spot="1" '
        'mid_symbol_distance="0"/>',
    )


def _add_mapgen_symbols(sset: SymbolSet) -> None:
    """Field-check ring, frame line and title/credit texts, which the OOM sets lack.

    Codes 900-902, 950 and 951 are free in both ISSprOM 2019 and ISOM 2017-2.
    """
    if sset.get(CHECK_CODE) is None:
        red = insert_color(sset.colors, sset.symbols, 0, CHECK_COLOR, CHECK_RED)  # on top
        _append_symbol(
            sset,
            CHECK_CODE,
            "Check in the field (mapgen)",
            SymbolType.POINT,
            f'<point_symbol inner_radius="1000" inner_color="-1" outer_width="250" '
            f'outer_color="{red}" elements="0"/>',
        )
        _append_symbol(
            sset,
            DISAGREE_CODE,
            "Sources disagree, check in the field (mapgen)",
            SymbolType.AREA,
            '<area_symbol inner_color="-1" min_area="0" patterns="1"><pattern type="1" '
            'angle="0.785398" rotatable="false" line_spacing="700" line_offset="0" '
            f'offset_along_line="0" color="{red}" line_width="180"/></area_symbol>',
        )
    black = sset.black_color_index()
    _append_symbol(
        sset,
        FRAME_CODE,
        "Map frame (mapgen)",
        SymbolType.LINE,
        f'<line_symbol color="{black}" line_width="250" minimum_length="0" join_style="0" '
        'cap_style="0" start_offset="0" end_offset="0" segment_length="4000" end_length="0" '
        'show_at_least_one_symbol="true" minimum_mid_symbol_count="0" '
        'minimum_mid_symbol_count_when_closed="0" dash_length="4000" break_length="1000" '
        'dashes_in_group="1" in_group_break_length="500" mid_symbols_per_spot="1" '
        'mid_symbol_distance="0"/>',
    )
    for code, name, size in (
        (TITLE_TEXT_CODE, "Title text (mapgen)", 6000),
        (CREDITS_TEXT_CODE, "Credits text (mapgen)", 2500),
    ):
        _append_symbol(
            sset,
            code,
            name,
            SymbolType.TEXT,
            f'<text_symbol icon_text="A" rotatable="true"><font family="Arial" size="{size}"/>'
            f'<text color="{black}" line_spacing="1" paragraph_spacing="0" '
            'character_spacing="0" kerning="true"/></text_symbol>',
        )


def symbols_dir_from_env() -> Path | None:
    """MAPGEN_OOM_SYMBOLS from the environment or the source checkout's .env, or
    else the symbol sets of the installed OpenOrienteering Mapper."""
    from mapgen.settings import load_dev_env
    from mapgen.tools import mapper_symbol_sets

    load_dev_env()
    value = os.environ.get("MAPGEN_OOM_SYMBOLS")
    return Path(value) if value else mapper_symbol_sets()


def find_symbol_set(
    symbols_dir: Path | None = None, scale: int = 4000, prefix: str = "ISSprOM"
) -> Path:
    """Find e.g. ``<symbols_dir>/4000/ISSprOM 2019_4000.omap``.

    Only a set made for ``scale`` is accepted: symbol sizes differ between scales,
    so a set for another scale is never used. The error lists what was found.
    """
    root = symbols_dir if symbols_dir is not None else symbols_dir_from_env()
    if root is None:
        raise FileNotFoundError(
            "no symbol sets: install OpenOrienteering Mapper 0.9.6, or set MAPGEN_OOM_SYMBOLS"
        )
    pattern = f"{prefix}*_{scale}.omap"
    candidates = sorted((root / str(scale)).glob(pattern)) or sorted(root.rglob(pattern))
    if not candidates:
        found = sorted(p.relative_to(root).as_posix() for p in root.rglob(f"{prefix}*.omap"))
        listing = ", ".join(found) if found else "none"
        raise FileNotFoundError(
            f"no {prefix} symbol set for 1:{scale} under {root} "
            f"(expected {scale}/{prefix}..._{scale}.omap; {prefix} sets found: {listing})"
        )
    return candidates[-1]  # the newest revision sorts last


def symbol_set_for(area: Area, symbols_dir: Path | None = None) -> Path:
    """The OOM symbol set for the area's map type and scale.

    Sprint maps use ISSprOM 2019 (1:4000 set, enlarged for 1:3000); forest maps use
    ISOM 2017-2 at 1:15000, or its 150 % enlarged 1:10000 set. MTBO maps use the
    same ISOM files, adapted by mtbo_symbols.adapt_to_ismtbom.
    """
    std = area.standard
    return find_symbol_set(symbols_dir, std.symbol_scale(area.scale), std.symbol_prefix)

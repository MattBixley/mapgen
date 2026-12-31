"""Bring OOM's bundled "ISSprOM 2019" symbol set in line with ISSprOM 2019-2.

Two things are done to the parsed XML, before mapgen's own symbols are added:

- ``enlarge``: a 1:3000 map is the 1:4000 map enlarged, so "all lines, symbols
  and screens" grow with it (ISSprOM 3.1). OOM ships no 1:3000 set; every size
  in the 1:4000 one is multiplied instead, as Mapper's own "Scale all symbols" does.
- ``insert_color``: 411 Uncrossable vegetation is dark green (CMYK 100/0/80/30 in
  the IOF printing and colour definitions, February 2022), which the set lacks.
  Colours are drawn in list order and referenced by position, so adding one in
  the middle renumbers the rest everywhere.
"""

from __future__ import annotations

from lxml import etree

NS = "http://openorienteering.org/apps/mapper/xml/v2"

# Lengths, in 1/1000 mm on paper.
_LENGTHS = frozenset(
    {
        *("inner_radius", "outer_width", "line_width", "width", "shift", "minimum_length"),
        *("start_offset", "end_offset", "segment_length", "end_length", "dash_length"),
        *("break_length", "in_group_break_length", "mid_symbol_distance", "pointed_cap_length"),
        *("line_spacing", "line_offset", "offset_along_line", "point_distance", "size"),
        *("line_half_width", "shadow_x_offset", "shadow_y_offset", "x", "y"),
    }
)
_AREAS = frozenset({"min_area"})
_COLOR_REFS = ("color", "inner_color", "outer_color")

DARK_GREEN_LINE = "Dark green for uncrossable vegetation, lines (mapgen)"
DARK_GREEN_AREA = "Dark green for uncrossable vegetation, areas (mapgen)"


def _tag(name: str) -> str:
    return f"{{{NS}}}{name}"


def enlarge(symbols: etree._Element, factor: float) -> None:
    """Multiply every size in a <symbols> element by ``factor``, in place."""
    for elem in symbols.iter():
        if elem.tag == _tag("coords"):
            out = []
            for coord in (elem.text or "").split(";"):
                if coord.strip():
                    x, y, *flags = coord.split()
                    out.append(" ".join([*(str(round(int(v) * factor)) for v in (x, y)), *flags]))
            elem.text = "".join(f"{c};" for c in out)
            continue
        if elem.tag == _tag("text"):
            continue  # its line_spacing is a ratio, not a length
        for key, value in elem.attrib.items():
            if key in _LENGTHS:
                elem.set(key, str(round(float(value) * factor)))
            elif key in _AREAS:
                elem.set(key, str(round(float(value) * factor**2)))


DARK_GREEN = (
    'c="1" m="0" y="0.8" k="0.3" opacity="1"><cmyk method="custom"/>'
    '<rgb method="cmyk" r="0" g="0.7" b="0.14"/>'
)
CHECK_RED = (
    'c="0" m="1" y="1" k="0" opacity="1"><cmyk method="custom"/>'
    '<rgb method="cmyk" r="1" g="0" b="0"/>'
)


def insert_color(
    colors: etree._Element,
    symbols: etree._Element,
    before: int,
    name: str,
    body: str = DARK_GREEN,
) -> int:
    """Insert a colour at position ``before``; renumber every colour reference."""

    def moved(value: str) -> str:
        return str(int(value) + 1) if int(value) >= before else value

    for color in colors.findall(_tag("color")):
        color.set("priority", moved(color.get("priority", "0")))
        for part in color.iter(_tag("component")):
            part.set("spotcolor", moved(part.get("spotcolor", "0")))
    for elem in symbols.iter():
        for key in _COLOR_REFS:
            value = elem.get(key)
            if value is not None:
                elem.set(key, moved(value))
    dark = etree.fromstring(f'<color xmlns="{NS}" priority="{before}" name="{name}" {body}</color>')
    dark.tail = "\n"
    colors.insert(before, dark)
    colors.set("count", str(len(colors.findall(_tag("color")))))
    return before


def color_position(colors: etree._Element, name: str) -> int | None:
    """Position of the colour called ``name``, or None."""
    for color in colors.findall(_tag("color")):
        if color.get("name", "").strip() == name:
            return int(color.get("priority", "0"))
    return None


def add_dark_greens(colors: etree._Element, symbols: etree._Element) -> tuple[int, int] | None:
    """Add dark green for lines and for areas; (line, area) positions.

    The line colour sits just under the solid green of point and line symbols,
    the area colour just above the solid green of areas. None when the set does
    not have both of those colours (it is not OOM's ISSprOM 2019).
    """
    line = color_position(colors, "Green 100%")
    area = color_position(colors, "Green 100% for area features")
    if line is None or area is None or line >= area:
        return None
    insert_color(colors, symbols, area, DARK_GREEN_AREA)
    insert_color(colors, symbols, line + 1, DARK_GREEN_LINE)
    return line + 1, area + 1

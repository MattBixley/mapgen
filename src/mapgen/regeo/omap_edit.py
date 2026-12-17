"""Move the drawing of an OpenOrienteering Mapper .omap/.xmap file without redrawing it.

Coordinates, symbol rotations and <georeferencing> change; everything else is kept.
Background templates with their own georeferencing follow by themselves; others keep
their place on the paper.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from lxml import etree

from mapgen.calibrate.omap_reader import OBJ_PATH, OBJ_POINT, _symbols, parse_coords
from mapgen.omap.georef import Georef
from mapgen.omap.symbols import NSMAP
from mapgen.regeo.layout import Counts, is_layout, turn_at
from mapgen.regeo.warp import XY

FLIP = np.array([1.0, -1.0])  # Mapper's y points down


def _main_code(code: str) -> int:
    main = code.split(".")[0]
    return int(main) if main.isdigit() else 0


def _write_coords(obj: etree._Element, xy: XY, flags: list[int]) -> None:
    coords = obj.find("o:coords", NSMAP)
    assert coords is not None
    for child in list(coords):
        coords.remove(child)
    ints = np.rint(xy).astype(np.int64).tolist()
    coords.text = "".join(
        f"{x} {y} {f};" if f else f"{x} {y};" for (x, y), f in zip(ints, flags, strict=True)
    )
    coords.set("count", str(len(ints)))


def edit_omap(data: bytes, move: Callable[[XY], XY], georef: Georef) -> tuple[bytes, Counts]:
    """``move`` takes old map coordinates (1/1000 mm, y UP) to new ones (y up)."""
    root = etree.fromstring(data, etree.XMLParser(huge_tree=True, resolve_entities=False))
    symbols = _symbols(root)
    counts = Counts()
    for obj in root.iterfind(".//o:parts/o:part/o:objects/o:object", NSMAP):
        kind = int(obj.get("type", "-1"))
        code = symbols.get(obj.get("symbol", ""), ("", 0))[0]
        pts, flags = parse_coords(obj)
        if kind not in (OBJ_POINT, OBJ_PATH) or is_layout(_main_code(code)) or not len(pts):
            counts.layout += 1
            continue
        up = pts * FLIP
        _write_coords(obj, move(up) * FLIP, flags)
        rotation = float(obj.get("rotation", "0"))
        if kind == OBJ_POINT and rotation:
            obj.set("rotation", f"{rotation + turn_at(move, up[0]):.6f}")
        counts.moved += 1
    old = root.find("o:georeferencing", NSMAP)
    if old is None:
        raise ValueError("no <georeferencing> element")
    new = georef.to_xml()
    new.tail = old.tail
    root.replace(old, new)
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True), counts

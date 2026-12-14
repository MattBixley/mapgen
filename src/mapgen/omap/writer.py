"""Write MapFeatures to an OpenOrienteering Mapper .omap file.

Layout follows what OOM 0.9.6 itself writes (xml_file_format.cpp)::

    <map xmlns=... version=9>
      <notes/> <georeferencing/> <colors/>
      <barrier version="6" required="0.6.0">
        <symbols/> <parts><part><objects/></part></parts> <templates/> <view/>
      </barrier>
    </map>

Objects: point type=0, path type=1, text type=4; ``symbol`` is the symbol's index. Coordinates
use the compact "x y[ flags];" encoding. Flags: 2 = close point, 16 = end of a sub-path (later
sub-paths of an area are holes), so every polygon ring ends with flag 18.

Rotations: MapFeature.rotation_deg is counter-clockwise against the NZTM grid; the writer adds
the grivation so the symbol keeps its ground orientation on the magnetic-north-up map. OOM stores
rotations in radians, counter-clockwise, and only for rotatable symbols.

Text: a feature on a text symbol takes its text from the ``mapgen:text`` tag and alignment from
``mapgen:h_align`` (left|center|right) and ``mapgen:v_align`` (baseline|top|center|bottom).
"""

from __future__ import annotations

import copy
import logging
import os
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import numpy.typing as npt
from lxml import etree
from shapely.geometry import LinearRing, LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry, BaseMultipartGeometry

from mapgen.cache import atomic_write_text
from mapgen.features.model import MapFeature
from mapgen.omap.georef import EPSG_CODE, MAX_COORD, Georef
from mapgen.omap.symbols import OOM_NS, SymbolInfo, SymbolSet, SymbolType

log = logging.getLogger(__name__)

TEXT_TAG = "mapgen:text"
HALIGN_TAG = "mapgen:h_align"
VALIGN_TAG = "mapgen:v_align"
CHECK_TAG = "mapgen:check"
_INTERNAL_TAGS = {TEXT_TAG, HALIGN_TAG, VALIGN_TAG}
HALIGN = {"left": 0, "center": 1, "right": 2}
VALIGN = {"baseline": 0, "top": 1, "center": 2, "bottom": 3}

CLOSE_POINT = 2
HOLE_POINT = 16  # marks the end of a sub-path
RING_END = CLOSE_POINT | HOLE_POINT

OBJ_POINT, OBJ_PATH, OBJ_TEXT = 0, 1, 4


def q(tag: str) -> str:
    return f"{{{OOM_NS}}}{tag}"


@dataclass(frozen=True)
class Template:
    """A georeferenced raster shown behind the map. Listed bottom-most first."""

    path: Path
    visible: bool = True
    opacity: float = 1.0
    name: str | None = None


@dataclass
class WriteReport:
    path: Path
    written: Counter[str] = field(default_factory=Counter)  # symbol code -> objects written
    skipped: Counter[str] = field(default_factory=Counter)  # "code: reason" -> features skipped

    @property
    def objects(self) -> int:
        return sum(self.written.values())

    @property
    def skipped_total(self) -> int:
        return sum(self.skipped.values())

    def summary(self) -> str:
        lines = [f"{self.path}: {self.objects} objects"]
        lines += [f"  {code}: {n}" for code, n in sorted(self.written.items())]
        if self.skipped:
            lines.append(f"skipped {self.skipped_total}:")
            lines += [f"  {why}: {n}" for why, n in sorted(self.skipped.items())]
        return "\n".join(lines)


# --- geometry -> coords -----------------------------------------------------------------------


def _parts(geom: BaseGeometry) -> Iterator[BaseGeometry]:
    if geom.is_empty:
        return
    if isinstance(geom, BaseMultipartGeometry):
        for part in geom.geoms:
            yield from _parts(part)
    else:
        yield geom


def _coords_text(xy: npt.NDArray[np.int64], flags: list[int]) -> str:
    out = []
    for (x, y), f in zip(xy.tolist(), flags, strict=True):
        out.append(f"{x} {y} {f};" if f else f"{x} {y};")
    return "".join(out)


def _ring_flags(n: int) -> list[int]:
    return [0] * (n - 1) + [RING_END]


def _path_coords(geom: BaseGeometry, georef: Georef) -> tuple[npt.NDArray[np.int64], list[int]]:
    """Coordinates and flags for a LineString or Polygon (outer ring then holes)."""
    if isinstance(geom, Polygon):
        rings = [geom.exterior, *geom.interiors]
        arrays, flags = [], []
        for ring in rings:
            pts = np.asarray(ring.coords)[:, :2]
            if len(pts) < 4:
                continue
            arrays.append(georef.to_map_array(pts))
            flags += _ring_flags(len(pts))
        if not arrays:
            return np.empty((0, 2), dtype=np.int64), []
        return np.vstack(arrays), flags
    assert isinstance(geom, LineString | LinearRing)
    pts = np.asarray(geom.coords)[:, :2]
    xy = georef.to_map_array(pts)
    closed = len(pts) > 2 and bool(np.all(pts[0] == pts[-1]))
    flags = _ring_flags(len(pts)) if closed else [0] * len(pts)
    return xy, flags


# --- objects ----------------------------------------------------------------------------------


def _accepts(info: SymbolInfo, geom: BaseGeometry) -> bool:
    if info.type in (SymbolType.POINT, SymbolType.TEXT):
        return isinstance(geom, Point)
    if info.type == SymbolType.AREA:
        return isinstance(geom, Polygon)
    return isinstance(geom, LineString | LinearRing | Polygon)  # line, combined


def _tags_element(feature: MapFeature) -> etree._Element | None:
    tags = {k: v for k, v in feature.tags.items() if k not in _INTERNAL_TAGS}
    if feature.flags:
        tags[CHECK_TAG] = "; ".join(feature.flags)
    if not tags:
        return None
    elem = etree.Element(q("tags"))
    for key, value in tags.items():
        t = etree.SubElement(elem, q("t"), k=str(key))
        t.text = str(value)
    return elem


def _object(
    feature: MapFeature, geom: BaseGeometry, info: SymbolInfo, georef: Georef
) -> etree._Element | None:
    obj = etree.Element(q("object"))
    if info.type == SymbolType.TEXT:
        obj_type = OBJ_TEXT
    elif info.type == SymbolType.POINT:
        obj_type = OBJ_POINT
    else:
        obj_type = OBJ_PATH
    obj.set("type", str(obj_type))
    obj.set("symbol", str(info.index))
    rotation = f"{georef.paper_rotation_rad(feature.rotation_deg):.6f}"
    if obj_type == OBJ_TEXT:
        obj.set("rotation", rotation)
        obj.set("h_align", str(HALIGN.get(feature.tags.get(HALIGN_TAG, "left"), 0)))
        obj.set("v_align", str(VALIGN.get(feature.tags.get(VALIGN_TAG, "top"), 1)))
    elif obj_type == OBJ_POINT and info.rotatable:
        obj.set("rotation", rotation)
    tags = _tags_element(feature)
    if tags is not None:
        obj.append(tags)

    if obj_type == OBJ_PATH:
        xy, flags = _path_coords(geom, georef)
    else:
        assert isinstance(geom, Point)
        xy, flags = georef.to_map_array([[geom.x, geom.y]]), [0]
    if len(xy) == 0 or len(xy) < (2 if obj_type == OBJ_PATH else 1):
        return None
    if int(np.abs(xy).max()) > MAX_COORD:
        raise _OutOfBounds
    coords = etree.SubElement(obj, q("coords"), count=str(len(xy)))
    coords.text = _coords_text(xy, flags)
    if obj_type == OBJ_PATH:
        pattern = etree.SubElement(obj, q("pattern"), rotation="0")
        etree.SubElement(pattern, q("coord"), x="0", y="0")
    elif obj_type == OBJ_TEXT:
        text = etree.SubElement(obj, q("text"))
        text.text = feature.tags.get(TEXT_TAG, "")
    return obj


class _OutOfBounds(Exception):
    pass


def _objects(
    features: list[MapFeature], symbol_set: SymbolSet, georef: Georef, report: WriteReport
) -> list[etree._Element]:
    out = []
    for feature in features:
        info = symbol_set.get(feature.symbol)
        code = feature.symbol.strip()
        if info is None:
            report.skipped[f"{code}: unknown symbol"] += 1
            continue
        for geom in _parts(feature.geometry):
            if not _accepts(info, geom):
                report.skipped[f"{code}: {geom.geom_type} on {info.type.name.lower()}"] += 1
                continue
            if info.type == SymbolType.TEXT and not feature.tags.get(TEXT_TAG):
                report.skipped[f"{code}: text symbol without {TEXT_TAG}"] += 1
                continue
            try:
                obj = _object(feature, geom, info, georef)
            except _OutOfBounds:
                report.skipped[f"{code}: outside OOM coordinate bounds"] += 1
                continue
            if obj is None:
                report.skipped[f"{code}: degenerate geometry"] += 1
                continue
            out.append(obj)
            report.written[code] += 1
    for why, n in sorted(report.skipped.items()):
        log.warning("omap: skipped %d feature part(s): %s", n, why)
    return out


# --- document ---------------------------------------------------------------------------------


def _templates(templates: list[Template], omap_dir: Path) -> etree._Element:
    elem = etree.Element(q("templates"), count=str(len(templates)))
    elem.set("first_front_template", str(len(templates)))  # all behind the map
    for t in templates:
        rel = Path(os.path.relpath(Path(t.path).resolve(), omap_dir.resolve())).as_posix()
        te = etree.SubElement(
            elem,
            q("template"),
            type="TemplateImage",
            open="true",
            name=t.name or Path(t.path).name,
            path=rel,
            relpath=rel,
            georef="true",
        )
        crs = etree.SubElement(te, q("crs_spec"), language="PROJ.4")
        crs.text = f"+init=epsg:{EPSG_CODE}"
    etree.SubElement(
        elem,
        q("defaults"),
        use_meters_per_pixel="true",
        meters_per_pixel="0",
        dpi="0",
        scale="0",
    )
    return elem


_DEFAULT_GRID = (
    f'<grid xmlns="{OOM_NS}" color="#646464" display="0" alignment="0" additional_rotation="0" '
    'unit="1" h_spacing="500" v_spacing="500" h_offset="0" v_offset="0" '
    'snapping_enabled="true"/>'
)


def _view(templates: list[Template], symbol_set: SymbolSet) -> etree._Element:
    view = etree.Element(q("view"))
    grid = (
        copy.deepcopy(symbol_set.grid)
        if symbol_set.grid is not None
        else etree.fromstring(_DEFAULT_GRID)
    )
    grid.tail = None
    view.append(grid)
    # The georeferencing ref point is the area centre and sits at map (0, 0).
    mv = etree.SubElement(view, q("map_view"), zoom="0.5", position_x="0", position_y="0")
    etree.SubElement(mv, q("map"), opacity="1", visible="true")
    refs = etree.SubElement(mv, q("templates"), count=str(len(templates)))
    for i, t in enumerate(templates):
        etree.SubElement(
            refs,
            q("ref"),
            template=str(i),
            visible="true" if t.visible else "false",
            opacity=f"{t.opacity:g}",
        )
    return view


def _newlines(elem: etree._Element) -> None:
    """Newline after each child, as OOM writes (only where lxml left no tail)."""
    for child in elem:
        if not child.tail:
            child.tail = "\n"
    if len(elem) and not elem.text:
        elem.text = "\n"


def build_document(
    features: list[MapFeature],
    symbol_set: SymbolSet,
    georef: Georef,
    templates: list[Template],
    omap_dir: Path,
    surround: list[MapFeature] | None = None,
    notes: str = "",
    report: WriteReport | None = None,
) -> etree._ElementTree:
    report = report if report is not None else WriteReport(path=omap_dir)
    root = etree.fromstring(f'<map xmlns="{OOM_NS}"/>')
    root.set("version", symbol_set.version)
    notes_el = etree.SubElement(root, q("notes"))
    notes_el.text = notes
    root.append(georef.to_xml())
    root.append(copy.deepcopy(symbol_set.colors))
    barrier = etree.SubElement(root, q("barrier"), version="6", required="0.6.0")
    barrier.append(copy.deepcopy(symbol_set.symbols))

    objs = _objects([*features, *(surround or [])], symbol_set, georef, report)
    parts = etree.SubElement(barrier, q("parts"), count="1", current="0")
    part = etree.SubElement(parts, q("part"), name="default layer")
    objects = etree.SubElement(part, q("objects"), count=str(len(objs)))
    for obj in objs:
        objects.append(obj)

    barrier.append(_templates(templates, omap_dir))
    barrier.append(_view(templates, symbol_set))
    for elem in (root, root[1], barrier, parts, part, objects, barrier[-2], barrier[-1]):
        _newlines(elem)
    return etree.ElementTree(root)


def write_omap(
    path: Path,
    features: list[MapFeature],
    symbol_set: SymbolSet,
    georef: Georef,
    templates: list[Template] | None = None,
    surround: list[MapFeature] | None = None,
    notes: str = "",
) -> WriteReport:
    """Write ``features`` (+ ``surround``) to ``path``. Unknown or mismatched symbols are skipped
    and counted in the returned report, never raised."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    report = WriteReport(path=path)
    tree = build_document(
        features, symbol_set, georef, templates or [], path.parent, surround, notes, report
    )
    body = etree.tostring(tree.getroot(), encoding="unicode")
    atomic_write_text(path, f'<?xml version="1.0" encoding="UTF-8"?>\n{body}\n')
    return report

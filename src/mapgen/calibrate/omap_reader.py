"""Read OpenOrienteering Mapper .omap / .xmap (XML) maps into NZTM objects.

Map coordinates are 1/1000 mm on paper, y down. Each coordinate carries flags: 1 = the next
two points are bezier control points, 16 = last point of a sub-path (later sub-paths of an
area are holes). Ground coordinates come from the <georeferencing> element through
:class:`mapgen.omap.georef.Georef`, then pyproj if the map's CRS is not NZTM.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import numpy.typing as npt
from lxml import etree

from mapgen.calibrate.model import Kind, MapData, MapObject, bezier, make_geometry, reprojector
from mapgen.omap.georef import Georef
from mapgen.omap.symbols import NSMAP, SymbolType

FLAG_CURVE = 1
FLAG_HOLE = 16  # end of a sub-path
OBJ_POINT, OBJ_PATH = 0, 1  # 4 = text, ignored


def _float(elem: etree._Element, name: str, default: float) -> float:
    value = elem.get(name)
    return float(value) if value not in (None, "") else default


def read_georef(
    root: etree._Element, crs: str | None = None
) -> tuple[Georef, tuple[float, float], str]:
    """(georef, map reference point in map units, CRS) from a <map> root. ``crs`` is used
    for a map without a known CRS (a "Local" map), which is otherwise refused."""
    g = root.find("o:georeferencing", NSMAP)
    if g is None:
        raise ValueError("no <georeferencing> element")
    proj = g.find("o:projected_crs", NSMAP)
    ref = proj.find("o:ref_point", NSMAP) if proj is not None else None
    if crs is None:
        if proj is None or ref is None:
            raise ValueError("georeferencing has no projected reference point")
        crs = _crs(proj)
    scale_factor = _float(g, "combined_scale_factor", _float(g, "grid_scale_factor", 1.0))
    grivation = _float(g, "grivation", 0.0)
    georef = Georef(
        scale=int(_float(g, "scale", 0)),
        ref_e=0.0 if ref is None else _float(ref, "x", 0.0),
        ref_n=0.0 if ref is None else _float(ref, "y", 0.0),
        ref_lat=0.0,
        ref_lon=0.0,
        declination_deg=grivation,  # with zero convergence, grivation_deg == the stored value
        convergence_deg=0.0,
        grid_scale_factor=scale_factor,
    )
    map_ref = g.find("o:ref_point", NSMAP)
    offset = (0.0, 0.0) if map_ref is None else (_float(map_ref, "x", 0), _float(map_ref, "y", 0))
    return georef, offset, crs


def _crs(proj: etree._Element) -> str:
    param = (proj.findtext("o:parameter", namespaces=NSMAP) or "").strip()
    spec = (proj.findtext("o:spec", namespaces=NSMAP) or "").strip()
    if proj.get("id") == "EPSG" and param:
        return f"EPSG:{param}"
    if spec.startswith("+init=epsg:"):
        return "EPSG:" + spec.removeprefix("+init=epsg:")
    if spec.startswith(("+proj", "PROJCS[", "PROJCRS[")):  # PROJ string or WKT
        return spec
    raise ValueError(f"unsupported georeferencing CRS {proj.get('id')!r} ({spec or param})")


def parse_coords(obj: etree._Element) -> tuple[npt.NDArray[np.float64], list[int]]:
    """(N, 2) map coords and per-point flags; both the compact and the <coord> forms."""
    coords = obj.find("o:coords", NSMAP)
    if coords is None:
        return np.empty((0, 2)), []
    pts: list[tuple[float, float]] = []
    flags: list[int] = []
    items = coords.findall("o:coord", NSMAP)
    if items:
        for c in items:
            pts.append((_float(c, "x", 0), _float(c, "y", 0)))
            flags.append(int(c.get("flags", "0")))
    else:
        for item in (coords.text or "").split(";"):
            nums = item.split()
            if len(nums) >= 2:
                pts.append((float(nums[0]), float(nums[1])))
                flags.append(int(nums[2]) if len(nums) > 2 else 0)
    return np.array(pts, dtype=float).reshape(-1, 2), flags


def split_paths(pts: npt.NDArray[np.float64], flags: list[int]) -> list[npt.NDArray[np.float64]]:
    """Sub-paths with curves flattened."""
    parts: list[npt.NDArray[np.float64]] = []
    i, n = 0, len(pts)
    while i < n:
        cur = [pts[i : i + 1]]
        while not flags[i] & FLAG_HOLE and i < n - 1:
            if flags[i] & FLAG_CURVE and i + 3 < n:
                cur.append(bezier(pts[i], pts[i + 1], pts[i + 2], pts[i + 3]))
                i += 3
            else:
                i += 1
                cur.append(pts[i : i + 1])
        parts.append(np.vstack(cur))
        i += 1
    return parts


def _symbols(root: etree._Element) -> dict[str, tuple[str, int]]:
    """Symbol id -> (code, OOM symbol type)."""
    symbols = root.find("o:barrier/o:symbols", NSMAP)
    if symbols is None:
        symbols = root.find("o:symbols", NSMAP)
    if symbols is None:
        raise ValueError("no <symbols> element")
    out = {}
    for index, elem in enumerate(symbols.findall("o:symbol", NSMAP)):
        key = elem.get("id") or str(index)
        out[key] = (elem.get("code", "").strip(), int(elem.get("type", "0")))
    return out


def read_omap(path: Path, crs: str | None = None) -> MapData:
    """Read an uncompressed OOM map (.omap or .xmap). ``crs`` overrides the map's own CRS."""
    path = Path(path)
    with path.open("rb") as fh:
        head = fh.read(64).lstrip()
    if not head.startswith(b"<"):
        raise ValueError(f"{path}: not an XML map; save it from OOM as .xmap or XML .omap")
    root = etree.parse(str(path)).getroot()
    georef, (ox, oy), src_crs = read_georef(root, crs)
    to_nztm = reprojector(src_crs)
    symbols = _symbols(root)
    data = MapData(path=str(path), fmt=path.suffix.lstrip(".").lower(), scale=georef.scale)
    for obj in root.iterfind("o:barrier/o:parts/o:part/o:objects/o:object", NSMAP):
        otype = int(obj.get("type", "-1"))
        code, stype = symbols.get(obj.get("symbol", ""), ("", 0))
        pts, flags = parse_coords(obj)
        if otype not in (OBJ_POINT, OBJ_PATH) or not code or not len(pts):
            data.skipped += 1
            continue
        if otype == OBJ_POINT:
            kind, parts = Kind.POINT, [pts[:1]]
        else:
            parts = split_paths(pts, flags)
            closed = all(len(p) >= 3 and np.allclose(p[0], p[-1]) for p in parts)
            area_like = stype in (SymbolType.AREA, SymbolType.COMBINED)
            kind = Kind.AREA if area_like and closed else Kind.LINE
        ground = [to_nztm(georef.to_ground_array(p - (ox, oy))) for p in parts]
        geom = make_geometry(kind, ground)
        if geom is None:
            data.skipped += 1
            continue
        data.objects.append(MapObject(code=code, kind=kind, geometry=geom))
    return data

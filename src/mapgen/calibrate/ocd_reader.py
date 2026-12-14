"""Read OCAD .ocd maps (file versions 10 to 2018+) into NZTM objects.

Layout (little-endian), after OCAD's file-format notes and panmap's reader:

- File header: 0x0CAD mark at 0, version (u16) at 4, first object index block at 12,
  first string index block at 32.
- Object index block: next-block pointer (i32), then 256 entries of 40 bytes:
  bounding rect (16), pos (i32 @16), len, sym (i32 @24), object type (u8 @28),
  encrypted mode (@29), status (@30; 1 = normal), view type (@31; 1 = course setting).
- Object: a header of 56 bytes for version 12 and later (nItem u32 @44), 40 bytes for
  versions 10-11 (nItem @8); symbol (i32 @0), object type (u8 @4). Then nItem (x, y)
  pairs of i32: value in 1/100 mm in the high 24 bits (y up), flags in the low 8.
  x flags: 1 / 2 = first / second bezier control point. y flags: 2 = first point of a hole.
- String index block: next pointer, then 256 entries (pos, len, type, object), all i32.
  Type 1039 is the scale parameter string: ``\\tm<scale>\\tx<easting>\\ty<northing>\\ta<angle>
  \\ti<grid id>``. Ground = offset + rotate(-angle) * paper * scale.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt

from mapgen.calibrate.model import (
    Kind,
    MapData,
    MapObject,
    bezier,
    code_from_ocad,
    make_geometry,
    reprojector,
)

OCAD_MARK = 0x0CAD
INDEX_ENTRIES = 256
INDEX_ENTRY_SIZE = 40
STRING_ENTRY_SIZE = 16
SCALE_PARAMETER = 1039
X_CTRL1, X_CTRL2 = 1, 2
Y_HOLE = 2
OBJ_KIND = {1: Kind.POINT, 2: Kind.LINE, 3: Kind.AREA}  # 4-6 text, 7 rectangle: skipped

# OCAD grid ids for the CRSs NZ maps use (OCAD's CRS table, as in panmap's crs-grids.csv).
GRID_CRS = {19000: "EPSG:2193", 24000: "EPSG:4272"}


@dataclass(frozen=True)
class OcdGeoref:
    scale: float
    easting: float  # real-world offset of paper (0, 0)
    northing: float
    angle_deg: float  # grivation, counter-clockwise
    grid_id: int

    def to_ground(self, xy: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
        """(N, 2) paper coords in 1/100 mm (y up) -> (N, 2) ground metres in the map's CRS."""
        t = -math.radians(self.angle_deg)
        x = xy[:, 0] * math.cos(t) - xy[:, 1] * math.sin(t)
        y = xy[:, 0] * math.sin(t) + xy[:, 1] * math.cos(t)
        k = self.scale / 100_000.0
        return np.column_stack([x * k + self.easting, y * k + self.northing])

    def crs(self) -> str:
        if self.grid_id in GRID_CRS:
            return GRID_CRS[self.grid_id]
        zone = abs(self.grid_id) - 2000
        if 1 <= zone <= 60:  # UTM: 20zz north, -20zz south
            return f"EPSG:{32600 + zone if self.grid_id > 0 else 32700 + zone}"
        raise ValueError(f"unknown OCAD grid id {self.grid_id}; pass crs= explicitly")


def _i32(buf: bytes, pos: int) -> int:
    return int(struct.unpack_from("<i", buf, pos)[0])


def _blocks(buf: bytes, first: int, entry_size: int) -> list[int]:
    """Start offsets of the entries of a chained index (object or string)."""
    out: list[int] = []
    seen: set[int] = set()
    block = first
    while 0 < block <= len(buf) - (4 + INDEX_ENTRIES * entry_size) and block not in seen:
        seen.add(block)
        out.extend(block + 4 + i * entry_size for i in range(INDEX_ENTRIES))
        block = _i32(buf, block)
    return out


def parameter_strings(buf: bytes, rec_type: int) -> list[dict[str, str]]:
    """Parameter strings of one record type, as {code: value} ("_first" = leading value)."""
    out = []
    for entry in _blocks(buf, _i32(buf, 32), STRING_ENTRY_SIZE):
        pos, length, rtype = struct.unpack_from("<iii", buf, entry)
        if rtype != rec_type or pos <= 0 or length <= 0 or pos + length > len(buf):
            continue
        raw = buf[pos : pos + length].split(b"\0", 1)[0]
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
        first, *fields = text.split("\t")
        values = {"_first": first}
        for f in fields:
            if f:
                values.setdefault(f[0], f[1:])
        out.append(values)
    return out


def read_georef(buf: bytes) -> OcdGeoref:
    params = parameter_strings(buf, SCALE_PARAMETER)
    if not params:
        raise ValueError("no scale parameter string (type 1039)")
    p = params[0]

    def num(code: str, default: float = 0.0) -> float:
        try:
            return float(p.get(code, default))
        except ValueError:
            return default

    return OcdGeoref(
        scale=num("m", 10000.0),
        easting=num("x"),
        northing=num("y"),
        angle_deg=num("a"),
        grid_id=int(num("i")),
    )


def split_paths(
    pts: npt.NDArray[np.float64], xf: npt.NDArray[np.int64], yf: npt.NDArray[np.int64], area: bool
) -> list[npt.NDArray[np.float64]]:
    """Sub-paths (areas: outer ring then holes) with bezier curves flattened."""
    parts: list[npt.NDArray[np.float64]] = []
    cur: list[npt.NDArray[np.float64]] = []
    i, n = 0, len(pts)
    while i < n:
        if area and cur and yf[i] & Y_HOLE:
            parts.append(np.vstack(cur))
            cur = []
        if cur and xf[i] & X_CTRL1 and i + 2 < n and xf[i + 1] & X_CTRL2:
            cur.append(bezier(cur[-1][-1], pts[i], pts[i + 1], pts[i + 2]))
            i += 3
            continue
        cur.append(pts[i : i + 1])
        i += 1
    if cur:
        parts.append(np.vstack(cur))
    return parts


def read_ocd(path: Path, crs: str | None = None) -> MapData:
    """Read an OCAD map. ``crs`` overrides the CRS implied by the OCAD grid id."""
    path = Path(path)
    buf = path.read_bytes()
    if len(buf) < 48 or struct.unpack_from("<H", buf, 0)[0] != OCAD_MARK:
        raise ValueError(f"{path}: not an OCAD file")
    version = struct.unpack_from("<H", buf, 4)[0]
    if version < 10:
        raise ValueError(f"{path}: OCAD version {version} is not supported (10 or later)")
    header, n_item_at = (56, 44) if version >= 12 else (40, 8)
    georef = read_georef(buf)
    src_crs = crs or georef.crs()
    to_nztm = reprojector(src_crs)
    data = MapData(path=str(path), fmt="ocd", scale=round(georef.scale))
    for entry in _blocks(buf, _i32(buf, 12), INDEX_ENTRY_SIZE):
        pos = _i32(buf, entry + 16)
        if pos <= 0:
            continue  # unused slot
        otp, encrypted, status, view = buf[entry + 28 : entry + 32]
        kind = OBJ_KIND.get(otp)
        if status != 1 or encrypted or view == 1 or kind is None or pos + header > len(buf):
            data.skipped += 1
            continue
        sym = _i32(buf, pos)
        n = struct.unpack_from("<I", buf, pos + n_item_at)[0]
        if n == 0 or pos + header + 8 * n > len(buf):
            data.skipped += 1
            continue
        raw = np.frombuffer(buf, dtype="<i4", count=2 * n, offset=pos + header).reshape(n, 2)
        raw = raw.astype(np.int64)
        flags = raw & 0xFF
        pts = (raw >> 8).astype(float)
        parts = split_paths(pts, flags[:, 0], flags[:, 1], kind is Kind.AREA)
        ground = [to_nztm(georef.to_ground(p)) for p in parts]
        geom = make_geometry(kind, ground)
        if geom is None:
            data.skipped += 1
            continue
        data.objects.append(MapObject(code=code_from_ocad(sym), kind=kind, geometry=geom))
    return data

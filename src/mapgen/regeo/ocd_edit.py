"""Move the drawing of an OCAD file without redrawing it.

Only coordinates, symbol angles, the georeferencing string and the background images'
positions change. Symbols, colours, curves, text and everything else in the file stay
byte for byte, so the result opens in OCAD like the original. File layout: see
mapgen.calibrate.ocd_reader.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Callable

import numpy as np

from mapgen.calibrate.ocd_reader import (
    INDEX_ENTRY_SIZE,
    OCAD_MARK,
    SCALE_PARAMETER,
    STRING_ENTRY_SIZE,
    _blocks,
)
from mapgen.regeo.layout import Counts, is_layout, turn_at
from mapgen.regeo.warp import XY

BACKGROUND = 8  # string type of a background image
POINT = 1
DRAWN = (1, 2, 3)  # point, line, area; 4-7 are text and rectangles
ANGLE_AT = 6  # i16, 1/10 degree anticlockwise
NZTM_GRID = "19000"


def _int(buf: bytes | bytearray, pos: int) -> int:
    return int(struct.unpack_from("<i", buf, pos)[0])


def _set_fields(text: str, values: dict[str, str]) -> str:
    """Replace the coded fields of a parameter string, adding missing ones at the end."""
    first, *fields = text.split("\t")
    left = dict(values)
    out = [first]
    for f in fields:
        out.append(f[0] + left.pop(f[0]) if f and f[0] in left else f)
    return "\t".join(out + [k + v for k, v in left.items()])


def _rewrite_strings(
    buf: bytearray, rec_type: int, change: Callable[[dict[str, str]], dict[str, str]]
) -> int:
    """Apply ``change`` (fields -> new fields) to every string of a type. New text goes at
    the end of the file, where its length doesn't matter."""
    n = 0
    for entry in _blocks(bytes(buf), _int(buf, 32), STRING_ENTRY_SIZE):
        pos, length, rtype = struct.unpack_from("<iii", buf, entry)
        if rtype != rec_type or pos <= 0 or length <= 0 or pos + length > len(buf):
            continue
        raw = bytes(buf[pos : pos + length]).split(b"\0", 1)[0]
        try:
            text, coding = raw.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            text, coding = raw.decode("latin-1"), "latin-1"
        fields = {f[0]: f[1:] for f in reversed(text.split("\t")[1:]) if f}
        new = _set_fields(text, change(fields)).encode(coding) + b"\0"
        struct.pack_into("<ii", buf, entry, len(buf), len(new))
        buf += new
        n += 1
    return n


def _num(fields: dict[str, str], code: str) -> float:
    try:
        return float(fields.get(code) or 0)
    except ValueError:
        return 0.0


def _move_object(
    buf: bytearray, entry: int, header: int, n_at: int, move: Callable[[XY], XY]
) -> bool:
    pos = _int(buf, entry + 16)
    n = struct.unpack_from("<I", buf, pos + n_at)[0]
    if n == 0 or pos + header + 8 * n > len(buf):
        return False
    stored = np.frombuffer(bytes(buf[pos + header : pos + header + 8 * n]), dtype="<i4")
    raw = stored.reshape(n, 2).astype(np.int64)
    old = (raw >> 8).astype(float)
    new = move(old)
    moved = np.rint(new).astype(np.int64)
    if int(np.abs(moved).max()) >= 1 << 23:
        raise ValueError("the corrected drawing is outside OCAD's 83 m of paper")
    packed = (moved << 8) | (raw & 0xFF)
    buf[pos + header : pos + header + 8 * n] = packed.astype("<i4").tobytes()
    # The index keeps each object's extent, line width included: move its sides along.
    sides = np.array(struct.unpack_from("<4i", buf, entry), dtype=np.int64)
    by = np.concatenate([moved.min(axis=0) - old.min(axis=0), moved.max(axis=0) - old.max(axis=0)])
    struct.pack_into("<4i", buf, entry, *(int(v) for v in sides + by.astype(np.int64) * 256))
    angle = struct.unpack_from("<h", buf, pos + ANGLE_AT)[0]
    if buf[entry + 28] == POINT and angle:  # 0 = upright on the paper: stays upright
        turned = round(angle + 10 * math.degrees(turn_at(move, old[0]))) % 3600
        struct.pack_into("<h", buf, pos + ANGLE_AT, turned)
    return True


def _move_backgrounds(buf: bytearray, matrix: XY, offset: XY) -> int:
    size = math.sqrt(abs(float(np.linalg.det(matrix))))
    turn = math.degrees(math.atan2(matrix[1, 0] - matrix[0, 1], matrix[0, 0] + matrix[1, 1]))

    def background(f: dict[str, str]) -> dict[str, str]:
        x, y = matrix @ np.array([_num(f, "x"), _num(f, "y")]) + offset / 100  # in mm
        new = {"x": f"{x:.6f}", "y": f"{y:.6f}"}
        new |= {k: f"{_num(f, k) + turn:.8f}" for k in "ab"}
        return new | {k: f"{_num(f, k) * size:.10f}" for k in "uv"}

    return _rewrite_strings(buf, BACKGROUND, background)


def edit_ocd(
    data: bytes,
    move: Callable[[XY], XY],
    paper: tuple[XY, XY] | None,
    easting: float,
    northing: float,
    angle_deg: float,
) -> tuple[bytes, Counts]:
    """``move`` takes old paper coordinates (1/100 mm, y up) to new ones; ``paper`` is its
    (matrix, offset) without local shifts, for the background images (None: they stay)."""
    version = struct.unpack_from("<H", data, 4)[0] if len(data) >= 48 else 0
    if not version or struct.unpack_from("<H", data, 0)[0] != OCAD_MARK or version < 10:
        raise ValueError("not an OCAD 10 or later file")
    header, n_at = (56, 44) if version >= 12 else (40, 8)
    buf = bytearray(data)
    counts = Counts()
    for entry in _blocks(data, _int(buf, 12), INDEX_ENTRY_SIZE):
        pos = _int(buf, entry + 16)
        otp, encrypted, status, _ = buf[entry + 28 : entry + 32]
        if pos <= 0 or pos + header > len(data) or status == 0:
            continue
        if encrypted:
            raise ValueError("the file has protected objects: unprotect it in OCAD first")
        if otp not in DRAWN or is_layout(_int(buf, pos) // 1000):
            counts.layout += 1
        elif _move_object(buf, entry, header, n_at, move):
            counts.moved += 1
    if paper is not None:
        counts.backgrounds = _move_backgrounds(buf, *paper)
    georef = {
        "x": f"{easting:.2f}",
        "y": f"{northing:.2f}",
        "a": f"{angle_deg:.8f}",
        "i": NZTM_GRID,
        "r": "1",
    }
    if not _rewrite_strings(buf, SCALE_PARAMETER, lambda _: georef):
        raise ValueError("the OCAD file has no scale setting: save it again from OCAD")
    return bytes(buf), counts

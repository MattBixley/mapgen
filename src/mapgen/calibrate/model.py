"""What the map readers hand to the rasteriser: symbolised objects in NZTM metres."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np
import numpy.typing as npt
from pyproj import Transformer
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.validation import make_valid

from mapgen.area import NZTM

BBox = tuple[float, float, float, float]
XY = npt.NDArray[np.float64]


BEZIER_STEPS = 8  # straight segments per cubic bezier when flattening curves


class Kind(StrEnum):
    POINT = "point"
    LINE = "line"
    AREA = "area"


@dataclass(frozen=True)
class MapObject:
    code: str  # symbol code as "main" or "main.sub", e.g. "406" or "529.1"
    kind: Kind  # the object's own geometry type in the source file
    geometry: BaseGeometry  # NZTM metres


@dataclass
class MapData:
    path: str
    fmt: str  # "omap", "xmap" or "ocd"
    scale: int
    objects: list[MapObject] = field(default_factory=list)
    skipped: int = 0  # text, rectangles, deleted or unreadable objects

    @property
    def bounds(self) -> BBox | None:
        """Bounding box of all objects, or None if the map is empty."""
        if not self.objects:
            return None
        b = np.array([o.geometry.bounds for o in self.objects if not o.geometry.is_empty])
        if b.size == 0:
            return None
        return (
            float(b[:, 0].min()),
            float(b[:, 1].min()),
            float(b[:, 2].max()),
            float(b[:, 3].max()),
        )


def bezier(
    p0: npt.ArrayLike, c1: npt.ArrayLike, c2: npt.ArrayLike, p1: npt.ArrayLike
) -> npt.NDArray[np.float64]:
    """Points on a cubic bezier after ``p0``, up to and including ``p1``."""
    t = np.linspace(0.0, 1.0, BEZIER_STEPS + 1)[1:, None]
    a, b, c, d = (np.asarray(p, dtype=float) for p in (p0, c1, c2, p1))
    out: npt.NDArray[np.float64] = (
        (1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t**2 * c + t**3 * d
    )
    return out


def code_from_ocad(sym: int) -> str:
    """OCAD symbol number (main * 1000 + sub) as a code string: 406000 -> "406"."""
    main, sub = divmod(sym, 1000)
    return str(main) if sub == 0 else f"{main}.{sub}"


def make_geometry(kind: Kind, parts: list[npt.NDArray[np.float64]]) -> BaseGeometry | None:
    """Shapely geometry from sub-paths of (N, 2) ground coordinates, or None if degenerate.

    Areas use even-odd filling, like OOM and OCAD: later rings cut holes, and a ring inside a
    hole fills again.
    """
    parts = [p for p in parts if len(p)]
    if not parts:
        return None
    if kind is Kind.POINT:
        return Point(parts[0][0])
    if kind is Kind.LINE:
        lines = [LineString(p) for p in parts if len(p) >= 2]
        if not lines:
            return None
        return lines[0] if len(lines) == 1 else MultiLineString(lines)
    area: BaseGeometry | None = None
    for ring in parts:
        if len(ring) < 3:
            continue
        poly = make_valid(Polygon(ring))
        area = poly if area is None else area.symmetric_difference(poly)
    if area is None or area.is_empty or area.area <= 0:
        return None
    return area


def reprojector(crs: str) -> Callable[[XY], XY]:
    """A function taking (N, 2) coordinates in ``crs`` to NZTM (identity for NZTM)."""
    if crs == NZTM:
        return lambda xy: xy
    t = Transformer.from_crs(crs, NZTM, always_xy=True)

    def run(xy: XY) -> XY:
        e, n = t.transform(xy[:, 0], xy[:, 1])
        return np.column_stack([e, n])

    return run

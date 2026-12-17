"""An old map file: its objects on the ground, its paper coordinates, and how to rewrite it."""

from __future__ import annotations

import logging
import math
import struct
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import shapely
from lxml import etree

from mapgen.area import NZTM
from mapgen.calibrate.model import MapData, reprojector
from mapgen.calibrate.ocd_reader import read_georef as read_ocd_georef
from mapgen.calibrate.ocd_reader import read_ocd
from mapgen.calibrate.omap_reader import read_georef as read_omap_georef
from mapgen.calibrate.omap_reader import read_omap
from mapgen.omap.georef import Georef, grid_factors
from mapgen.regeo.layout import Counts, is_layout
from mapgen.regeo.ocd_edit import edit_ocd
from mapgen.regeo.omap_edit import edit_omap
from mapgen.regeo.warp import XY

log = logging.getLogger(__name__)

SUFFIXES = (".ocd", ".omap", ".xmap")


@dataclass(frozen=True)
class Sheet:
    """Where the paper lies: ground = turn(-angle) * paper * unit + origin (paper y up)."""

    unit: float  # ground metres per paper coordinate
    angle_deg: float  # grid north to the top of the paper, clockwise
    easting: float  # ground position of paper (0, 0)
    northing: float

    def _turn(self) -> XY:
        t = -math.radians(self.angle_deg)
        return np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])

    def to_ground(self, paper: XY) -> XY:
        out: XY = paper @ self._turn().T * self.unit + (self.easting, self.northing)
        return out

    def to_paper(self, ground: XY) -> XY:
        out: XY = (ground - (self.easting, self.northing)) @ self._turn() / self.unit
        return out

    @classmethod
    def through(cls, unit: float, angle_deg: float, paper: XY, ground: XY) -> Sheet:
        """The sheet at this angle that has a paper point on a ground point."""
        e, n = ground - cls(unit, angle_deg, 0.0, 0.0).to_ground(paper[None])[0]
        return cls(unit, angle_deg, float(e), float(n))


@dataclass(frozen=True)
class Drawing:
    path: Path
    data: MapData  # objects at their old ground positions, NZTM
    sheet: Sheet  # the file's own georeferencing, in its own CRS
    crs: str
    grid_scale: float  # Mapper's combined scale factor; OCAD has none
    note: str = ""

    def to_old_ground(self, paper: XY) -> XY:
        return reprojector(self.crs)(self.sheet.to_ground(paper))

    def rewrite(
        self,
        move: Callable[[XY], XY],
        paper: tuple[XY, XY] | None,
        sheet: Sheet,
        declination_deg: float,
    ) -> tuple[bytes, Counts]:
        raw = self.path.read_bytes()
        if self.data.fmt == "ocd":
            return edit_ocd(raw, move, paper, sheet.easting, sheet.northing, sheet.angle_deg)
        lat, lon, _, _ = grid_factors(sheet.easting, sheet.northing)
        georef = Georef(
            scale=self.data.scale,
            ref_e=sheet.easting,
            ref_n=sheet.northing,
            ref_lat=lat,
            ref_lon=lon,
            declination_deg=declination_deg,
            convergence_deg=declination_deg - sheet.angle_deg,
            grid_scale_factor=self.grid_scale,
        )
        return edit_omap(raw, move, georef)


def ground_points(data: MapData) -> XY:
    """Every vertex of the ground features (no text, north lines or legend)."""
    pts = [
        shapely.get_coordinates(o.geometry)
        for o in data.objects
        if not is_layout(int(o.code.split(".")[0]) if o.code.split(".")[0].isdigit() else 0)
    ]
    if not pts:
        raise ValueError("the old map has no ground features")
    return np.vstack(pts)


def _open_ocd(path: Path, crs: str | None) -> Drawing:
    g, note = read_ocd_georef(path.read_bytes()), ""
    if crs is None:
        try:
            crs = g.crs()
        except ValueError:
            crs, note = NZTM, "The old file names no known map grid, so it was read as NZTM."
    data = read_ocd(path, crs=crs)
    sheet = Sheet(g.scale / 100_000, g.angle_deg, g.easting, g.northing)
    return Drawing(path, data, sheet, crs, 1.0, note)


def _open_omap(path: Path, crs: str | None) -> Drawing:
    root, note = etree.parse(str(path)).getroot(), ""
    try:
        g, (ox, oy), src = read_omap_georef(root, crs)
    except ValueError:
        g, (ox, oy), src = read_omap_georef(root, NZTM)
        note = "The old file has no map grid, so it was read as NZTM."
    data = read_omap(path, crs=src)
    sheet = Sheet.through(
        g.metres_per_mm / 1000, g.grivation_deg, np.array([ox, -oy]), np.array([g.ref_e, g.ref_n])
    )
    return Drawing(path, data, sheet, src, g.combined_scale_factor, note)


def open_drawing(path: Path, crs: str | None = None) -> Drawing:
    suffix = path.suffix.lower()
    if suffix not in SUFFIXES:
        raise ValueError(f"{path.name}: use an OCAD (.ocd) or Mapper (.omap, .xmap) file")
    try:
        drawing = _open_ocd(path, crs) if suffix == ".ocd" else _open_omap(path, crs)
    except etree.XMLSyntaxError:
        raise ValueError(f"{path.name}: not an XML map; save it again from Mapper") from None
    except (struct.error, IndexError):
        raise ValueError(f"{path.name}: the file is damaged or not a map") from None
    if not drawing.data.objects:
        raise ValueError(f"{path.name}: no drawn objects found")
    return drawing

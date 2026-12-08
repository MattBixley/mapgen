"""NZTM metres <-> OOM map coordinates, and the <georeferencing> element.

OOM map coordinates are integers in 1/1000 mm on paper, x right, y DOWN. The map reference
point (0, 0) on paper sits at the projected reference point, here the centre of the area bbox.

OOM's transform (georeferencing.cpp) is: projected = P_ref + R(-grivation) * S(s, -s) * map_mm,
with s = combined_scale_factor * scale / 1000 (grid metres per paper mm). Grivation is the angle
from grid north to magnetic north, clockwise positive; OOM defines grivation = declination -
convergence, where convergence is the angle from true north to grid north, clockwise positive
(the same sign as pyproj's ``meridian_convergence``; checked numerically in the tests).

OOM stores declination and grivation rounded to 2 decimals and scale factors to 6, then uses
the stored values, so we round first and transform with exactly what OOM will read back.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
from lxml import etree
from pyproj import Proj, Transformer

from mapgen.area import NZTM, WGS84, Area
from mapgen.omap.symbols import OOM_NS

EPSG_CODE = 2193
MAX_COORD = 50_000_000  # OOM's bounds for native coordinates (+-50 m on paper)


@dataclass(frozen=True)
class Georef:
    scale: int
    ref_e: float  # projected reference point, NZTM metres
    ref_n: float
    ref_lat: float  # same point, WGS84 degrees
    ref_lon: float
    declination_deg: float  # magnetic, east positive
    convergence_deg: float  # true north -> grid north, clockwise positive
    grid_scale_factor: float  # point scale factor of the projection at the ref point
    auxiliary_scale_factor: float = 1.0  # elevation correction; 1 = sea level

    @property
    def grivation_deg(self) -> float:
        return round(self.declination_deg - self.convergence_deg, 2)

    @property
    def combined_scale_factor(self) -> float:
        return round(self.grid_scale_factor * self.auxiliary_scale_factor, 6)

    @property
    def metres_per_mm(self) -> float:
        """Grid metres per paper millimetre."""
        return self.combined_scale_factor * self.scale / 1000.0

    def to_map_array(self, en: npt.ArrayLike) -> npt.NDArray[np.int64]:
        """(N, 2) NZTM easting/northing -> (N, 2) integer map coords (1/1000 mm, y down)."""
        arr = np.asarray(en, dtype=float).reshape(-1, 2)
        g = math.radians(self.grivation_deg)
        e = arr[:, 0] - self.ref_e
        n = arr[:, 1] - self.ref_n
        dx = e * math.cos(g) - n * math.sin(g)
        dy = e * math.sin(g) + n * math.cos(g)
        k = 1000.0 / self.metres_per_mm
        out = np.empty_like(arr)
        out[:, 0] = dx * k
        out[:, 1] = -dy * k
        return np.rint(out).astype(np.int64)

    def to_map(self, e: float, n: float) -> tuple[int, int]:
        x, y = self.to_map_array([[e, n]])[0]
        return int(x), int(y)

    def to_ground_array(self, xy: npt.ArrayLike) -> npt.NDArray[np.float64]:
        """(N, 2) map coords (1/1000 mm, y down) -> (N, 2) NZTM easting/northing."""
        arr = np.asarray(xy, dtype=float).reshape(-1, 2)
        g = math.radians(self.grivation_deg)
        s = self.metres_per_mm / 1000.0
        dx = arr[:, 0] * s
        dy = -arr[:, 1] * s
        out = np.empty_like(arr)
        out[:, 0] = self.ref_e + dx * math.cos(g) + dy * math.sin(g)
        out[:, 1] = self.ref_n - dx * math.sin(g) + dy * math.cos(g)
        return out

    def to_ground(self, x: float, y: float) -> tuple[float, float]:
        e, n = self.to_ground_array([[x, y]])[0]
        return float(e), float(n)

    def paper_rotation_rad(self, ground_ccw_deg: float) -> float:
        """A rotation measured counter-clockwise against the grid, as OOM's on-paper radians."""
        return math.radians(ground_ccw_deg + self.grivation_deg)

    def to_xml(self) -> etree._Element:
        """The <georeferencing> element, in the form OOM 0.9.6 writes."""
        g = etree.fromstring(f'<georeferencing xmlns="{OOM_NS}"/>')
        g.set("scale", str(self.scale))
        g.set("grid_scale_factor", _num(self.combined_scale_factor, 6))
        g.set("auxiliary_scale_factor", _num(self.auxiliary_scale_factor, 6))
        g.set("declination", _num(self.declination_deg, 2))
        g.set("grivation", _num(self.grivation_deg, 2))
        proj = etree.SubElement(g, f"{{{OOM_NS}}}projected_crs", id="EPSG")
        spec = etree.SubElement(proj, f"{{{OOM_NS}}}spec", language="PROJ.4")
        spec.text = f"+init=epsg:{EPSG_CODE}"
        param = etree.SubElement(proj, f"{{{OOM_NS}}}parameter")
        param.text = str(EPSG_CODE)
        etree.SubElement(
            proj, f"{{{OOM_NS}}}ref_point", x=_num(self.ref_e, 3), y=_num(self.ref_n, 3)
        )
        geo = etree.SubElement(g, f"{{{OOM_NS}}}geographic_crs", id="Geographic coordinates")
        gspec = etree.SubElement(geo, f"{{{OOM_NS}}}spec", language="PROJ.4")
        gspec.text = "+proj=latlong +datum=WGS84"
        etree.SubElement(
            geo,
            f"{{{OOM_NS}}}ref_point_deg",
            lat=_num(self.ref_lat, 8),
            lon=_num(self.ref_lon, 8),
        )
        return g


def _num(value: float, decimals: int) -> str:
    """Fixed-point without trailing zeros, like Qt's number formatting."""
    text = f"{value:.{decimals}f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def grid_factors(e: float, n: float) -> tuple[float, float, float, float]:
    """(lat, lon, convergence_deg, point_scale_factor) of NZTM at (e, n)."""
    lon, lat = Transformer.from_crs(NZTM, WGS84, always_xy=True).transform(e, n)
    factors = Proj(NZTM).get_factors(lon, lat)
    return lat, lon, factors.meridian_convergence, factors.meridional_scale


def georef_for_area(
    area: Area,
    declination_deg: float | None = None,
    auxiliary_scale_factor: float = 1.0,
) -> Georef:
    """Georeferencing for an area: ref point at the bbox centre, magnetic north up."""
    decl = declination_deg if declination_deg is not None else area.declination_deg
    if decl is None:
        raise ValueError(f"area {area.name}: no magnetic declination (declination_deg)")
    minx, miny, maxx, maxy = area.bbox
    e, n = (minx + maxx) / 2, (miny + maxy) / 2
    lat, lon, convergence, k = grid_factors(e, n)
    return Georef(
        scale=area.scale,
        ref_e=e,
        ref_n=n,
        ref_lat=lat,
        ref_lon=lon,
        declination_deg=round(decl, 2),
        convergence_deg=convergence,
        grid_scale_factor=round(k, 6),
        auxiliary_scale_factor=round(auxiliary_scale_factor, 6),
    )

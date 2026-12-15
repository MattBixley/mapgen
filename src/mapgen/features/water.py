"""Sea areas from OSM coastlines.

OSM maps the sea only as `natural=coastline` lines, drawn with the land on
the left and the sea on the right. Without a sea area, the landcover stage
reads dark, flat harbour water as paved (bayfield: 33 ha of Otago Harbour).
`sea_polygon` cuts the map extent along the coastlines and keeps the faces
on the right of the line direction.
"""

from __future__ import annotations

import itertools
import logging
from collections.abc import Iterable

import numpy as np
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import linemerge, polygonize, unary_union

from mapgen.area import BBox
from mapgen.features.model import MapFeature

log = logging.getLogger(__name__)

SEA = "301"
COASTLINE_TAG = ("natural", "coastline")
SIDE_OFFSET_M = 0.05  # test points this far off each coastline segment
SEA_FLAG = "sea from OSM coastline: check the shoreline"
NO_SEA_FLAG = "OSM coastline, no sea area found (open or tied coastline): draw the sea"


def is_coastline(f: MapFeature) -> bool:
    key, value = COASTLINE_TAG
    return f.tags.get(key) == value and f.geometry.geom_type.endswith("LineString")


def _lines(coastlines: Iterable[BaseGeometry]) -> list[LineString]:
    parts: list[LineString] = []
    for g in coastlines:
        for p in getattr(g, "geoms", [g]):
            if isinstance(p, LineString) and not p.is_empty:
                parts.append(p)
    return parts


def _side_votes(
    faces: list[Polygon], lines: list[LineString], extent: Polygon
) -> tuple[list[float], list[float]]:
    """Coastline length with each face on its right (sea) and on its left (land)."""
    sea = [0.0] * len(faces)
    land = [0.0] * len(faces)
    for line in lines:
        xy = np.asarray(line.coords)
        for (x0, y0), (x1, y1) in itertools.pairwise(xy):
            dx, dy = x1 - x0, y1 - y0
            length = float(np.hypot(dx, dy))
            if length == 0:
                continue
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            if not extent.contains(Point(mx, my)):
                continue
            off = min(SIDE_OFFSET_M, length / 4)
            nx, ny = dy / length * off, -dx / length * off  # right-hand normal
            right, left = Point(mx + nx, my + ny), Point(mx - nx, my - ny)
            for i, face in enumerate(faces):
                if face.contains(right):
                    sea[i] += length
                if face.contains(left):  # both, where a line dangles inside a face
                    land[i] += length
    return sea, land


def sea_polygon(coastlines: Iterable[BaseGeometry], extent: BBox | Polygon) -> BaseGeometry:
    """The sea inside `extent`: faces cut by the coastlines that lie on their right.

    A face is sea when more coastline runs with it on the right than on the
    left, so a coastline that ends inside the extent (incomplete data) does
    not flood its whole face. Returns an empty polygon when there is no sea.
    """
    frame = box(*extent) if isinstance(extent, tuple) else extent
    lines = _lines(coastlines)
    if not lines or frame.is_empty:
        return Polygon()
    merged = linemerge(lines, directed=True)
    lines = _lines([merged])
    # Clip to a slightly larger frame, so lines ending on the frame edge
    # still cross it; polygonize ignores dangling ends.
    cut = [line.intersection(frame.buffer(1.0)) for line in lines]
    noded = unary_union([frame.exterior, *cut])
    faces = [f for f in polygonize(noded) if frame.contains(f.representative_point())]
    sea, land = _side_votes(faces, lines, frame)
    keep = [f for f, s, lnd in zip(faces, sea, land, strict=True) if s > lnd]
    return unary_union(keep).intersection(frame) if keep else Polygon()


def add_sea(features: list[MapFeature], extent: BBox | Polygon) -> list[MapFeature]:
    """Replace coastline lines with sea (301) areas inside `extent`.

    Call before landcover is merged, so the sea counts as mapped and no paved
    or green landcover is laid over it. When no sea face is found (coastlines
    that dangle or are tied), the coastlines are kept, flagged, so the shore
    still shows and the report counts them.
    """
    coast = [f for f in features if is_coastline(f)]
    if not coast:
        return features
    rest = [f for f in features if not is_coastline(f)]
    sea = sea_polygon([f.geometry for f in coast], extent)
    if sea.is_empty:
        log.warning("sea: no sea area from %d coastline lines; kept as lines", len(coast))
        return rest + [
            MapFeature(f.symbol, f.geometry, dict(f.tags), [*f.flags, NO_SEA_FLAG], f.rotation_deg)
            for f in coast
        ]
    tags = {"source": "osm", "natural": "coastline"}
    out = rest + [
        MapFeature(SEA, p, dict(tags), [SEA_FLAG])
        for p in getattr(sea, "geoms", [sea])
        if p.geom_type == "Polygon" and not p.is_empty
    ]
    log.info("sea: %.1f ha from %d coastline lines", sea.area / 1e4, len(coast))
    return out

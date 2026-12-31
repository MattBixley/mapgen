"""The ground extent every stage fetches and processes: the printed frame plus buffer.

The map is turned to magnetic north, so its paper-aligned frame reaches past the
area's bbox at the corners (by a quarter of the frame for a 25 degree grivation).
Fetching only bbox + buffer left those corners with no contours, lidar greens or
barriers. Every stage instead works over the NZTM envelope of the frame polygon,
plus the area's buffer.

Stages that take an ``Area`` read ``area.buffered_bbox`` (or ``bbox_wgs84()``).
:func:`data_area` returns a copy of the area whose bbox is the frame envelope, so
those stages cover the frame without changing their signatures. Use the original
area for anything about the map itself (georeferencing, frame, surround).
"""

from __future__ import annotations

import dataclasses
import math

from mapgen.area import Area, BBox
from mapgen.omap.georef import Georef, georef_for_area
from mapgen.omap.surround import map_polygon


def frame_envelope(area: Area, georef: Georef | None = None) -> BBox:
    """NZTM bbox of the printed frame (or the drawn outline), rounded outwards to whole metres."""
    g = georef if georef is not None else georef_for_area(area)
    minx, miny, maxx, maxy = map_polygon(area, g).bounds
    return (
        float(math.floor(minx)),
        float(math.floor(miny)),
        float(math.ceil(maxx)),
        float(math.ceil(maxy)),
    )


def data_area(area: Area, georef: Georef | None = None) -> Area:
    """A copy of area whose bbox is the frame envelope: pass it to fetch and terrain stages.

    Its ``buffered_bbox`` is :func:`data_extent`. Needs the area's declination
    (or ``georef``), since the frame is turned to magnetic north.
    """
    return dataclasses.replace(area, bbox=frame_envelope(area, georef))


def data_extent(area: Area, georef: Georef | None = None) -> BBox:
    """The NZTM bbox to fetch and process: the frame's envelope plus ``area.buffer_m``."""
    return data_area(area, georef).buffered_bbox

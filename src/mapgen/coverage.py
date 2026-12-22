"""How much of the map frame the elevation sources cover, for report.md.

A survey can end inside the frame. The ground beyond it then has no contours or
greens, which looks just like flat open land, so the report has to say so.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
import shapely
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

FULL_SHARE = 0.98  # below this the report warns; slivers at the edge don't matter
MAX_PIXELS = 1000  # per side: plenty for a percentage


def lidar_share(footprint: BaseGeometry, frame: Polygon) -> float:
    """Share of the frame inside the lidar tiles (their outlines: the most it can be)."""
    return float(shapely.force_2d(footprint).intersection(frame).area / frame.area)


def dem_share(dem: Path, frame: Polygon) -> float:
    """Share of the frame where the DEM has a height."""
    with rasterio.open(dem) as src:
        step = max(1.0, max(src.width, src.height) / MAX_PIXELS)
        shape = (max(1, round(src.height / step)), max(1, round(src.width / step)))
        valid = src.read_masks(1, out_shape=shape, resampling=Resampling.nearest) > 0
        transform = src.transform @ src.transform.scale(src.width / shape[1], src.height / shape[0])
    inside = geometry_mask([frame], shape, transform, invert=True)
    return float(valid[inside].mean()) if np.any(inside) else 0.0


def coverage_notes(
    lidar: float | None, dem: float | None, dataset: str = "", area: str = ""
) -> list[str]:
    """Report lines for sources that leave part of the frame empty."""
    notes = []
    if lidar is not None and lidar < FULL_SHARE:
        text = (
            f"lidar {dataset} covers at most {lidar:.0%} of the map: the rest has no contours, "
            "cliffs or lidar greens (normal over water)"
        )
        if dem is not None and dem > lidar + 1 - FULL_SHARE:
            text += (
                f". The LINZ 1 m DEM covers {dem:.0%}: `mapgen build {area} --no-lidar` draws "
                "contours from it, or choose another lidar dataset"
            )
        notes.append(text)
    if dem is not None and dem < FULL_SHARE:
        lost = "hillshade or landcover" if lidar is not None else "contours or cliffs"
        notes.append(
            f"LINZ 1 m DEM covers {dem:.0%} of the map: the rest has no {lost} (normal over water)"
        )
    return notes

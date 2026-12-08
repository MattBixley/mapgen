"""The feature type every stage hands to the next.

Fetchers and terrain produce GeoDataFrames; the rules stage turns rows into
MapFeatures; the .omap writer draws MapFeatures. Geometry is NZTM metres.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from shapely.geometry.base import BaseGeometry


@dataclass
class MapFeature:
    symbol: str  # ISSprOM code as it appears in the symbol set, e.g. "521" or "529.1"
    geometry: BaseGeometry  # Point, LineString or Polygon (multi-parts are split by the writer)
    tags: dict[str, str] = field(default_factory=dict)  # kept as OOM object tags
    flags: list[str] = field(default_factory=list)  # "check in field" reasons
    rotation_deg: float = 0.0  # for oriented point symbols

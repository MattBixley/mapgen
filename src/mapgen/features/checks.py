"""Red marks on the map for the objects a mapper has to decide about in the field.

Features carry their doubts as ``flags``, which the writer keeps as an object tag and
report.md counts. This stage also draws them: a red ring (symbol 950) per object. A ring
stands for every flagged object within ``MERGE_MM`` of it on paper, so a row of lidar
walls gives one ring, not ten.

Flags that every object of a kind carries (all greens: "runnability?", all lidar trees:
"prominent?") say nothing about one place. They stay in the report only.
"""

from __future__ import annotations

from collections.abc import Iterable

from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry

from mapgen.features.model import MapFeature

CHECK_CODE = "950"
MERGE_MM = 4.0

# Beginnings of the flags that are left to the report.
GENERAL_FLAGS = (
    "green from lidar",
    "vegetation:",
    "dense low shrub",
    "shelterbelt from lidar",
    "tree from lidar",
    "tree: height unknown",
    "gap filled",
    "compliance:",
    "Topo50",
    "path: distinctness",
    "street: heavy traffic",
    "sea from OSM",
    "water: sea",
)


def _spot(geom: BaseGeometry) -> Point:
    """A point on the object, about in its middle."""
    if geom.geom_type == "LineString":
        return geom.interpolate(0.5, normalized=True)
    return geom.representative_point()


def check_marks(features: Iterable[MapFeature], m_per_mm: float) -> list[MapFeature]:
    """Rings for the flagged features; each lists its reasons as flags."""
    reach = MERGE_MM * m_per_mm
    cells: dict[tuple[int, int], list[MapFeature]] = {}
    marks: list[MapFeature] = []
    for f in features:
        reasons = [flag for flag in f.flags if not flag.startswith(GENERAL_FLAGS)]
        if not reasons or f.geometry.is_empty:
            continue
        spot = _spot(f.geometry)
        col, row = int(spot.x // reach), int(spot.y // reach)
        near = (
            mark
            for dx in (-1, 0, 1)
            for dy in (-1, 0, 1)
            for mark in cells.get((col + dx, row + dy), ())
        )
        mark = next((m for m in near if m.geometry.distance(spot) <= reach), None)
        if mark is None:
            mark = MapFeature(CHECK_CODE, spot)
            marks.append(mark)
            cells.setdefault((col, row), []).append(mark)
        mark.flags += [r for r in reasons if r not in mark.flags]
    return marks

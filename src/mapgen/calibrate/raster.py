"""Rasterise a map's objects to class cells on a common NZTM grid.

Areas fill in class priority order (an approximation of OOM's colour-priority drawing).
Lines are buffered by their paper width at one common scale and drawn over the areas, so
both maps are drawn with the same line widths.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt
from rasterio.features import rasterize
from rasterio.transform import from_origin
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

from mapgen.calibrate.classes import ClassConfig, SymbolClass
from mapgen.calibrate.model import BBox, Kind, MapData

Mask = npt.NDArray[np.bool_]


@dataclass(frozen=True)
class Grid:
    bounds: BBox  # snapped to whole cells
    cell: float

    @classmethod
    def over(cls, bounds: BBox, cell: float) -> Grid:
        minx, miny, maxx, maxy = bounds
        if minx >= maxx or miny >= maxy:
            raise ValueError(f"empty region {bounds}")
        if cell <= 0:
            raise ValueError("cell size must be positive")
        snap = (
            math.floor(minx / cell) * cell,
            math.floor(miny / cell) * cell,
            math.ceil(maxx / cell) * cell,
            math.ceil(maxy / cell) * cell,
        )
        return cls(bounds=snap, cell=cell)

    @property
    def shape(self) -> tuple[int, int]:
        minx, miny, maxx, maxy = self.bounds
        return round((maxy - miny) / self.cell), round((maxx - minx) / self.cell)

    @property
    def transform(self):  # type: ignore[no-untyped-def]
        return from_origin(self.bounds[0], self.bounds[3], self.cell, self.cell)

    @property
    def km2(self) -> float:
        minx, miny, maxx, maxy = self.bounds
        return (maxx - minx) * (maxy - miny) / 1e6

    def burn(
        self, shapes: list[tuple[BaseGeometry, int]], fill: int = 0, all_touched: bool = False
    ) -> npt.NDArray[np.uint8]:
        if not shapes:
            return np.full(self.shape, fill, dtype=np.uint8)
        out: npt.NDArray[np.uint8] = rasterize(
            shapes,
            out_shape=self.shape,
            transform=self.transform,
            fill=fill,
            all_touched=all_touched,
            dtype=np.uint8,
        )
        return out

    def mask(self, geoms: list[BaseGeometry], all_touched: bool = False) -> Mask:
        return self.burn([(g, 1) for g in geoms], all_touched=all_touched).astype(bool)


@dataclass
class Layers:
    areas: npt.NDArray[np.uint8]  # area classes only
    composite: npt.NDArray[np.uint8]  # areas with lines drawn over them
    lines: dict[str, list[BaseGeometry]] = field(default_factory=dict)  # raw line geometry


def _line_geometry(geom: BaseGeometry, kind: Kind) -> BaseGeometry | None:
    if kind is Kind.LINE:
        return geom
    if kind is Kind.AREA:
        return geom.boundary
    return None


def rasterise(data: MapData, config: ClassConfig, grid: Grid, line_scale: float) -> Layers:
    """Class cells of ``data`` on ``grid``; line widths are paper mm at ``line_scale``."""
    clip = box(*grid.bounds)
    areas: list[tuple[int, BaseGeometry, int]] = []
    lines: dict[str, list[BaseGeometry]] = {}
    for obj in data.objects:
        if not obj.geometry.intersects(clip):
            continue
        cls = config.classify(obj.code)
        if obj.kind is Kind.AREA and cls.fills:
            areas.append((cls.priority, obj.geometry, cls.index))
        if cls.draws_lines and (obj.kind is Kind.LINE or cls.kind == "line"):
            line = _line_geometry(obj.geometry, obj.kind)
            if line is not None:
                lines.setdefault(cls.name, []).append(line)
    areas.sort(key=lambda t: t[0])  # stable: file order within a priority
    area_cells = grid.burn([(g, v) for _, g, v in areas], fill=config.background.index)
    composite = area_cells.copy()
    for cls in sorted((config.by_name(n) for n in lines), key=lambda c: c.priority):
        composite[line_mask(grid, lines[cls.name], cls, line_scale)] = cls.index
    return Layers(areas=area_cells, composite=composite, lines=lines)


def line_mask(grid: Grid, geoms: list[BaseGeometry], cls: SymbolClass, line_scale: float) -> Mask:
    """Cells under lines drawn ``cls.width_mm`` wide at ``line_scale``; at least one cell."""
    half = cls.width_mm * line_scale / 1000.0 / 2.0
    if half < grid.cell / 2:
        return grid.mask(geoms, all_touched=True)
    return grid.mask([g.buffer(half, cap_style="flat") for g in geoms])

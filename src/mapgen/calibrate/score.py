"""score(built, reference) -> Scores: the calibration entry point and tuning hook."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from mapgen.calibrate.classes import ClassConfig, load_classes
from mapgen.calibrate.metrics import (
    ClassScore,
    LineScore,
    accuracy,
    class_scores,
    confusion,
    density,
    kappa,
    line_scores,
)
from mapgen.calibrate.model import BBox, MapData
from mapgen.calibrate.ocd_reader import read_ocd
from mapgen.calibrate.omap_reader import read_omap
from mapgen.calibrate.raster import Grid, rasterise

MapLike = Path | str | MapData


@dataclass
class Scores:
    reference: str
    built: str
    region: BBox
    cell: float
    km2: float
    line_scale: float  # scale at which line widths were drawn
    tolerance_m: float
    classes: list[str]
    accuracy: float  # all cells, lines drawn over areas
    kappa: float
    area_accuracy: float  # area classes only (vegetation, paved, buildings, ...)
    area_kappa: float
    per_class: dict[str, ClassScore]
    confusion: list[list[int]]  # rows: reference class, columns: built class
    area_confusion: list[list[int]]
    lines: dict[str, LineScore]
    density: dict[str, dict[str, float]]  # metric -> {"reference": x, "built": y}
    objects: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def read_map(path: Path | str, crs: str | None = None) -> MapData:
    """Read an .ocd, .omap or .xmap file (``crs`` overrides an OCAD file's grid)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".ocd":
        return read_ocd(path, crs=crs)
    if suffix in (".omap", ".xmap"):
        return read_omap(path)
    raise ValueError(f"{path}: unsupported map format {suffix!r} (.ocd, .omap or .xmap)")


def _load(m: MapLike) -> MapData:
    return m if isinstance(m, MapData) else read_map(m)


def overlap(a: MapData, b: MapData) -> BBox | None:
    ba, bb = a.bounds, b.bounds
    if ba is None or bb is None:
        return None
    out = (max(ba[0], bb[0]), max(ba[1], bb[1]), min(ba[2], bb[2]), min(ba[3], bb[3]))
    return out if out[0] < out[2] and out[1] < out[3] else None


def score(
    built_omap: MapLike,
    reference: MapLike,
    region: BBox | None = None,
    *,
    cell: float = 0.5,
    tolerance_m: float = 2.0,
    classes: ClassConfig | Path | None = None,
    line_scale: float | None = None,
) -> Scores:
    """Score a built map against a field-checked reference over ``region`` (NZTM bbox).

    ``region`` defaults to the overlap of the two maps' extents. Line widths are drawn at
    ``line_scale`` (default: the reference map's scale) for both maps.
    """
    config = classes if isinstance(classes, ClassConfig) else load_classes(classes)
    ref, bld = _load(reference), _load(built_omap)
    if region is None:
        region = overlap(ref, bld)
        if region is None:
            raise ValueError(f"{ref.path} and {bld.path} do not overlap")
    grid = Grid.over(region, cell)
    scale = float(line_scale or ref.scale or bld.scale)
    ref_layers = rasterise(ref, config, grid, scale)
    bld_layers = rasterise(bld, config, grid, scale)
    n = len(config.classes)
    cm = confusion(ref_layers.composite, bld_layers.composite, n)
    area_cm = confusion(ref_layers.areas, bld_layers.areas, n)
    ref_density, bld_density = density(ref, config, grid), density(bld, config, grid)
    return Scores(
        reference=ref.path,
        built=bld.path,
        region=grid.bounds,
        cell=cell,
        km2=grid.km2,
        line_scale=scale,
        tolerance_m=tolerance_m,
        classes=config.names,
        accuracy=accuracy(cm),
        kappa=kappa(cm),
        area_accuracy=accuracy(area_cm),
        area_kappa=kappa(area_cm),
        per_class=class_scores(cm, config.names),
        confusion=cm.tolist(),
        area_confusion=area_cm.tolist(),
        lines=line_scores(ref_layers, bld_layers, config, grid, tolerance_m),
        density={k: {"reference": ref_density[k], "built": bld_density[k]} for k in ref_density},
        objects={"reference": len(ref.objects), "built": len(bld.objects)},
    )

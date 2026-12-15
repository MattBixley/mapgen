"""Agreement scores between a reference and a built class raster, plus object densities."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

from mapgen.calibrate.classes import ClassConfig, code_matches
from mapgen.calibrate.model import Kind, MapData
from mapgen.calibrate.raster import Grid, Layers


@dataclass(frozen=True)
class ClassScore:
    precision: float
    recall: float
    f1: float
    reference_share: float  # fraction of cells
    built_share: float


@dataclass(frozen=True)
class LineScore:
    precision: float  # built line cells within tolerance of a reference line
    recall: float  # reference line cells within tolerance of a built line
    f1: float
    reference_km: float
    built_km: float


def _ratio(num: float, den: float) -> float:
    return num / den if den else math.nan


def f1(precision: float, recall: float) -> float:
    if math.isnan(precision) or math.isnan(recall):
        return math.nan
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


def confusion(
    reference: npt.NDArray[np.uint8], built: npt.NDArray[np.uint8], n: int
) -> npt.NDArray[np.int64]:
    """Rows: reference class, columns: built class."""
    idx = reference.astype(np.int64).ravel() * n + built.astype(np.int64).ravel()
    out: npt.NDArray[np.int64] = np.bincount(idx, minlength=n * n).reshape(n, n)
    return out


def accuracy(cm: npt.NDArray[np.int64]) -> float:
    return _ratio(float(np.trace(cm)), float(cm.sum()))


def kappa(cm: npt.NDArray[np.int64]) -> float:
    """Cohen's kappa: agreement beyond what the two class mixes give by chance."""
    total = float(cm.sum())
    if not total:
        return math.nan
    po = np.trace(cm) / total
    pe = float((cm.sum(0) * cm.sum(1)).sum()) / total**2
    return 1.0 if pe == 1 else float((po - pe) / (1 - pe))


def class_scores(cm: npt.NDArray[np.int64], names: list[str]) -> dict[str, ClassScore]:
    total = float(cm.sum())
    out = {}
    for i, name in enumerate(names):
        tp = float(cm[i, i])
        p, r = _ratio(tp, float(cm[:, i].sum())), _ratio(tp, float(cm[i, :].sum()))
        out[name] = ClassScore(
            precision=p,
            recall=r,
            f1=f1(p, r),
            reference_share=_ratio(float(cm[i, :].sum()), total),
            built_share=_ratio(float(cm[:, i].sum()), total),
        )
    return out


def _length_km(geoms: list[BaseGeometry], clip: BaseGeometry) -> float:
    return float(sum(g.intersection(clip).length for g in geoms)) / 1000.0


def line_scores(
    reference: Layers,
    built: Layers,
    config: ClassConfig,
    grid: Grid,
    tolerance_m: float,
    within: BaseGeometry | None = None,
) -> dict[str, LineScore]:
    """Buffer-tolerance F1 per line class: a line within ``tolerance_m`` counts as matched.

    ``within`` (e.g. the printed frame) limits the cells and lengths counted.
    """
    clip = box(*grid.bounds) if within is None else box(*grid.bounds).intersection(within)
    inside = None if within is None else grid.mask([clip])
    out = {}
    for cls in config.classes:
        if not cls.line_score:
            continue
        ref = reference.lines.get(cls.name, [])
        bld = built.lines.get(cls.name, [])
        ref_c, bld_c = grid.mask(ref, all_touched=True), grid.mask(bld, all_touched=True)
        if inside is not None:
            ref_c, bld_c = ref_c & inside, bld_c & inside
        ref_t = grid.mask([g.buffer(tolerance_m) for g in ref])
        bld_t = grid.mask([g.buffer(tolerance_m) for g in bld])
        p = _ratio(float((bld_c & ref_t).sum()), float(bld_c.sum()))
        r = _ratio(float((ref_c & bld_t).sum()), float(ref_c.sum()))
        out[cls.name] = LineScore(p, r, f1(p, r), _length_km(ref, clip), _length_km(bld, clip))
    return out


def density(
    data: MapData, config: ClassConfig, grid: Grid, within: BaseGeometry | None = None
) -> dict[str, float]:
    """Objects per km² (``counts``) and line km per km² (``lengths``) inside the
    grid (and inside ``within``, when given)."""
    clip = box(*grid.bounds) if within is None else box(*grid.bounds).intersection(within)
    km2 = clip.area / 1e6 or math.nan
    out: dict[str, float] = {}
    for name, codes in config.density_counts.items():
        n = sum(
            1
            for o in data.objects
            if any(code_matches(o.code, c) for c in codes)
            and clip.contains(o.geometry.representative_point())
        )
        out[name] = n / km2
    for name, codes in config.density_lengths.items():
        geoms = [
            o.geometry
            for o in data.objects
            if o.kind is Kind.LINE and any(code_matches(o.code, c) for c in codes)
        ]
        out[name] = _length_km(geoms, clip) / km2
    return out

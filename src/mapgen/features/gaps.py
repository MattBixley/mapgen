"""Fill white gaps so every part of the map has an area symbol.

Terje Mathisen's base-map approach gives every 2 x 2 m cell a vegetation
class, then smooths with a majority vote, so nothing is left unclassified.
Here, after cleanup and compliance, the frame minus all area symbols leaves
thousands of slivers between areas plus patches the landcover called
"other" (low ground, neither green nor grey). This step:

- merges slivers (< SLIVER_MM2 on paper) into the neighbouring area that
  shares the longest edge, never into buildings, water or impassable
  vegetation (410);
- gives larger gaps the symbol of their dominant landcover class, the same
  symbols the landcover stage uses (canopy 405, shrub 408, grass 401, paved
  501.5); "other", building fringes and no-data take the neighbour's symbol
  instead. In pullauta builds shrub counts as "other", as the pullauta
  greens replace the landcover shrub. Larger fills are flagged for the
  field check.

Gaps never cover water: water areas are part of the covered map.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.io import DatasetReader
from rasterio.windows import from_bounds
from shapely import STRtree, clip_by_rect, get_parts
from shapely.errors import GEOSException
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from mapgen.features.model import MapFeature
from mapgen.features.symbols import ABSORBERS, DEFAULT_SCALE, ground_m2
from mapgen.terrain.landcover import CLASS_SYMBOLS, PAVED, SHRUB

log = logging.getLogger(__name__)

SLIVER_MM2 = 3.125  # 50 m2 at 1:4000
MAX_MERGE_MM2 = 62.5  # 1000 m2 at 1:4000; larger unclassified gaps are left white
SLIVER_M2 = ground_m2(SLIVER_MM2)
MAX_MERGE_M2 = ground_m2(MAX_MERGE_MM2)
MIN_GAP_M2 = 0.5  # ignore numerical dust
# Landcover raster class -> symbol: the same table terrain/landcover.py uses
# (water included, so a gap on the harbour is filled with water, never paved).
LANDCOVER_SYMBOL = dict(CLASS_SYMBOLS)
NEIGHBOUR_TOUCH_M = 0.05
FLAG = "gap filled automatically; check what is here"


def _absorbs(f: MapFeature) -> bool:
    return f.symbol in ABSORBERS or f.symbol.startswith("501")


def _is_area(f: MapFeature) -> bool:
    return f.geometry.geom_type in ("Polygon", "MultiPolygon")


@dataclass
class GapReport:
    gap_m2: float = 0.0
    pieces: int = 0
    merged: Counter[str] = field(default_factory=Counter)  # symbol -> slivers merged in
    filled: Counter[str] = field(default_factory=Counter)  # symbol -> new fill areas
    left_m2: float = 0.0


def _dominant_class(piece: BaseGeometry, src: DatasetReader | None) -> int:
    if src is None:
        return 0
    win = from_bounds(*piece.bounds, transform=src.transform).round_offsets().round_lengths()
    data = src.read(1, window=win, boundless=True, fill_value=0)
    if data.size == 0:
        return 0
    tr = src.window_transform(win)
    inside = ~geometry_mask([piece], out_shape=data.shape, transform=tr, all_touched=True)
    values = data[inside]
    values = values[values > 0]
    if values.size == 0:
        return 0
    return int(np.bincount(values).argmax())


def _clip(geom: BaseGeometry, rect: tuple[float, float, float, float]) -> BaseGeometry:
    """Fast rectangle clip; exact intersection where GEOS's clip fails.

    clip_by_rect can raise on valid polygons whose edges nearly touch inside
    the box (a collapsed 3-point ring); intersection handles them. Only the
    polygon parts are kept, as a collection has no boundary.
    """
    try:
        cut = clip_by_rect(geom, *rect)
    except GEOSException:
        cut = geom.intersection(box(*rect))
    if cut.geom_type in ("Polygon", "MultiPolygon"):
        return cut
    # clip_by_rect can also return a collection with line parts (an edge lying
    # on the box side): keep the polygons, a collection's boundary is None.
    return unary_union([p for p in get_parts(cut) if p.geom_type.endswith("Polygon")])


@dataclass(frozen=True)
class _Fill:
    raster: DatasetReader | None
    sliver_m2: float
    max_merge_m2: float
    symbols: dict[int, str]


def _assign(
    pieces: list[BaseGeometry],
    features: list[MapFeature],
    absorbers: list[int],
    tree: STRtree,
    fill: _Fill,
    additions: dict[int, list[BaseGeometry]],
    new: list[MapFeature],
    report: GapReport,
) -> None:
    raster, sliver_m2 = fill.raster, fill.sliver_m2
    for piece in pieces:
        best, best_len = None, 0.0
        zone = piece.boundary.buffer(NEIGHBOUR_TOUCH_M)
        # Clip neighbours to a box just around the gap: big 520 blocks stay cheap.
        # The box is wider than the zone, so its own edges never count as shared.
        rect = piece.buffer(2 * NEIGHBOUR_TOUCH_M).bounds
        for j in tree.query(piece, predicate="dwithin", distance=NEIGHBOUR_TOUCH_M):
            idx = absorbers[int(j)]
            near = _clip(features[idx].geometry, rect)
            if near.is_empty:  # no polygon part inside the box: shares no edge
                continue
            shared = zone.intersection(near.boundary).length
            if shared > best_len:
                best, best_len = idx, shared
        symbol = None
        if piece.area >= sliver_m2:
            symbol = fill.symbols.get(_dominant_class(piece, raster))
        if symbol is None and piece.area >= (sliver_m2 if raster is None else fill.max_merge_m2):
            # Unknown ground too big to guess (or no landcover at all): leave it
            # white for the field check rather than spreading a neighbour over it.
            report.left_m2 += piece.area
            continue
        if symbol is not None:
            new.append(MapFeature(symbol, piece, {"source": "gapfill"}, [FLAG]))
            report.filled[symbol] += 1
        elif best is not None:
            additions[best].append(piece)
            report.merged[features[best].symbol] += 1
        else:
            report.left_m2 += piece.area


def fill_gaps(
    features: list[MapFeature],
    frame: BaseGeometry,
    landcover: Path | None = None,
    *,
    sliver_m2: float | None = None,
    scale: int = DEFAULT_SCALE,
    pullauta_greens: bool = False,
    no_fill: frozenset[str] = frozenset(),
    guessed_paved: str | None = None,
) -> tuple[list[MapFeature], GapReport]:
    """Merge slivers into neighbours and fill larger gaps from the landcover raster.

    Sizes are paper areas at `scale` (SLIVER_MM2, MAX_MERGE_MM2) unless
    sliver_m2 is given. pullauta_greens: the build took its greens from
    pullauta and removed the landcover shrub, so shrub is not filled here.
    no_fill: area symbols without a ground colour (marsh lines); the ground
    under them is filled like any other gap.
    guessed_paved: symbol for paved landcover (StageCodes.guessed_paved).
    """
    if sliver_m2 is None:
        sliver_m2 = ground_m2(SLIVER_MM2, scale)
    symbols = dict(LANDCOVER_SYMBOL)
    if pullauta_greens:
        del symbols[SHRUB]
    if guessed_paved is not None:
        symbols[PAVED] = guessed_paved
    report = GapReport()
    areas = [
        f.geometry
        for f in features
        if _is_area(f) and not f.symbol.startswith("90") and f.symbol not in no_fill
    ]
    gaps = frame.difference(unary_union(areas)) if areas else frame
    pieces = [p for p in getattr(gaps, "geoms", [gaps]) if p.area >= MIN_GAP_M2]
    report.gap_m2 = sum(p.area for p in pieces)
    report.pieces = len(pieces)

    absorbers = [i for i, f in enumerate(features) if _is_area(f) and _absorbs(f)]
    tree = STRtree([features[i].geometry for i in absorbers])
    additions: dict[int, list[BaseGeometry]] = defaultdict(list)
    new: list[MapFeature] = []
    with ExitStack() as stack:
        raster = (
            stack.enter_context(rasterio.open(landcover))
            if landcover is not None and landcover.exists()
            else None
        )
        fill = _Fill(raster, sliver_m2, ground_m2(MAX_MERGE_MM2, scale), symbols)
        _assign(pieces, features, absorbers, tree, fill, additions, new, report)

    out: list[MapFeature] = []
    for i, f in enumerate(features):
        if i in additions:
            merged = unary_union([f.geometry, *additions[i]])
            for part in getattr(merged, "geoms", [merged]):
                if part.geom_type == "Polygon":
                    out.append(MapFeature(f.symbol, part, dict(f.tags), list(f.flags)))
        else:
            out.append(f)
    log.info(
        "gaps: %.1f ha in %d pieces; merged %d, filled %d, left %.2f ha",
        report.gap_m2 / 1e4,
        report.pieces,
        sum(report.merged.values()),
        sum(report.filled.values()),
        report.left_m2 / 1e4,
    )
    return out + new, report

"""What a georeferencing run hands back."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from mapgen.calibrate.model import MapData
from mapgen.regeo.contours import ContourCheck
from mapgen.regeo.drawing import Sheet
from mapgen.regeo.layout import Counts
from mapgen.regeo.match import Fit
from mapgen.regeo.warp import Warp

GEOREF_ONLY = "georeferencing only"


@dataclass(frozen=True)
class Result:
    path: Path
    report: Path  # markdown; html is the same report as a web page
    html: Path
    model: str
    warp: Warp
    before: dict[str, Fit]
    after: dict[str, Fit]
    contours: ContourCheck | None
    held_out: dict[str, float]
    counts: Counts
    old_sheet: Sheet
    sheet: Sheet
    beyond: float  # share of old objects outside the reference features
    share: float  # of old lines near a new one that are now within 5 m
    notes: tuple[str, ...]
    old: MapData
    new: MapData
    reference: MapData
    label: str  # of the reference, for legends
    source: str  # where the reference came from, with credits

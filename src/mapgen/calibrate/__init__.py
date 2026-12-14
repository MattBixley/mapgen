"""Calibration harness: score a mapgen-built map against a field-checked reference map.

Both maps are read (.ocd, .omap or .xmap), classified into a few comparable symbol classes,
rasterised to the same NZTM grid and compared cell by cell (accuracy, Cohen's kappa,
per-class F1, confusion matrix), line by line within a tolerance, and by object density.
"""

from mapgen.calibrate.classes import ClassConfig, load_classes
from mapgen.calibrate.score import Scores, read_map, score

__all__ = ["ClassConfig", "Scores", "load_classes", "read_map", "score"]

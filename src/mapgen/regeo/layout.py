"""What both file editors share: which objects belong to the paper, and local turns."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from mapgen.regeo.warp import XY


@dataclass
class Counts:
    moved: int = 0  # ground objects
    layout: int = 0  # north lines, text, scale bars: left where they are on the paper
    backgrounds: int = 0  # background images moved with the drawing


def is_layout(main_code: int) -> bool:
    """North lines and registration marks (601-699), and text, logos and frames (800 up).
    709 and other 7xx codes mark ground, such as out-of-bounds areas."""
    return 600 <= main_code < 700 or main_code >= 800


def turn_at(move: Callable[[XY], XY], at: XY) -> float:
    """Anticlockwise turn (radians, for y up) that ``move`` gives the drawing at a point."""
    d = 100.0
    e, w, n, s = move(at + np.array([[d, 0], [-d, 0], [0, d], [0, -d]]))
    return math.atan2((e - w)[1] - (n - s)[0], (e - w)[0] + (n - s)[1])

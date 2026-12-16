"""Cliff tags point downhill (terrain/cliff_side.py)."""

import numpy as np
import pytest
from rasterio.transform import from_origin
from shapely.geometry import LineString, Point

from mapgen.features.compliance import check_compliance
from mapgen.features.model import MapFeature
from mapgen.terrain.cliff_side import orient_cliffs

TRANSFORM = from_origin(0, 100, 1, 1)
LOW_SOUTH = np.repeat(np.arange(100, 0, -1, dtype=np.float32)[:, None], 100, axis=1)
EAST, WEST = LineString([(40, 50), (60, 50)]), LineString([(60, 50), (40, 50)])


@pytest.mark.parametrize("symbol", ["201", "202"])
@pytest.mark.parametrize("line", [EAST, WEST])
def test_low_side_ends_up_on_the_right(symbol: str, line: LineString) -> None:
    # Low ground is south, which is right of a line drawn to the east.
    (out,) = orient_cliffs([MapFeature(symbol, line)], LOW_SOUTH, TRANSFORM)
    assert out.geometry.equals_exact(EAST)
    (flipped,) = orient_cliffs([MapFeature(symbol, line)], LOW_SOUTH[::-1], TRANSFORM)
    assert flipped.geometry.equals_exact(WEST)


def test_other_features_and_unknown_ground_are_left_alone() -> None:
    feats = [
        MapFeature("101", WEST),
        MapFeature("201", Point(1, 1)),
        MapFeature("205", Point(5, 5)),
    ]
    assert orient_cliffs(feats, LOW_SOUTH, TRANSFORM) == feats
    nowhere = [MapFeature("201", LineString([(900, 900), (910, 900)]))]
    assert orient_cliffs(nowhere, LOW_SOUTH, TRANSFORM) == nowhere
    no_data = np.full_like(LOW_SOUTH, np.nan)
    assert orient_cliffs([MapFeature("201", WEST)], no_data, TRANSFORM)[0].geometry == WEST


def test_minimum_size_cliff_gets_the_same_rotation_either_way_round() -> None:
    short = LineString([(50, 50), (54, 50)])
    rotations = []
    for line in (short, short.reverse()):
        feats = orient_cliffs([MapFeature("201", line)], LOW_SOUTH, TRANSFORM)
        (point,), _ = check_compliance(feats, 10000, map_type="forest")
        assert point.symbol == "201.1"
        rotations.append(point.rotation_deg % 360)
    assert rotations == [180.0, 180.0]  # the symbol's tags point north unrotated

from __future__ import annotations

import pytest

from mapgen.area import area_from_dict


def test_frame_mm_parsed_and_validated() -> None:
    base = {"name": "x", "bbox": [0, 0, 100, 100]}
    assert area_from_dict({**base, "frame_mm": [200, 150]}).frame_mm == (200.0, 150.0)
    assert area_from_dict(base).frame_mm is None
    with pytest.raises(ValueError, match="frame_mm"):
        area_from_dict({**base, "frame_mm": [200, -1]})
    with pytest.raises(ValueError, match="frame_mm"):
        area_from_dict({**base, "frame_mm": [200]})


def test_vegetation_source_defaults_by_map_type() -> None:
    sprint = area_from_dict({"name": "s", "bbox": [0, 0, 100, 100]})
    forest = area_from_dict(
        {
            "name": "f",
            "bbox": [0, 0, 100, 100],
            "map": "forest",
            "scale": 10000,
            "contour_interval_m": 5,
        }
    )
    assert sprint.vegetation_source == "lidar" and forest.vegetation_source == "pullauta"
    override = area_from_dict({"name": "s", "bbox": [0, 0, 100, 100], "vegetation": "pullauta"})
    assert override.vegetation_source == "pullauta"
    with pytest.raises(ValueError, match="vegetation"):
        area_from_dict({"name": "s", "bbox": [0, 0, 100, 100], "vegetation": "aerial"})

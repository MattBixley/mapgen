from __future__ import annotations

import pytest

from mapgen.area import area_from_dict


def test_frame_m_parsed_and_validated() -> None:
    base = {"name": "x", "bbox": [0, 0, 10, 10]}
    assert area_from_dict({**base, "frame_m": [3000, 2000]}).frame_m == (3000.0, 2000.0)
    assert area_from_dict(base).frame_m is None
    for bad in ([200, -1], [200], [200, float("nan")]):
        with pytest.raises(ValueError, match="frame_m must"):
            area_from_dict({**base, "frame_m": bad})
    with pytest.raises(ValueError, match="not both"):
        area_from_dict({**base, "frame_m": [1, 1], "frame_mm": [1, 1]})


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


def test_green_smoothing_scales_forest_only() -> None:
    from mapgen.terrain.generalise import DEFAULT_CLEANUP, scaled_cleanup

    sprint = area_from_dict({"name": "s", "bbox": [0, 0, 100, 100]})
    forest = {"name": "f", "bbox": [0, 0, 100, 100], "map": "forest", "contour_interval_m": 5}
    assert sprint.green_smoothing == 1.0
    assert area_from_dict({**forest, "scale": 10000}).green_smoothing == 4.0
    assert area_from_dict({**forest, "scale": 15000}).green_smoothing == 6.0
    assert area_from_dict({**forest, "scale": 10000}).standard.ndvd_thresholds == (-0.6, -0.1, 0.3)
    assert scaled_cleanup(1.0) is DEFAULT_CLEANUP
    big = scaled_cleanup(4.0)
    assert big.kernels_m[0] == (4.0, 4.0) and big.min_area_m2[0] == 16.0 * 16

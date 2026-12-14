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

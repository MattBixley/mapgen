"""The fetch extent covers the printed frame, and point-mode frames keep their size."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import pytest
from shapely.geometry import box

from mapgen.area import Area, area_from_dict
from mapgen.extent import data_area, data_extent, frame_envelope
from mapgen.omap.georef import georef_for_area
from mapgen.omap.surround import (
    build_surround,
    fits_paper,
    frame_polygon,
    frame_size_mm,
    usable_paper_um,
)
from mapgen.omap.symbols import load_symbol_set

FIXTURE = Path(__file__).parent / "fixtures" / "omap" / "mini_symbols.omap"

# A drawn bbox at Wanaka like mac (686 x 1225 m), declination 25.07.
MAC = {
    "name": "mac",
    "bbox": [1293286, 5048062, 1293972, 5049287],
    "declination_deg": 25.07,
    "buffer_m": 100,
}
# Dunedin, declination 26.4.
DUNEDIN = {
    "name": "dun",
    "bbox": [1407000, 4917000, 1407600, 4917900],
    "declination_deg": 26.4,
    "buffer_m": 100,
}


@dataclass(frozen=True)
class FramedArea(Area):
    """An Area with the explicit point-mode frame size the picker will save."""

    frame_mm: tuple[float, float] | None = None


@pytest.mark.parametrize("spec", [MAC, DUNEDIN])
def test_frame_is_inside_data_extent_for_rotated_frame(spec: dict[str, object]) -> None:
    area = area_from_dict(spec)
    g = georef_for_area(area)
    assert 20 < g.grivation_deg < 30  # about 25 deg
    frame = frame_polygon(area, g)
    # The old fetch extent (bbox + buffer) misses the frame's corners ...
    assert not box(*area.buffered_bbox).contains(frame)
    # ... the data extent covers all of it, with the buffer to spare.
    extent = data_extent(area, g)
    assert box(*extent).contains(frame)
    assert box(*extent).exterior.distance(frame) >= area.buffer_m - 1
    assert data_area(area, g).buffered_bbox == extent
    assert data_area(area, g).bbox == frame_envelope(area, g)
    # Without a georef, it is worked out from the area's declination.
    assert data_extent(area) == extent


def test_data_extent_needs_declination() -> None:
    with pytest.raises(ValueError, match="declination"):
        data_extent(area_from_dict({"name": "x", "bbox": [0, 0, 10, 10]}))


def test_point_mode_frame_matches_picker_size(caplog: pytest.LogCaptureFixture) -> None:
    base = area_from_dict(DUNEDIN)
    area = FramedArea(**{**base.__dict__, "frame_mm": (200.0, 150.0)})
    g = georef_for_area(area)
    assert frame_size_mm(area, g) == (200.0, 150.0)  # not 313 x 261
    assert fits_paper(area, g)
    frame = frame_polygon(area, g)
    assert frame.centroid.distance(box(*area.bbox).centroid) < 1
    assert box(*data_extent(area, g)).contains(frame)
    with caplog.at_level(logging.WARNING):
        build_surround(area, g, load_symbol_set(FIXTURE), credits="c")
    assert "larger than" not in caplog.text


def test_point_mode_frame_larger_than_paper_is_cut(caplog: pytest.LogCaptureFixture) -> None:
    base = area_from_dict(DUNEDIN)
    area = FramedArea(**{**base.__dict__, "frame_mm": (500.0, 300.0)})
    g = georef_for_area(area)
    max_w, max_h = usable_paper_um(area, landscape=True)
    assert frame_size_mm(area, g) == (max_w / 1000, max_h / 1000)
    assert not fits_paper(area, g)
    with caplog.at_level(logging.WARNING):
        build_surround(area, g, load_symbol_set(FIXTURE), credits="c")
    assert "larger than A3" in caplog.text


def test_drawn_frame_is_never_cut_to_paper(caplog: pytest.LogCaptureFixture) -> None:
    for scale in (3000, 4000):  # the ground rectangle stays put when the scale changes
        area = area_from_dict({**DUNEDIN, "frame_m": [3000, 2000], "scale": scale, "paper": "A4"})
        g = georef_for_area(area)
        frame = frame_polygon(area, g)
        assert frame.area == pytest.approx(3000 * 2000, rel=1e-4)
        assert frame.centroid.distance(box(*area.bbox).centroid) < 0.1
        assert fits_paper(area, g)
        assert box(*data_extent(area, g)).exterior.distance(frame) >= area.buffer_m - 1
        with caplog.at_level(logging.WARNING):
            build_surround(area, g, load_symbol_set(FIXTURE), credits="c")
        assert "larger than" not in caplog.text


def test_bad_frame_mm_rejected() -> None:
    area = FramedArea(**{**area_from_dict(DUNEDIN).__dict__, "frame_mm": (0.0, 10.0)})
    with pytest.raises(ValueError, match="frame_mm"):
        frame_size_mm(area, georef_for_area(area))


def test_old_point_mode_bbox_has_no_false_warning(caplog: pytest.LogCaptureFixture) -> None:
    # Older picker: bbox saved as the ground envelope of the turned full-paper frame.
    base = area_from_dict(DUNEDIN)
    framed = FramedArea(**{**base.__dict__, "frame_mm": (400.0, 261.0)})
    env = frame_polygon(framed, georef_for_area(framed)).bounds
    old = area_from_dict({**DUNEDIN, "bbox": [round(v) for v in env]})
    g = georef_for_area(old)
    assert frame_size_mm(old, g) == (400.0, 261.0)
    assert fits_paper(old, g)
    with caplog.at_level(logging.WARNING):
        build_surround(old, g, load_symbol_set(FIXTURE), credits="c")
    assert "larger than" not in caplog.text


def test_unknown_paper_is_an_error() -> None:
    area = area_from_dict({**DUNEDIN, "paper": "A5"})
    with pytest.raises(ValueError, match="unknown paper 'A5'"):
        frame_polygon(area, georef_for_area(area))

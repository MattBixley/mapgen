"""A drawn outline: area file, frame, clipping and the picker."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from shapely.geometry import Point, Polygon

from mapgen.area import Area, area_from_dict, load_area
from mapgen.extent import data_area
from mapgen.features.clean import clip_to_extent
from mapgen.features.model import MapFeature
from mapgen.omap.georef import georef_for_area
from mapgen.omap.surround import (
    NORTH_LINE_CODE,
    build_surround,
    fits_paper,
    frame_polygon,
    map_polygon,
)
from mapgen.omap.symbols import FRAME_CODE
from mapgen.web.picker import area_yaml, existing_areas, outline_for

# An L: the notch at the top right is outside the map.
L_SHAPE = [
    [1409400, 4921100],
    [1410400, 4921100],
    [1410400, 4921600],
    [1409900, 4921600],
    [1409900, 4922200],
    [1409400, 4922200],
]
IN_NOTCH = Point(1410200, 4921900)


def _area(**extra: object) -> Area:
    data = {"name": "ell", "map": "forest", "scale": 10000, "declination_deg": 26.4}
    return area_from_dict({**data, "outline": L_SHAPE, **extra})


def test_outline_sets_the_bbox_and_a_frame_round_it() -> None:
    area = _area()
    georef = georef_for_area(area)
    assert area.bbox == (1409400, 4921100, 1410400, 4922200)
    shape, frame = map_polygon(area, georef), frame_polygon(area, georef)
    assert shape.equals(Polygon(L_SHAPE))
    assert frame.buffer(0.1).contains(shape) and frame.area > shape.area
    assert fits_paper(area, georef)  # never cut to a paper size
    assert data_area(area, georef).bbox == area.bbox  # nothing beyond it is fetched


def test_only_ground_inside_the_outline_is_mapped() -> None:
    area = _area()
    ground = map_polygon(area, georef_for_area(area))
    block = MapFeature("401", Point(1409900, 4921600).buffer(300))
    out = clip_to_extent([block, MapFeature("417", IN_NOTCH)], ground)
    assert [f.symbol for f in out] == ["401"]
    assert ground.buffer(0.01).contains(out[0].geometry)


class _Symbols:
    """Knows every code; enough of a SymbolSet to lay out the surround."""

    def get(self, code: str) -> str:
        return code

    def north_line_spacing_um(self) -> int:
        return 30000


def test_north_lines_stay_inside_the_outline() -> None:
    area = _area()
    georef = georef_for_area(area)
    out = build_surround(area, georef, _Symbols())  # type: ignore[arg-type]
    lines = [f for f in out if f.symbol == NORTH_LINE_CODE]
    ground = map_polygon(area, georef).buffer(0.1)
    assert lines and all(ground.contains(f.geometry) for f in lines)
    assert sum(f.symbol == FRAME_CODE for f in out) == 1


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"outline": L_SHAPE[:2]}, "at least 3 corners"),
        ({"outline": [L_SHAPE[0], L_SHAPE[4], L_SHAPE[1], L_SHAPE[5]]}, "crosses itself"),
        ({"outline": [1, 2, 3]}, "list of"),
        ({"outline": [[0, 0], [1, float("nan")], [2, 0]]}, "must be numbers"),
        ({"frame_m": [100, 100]}, "not both"),
    ],
)
def test_bad_outlines_are_refused(extra: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _area(**extra)


def _request(**extra: object) -> dict[str, object]:
    corners = [[-45.845, 170.68], [-45.845, 170.69], [-45.838, 170.685]]
    return {"corners": corners, "map": "forest", "scale": 10000, "declination": 26.4, **extra}


def test_picker_saves_an_outline_the_build_can_load(tmp_path: Path) -> None:
    fit = outline_for(_request())
    text = area_yaml({**_request(), "name": "tri", "bbox": fit["bbox"], "outline": fit["outline"]})
    assert not {"frame_m", "frame_mm", "paper"} & set(yaml.safe_load(text))
    (tmp_path / "tri.yaml").write_text(text, encoding="utf-8")
    area = load_area(str(tmp_path / "tri.yaml"))
    assert area.outline is not None and len(area.outline) == 3
    assert fit["km2"] == pytest.approx(
        map_polygon(area, georef_for_area(area)).area / 1e6, abs=0.001
    )
    ring = existing_areas(tmp_path)[0]["ring"]
    assert len(ring) == 3  # shown as drawn, not as its frame


def test_a_hand_written_outline_needs_no_bbox(tmp_path: Path) -> None:
    path = tmp_path / "hand.yaml"
    path.write_text(yaml.safe_dump({"name": "hand", "outline": L_SHAPE}), encoding="utf-8")
    assert load_area(str(path)).bbox == (1409400, 4921100, 1410400, 4922200)

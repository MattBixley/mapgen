from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box

from mapgen.features.gaps import FLAG, LANDCOVER_SYMBOL, fill_gaps
from mapgen.features.model import MapFeature


def test_slivers_merge_into_longest_neighbour() -> None:
    frame = box(0, 0, 100, 10)
    feats = [
        MapFeature("520", box(0, 0, 50, 10)),
        MapFeature("401", box(50.5, 0, 100, 10)),  # 0.5 m sliver between them
        MapFeature("521", box(50, 9, 50.5, 10)),  # building: never absorbs
    ]
    out, rep = fill_gaps(feats, frame)
    assert rep.pieces == 1 and sum(rep.merged.values()) == 1 and rep.left_m2 == 0
    covered = sum(f.geometry.area for f in out)
    assert abs(covered - 1000) < 1e-6


def _raster(path: Path, value: int) -> Path:
    classes = np.full((20, 40), value, dtype=np.uint8)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=20,
        width=40,
        count=1,
        dtype="uint8",
        crs="EPSG:2193",
        transform=from_origin(0, 20, 1, 1),
    ) as dst:
        dst.write(classes, 1)
    return path


def test_fill_symbols_match_the_landcover_stage() -> None:
    """features.md #4: one raster class, one symbol, whichever stage draws it."""
    from mapgen.terrain.landcover import CANOPY, GRASS, PAVED, SHRUB, to_features

    big = box(0, 0, 100, 100)  # above every landcover minimum area and tree size
    for cls in (CANOPY, SHRUB, GRASS, PAVED):
        (feat,) = to_features({cls: [big]})
        assert LANDCOVER_SYMBOL[cls] == feat.symbol, cls


def test_shrub_gap_is_408_and_skipped_in_pullauta_builds(tmp_path: Path) -> None:
    from mapgen.terrain.landcover import SHRUB

    lc = _raster(tmp_path / "landcover.tif", SHRUB)
    frame = box(0, 0, 40, 20)
    feats = [MapFeature("520", box(0, 0, 20, 20))]
    out, rep = fill_gaps(feats, frame, lc)
    assert rep.filled == {"408": 1} and out[-1].symbol == "408"
    # Pullauta greens replaced the landcover shrub: a small gap goes to the neighbour.
    _out, rep = fill_gaps(feats, frame, lc, pullauta_greens=True)
    assert rep.filled == {} and rep.merged == {"520": 1}


def test_slivers_never_grow_impassable_vegetation() -> None:
    frame = box(0, 0, 100, 10)
    feats = [MapFeature("410", box(0, 0, 50, 10)), MapFeature("410", box(50.5, 0, 100, 10))]
    _out, rep = fill_gaps(feats, frame)
    assert rep.merged == {} and rep.left_m2 == pytest.approx(5)


def test_gap_sizes_scale_with_the_map() -> None:
    frame = box(0, 0, 100, 100)
    feats = [MapFeature("520", box(0, 0, 100, 60)), MapFeature("401", box(0, 60.4, 100, 100))]
    # A 40 m2 gap is a sliver at 1:4000 (50 m2) but not at 1:3000 (28 m2).
    _, rep = fill_gaps(feats, frame)
    assert sum(rep.merged.values()) == 1
    _, rep = fill_gaps(feats, frame, scale=3000)
    assert rep.merged == {} and rep.left_m2 == pytest.approx(40)


def test_large_gap_takes_landcover_class(tmp_path: Path) -> None:
    lc = tmp_path / "landcover.tif"
    classes = np.full((20, 40), 4, dtype=np.uint8)  # grass
    with rasterio.open(
        lc,
        "w",
        driver="GTiff",
        height=20,
        width=40,
        count=1,
        dtype="uint8",
        crs="EPSG:2193",
        transform=from_origin(0, 20, 1, 1),
    ) as dst:
        dst.write(classes, 1)
    frame = box(0, 0, 40, 20)
    feats = [MapFeature("520", box(0, 0, 20, 20))]
    out, rep = fill_gaps(feats, frame, lc)
    assert rep.filled == {"401": 1}
    assert out[-1].symbol == "401" and out[-1].flags == [FLAG] and out[-1].geometry.area == 400


def test_other_class_and_no_neighbour(tmp_path: Path) -> None:
    frame = box(0, 0, 40, 20)
    out, rep = fill_gaps([MapFeature("521", box(0, 0, 20, 20))], frame)
    assert rep.left_m2 == 400 and len(out) == 1  # nothing to merge into, no landcover


def test_large_gap_without_landcover_is_left_white() -> None:
    frame = box(0, 0, 100, 100)
    out, rep = fill_gaps([MapFeature("520", box(0, 0, 50, 100))], frame)
    assert rep.left_m2 == 5000 and len(out) == 1 and out[0].geometry.area == 5000


def test_clip_falls_back_when_geos_clip_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    from shapely.errors import GEOSException
    from shapely.geometry import MultiPolygon
    from shapely.geometry import box as rect

    from mapgen.features import gaps

    def broken(*_args: object) -> None:
        raise GEOSException("Invalid number of points in LinearRing found 3")

    monkeypatch.setattr(gaps, "clip_by_rect", broken)
    out = gaps._clip(rect(0, 0, 10, 10), (5.0, 5.0, 15.0, 15.0))
    assert out.equals(rect(5, 5, 10, 10))
    # A part touching the box edge leaves a line: only the polygon is kept.
    two = MultiPolygon([rect(0, 0, 10, 10), rect(20, 0, 30, 10)])
    out = gaps._clip(two, (5.0, 0.0, 20.0, 10.0))
    assert out.equals(rect(5, 0, 10, 10)) and out.boundary is not None


def test_clip_keeps_only_polygons(monkeypatch: pytest.MonkeyPatch) -> None:
    """otago-campus: clip_by_rect returned a GeometryCollection with a line,
    whose .boundary is None, and gap fill crashed on .length."""
    from shapely.geometry import GeometryCollection, LineString, box

    from mapgen.features import gaps

    mixed = GeometryCollection([box(0, 0, 1, 1), LineString([(1, 0), (1, 5)])])
    monkeypatch.setattr(gaps, "clip_by_rect", lambda g, *r: mixed)
    out = gaps._clip(box(0, 0, 5, 5), (0, 0, 1, 1))
    assert out.geom_type == "Polygon" and out.boundary is not None


def test_clip_with_no_polygon_part_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """otago-campus again: a clip with only line parts gave an empty
    collection (boundary None); _assign must skip it, not crash."""
    from shapely.geometry import LineString, box

    from mapgen.features import gaps

    monkeypatch.setattr(gaps, "clip_by_rect", lambda g, *r: LineString([(1, 0), (1, 5)]))
    assert gaps._clip(box(0, 0, 5, 5), (0, 0, 1, 1)).is_empty
    frame = box(0, 0, 20, 10)
    feats = [MapFeature("401", box(0, 0, 10, 10))]
    out, _ = gaps.fill_gaps(feats, frame)  # every neighbour clips to nothing
    assert out


def test_marsh_gets_a_ground_colour_under_its_lines() -> None:
    """ISSprOM 308: combined with a vegetation symbol to show runnability."""
    marsh, land = MapFeature("308", box(0, 0, 5, 5)), MapFeature("401", box(5, 0, 50, 5))
    frame = box(0, 0, 50, 5)
    out, _ = fill_gaps([marsh, land], frame, no_fill=frozenset({"308"}))
    assert next(x for x in out if x.symbol == "401").geometry.area == pytest.approx(250)
    out, _ = fill_gaps([marsh, land], frame)
    assert next(x for x in out if x.symbol == "401").geometry.area == pytest.approx(225)


def test_guessed_paving_is_rough_open_outside_town(tmp_path: Path) -> None:
    """Waikaia: grey ground seen only from the air is bare earth, not 501."""
    from mapgen.features.symbols import stage_codes
    from mapgen.terrain.landcover import FLAG_BARE, GRASS, PAVED, paved_as, to_features

    square = box(0, 0, 100, 100)
    guessed = to_features({PAVED: [square], GRASS: [square]})
    lc = _raster(tmp_path / "landcover.tif", PAVED)
    feats = [MapFeature("520", box(0, 0, 20, 20))]
    for map_type, symbol in (("sprint", "501.5"), ("forest", "403"), ("mtbo", "403")):
        code = stage_codes(map_type).guessed_paved
        drawn = {f.symbol: f.flags for f in paved_as(guessed, code)}
        assert set(drawn) == {"401", symbol}, map_type
        assert (drawn[symbol] == [FLAG_BARE]) == (map_type != "sprint")
        _out, rep = fill_gaps(feats, box(0, 0, 40, 20), lc, guessed_paved=code)
        assert rep.filled == {symbol: 1}, map_type

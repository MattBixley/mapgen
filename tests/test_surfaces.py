"""Paved and grass ground learned from OSM examples (mapgen.terrain.surfaces)."""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

from mapgen.features.model import MapFeature
from mapgen.terrain import landcover as lc
from mapgen.terrain import surfaces as sf

SIZE = 120
GRID = lc.Grid(from_origin(0, SIZE, 1, 1), (SIZE, SIZE))
ASPHALT, DRY_GRASS = (110, 108, 105), (150, 138, 115)


def _osm(path: Path) -> Path:
    """A street along y = 60, a car park south of it and a park north of it."""
    lines = [(LineString([(0, 60), (SIZE, 60)]), {"highway": "residential"})]
    areas = [
        (box(0, 0, SIZE, 30), {"amenity": "parking"}),
        (box(0, 70, SIZE, SIZE), {"leisure": "park"}),
        (box(100, 100, 120, 120), {"leisure": "pitch", "sport": "tennis"}),
    ]
    for layer, rows in (("lines", lines), ("polygons", areas)):
        gpd.GeoDataFrame(
            {"tags": [json.dumps(t) for _, t in rows]},
            geometry=[g for g, _ in rows],
            crs="EPSG:2193",
        ).to_file(path, layer=layer, driver="GPKG")
    return path


def _scene() -> tuple[lc.ByteArray, lc.FloatArray, sf.Imagery, np.ndarray]:
    """Paved below y = 66 (rows from 54), dry grass above, with noise."""
    rng = np.random.default_rng(1)
    paved = np.zeros(GRID.shape, dtype=bool)
    paved[SIZE - 66 :] = True
    rgb = np.where(paved[None], np.reshape(ASPHALT, (3, 1, 1)), np.reshape(DRY_GRASS, (3, 1, 1)))
    rgb = (rgb + rng.normal(0, 5, rgb.shape)).astype(np.float32)
    intensity = np.where(paved, 400, 2000) + rng.normal(0, 150, GRID.shape)
    ndsm = np.zeros(GRID.shape, dtype=np.float32)
    # The fixed limits call all of this grey ground paved.
    classes = np.full(GRID.shape, lc.PAVED, dtype=np.uint8)
    img = sf.Imagery(rgb, None, intensity.astype(np.float32))
    return classes, ndsm, img, paved


def _run(
    tmp_path: Path, classes: lc.ByteArray, ndsm: lc.FloatArray, img: sf.Imagery
) -> sf.Surfaces:
    slope = np.zeros(GRID.shape, dtype=np.float32)
    examples = sf.osm_examples(_osm(tmp_path / "osm.gpkg"), GRID)
    return sf.derive_surfaces(classes, ndsm, slope, GRID, img, examples)


def test_examples_keep_paths_and_courts_out_of_the_grass(tmp_path: Path) -> None:
    ex = sf.osm_examples(_osm(tmp_path / "osm.gpkg"), GRID)
    assert ex.paved[SIZE - 60, 50] and ex.paved[SIZE - 10, 50]
    assert ex.grass[SIZE - 90, 50] and not ex.grass[5, 110]  # the tennis court
    assert not (ex.paved & ex.grass).any()
    assert ex.street.sum() == pytest.approx(7 * SIZE, rel=0.15)


def test_dry_grass_is_told_from_asphalt(tmp_path: Path) -> None:
    classes, ndsm, img, paved = _scene()
    got = _run(tmp_path, classes, ndsm, img)
    assert got.learned
    assert ((got.classes == lc.PAVED) == paved).mean() > 0.98
    assert unary_union(got.polygons[lc.PAVED]).area == pytest.approx(paved.sum(), rel=0.03)
    # One clean piece each: no specks, no stair-steps.
    assert len(got.polygons[lc.PAVED]) == len(got.polygons[lc.GRASS]) == 1
    assert len(got.polygons[lc.PAVED][0].exterior.coords) < 40


def test_no_gaps_beside_cars_buildings_and_trees(tmp_path: Path) -> None:
    classes, ndsm, img, _ = _scene()
    street = SIZE - 60
    classes[80:90, 20:40], ndsm[80:90, 20:40] = lc.BUILDING, 5  # on the car park
    classes[70:73, 60:65], ndsm[70:73, 60:65] = lc.OTHER, 1.5  # a car
    classes[10:18, 20:28], ndsm[10:18, 20:28] = lc.CANOPY, 8  # one tree, 64 m²
    classes[street - 10 : street + 10, 80:110] = lc.CANOPY  # big crowns over the street
    ndsm[street - 10 : street + 10, 80:110] = 8
    got = _run(tmp_path, classes, ndsm, img)
    paved, grass = (unary_union(got.polygons[c]) for c in (lc.PAVED, lc.GRASS))
    assert paved.contains(box(20, SIZE - 90, 40, SIZE - 80))  # runs on under the building
    assert paved.contains(box(60, SIZE - 73, 65, SIZE - 70))
    assert grass.contains(box(20, SIZE - 18, 28, SIZE - 10))
    assert paved.contains(LineString([(75, 60), (115, 60)]).buffer(2.5))
    woods = unary_union(got.polygons[lc.CANOPY])
    assert woods.area > 200 and not woods.contains(Point(95, 60))
    assert got.classes[85, 30] == lc.BUILDING and got.classes[14, 24] == lc.CANOPY
    assert got.classes[street, 95] == lc.PAVED
    everything = [p for polys in got.polygons.values() for p in polys]
    assert unary_union(everything).area == pytest.approx(SIZE**2, rel=0.01)
    assert sum(p.area for p in everything) == pytest.approx(SIZE**2, rel=0.01)  # no overlaps


def test_too_few_examples_falls_back_to_the_fixed_limits() -> None:
    classes, ndsm, img, _ = _scene()
    classes[:40] = lc.GRASS
    none = np.zeros(GRID.shape, dtype=bool)
    slope = np.zeros(GRID.shape, dtype=np.float32)
    got = sf.derive_surfaces(classes, ndsm, slope, GRID, img, sf.Examples(none, none, none))
    assert not got.learned
    assert got.classes[10, 10] == lc.GRASS and got.classes[100, 10] == lc.PAVED


def test_examples_that_look_alike_are_not_trusted() -> None:
    noise = np.random.default_rng(2).normal(0, 1, (2, SIZE, SIZE)).astype(np.float32)
    top = np.zeros(GRID.shape, dtype=bool)
    top[:60] = True
    assert sf.fit_paved(noise, top, ~top) is None


@pytest.mark.parametrize(
    ("tags", "half"),
    [
        ({"highway": "residential"}, 3.5),
        ({"highway": "secondary", "width": "14"}, 7.0),
        ({"highway": "tertiary", "lanes": "4"}, 6.0),
        ({"highway": "tertiary", "width": "narrow"}, 4.0),
        ({"highway": "residential", "surface": "gravel"}, None),
        ({"highway": "secondary", "tunnel": "yes"}, None),
        ({"highway": "footway"}, None),
    ],
)
def test_half_width(tags: dict[str, str], half: float | None) -> None:
    assert sf.half_width(tags) == half


def test_untagged_pitch_follows_the_ground(tmp_path: Path) -> None:
    classes = np.full(GRID.shape, lc.GRASS, dtype=np.uint8)
    classes[:, 60:] = lc.PAVED
    tif = tmp_path / "lc.tif"
    with rasterio.open(
        tif, "w", driver="GTiff", width=SIZE, height=SIZE, count=1, dtype="uint8",
        crs="EPSG:2193", transform=GRID.transform,
    ) as dst:  # fmt: skip
        dst.write(classes, 1)
    pitch = {"leisure": "pitch"}
    feats = [
        MapFeature("401", box(10, 10, 40, 40), dict(pitch)),
        MapFeature("401", box(70, 10, 100, 40), dict(pitch)),
        MapFeature("401", box(70, 50, 100, 80), pitch | {"surface": "grass"}),
    ]
    assert [f.symbol for f in sf.pitches_by_ground(feats, tif)] == ["401", "501.5", "401"]
    assert sf.pitches_by_ground(feats, None) is feats


def test_sprint_rules_keep_the_tags_the_pitch_check_reads() -> None:
    """Rules drop OSM tags by default, which would switch pitches_by_ground off."""
    from mapgen.features.rules import classify, load_rules
    from mapgen.resources import RULES_DIR

    rules = load_rules(RULES_DIR / "issprom2019.yaml")
    rows = [
        ({"tags": json.dumps(tags)}, box(0, 0, 20, 20))
        for tags in ({"leisure": "pitch"}, {"leisure": "pitch", "surface": "grass"})
    ]
    feats, _ = classify(rules, "osm", "polygons", rows)
    assert [f.symbol for f in feats] == ["401", "401"]
    assert [f.tags.get("leisure") for f in feats] == ["pitch", "pitch"]
    assert ["surface" in f.tags for f in feats] == [False, True]


def test_no_surfacer_without_osm(tmp_path: Path) -> None:
    assert sf.sprint_surfacer(None, None) is None
    assert sf.sprint_surfacer(tmp_path / "none.gpkg", None) is None

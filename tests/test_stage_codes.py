"""Per-standard symbol groups (features/symbols.StageCodes): forest maps test the
ISOM 2017-2 codes the forest rules emit, not only the ISSprOM ones (review B4, B7)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import LineString, Point, box

from mapgen.features.clean import (
    drop_duplicate_cliffs,
    drop_duplicate_points,
    narrow_passages,
    simplify_no_entry,
)
from mapgen.features.compliance import check_compliance
from mapgen.features.merge import add_greens, merge_landcover
from mapgen.features.model import MapFeature
from mapgen.features.symbols import FOREST_CODES, SPRINT_CODES, stage_codes
from mapgen.terrain.barriers import cliffs_to_retaining_walls, detect_barriers


def osm(symbol: str, geom: object) -> MapFeature:
    return MapFeature(symbol, geom, {"source": "osm"}, [])


def test_stage_codes_by_map_type() -> None:
    assert stage_codes("sprint") is SPRINT_CODES and stage_codes("forest") is FOREST_CODES
    # Every sprint stage code stays in the forest groups (stages emit them on
    # both), except where ISOM gives the code another meaning.
    for name in ("road_lines", "mapped_barriers", "edges", "rock_edges"):
        assert getattr(SPRINT_CODES, name) <= getattr(FOREST_CODES, name), name
    # Screens such as marsh are printed over the vegetation in ISOM.
    assert SPRINT_CODES.green_blockers - FOREST_CODES.green_blockers == {"210", "308"}
    assert {"502", "503", "504", "509"} <= FOREST_CODES.road_lines
    assert {"509", "103"} <= FOREST_CODES.keep_in_no_entry


def test_isom_fight_is_passable() -> None:
    """B7: ISOM 410 is fight (passable); 411 is impassable."""
    pair = [osm("410", box(0, 0, 10, 10)), osm("410", box(11, 0, 20, 10))]
    assert narrow_passages(pair, scale=4000) == []  # ISSprOM 2019-2: fight too
    assert narrow_passages(pair, scale=4000, codes=FOREST_CODES) == []
    walls = [osm("411", box(0, 0, 10, 10)), osm("411", box(11, 0, 20, 10))]
    assert len(narrow_passages(walls, scale=4000, codes=FOREST_CODES)) == 1
    assert len(narrow_passages(walls, scale=4000)) == 1


def test_forest_codes_in_clean_and_merge() -> None:
    # A lidar cliff along an ISOM wall (513) is a duplicate.
    wall = osm("513", LineString([(0, 0), (20, 0)]))
    cliff = MapFeature("201", LineString([(1, 1), (19, 1)]), {"source": "terrain"})
    assert drop_duplicate_cliffs([wall, cliff], codes=FOREST_CODES) == [wall]
    assert drop_duplicate_cliffs([wall, cliff]) == [wall, cliff]  # sprint has no 513
    # Railway (509) and form lines (103) stay inside 520.
    lot = osm("520", box(0, 0, 50, 50))
    rail = osm("509", LineString([(5, 25), (45, 25)]))
    form = osm("103", LineString([(5, 30), (45, 30)]))
    kept = simplify_no_entry([lot, rail, form], codes=FOREST_CODES)
    assert [x.symbol for x in kept] == ["520", "509", "103"]
    # Green is cut out of an ISOM out-of-bounds area (709).
    oob = osm("709", box(0, 0, 10, 10))
    green = MapFeature("406", box(0, 0, 20, 10), {"source": "lidar"}, [])
    out = add_greens([oob], [green], min_area_m2=1.0, codes=FOREST_CODES)
    assert next(x for x in out if x.symbol == "406").geometry.area == 100.0


def test_forest_codes_in_barriers(tmp_path: Path) -> None:
    house = MapFeature("521", box(0, 0, 10, 10))
    wall = osm("513", LineString([(0, 14), (10, 14)]))
    along = MapFeature("202", LineString([(0, 14.5), (10, 14.5)]), {"source": "terrain"})
    assert cliffs_to_retaining_walls([house, wall, along], codes=FOREST_CODES) == [house, wall]
    # A forest road (503) suppresses the lidar "wall" of parked cars beside it.
    h = np.zeros((60, 60), dtype=np.float32)
    h[10, 5:45] = 1.8
    lc = np.full((60, 60), 4, dtype=np.uint8)
    paths = []
    for name, data, dtype in (("ndsm", h, "float32"), ("landcover", lc, "uint8")):
        path = tmp_path / f"{name}.tif"
        with rasterio.open(
            path, "w", driver="GTiff", height=60, width=60, count=1, dtype=dtype,
            crs="EPSG:2193", transform=from_origin(0, 60, 1, 1),
        ) as dst:  # fmt: skip
            dst.write(data, 1)
        paths.append(path)
    road = osm("503", LineString([(0, 49.5), (60, 49.5)]))
    ndsm, land = paths
    assert [f.symbol for f in detect_barriers(ndsm, land, [road])] == ["515"]
    assert detect_barriers(ndsm, land, [road], codes=FOREST_CODES) == []


def test_isom_compliance_checks_stage_codes() -> None:
    """Stage codes (501.5 paved, 513.2 retaining wall) get their ISOM minimums."""
    paved = MapFeature("501.5", box(0, 0, 5, 5), {"source": "landcover"}, [])
    step = MapFeature("513.2", LineString([(100, 0), (105, 0)]), {"source": "terrain"}, [])
    out, report = check_compliance([paved, step], 10000, map_type="forest")
    assert out == [] and report.dropped == {"501.5": 1, "513.2": 1}


def test_forest_passages_beside_cliffs_and_boulders() -> None:
    """ISOM 2.11.3: 0.4 mm (6 m) passages, 0.25 mm beside 201, 0.15 mm beside 206."""

    def found(symbol: str, gap: float) -> int:
        house = osm("521", box(0, 0, 10, 10))
        other = osm(symbol, box(10 + gap, 0, 30, 10))
        return len(narrow_passages([house, other], scale=15000, codes=FOREST_CODES))

    assert (found("520", 5), found("520", 6.5)) == (1, 0)
    assert (found("201", 3.5), found("201", 5)) == (1, 0)
    assert (found("206", 2), found("206", 3)) == (1, 0)


def test_forest_marsh_and_stones_keep_the_vegetation_under_them() -> None:
    """ISOM 308 and 2.11.4: combined with green and yellow; never with paved or water."""
    big = box(0, 0, 100, 100)
    green = MapFeature("406", big, {"source": "pullauta"}, [])
    grass = MapFeature("401", big, {"source": "landcover"}, [])
    paved = MapFeature("501.5", big, {"source": "landcover"}, [])
    for symbol in ("308", "210", "523"):
        screen = [osm(symbol, big)]
        out = add_greens(screen, [green], scale=15000, codes=FOREST_CODES)
        assert [x.symbol for x in out] == [symbol, "406"]
        over = FOREST_CODES.overlays
        out = merge_landcover(screen, [grass, paved], scale=15000, overlays=over)
        assert [x.symbol for x in out] == [symbol, "401"]
        assert merge_landcover(screen, [grass], scale=15000) == screen  # sprint
    # Uncrossable marsh still blocks green.
    assert len(add_greens([osm("307", big)], [green], scale=15000, codes=FOREST_CODES)) == 1


def test_topo50_points_give_way_to_better_sources() -> None:
    trig = MapFeature("526", Point(0, 0), {"source": "osm"}, [])
    near, far, other = (
        MapFeature(symbol, Point(x, 0), {"source": "lds"}, [])
        for symbol, x in (("526", 20), ("526", 40), ("311", 5))
    )
    assert drop_duplicate_points([trig, near, far, other]) == [trig, far, other]

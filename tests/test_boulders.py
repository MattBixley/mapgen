from __future__ import annotations

import pytest
from shapely.geometry import LineString, Point, box

from mapgen.features.model import MapFeature
from mapgen.terrain.boulders import boulder_symbol, thin_boulders, walls_to_boulders


@pytest.mark.parametrize(
    ("height", "forest", "sprint"),
    [(1.0, "204", "204"), (1.5, "204.5", "204"), (1.9, "204.5", "204"), (2.0, "205", "205")],
)
def test_symbol_by_height(height: float, forest: str, sprint: str) -> None:
    assert boulder_symbol(height, forest=True) == forest
    assert boulder_symbol(height, forest=False) == sprint


def _wall(*xy: tuple[float, float], source: str = "lidar") -> MapFeature:
    tags = {"source": source, "height_m": "1.2", "top_m": "1.7"}
    return MapFeature("513.1", LineString(xy), tags, ["wall?"])


def test_small_walls_in_the_open_become_boulders() -> None:
    (rock,) = walls_to_boulders([_wall((0, 0), (8, 0), (8, 8))], scale=15000, forest=True)
    assert rock.symbol == "204.5" and rock.geometry.geom_type == "Point"
    assert rock.tags["height_m"] == "1.7" and "boulder" in rock.flags[0]
    (rock,) = walls_to_boulders([_wall((0, 0), (8, 0))], scale=4000, forest=False)
    assert rock.symbol == "204"


def test_real_walls_stay_walls() -> None:
    pieces = [_wall((x, 0), (x + 9, 0)) for x in (0, 10, 20)]  # one wall in three pieces
    assert walls_to_boulders(pieces, scale=15000, forest=True) == pieces
    garden = [_wall((0, 0), (9, 0)), MapFeature("521", box(0, 20, 10, 30))]
    assert walls_to_boulders(garden, scale=15000, forest=True) == garden
    osm = [_wall((0, 0), (9, 0), source="osm")]
    assert walls_to_boulders(osm, scale=15000, forest=True) == osm


def _boulder(x: float, symbol: str, source: str, height: str = "") -> MapFeature:
    return MapFeature(symbol, Point(x, 0), {"source": source, "height_m": height}, [])


def test_overlapping_lidar_boulders_keep_the_highest() -> None:
    low, high = _boulder(0, "204", "lidar", "1.2"), _boulder(4, "205", "lidar-rock", "2.4")
    apart = _boulder(20, "204", "lidar", "1.1")
    assert thin_boulders([low, high, apart], scale=15000) == [high, apart]
    assert thin_boulders([low, high, apart], scale=4000) == [low, high, apart]  # 1.6 m symbol


def test_mapped_boulders_stay() -> None:
    osm = [_boulder(0, "204", "osm"), _boulder(1, "204", "osm")]
    assert thin_boulders([_boulder(2, "205", "lidar", "2.5"), *osm], scale=15000) == osm

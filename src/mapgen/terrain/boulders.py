"""Boulder symbols from lidar: which detections are boulders, and how big.

The barrier detector (barriers.py) traces everything narrow that stands
0.5-2.5 m above ground, so a rock in open ground comes out as a short,
crooked "wall". Those lines become points here. Boulders are 204, 204.5 or
205 by height. ISSprOM has no 204.5, so sprint maps only get 204 and 205.
"""

from __future__ import annotations

import math

from shapely import STRtree
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from mapgen.features.model import MapFeature
from mapgen.features.symbols import ground_m

BOULDER_SYMBOLS = frozenset({"204", "204.5", "205"})
LIDAR_WALLS = frozenset({"513.1", "515"})
LIDAR_BOULDER_SOURCES = frozenset({"lidar", "lidar-rock"})
ROCK_FLAG = "lidar: boulder (204/205), or a bush? height in height_m"

# ISOM 2017-2: a boulder is over 1 m high, a large boulder over 2 m. 204.5 is
# for sizes in between.
MEDIUM_M = 1.5
LARGE_M = 2.0

# Walls stand near houses, or run on. Tuned on tekapo and mtiron.
HOUSE_M = 30.0
MAX_ROCK_M = 21.0  # ISOM's shortest isolated wall: 1.4 mm at 1:15 000
TOUCH_M = 3.0  # gaps between the pieces of one wall

FOOTPRINT_MM = 0.4  # 204 symbol diameter: closer boulders would overlap


def boulder_symbol(height_m: float, *, forest: bool) -> str:
    """204, 204.5 (forest maps only) or 205, by height above the ground."""
    if height_m >= LARGE_M:
        return "205"
    return "204.5" if forest and height_m >= MEDIUM_M else "204"


def walls_to_boulders(features: list[MapFeature], *, scale: int, forest: bool) -> list[MapFeature]:
    """Lidar walls that are rocks become boulder points, one per traced line.

    Lines that touch are judged together, so a wall traced in short pieces
    stays a wall: only a group that fits in ``MAX_ROCK_M`` and has no house
    near it is rock. Runs after the compliance stage, which has already
    dropped short isolated lines: those are more often bushes than rocks."""
    walls = [
        i
        for i, f in enumerate(features)
        if f.symbol in LIDAR_WALLS and f.tags.get("source") == "lidar"
    ]
    if not walls:
        return thin_boulders(features, scale=scale)
    houses = STRtree([f.geometry for f in features if f.symbol == "521"])
    out = list(features)
    for group in _touching([features[i].geometry for i in walls]):
        shape = unary_union([features[walls[k]].geometry for k in group])
        if _extent(shape) >= MAX_ROCK_M:
            continue
        if len(houses.query(shape, predicate="dwithin", distance=HOUSE_M)):
            continue
        for k in group:
            f = features[walls[k]]
            height = f.tags.get("top_m", f.tags["height_m"])
            out[walls[k]] = MapFeature(
                boulder_symbol(float(height), forest=forest),
                f.geometry.centroid,
                {"source": "lidar", "height_m": height},
                [ROCK_FLAG],
            )
    return thin_boulders(out, scale=scale)


def _touching(lines: list[BaseGeometry]) -> list[list[int]]:
    """Indices of ``lines`` in groups that lie within ``TOUCH_M`` of each other."""
    tree = STRtree(lines)
    left = set(range(len(lines)))
    groups = []
    while left:
        todo = [left.pop()]
        group = []
        while todo:
            k = todo.pop()
            group.append(k)
            near = tree.query(lines[k], predicate="dwithin", distance=TOUCH_M)
            new = left.intersection(int(n) for n in near)
            left -= new
            todo += new
        groups.append(group)
    return groups


def _extent(shape: BaseGeometry) -> float:
    minx, miny, maxx, maxy = shape.bounds
    return math.hypot(maxx - minx, maxy - miny)


def thin_boulders(features: list[MapFeature], *, scale: int) -> list[MapFeature]:
    """Drop lidar boulders whose symbol would overlap a higher or mapped one.

    One rock can give several traced lines, and both lidar detectors can find
    it. Boulders from other sources always stay."""
    ids = [i for i, f in enumerate(features) if f.symbol in BOULDER_SYMBOLS]
    if len(ids) < 2:
        return features

    def rank(i: int) -> tuple[bool, float]:
        f = features[i]
        return _from_lidar(f), -float(f.tags.get("height_m", 0) or 0) if _from_lidar(f) else 0.0

    ids.sort(key=rank)
    points = [features[i].geometry for i in ids]
    tree = STRtree(points)
    distance = ground_m(FOOTPRINT_MM, scale)
    dropped: set[int] = set()
    for k, i in enumerate(ids):
        near = tree.query(points[k], predicate="dwithin", distance=distance)
        if _from_lidar(features[i]) and any(j < k and ids[j] not in dropped for j in near):
            dropped.add(i)
    return [f for i, f in enumerate(features) if i not in dropped]


def _from_lidar(f: MapFeature) -> bool:
    return f.tags.get("source") in LIDAR_BOULDER_SOURCES

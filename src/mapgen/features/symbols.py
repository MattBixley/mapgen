"""Symbol groups shared by the feature stages, and paper-to-ground units.

Every set that decides how one stage treats another stage's output lives
here, so clean, merge, barriers, rock and gap fill agree on what is
uncrossable, what may grow over unknown ground and what blocks green
vegetation.

The stages emit ISSprOM codes (513.1, 513.2, 410.1, 501.5 ...) on every map,
but the forest rules emit ISOM 2017-2 codes (502-507, 509, 513, 410.4, 709 ...).
``StageCodes`` holds each group per standard: the forest groups add the ISOM
equivalents of the sprint codes, and differ where a code means something else
in ISOM (410 is passable "fight" there, 411 impassable). Pick them with
``stage_codes(area.map)``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

DEFAULT_SCALE = 4000

# Sources whose lines are derived from lidar: "terrain" (pullauta cliffs and
# the 513.2 retaining walls converted from them), "lidar" (barriers.py) and
# "lidar-rock" (rock.py steep rock faces).
LIDAR_SOURCES = frozenset({"terrain", "lidar", "lidar-rock"})

WATER = frozenset({"301", "302", "303"})

# A runner cannot cross these: narrow gaps between them are legibility problems.
# Not 410: ISSprOM 2019-2 renamed it "fight" (barely passable) and gave hedges and
# other vegetation that shall not be crossed their own symbol, 411. 410.1 is the
# stage code for hedge lines, written as 411.1 (pipeline.sprint_lines).
UNCROSSABLE = frozenset(
    {"521", "515", "518", "520", "411", "410.1", "301", "201", "714", "529", "307"}
)

# Ground-cover areas a gap sliver may be merged into. Not 410: impassable
# vegetation must not grow over unknown ground. Not buildings, water or canopies.
ABSORBERS = frozenset({"520", "401", "402", "403", "404", "405", "406", "408", "210", "213", "214"})

# Green vegetation never covers these: buildings, canopies, water, construction,
# sand, stony ground, rock and marsh (paved 501.x is tested by prefix). Not 520:
# green stays under private land in the draft so the field check can choose.
GREEN_BLOCKERS = frozenset(
    {"521", "522", "301", "302", "714", "210", "213", "214", "307", "308", "411"}
)

# Line patterns with no ground colour: ISSprOM 308 and 310 shall be combined with
# a vegetation symbol, so the gap fill gives the ground under them one.
MARSH_PATTERNS = frozenset({"308", "310"})

# Street and rail centrelines the rules produce (ISSprOM 2019-2 line footprints),
# where parked cars and kerbs look like walls to the lidar barrier detector
# (review features.md #12: 501.10 is an area and 501.20 does not exist).
# Footpaths (501.6/501.7) are left out on purpose: real walls and fences run along them.
ROAD_LINES = frozenset({"501.8", "501.9", "501.16", "501.17", "501.18", "501.19", "509.1", "509.2"})

# Mapped walls, fences and hedges: a lidar barrier or small cliff along one is a duplicate.
MAPPED_BARRIERS = frozenset({"513.1", "513.2", "515", "516", "518", "410.1"})

# Mapped man-made edges that lidar also sees as cliffs (clean.drop_duplicate_cliffs).
EDGE_SYMBOLS = frozenset({"521", "515", "513.1", "513.2", "518", "516", "522", "532.6"})

# Existing cliffs, walls and banks a lidar rock face may duplicate (terrain/rock.py).
ROCK_EDGES = frozenset({"201", "202", "513.1", "513.2", "515", "104"})

# Kept inside 520 (IOF sprint best practice): every building (521), railways,
# water (301/302), prominent trees (417), contours (101/102), impassable
# cliffs (201) and the map surround. Green vegetation is kept too, so the
# draft shows both and the field check decides which stays. Everything else
# there is left out, including knolls, depressions and passable rock (202).
GREENS = frozenset({"406", "408", "410"})
KEEP_IN_NO_ENTRY = (
    frozenset(
        {"520", "521", "509.1", "509.2", "301", "302", "417", "101", "102", "201", "601", "900"}
    )
    | GREENS
)


@dataclass(frozen=True)
class StageCodes:
    """The symbol groups above, for one mapping standard."""

    uncrossable: frozenset[str]
    green_blockers: frozenset[str]
    road_lines: frozenset[str]
    mapped_barriers: frozenset[str]
    edges: frozenset[str]
    rock_edges: frozenset[str]
    keep_in_no_entry: frozenset[str]
    no_fill: frozenset[str] = frozenset()  # areas that still need a ground symbol
    forest: bool = False  # ISOM 2017-2; has symbols ISSprOM lacks, such as 204.5
    # Screens printed over a ground cover (dots, triangles, blue lines): the
    # yellows and greens below them stay, so they show runnability and openness.
    overlays: frozenset[str] = frozenset()
    # Minimum passage (paper mm) beside a symbol, where it differs from
    # clean.MIN_PASSAGE_MM.
    passage_mm: Mapping[str, float] = field(default_factory=dict)
    # Symbol for ground that only the aerial photo and lidar call paved (low,
    # flat and grey); None keeps it paved. Mapped paved areas are not affected.
    guessed_paved: str | None = None


SPRINT_CODES = StageCodes(
    uncrossable=UNCROSSABLE,
    green_blockers=GREEN_BLOCKERS,
    road_lines=ROAD_LINES,
    mapped_barriers=MAPPED_BARRIERS,
    edges=EDGE_SYMBOLS,
    rock_edges=ROCK_EDGES,
    keep_in_no_entry=KEEP_IN_NO_ENTRY,
    no_fill=MARSH_PATTERNS,
)

# ISOM 2017-2 (2.11.4 and the texts of 308 and 310): broken ground, boulder
# fields, stony ground and crossable marsh are combined with the vegetation or
# open land under them; a ruin (523) is only an outline. Not 209 (never on 401)
# or 307 (never on green).
ISOM_OVERLAYS = frozenset({"113", "114", "208", "210", "211", "212", "308", "310", "523"})

# ISOM 2017-2: the stage codes stay (the writer aliases them), plus what the
# forest rules emit: 502/503/504 roads, 509 railway, 513 wall, 410.4 hedge,
# 532 stairway, 709 out-of-bounds (for ISSprOM 714), 103 form lines.
# Uncrossable: 410 is "fight" (passable) in ISOM, 411 impassable vegetation,
# and a 410.1 stage hedge becomes 410.4 "fight, minimum width". Passages are
# 0.4 mm, but 0.25 mm beside an impassable cliff (201) and 0.15 mm beside a
# gigantic boulder (206) (ISOM 2.11.3, 201, 206).
FOREST_CODES = StageCodes(
    uncrossable=(UNCROSSABLE - {"410", "410.1"}) | {"206", "411", "709"},
    green_blockers=(GREEN_BLOCKERS - ISOM_OVERLAYS) | {"709"},
    road_lines=ROAD_LINES | {"502", "503", "504", "509"},
    mapped_barriers=MAPPED_BARRIERS | {"513", "410.4"},
    edges=EDGE_SYMBOLS | {"513", "532"},
    rock_edges=ROCK_EDGES | {"513"},
    keep_in_no_entry=KEEP_IN_NO_ENTRY | {"509", "103"},
    forest=True,
    overlays=ISOM_OVERLAYS,
    passage_mm={"201": 0.25, "206": 0.15},
    guessed_paved="403",  # out of town, grey ground is bare earth or gravel
)

# ISMTBOM 2022: the ISOM groups, plus its track and path lines (815-822). Tracks
# stay inside 520, which is cut along them instead (features/mtbo.py).
MTBO_TRACKS = frozenset({"815", "816", "817", "818", "819", "820", "821", "822"})
MTBO_CODES = replace(
    FOREST_CODES,
    road_lines=FOREST_CODES.road_lines | MTBO_TRACKS,
    mapped_barriers=FOREST_CODES.mapped_barriers | {"410"},  # a hedge line in ISMTBOM
    keep_in_no_entry=FOREST_CODES.keep_in_no_entry | MTBO_TRACKS | {"502"},
    passage_mm={},  # the narrower ISOM passages beside 201 and 206 are ISOM's own
)

STAGE_CODES: dict[str, StageCodes] = {
    "sprint": SPRINT_CODES,
    "forest": FOREST_CODES,
    "mtbo": MTBO_CODES,
}


def stage_codes(map_type: str) -> StageCodes:
    """The symbol groups for an area's map type (Area.map)."""
    return STAGE_CODES[map_type]


def ground_m(paper_mm: float, scale: int = DEFAULT_SCALE) -> float:
    """Ground metres for a length on paper: 1 mm is scale/1000 m."""
    return paper_mm * scale / 1000


def ground_m2(paper_mm2: float, scale: int = DEFAULT_SCALE) -> float:
    """Ground square metres for an area on paper."""
    return paper_mm2 * (scale / 1000) ** 2

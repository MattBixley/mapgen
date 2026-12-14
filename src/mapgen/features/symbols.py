"""ISSprOM symbol groups shared by the feature stages, and paper-to-ground units.

Every set that decides how one stage treats another stage's output lives
here, so clean, merge and gap fill agree on what is uncrossable, what may
grow over unknown ground and what blocks green vegetation.
"""

from __future__ import annotations

DEFAULT_SCALE = 4000

# Sources whose lines are derived from lidar: "terrain" (pullauta cliffs and
# the 513.2 retaining walls converted from them) and "lidar" (barriers.py).
LIDAR_SOURCES = frozenset({"terrain", "lidar"})

WATER = frozenset({"301", "302", "303"})

# A runner cannot cross these: narrow gaps between them are legibility problems.
UNCROSSABLE = frozenset(
    {"521", "515", "518", "520", "410", "410.1", "301", "201", "714", "529", "307"}
)

# Ground-cover areas a gap sliver may be merged into. Not 410: impassable
# vegetation must not grow over unknown ground. Not buildings, water or canopies.
ABSORBERS = frozenset({"520", "401", "402", "403", "404", "405", "406", "408", "210", "213", "214"})

# Green vegetation never covers these: buildings, canopies, water, construction,
# sand, stony ground, rock and marsh (paved 501.x is tested by prefix). Not 520:
# green stays under private land in the draft so the field check can choose.
GREEN_BLOCKERS = frozenset({"521", "522", "301", "302", "714", "210", "213", "214", "307", "308"})

# Street and rail centrelines the rules produce (ISSprOM 2019-2 line footprints).
# barriers.py should use this set for its road clearance (features.md #12).
ROAD_LINES = frozenset({"501.8", "501.9", "501.16", "501.17", "501.18", "501.19", "509.1", "509.2"})


def ground_m(paper_mm: float, scale: int = DEFAULT_SCALE) -> float:
    """Ground metres for a length on paper: 1 mm is scale/1000 m."""
    return paper_mm * scale / 1000


def ground_m2(paper_mm2: float, scale: int = DEFAULT_SCALE) -> float:
    """Ground square metres for an area on paper."""
    return paper_mm2 * (scale / 1000) ** 2

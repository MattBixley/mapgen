"""Track width, rideability and bike access for MTBO maps (ISMTBOM 2022, 4.1).

ISMTBOM draws a road, track or path by two things: whether riders can pass each
other (track, about 1.8 m or wider since Revision 3; else path) and how fast it
rides compared with a hard smooth surface (fast 75-100 %, medium 50-75 %, slow
25-50 %, very slow 0-25 %). No New Zealand source records that speed, so this
module estimates it from tags and grades and says what it used:

    mapgen:ride        "track-fast" ... "path-very-slow", "road" or "none"
    mapgen:ride-basis  the evidence, e.g. "surface=gravel, tracktype=grade3"
    mapgen:ride-data   "estimated" from tags, or "default" (nothing recorded)
    mapgen:width-data  "tagged", or "default" (from the type of way)
    mapgen:bike        "yes", "no", "dismount" or "unknown"
    mapgen:oneway      "forward" or "backward" (against the drawing direction)

The rules file (rules/ismtbom2022.yaml) turns these into symbols and flags. With
several kinds of evidence the slowest wins: one bad property slows the rider.
Without any, the speed is "medium", a neutral middle value, flagged as a default.
The reasoning behind each value is in docs/research/ismtbom2022-review.md.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

from mapgen.features.rules import row_properties

SPEEDS = ("fast", "medium", "slow", "very-slow")
FAST, MEDIUM, SLOW, VERY_SLOW = range(4)
TRACK_WIDTH_M = 1.8  # Revision 3 (April 2024); 1.5 m in the 2022 original
NEUTRAL = MEDIUM

# OSM values -> speed band. Unlisted values are no evidence.
SMOOTHNESS = {
    "excellent": FAST, "good": FAST, "intermediate": MEDIUM, "bad": MEDIUM,
    "very_bad": SLOW, "horrible": SLOW, "very_horrible": VERY_SLOW, "impassable": VERY_SLOW,
}  # fmt: skip
TRACKTYPE = {
    "grade1": FAST, "grade2": FAST, "grade3": MEDIUM, "grade4": SLOW, "grade5": SLOW,
}  # fmt: skip
PAVED = frozenset(
    {"asphalt", "paved", "concrete", "chipseal", "paving_stones", "concrete:plates"}
    | {"concrete:lanes", "sett", "metal"}
)
SURFACE = dict.fromkeys(PAVED, FAST) | {
    "compacted": FAST, "fine_gravel": FAST,
    "gravel": MEDIUM, "unpaved": MEDIUM, "dirt": MEDIUM, "earth": MEDIUM, "ground": MEDIUM,
    "clay": MEDIUM, "wood": MEDIUM, "cobblestone": MEDIUM, "unhewn_cobblestone": MEDIUM,
    "grass": SLOW, "woodchips": SLOW, "pebblestone": SLOW, "rock": SLOW, "stone": SLOW,
    "sand": VERY_SLOW, "mud": VERY_SLOW, "stepping_stones": VERY_SLOW,
}  # fmt: skip
# Singletrail scale S0-S6 and IMBA grades 0-4: difficulty, used as a proxy for speed.
MTB_SCALE = {0: MEDIUM, 1: MEDIUM, 2: SLOW, 3: VERY_SLOW, 4: VERY_SLOW, 5: VERY_SLOW, 6: VERY_SLOW}
MTB_IMBA = {0: FAST, 1: MEDIUM, 2: MEDIUM, 3: SLOW, 4: VERY_SLOW}
VISIBILITY = {"bad": SLOW, "horrible": VERY_SLOW, "no": VERY_SLOW}
SAC_SCALE = {
    "mountain_hiking": SLOW, "demanding_mountain_hiking": VERY_SLOW,
    "alpine_hiking": VERY_SLOW, "demanding_alpine_hiking": VERY_SLOW,
    "difficult_alpine_hiking": VERY_SLOW,
}  # fmt: skip
# DOC mountain bike grades 1 (easiest) to 6 (extreme), doc.govt.nz/mtb-grades.
DOC_GRADE = {1: FAST, 2: MEDIUM, 3: MEDIUM, 4: SLOW, 5: VERY_SLOW, 6: VERY_SLOW}
# DOC track category, how far the track is formed; used without a bike grade.
DOC_CATEGORY = {
    "cycle_track": MEDIUM, "great_walk": MEDIUM, "short_walk": MEDIUM, "walking_track": MEDIUM,
    "easy_tramping_track": SLOW, "tramping_track": VERY_SLOW, "route": VERY_SLOW,
}  # fmt: skip

ROADS = frozenset(
    {"motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential"}
    | {"living_street", "motorway_link", "trunk_link", "primary_link", "secondary_link"}
    | {"tertiary_link"}
)
WIDE_WAYS = frozenset({"track", "service", "cycleway", "pedestrian"})  # tracks unless tagged
PATHS = frozenset({"path", "footway", "bridleway"})
NO = frozenset({"no", "private"})
YES = frozenset({"yes", "designated", "permissive", "official", "destination"})


def _metres(value: str) -> float | None:
    """'1.5', '1.5 m' or '1,5' in metres; anything else is unknown."""
    found = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*m?\s*", value)
    return float(found[1].replace(",", ".")) if found else None


def _grade(value: str) -> int | None:
    """The leading digit of 'S2', '2+', '2' or 'Grade 3'."""
    found = re.search(r"\d", value)
    return int(found[0]) if found else None


def _tag_speeds(tags: Mapping[str, str]) -> dict[str, int]:
    """{"key=value": speed band} for every OSM tag that says something about speed."""
    found: dict[str, int] = {}
    for key, table in (
        ("smoothness", SMOOTHNESS),
        ("tracktype", TRACKTYPE),
        ("surface", SURFACE),
        ("trail_visibility", VISIBILITY),
        ("sac_scale", SAC_SCALE),
    ):
        value = tags.get(key, "")
        if value in table:
            found[f"{key}={value}"] = table[value]
    for key, grades in (("mtb:scale", MTB_SCALE), ("mtb:scale:imba", MTB_IMBA)):
        grade = _grade(tags.get(key, ""))
        if grade in grades:
            found[f"{key}={tags[key]}"] = grades[grade]
    return found


def bike_access(tags: Mapping[str, str]) -> str:
    """yes, no, dismount or unknown, from the most specific OSM tag set."""
    for key in ("bicycle", "vehicle", "access"):
        value = tags.get(key, "")
        if key == "bicycle" and value == "dismount":
            return "dismount"
        if value in NO:
            return "no"
        if value in YES:
            return "yes" if key == "bicycle" else "unknown"
    return "no" if tags.get("highway") in ("motorway", "motorway_link") else "unknown"


def one_way(tags: Mapping[str, str]) -> str:
    """forward, backward or empty: the bicycle tag first, then oneway."""
    value = tags.get("oneway:bicycle") or tags.get("oneway", "")
    if value in ("yes", "true", "1"):
        return "forward"
    return "backward" if value in ("-1", "reverse") else ""


def _result(wide: bool, speeds: dict[str, int], default: int = NEUTRAL) -> dict[str, str]:
    speed = max(speeds.values()) if speeds else default
    return {
        "mapgen:ride": f"{'track' if wide else 'path'}-{SPEEDS[speed]}",
        "mapgen:ride-basis": ", ".join(speeds) or "nothing recorded",
        "mapgen:ride-data": "estimated" if speeds else "default",
    }


def osm_ride(tags: Mapping[str, str]) -> dict[str, str]:
    highway = tags.get("highway", "")
    if highway not in ROADS | WIDE_WAYS | PATHS:
        return {}
    speeds = _tag_speeds(tags)
    width = _metres(tags.get("width") or tags.get("est_width", ""))
    wide = width >= TRACK_WIDTH_M if width is not None else highway not in PATHS
    surface = tags.get("surface", "")
    if highway in ROADS:
        # 502 is for paved roads; a road with a loose surface is a track.
        paved = surface in PAVED or not surface
        out = _result(True, speeds or {f"highway={highway}": FAST})
        if paved:
            out["mapgen:ride"] = "road"
        if not surface:
            out["mapgen:ride-data"] = "default"
    elif highway == "service":
        out = _result(wide, speeds or {"highway=service": FAST})
    else:
        out = _result(wide, speeds)
    out["mapgen:width-data"] = "tagged" if width is not None else "default"
    out["mapgen:bike"] = bike_access(tags)
    direction = one_way(tags)
    if direction and highway not in ROADS:
        out["mapgen:oneway"] = direction
    return out


def doc_ride(props: Mapping[str, str]) -> dict[str, str]:
    """DOC visitor track: the bike grade when DOC gives one, else the track category.

    A list such as "Grade 2,Grade 3" takes the hardest. A track without a grade is
    not known to be open to bikes: most DOC tracks are for walkers only.
    """
    grades = [int(g) for g in re.findall(r"\d", props.get("mtb_grade", ""))]
    grades = [g for g in grades if g in DOC_GRADE]
    category = props.get("category", "")
    speeds: dict[str, int] = {}
    if grades:
        speeds[f"DOC MTB grade {max(grades)}"] = DOC_GRADE[max(grades)]
    elif category in DOC_CATEGORY:
        speeds[f"DOC category {category}"] = DOC_CATEGORY[category]
    out = _result(False, speeds)
    out["mapgen:width-data"] = "default"
    out["mapgen:bike"] = "yes" if grades or category == "cycle_track" else "unknown"
    return out


def topo50_ride(props: Mapping[str, str]) -> dict[str, str]:
    """LINZ Topo50 track: use and type only, nothing on surface, speed or access."""
    use = props.get("track_use", "").lower()
    kind = props.get("track_type", "").lower()
    if kind == "connector":  # joins track ends in the data; nothing on the ground
        return {"mapgen:ride": "none"}
    speeds = {"track_type=route": VERY_SLOW} if kind == "route" else {}
    out = _result(use == "vehicle" and kind != "route", speeds)
    out["mapgen:width-data"] = "default"
    out["mapgen:bike"] = "yes" if "cycle" in use else "unknown"
    return out


def with_ride(source: str, layer: str, row: Mapping[str, Any]) -> dict[str, Any]:
    """The source row plus its mapgen:* ride properties, for the MTBO rules."""
    clean = {k: v for k, v in row.items() if not (isinstance(v, float) and math.isnan(v))}
    if source == "osm" and layer == "lines":
        extra = osm_ride(row_properties(clean))
    elif source == "doc" and layer == "tracks":
        extra = doc_ride(row_properties(clean))
    elif source == "lds" and layer == "tracks":
        extra = topo50_ride(row_properties(clean))
    else:
        extra = {}
    return {**row, **extra}

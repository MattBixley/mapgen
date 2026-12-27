"""Check features against the ISSprOM 2019-2 minimum dimensions.

OOM has no compliance checker (OCAD does), and Orienteering Australia's
mapping guide asks for minimum gaps, line lengths and area sizes to be tested
before printing. Gaps are already reported by clean.narrow_passages; this
stage handles minimum areas, widths and line lengths.

Values are paper millimetres at 1:4000 from ISSprOM 2019-2 section 4 (symbol
texts): Revision 5 in English, and Revision 6 (January 2024) in the Czech
federation's translation; see docs/research/issprom2019-2-review.md. 1 mm is
4 m on the ground, also at 1:3000, which enlarges every symbol to 133 %.

Actions per symbol:
- convert: replace with another symbol (a minimum-size point at the centroid,
  for 518 the 515 line and for 402/404/501.3 the plain area the spec prescribes);
- drop: too small to print legibly; the surrounding area shows through;
- flag: keep and add a field-check flag, used where dropping could hide
  something a runner must not cross.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Literal

from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry

from mapgen.area import STANDARDS
from mapgen.features.model import MapFeature
from mapgen.features.symbols import MTBO_TRACKS

Action = Literal["convert", "drop", "flag"]

# Same-colour gap (ISSprOM 3.3): a line ending closer than this to another
# feature is joined to it, so it is not "isolated".
JOIN_GAP_MM = 0.15
FLAG_AREA = "compliance: below ISSprOM minimum area"
FLAG_WIDTH = "compliance: narrower than ISSprOM minimum width"
FLAG_LENGTH = "compliance: isolated line below ISSprOM minimum length"
FLAG_STAIRS = "stairs shorter than 3 drawn steps: lengthen or leave out"
FLAG_UNDERPASS = "underpass shorter than 2 dashes: use 512.3 or lengthen"


@dataclass(frozen=True)
class AreaRule:
    min_area_mm2: float
    action: Action
    to: str | None = None  # point symbol for "convert"
    min_width_mm: float | None = None  # polygons narrower than this everywhere ...
    note: str = ""
    narrow: Literal["flag", "act"] = "flag"  # ... are flagged, or get `action`
    to_area: bool = False  # `to` is an area symbol, not a minimum-size point


@dataclass(frozen=True)
class LengthRule:
    min_length_mm: float
    action: Action
    to: str | None = None  # line symbol, or a point symbol if to_point
    to_point: bool = False
    isolated: bool = False  # the spec minimum applies to isolated lines only
    note: str = ""
    flag: str = FLAG_LENGTH
    min_open_mm: float | None = None  # minimum for lines that aren't closed, if longer


@dataclass(frozen=True)
class RingRule:
    """Smallest contour ring: (length, width) outside measure, in spec millimetres."""

    knoll_mm: tuple[float, float]
    depression_mm: tuple[float, float]
    line_mm: float  # contour line width, part of the outside measure


AREA_RULES: dict[str, AreaRule] = {
    "521": AreaRule(0.25, "convert", "521.1", 0.5, "building; spec: min 0.25 mm², width 0.5 mm"),
    "522": AreaRule(0.25, "drop", None, 0.5, "canopy; spec: min 0.25 mm², width 0.5 mm"),
    "714": AreaRule(0.25, "convert", "714.1", 0.5, "temporary construction; spec: 0.25 mm²"),
    "520": AreaRule(0.25, "drop", None, 0.25, "no-entry; spec: min 0.25 mm², width 0.25 mm"),
    "206": AreaRule(0.75, "convert", "205", 0.3, "gigantic boulder; spec: 0.75 mm², width 0.3"),
    "301": AreaRule(0.5, "flag", None, 0.3, "uncrossable water; spec: inside 0.5 mm²; kept"),
    "302": AreaRule(0.5, "convert", "303", 0.3, "shallow water; spec: 0.5 mm² -> waterhole"),
    "308": AreaRule(0.25, "convert", "308.1", note="marsh; spec: 2 lines wide = 308.1 footprint"),
    "210": AreaRule(1.0, "drop", note="stony ground; derived from 213/214, not spec"),
    "213": AreaRule(1.0, "drop", None, 0.3, "open sandy ground; spec: 1 mm²", "act"),
    "214": AreaRule(1.0, "drop", None, 0.25, "bare rock; spec: 1 mm²", "act"),
    "401": AreaRule(0.5, "drop", None, 0.3, "open land; spec: 0.5 mm²", "act"),
    "402": AreaRule(6.25, "convert", "401", 2.2, "scattered trees; spec: -> 401", "act", True),
    "403": AreaRule(1.0, "drop", None, 0.4, "rough open land; spec: 1 mm²", "act"),
    "404": AreaRule(6.25, "convert", "403", 2.5, "scattered trees; spec: -> 403", "act", True),
    "405": AreaRule(1.0, "drop", None, 0.3, "forest; spec: 1 mm² (0.5 in 401, 0.3 in 410)", "act"),
    "406": AreaRule(1.0, "drop", None, 0.4, "vegetation slow running; spec: 1 mm²", "act"),
    "408": AreaRule(0.5, "drop", None, 0.4, "vegetation walk; spec: 0.5 mm²", "act"),
    "410": AreaRule(0.3, "flag", None, 0.25, "vegetation fight; spec: 0.3 mm²; kept"),
    "411": AreaRule(0.3, "flag", None, 0.4, "uncrossable vegetation; spec: 0.3 mm²; kept"),
    "412": AreaRule(9.0, "drop", None, 3.0, "cultivated land; spec: 9 mm²", "act"),
    "413": AreaRule(4.0, "drop", None, 2.0, "orchard; spec: 4 mm²", "act"),
    "414": AreaRule(4.0, "drop", None, 2.0, "vineyard; spec: 4 mm²", "act"),
    "501.3": AreaRule(6.25, "convert", "501.5", 2.2, "scattered trees; spec: -> 501", "act", True),
}
# 501 paved areas have no minimum area. Rev 6 gives a minimum inner width of
# 0.35 mm: slivers below 0.35 x 0.35 mm are dropped (derived), thin ones flagged.
for _paved in ("501", "501.5", "501.2", "501.10", "501.11", "501.12"):
    AREA_RULES[_paved] = AreaRule(0.35**2, "drop", None, 0.35, "paved; spec: width 0.35 mm")

LENGTH_RULES: dict[str, LengthRule] = {
    "201": LengthRule(1.1, "convert", "201.1", True, note="uncrossable cliff; spec: 1.1 mm"),
    "202": LengthRule(1.1, "drop", note="passable rock face; spec: 1.1 mm"),
    "104": LengthRule(1.4, "drop", note="earth bank; no spec minimum: two tags, derived"),
    "105": LengthRule(1.4, "drop", note="small earth wall; spec: 1.4 mm"),
    "107": LengthRule(2.0, "drop", note="erosion gully; spec: min 2 mm"),
    "108": LengthRule(1.0, "drop", isolated=True, note="small gully; spec: isolated two dots"),
    # Rivers and streams are cut at every OSM tag change: judge the whole network.
    "305": LengthRule(1.0, "drop", isolated=True, note="small watercourse; spec: min 1 mm"),
    "306": LengthRule(4.11, "drop", isolated=True, note="minor watercourse; spec: 2 dashes"),
    "309": LengthRule(1.0, "drop", isolated=True, note="narrow marsh; spec: isolated two dots"),
    "415": LengthRule(1.0, "drop", note="cultivation boundary; spec: min 1 mm"),
    "416": LengthRule(2.65, "drop", isolated=True, note="vegetation boundary; spec: 5 dots"),
    "506": LengthRule(3.4, "drop", isolated=True, note="small footpath; spec: 2 dashes"),
    "507": LengthRule(7.9, "drop", isolated=True, note="less distinct path; spec: 2 sections"),
    "508": LengthRule(9.75, "drop", isolated=True, note="narrow ride; spec: 2 dashes"),
    "509.1": LengthRule(4.0, "drop", isolated=True, note="railway; spec: isolated 2 dashes"),
    "510": LengthRule(3.75, "drop", isolated=True, note="power line; spec: 3.75 mm"),
    "512.2": LengthRule(0.7, "flag", note="underpass; Rev 6: 2 dashes", flag=FLAG_UNDERPASS),
    "513.1": LengthRule(1.4, "drop", isolated=True, note="passable wall; spec: isolated 1.4 mm"),
    "513.2": LengthRule(1.4, "drop", isolated=True, note="retained wall; Rev 6: 1.4 (was 2.4)"),
    "515": LengthRule(1.0, "flag", isolated=True, note="uncrossable wall; spec: 1 mm; kept"),
    "516": LengthRule(2.2, "drop", isolated=True, note="passable fence; spec: isolated 2.2 mm"),
    "518": LengthRule(
        3.0, "convert", "515", isolated=True, note="impassable fence; spec: isolated < 3 mm -> 515"
    ),
    "528": LengthRule(2.2, "drop", isolated=True, note="line feature; spec: isolated 2.2 mm"),
    "529": LengthRule(3.0, "flag", isolated=True, note="impassable line; spec: 3 mm; kept"),
}
# Stairs need 3 graphical steps: 1.1 mm with OOM's 0.5 mm step spacing.
for _stairs in ("532.6", "532.7", "532.8", "532.9"):
    LENGTH_RULES[_stairs] = LengthRule(1.1, "flag", note="stairs; spec: 3 steps", flag=FLAG_STAIRS)

# Features a short line can join; a line ending on one of these is not isolated.
# Barriers, structures, water and cliffs only: paved edges, paths and 520 lot
# lines are everywhere in town and would make every fence "connected".
CONNECTORS = frozenset(
    {"513.1", "513.2", "515", "516", "518", "528", "529", "521", "522", "714"}
    | {"201", "202", "301", "302", "307", "410", "410.1", "411"}
)

# Lines that form one network with their neighbours. OSM and LINZ split a path or
# stream at every junction and tag change, so its length is the whole network's.
# Numbers are symbol groups: "505" also stands for 505.1.
NETWORKS: tuple[frozenset[str], ...] = (
    frozenset({"501", "502", "503", "504", "505", "506", "507", "508", "512", "532"}) | MTBO_TRACKS,
    frozenset({"301", "302", "304", "305", "306", "307", "308", "309"}),
    frozenset({"509"}),
    frozenset({"510", "511"}),
)

# --- ISOM 2017-2 (forest maps) -------------------------------------------------------------
# Values are paper millimetres at 1:15000 from the symbol texts of ISOM 2017-2
# Revision 6 (January 2024; docs/research/isom2017-2-review.md). OOM 0.9.6's symbol
# set is older: its descriptions still give the former minimum of 709.
# A 1:10000 map enlarges every symbol to 150 %, so the ground footprint is the
# same at both scales: 1 spec mm = 15 m (ISOM_M_PER_MM).
# "a x b mm" minimum areas are stored as a*b mm².
ISOM_M_PER_MM = 15.0
ISSPROM_M_PER_MM = 4.0  # 1:4000; 1:3000 enlarges every symbol to 133 % (ISSprOM 3.1)

ISOM_AREA_RULES: dict[str, AreaRule] = {
    "521": AreaRule(0.25, "convert", "521.1", 0.5, "building; spec: min 0.5 x 0.5 mm"),
    "522": AreaRule(0.36, "drop", None, 0.4, "canopy; spec: isolated 0.6 x 0.6 mm, width 0.4"),
    "520": AreaRule(1.0, "drop", note="no-entry; spec: min 1 x 1 mm"),
    "523": AreaRule(0.64, "convert", "523.1", note="ruin; spec: 0.8 x 0.8 mm outside"),
    "709": AreaRule(9.0, "flag", None, 3.0, "out-of-bounds area; spec: 3 x 3 mm; kept"),
    "206": AreaRule(0.3, "convert", "205", 0.25, "gigantic boulder; spec: 0.3 mm² -> 205"),
    "213": AreaRule(1.0, "drop", note="sandy ground; spec: 1 x 1 mm"),
    "214": AreaRule(1.0, "drop", note="bare rock; spec: 1 x 1 mm"),
    "301": AreaRule(0.3025, "flag", None, 0.3, "uncrossable water; spec: 0.55 x 0.55 mm; kept"),
    "302": AreaRule(0.49, "convert", "303", 0.3, "shallow water; spec: 0.7 x 0.7 mm -> 303"),
    "307": AreaRule(0.64, "flag", None, 0.8, "uncrossable marsh; spec: width 0.8 mm; kept"),
    "308": AreaRule(0.2, "convert", "308.1", note="marsh; spec: 0.5 x 0.4 mm -> 308.1"),
    "310": AreaRule(1.4, "convert", "310.1", note="indistinct marsh; spec: 2.0 x 0.7 mm"),
    "401": AreaRule(0.3025, "drop", note="open land; spec: 0.55 x 0.55 mm"),
    "402": AreaRule(4.0, "drop", None, 1.5, "open land, scattered trees; spec: 2 x 2 mm"),
    "403": AreaRule(1.0, "drop", note="rough open land; spec: 1 x 1 mm"),
    "404": AreaRule(6.25, "drop", None, 1.5, "rough open, scattered trees; spec: 2.5 x 2.5"),
    "405": AreaRule(1.0, "drop", note="forest; spec: 1 x 1 mm (0.7 x 0.7 in 401/408)"),
    "406": AreaRule(1.0, "drop", None, 0.4, "vegetation slow running; spec: 1 x 1 mm"),
    "407": AreaRule(1.5, "drop", note="slow running, good visibility; spec: 1.5 x 1 mm"),
    "408": AreaRule(0.49, "drop", None, 0.3, "vegetation walk; spec: 0.7 x 0.7 mm"),
    "409": AreaRule(1.0, "drop", note="walk, good visibility; spec: 1 x 1 mm"),
    "410": AreaRule(0.3025, "flag", None, 0.25, "vegetation fight; spec: 0.55 x 0.55; kept"),
    "412": AreaRule(9.0, "drop", note="cultivated land; spec: 3 x 3 mm"),
    "413": AreaRule(4.0, "drop", note="orchard; spec: 2 x 2 mm"),
    "414": AreaRule(4.0, "drop", note="vineyard; spec: 2 x 2 mm"),
    "501": AreaRule(1.0, "drop", note="paved area; spec: 1 x 1 mm"),
    "501.1": AreaRule(1.0, "drop", note="paved area; spec: 1 x 1 mm"),
}
# Stage outputs keep their ISSprOM codes until the writer aliases them
# (omap.symbols.ISOM_ALIASES): check them as the ISOM symbol they print as.
ISOM_AREA_RULES["501.5"] = ISOM_AREA_RULES["501.1"]  # landcover paved

ISOM_LENGTH_RULES: dict[str, LengthRule] = {
    "103": LengthRule(
        1.1, "drop", note="form line; spec: ring 1.1 mm, open line 2 dashes", min_open_mm=4.2
    ),
    "104": LengthRule(0.6, "convert", "104.1", True, note="earth bank; spec: 0.6 mm"),
    "105": LengthRule(1.4, "drop", note="earth wall; spec: 1.4 mm"),
    "106": LengthRule(3.65, "convert", "105", note="ruined earth wall; spec: shorter -> 105"),
    "107": LengthRule(1.15, "drop", note="erosion gully; spec: 1.15 mm"),
    "108": LengthRule(0.7, "drop", isolated=True, note="small gully; spec: isolated 2 dots"),
    "201": LengthRule(0.6, "convert", "201.1", True, note="impassable cliff; spec: 0.6 mm"),
    "202": LengthRule(0.6, "convert", "202.1", True, note="cliff; spec: 0.6 mm"),
    "215": LengthRule(1.0, "drop", note="trench; spec: 1 mm"),
    "304": LengthRule(1.0, "drop", isolated=True, note="watercourse; spec: isolated 1 mm"),
    "305": LengthRule(1.0, "drop", isolated=True, note="small watercourse; spec: isolated 1"),
    "306": LengthRule(2.75, "drop", isolated=True, note="minor channel; spec: 2 dashes"),
    "309": LengthRule(0.7, "drop", isolated=True, note="narrow marsh; spec: two dots"),
    "415": LengthRule(2.0, "drop", note="cultivation boundary; spec: 2 mm"),
    "416": LengthRule(2.5, "drop", note="vegetation boundary, dots; spec: 5 dots"),
    "416.1": LengthRule(1.8, "drop", note="vegetation boundary, dashes; spec: 4 dashes"),
    "504": LengthRule(6.25, "drop", isolated=True, note="vehicle track; spec: 2 dashes"),
    "505": LengthRule(4.25, "drop", isolated=True, note="footpath; spec: 2 dashes"),
    "506": LengthRule(2.25, "drop", isolated=True, note="small footpath; spec: 2 dashes"),
    "507": LengthRule(5.3, "drop", isolated=True, note="less distinct path; spec: 5.3 mm"),
    "508": LengthRule(3.25, "drop", note="narrow ride; spec: 2 dashes"),
    "509": LengthRule(4.0, "drop", isolated=True, note="railway; spec: isolated 2 dashes"),
    "510": LengthRule(5.0, "drop", isolated=True, note="power line; spec: isolated 5 mm"),
    "512": LengthRule(0.4, "convert", "512.1", True, note="bridge; spec: baseline 0.4 mm"),
    "513": LengthRule(1.4, "drop", isolated=True, note="wall; spec: isolated 1.4 mm"),
    "514": LengthRule(3.65, "convert", "513", note="ruined wall; spec: shorter -> 513"),
    "515": LengthRule(3.0, "flag", isolated=True, note="impassable wall; spec: 3 mm; kept"),
    "516": LengthRule(1.5, "drop", isolated=True, note="fence; spec: isolated 1.5 mm"),
    "517": LengthRule(3.65, "convert", "516", note="ruined fence; spec: shorter -> 516"),
    "518": LengthRule(2.0, "flag", isolated=True, note="impassable fence; spec: 2 mm; kept"),
    "528": LengthRule(1.5, "drop", note="prominent line feature; spec: 1.5 mm"),
    "529": LengthRule(2.0, "flag", note="impassable line feature; spec: 2 mm; kept"),
}
ISOM_LENGTH_RULES["513.1"] = ISOM_LENGTH_RULES["513"]  # lidar walls
ISOM_LENGTH_RULES["513.2"] = ISOM_LENGTH_RULES["513"]  # retaining walls from lidar cliffs

ISOM_CONTOURS = frozenset({"101", "102", "103"})
# 101: a contour knoll is at least 0.9 x 0.6 mm, a depression 1.1 x 0.7 mm.
ISOM_RINGS = RingRule((0.9, 0.6), (1.1, 0.7), 0.14)
RING_NOTE = "ring below the minimum (a prominent knoll needs 109/110: check in field)"

# 513.1/513.2 and 410.1 (hedge lines) are stage codes: walls, and hedges that
# isom_lines recodes to 410.4 only after compliance.
ISOM_CONNECTORS = frozenset(
    {"513", "514", "515", "516", "517", "518", "528", "529", "521", "522", "709"}
    | {"104", "105", "201", "202", "301", "302", "307", "410", "410.4"}
    | {"513.1", "513.2", "410.1"}
)


# --- ISMTBOM 2022 (mountain bike maps) ------------------------------------------------------
# Paper millimetres at 1:15000 from ISMTBOM 2022, symbol texts of the January 2022
# original and of Revision 4 (January 2025). Larger scales enlarge symbols to 150 %.
# Areas without their own minimum use section 3's defaults: full colour 1 mm² and
# 1 mm wide, dot screens 2 mm² and 1.4 mm wide.
ISMTBOM_AREA_RULES: dict[str, AreaRule] = {
    "521": AreaRule(0.25, "convert", "521.1", note="building; drawn min 0.5 x 0.5, text 1 mm²"),
    "522": AreaRule(2.0, "drop", None, 1.0, "canopy; spec: 2 mm², width 1 mm"),
    "520": AreaRule(2.0, "drop", None, 1.0, "no-entry; spec: 2 mm², width 1 mm"),
    "709": AreaRule(4.0, "flag", None, 2.0, "out-of-bounds; spec: 4 mm², width 2 mm; kept"),
    "213": AreaRule(16.0, "drop", None, 1.4, "sandy ground; spec: 16 mm², width 1.4 mm"),
    "301": AreaRule(2.0, "flag", None, 0.3, "water; spec: 2 mm², width 0.3 mm; kept"),
    "307": AreaRule(2.0, "flag", None, 0.3, "uncrossable marsh; spec: 2 mm²; kept"),
    "308": AreaRule(0.2, "convert", "308.1", note="marsh; spec: 0.5 x 0.4 mm -> 308.1"),
    "401": AreaRule(2.0, "drop", note="open land; spec: 2 mm², width 0.6 mm"),
    "402": AreaRule(4.0, "drop", None, 1.5, "open land, scattered trees; spec: 4 mm²"),
    "403": AreaRule(2.0, "drop", note="rough open land; spec: 2 mm², width 0.6 mm"),
    "404": AreaRule(6.0, "drop", None, 0.6, "rough open, scattered trees; spec: 6 mm²"),
    "405": AreaRule(2.0, "drop", note="forest; spec: 2 mm², width 0.8 mm"),
    "406": AreaRule(2.0, "drop", note="reduced rideability; spec: 2 mm², width 0.8 mm"),
    "413": AreaRule(4.0, "drop", note="orchard; spec: 4 mm²"),
    "414": AreaRule(4.0, "drop", note="vineyard; spec: 4 mm²"),
    "501": AreaRule(2.0, "drop", None, 0.9, "paved area; spec: 2 mm², width 0.9 mm"),
}
ISMTBOM_LENGTH_RULES: dict[str, LengthRule] = {
    "104": LengthRule(0.9, "convert", "104.1", True, note="earth bank; spec: 0.9 mm"),
    "105": LengthRule(1.6, "drop", note="earth wall; spec: 1.6 mm"),
    "107": LengthRule(1.15, "drop", note="erosion gully; spec: 1.15 mm"),
    "108": LengthRule(1.6, "drop", isolated=True, note="small gully; spec: isolated 1.6 mm"),
    "201": LengthRule(0.6, "convert", "201.1", True, note="impassable cliff; spec: 0.6 mm"),
    "304": LengthRule(1.0, "drop", isolated=True, note="watercourse; spec: isolated 1 mm"),
    "305": LengthRule(1.0, "drop", isolated=True, note="small watercourse; spec: isolated 1"),
    "306": LengthRule(2.75, "drop", isolated=True, note="minor channel; spec: 2 dashes"),
    "410": LengthRule(1.0, "drop", isolated=True, note="hedge; spec: isolated 1 mm"),
    "509": LengthRule(4.0, "drop", isolated=True, note="railway; spec: isolated 4 mm"),
    "510": LengthRule(5.0, "drop", isolated=True, note="power line; spec: isolated 5 mm"),
    "512": LengthRule(0.4, "convert", "512.1", True, note="bridge; spec: baseline 0.4 mm"),
    "515": LengthRule(2.0, "flag", isolated=True, note="impassable wall; spec: 2 mm; kept"),
    "518": LengthRule(2.0, "flag", isolated=True, note="impassable fence; spec: 2 mm; kept"),
    "529": LengthRule(2.0, "flag", note="impassable line feature; spec: 2 mm; kept"),
    "817": LengthRule(6.5, "drop", isolated=True, note="track, medium; spec: 2 dashes"),
    "818": LengthRule(6.5, "drop", isolated=True, note="path, medium; spec: 2 dashes"),
    "819": LengthRule(3.4, "drop", isolated=True, note="track, slow; spec: 2 dashes"),
    "820": LengthRule(3.4, "drop", isolated=True, note="path, slow; spec: 2 dashes"),
    "821": LengthRule(1.9, "drop", isolated=True, note="track, very slow; spec: 2 dashes"),
    "822": LengthRule(1.5, "drop", isolated=True, note="path, very slow; spec: 2 dashes"),
}
ISMTBOM_CONNECTORS = frozenset(
    {"104", "105", "201", "301", "307", "410", "515", "518", "521", "522", "529", "709"}
)


@dataclass(frozen=True)
class ComplianceTables:
    """Minimum-size tables of one mapping standard."""

    standard: str
    area: dict[str, AreaRule]
    length: dict[str, LengthRule]
    connectors: frozenset[str]
    rings: RingRule | None = None  # smallest contour ring, where the standard sets one

    def m_per_mm(self, scale: int) -> float:
        """Ground metres per spec millimetre at this map scale."""
        if self.standard == "ISMTBOM":
            return STANDARDS["mtbo"].m_per_mm(scale)
        fixed = {"ISOM": ISOM_M_PER_MM, "ISSprOM": ISSPROM_M_PER_MM}
        return fixed.get(self.standard, scale / 1000)


# Selected by Area.map.
TABLES: dict[str, ComplianceTables] = {
    "sprint": ComplianceTables("ISSprOM", AREA_RULES, LENGTH_RULES, CONNECTORS),
    "forest": ComplianceTables(
        "ISOM", ISOM_AREA_RULES, ISOM_LENGTH_RULES, ISOM_CONNECTORS, ISOM_RINGS
    ),
    "mtbo": ComplianceTables(
        "ISMTBOM", ISMTBOM_AREA_RULES, ISMTBOM_LENGTH_RULES, ISMTBOM_CONNECTORS
    ),
}


@dataclass
class ComplianceReport:
    scale: int
    features_in: int = 0
    features_out: int = 0
    converted: Counter[str] = field(default_factory=Counter)  # "521 -> 521.1" -> count
    dropped: Counter[str] = field(default_factory=Counter)  # symbol -> count
    flagged: Counter[str] = field(default_factory=Counter)  # symbol -> count

    def markdown(self) -> list[str]:
        lines = [
            f"Scale 1:{self.scale}. Features {self.features_in} -> {self.features_out}.",
            "Minimum gaps between uncrossable features are listed under Narrow passages.",
            "",
        ]
        for title, counts in (
            ("Converted", self.converted),
            ("Dropped", self.dropped),
            ("Flagged", self.flagged),
        ):
            total = sum(counts.values())
            lines.append(f"- {title}: {total}")
            lines += [f"  - {k}: {n}" for k, n in sorted(counts.items())]
        return lines


def _parts(geom: BaseGeometry) -> list[BaseGeometry]:
    if geom.is_empty:
        return []
    return [g for g in geom.geoms if not g.is_empty] if hasattr(geom, "geoms") else [geom]


def _angle(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


def _box_axes(geom: BaseGeometry) -> tuple[float, float, float]:
    """Length, width and long-side direction (ccw from east) of the smallest rotated box."""
    rect = geom.minimum_rotated_rectangle
    if rect.geom_type != "Polygon":
        return rect.length, 0.0, 0.0
    c = list(rect.exterior.coords)
    sides = sorted(((c[i], c[i + 1]) for i in range(2)), key=lambda s: math.dist(s[0], s[1]))
    (a, b), (p, q) = sides[1], sides[0]
    return math.dist(a, b), math.dist(p, q), _angle(a, b)


def _long_axis_deg(poly: Polygon) -> float:
    """Direction of the long side of the minimum rotated rectangle, ccw from east."""
    return _box_axes(poly)[2]


def _inside_point(poly: BaseGeometry) -> Point:
    c = poly.centroid
    return c if poly.contains(c) else poly.representative_point()


def _too_narrow(poly: BaseGeometry, width_m: float) -> bool:
    return bool(poly.buffer(-width_m / 2).is_empty)


class _Joins:
    """Answer 'does this line end on another feature?' for the isolation rule."""

    def __init__(
        self,
        features: list[MapFeature],
        tolerance_m: float,
        connectors: frozenset[str] = CONNECTORS,
    ) -> None:
        self.geoms: list[BaseGeometry] = []
        self.owners: list[int] = []
        for i, f in enumerate(features):
            if f.symbol not in connectors:
                continue
            for part in _parts(f.geometry):
                if part.geom_type == "Point":
                    continue
                self.geoms.append(part.boundary if part.geom_type == "Polygon" else part)
                self.owners.append(i)
        self.tree = STRtree(self.geoms)
        self.tol = tolerance_m

    def isolated(self, line: LineString, owner: int) -> bool:
        for end in (Point(line.coords[0]), Point(line.coords[-1])):
            hits = self.tree.query(end, predicate="dwithin", distance=self.tol)
            if any(self.owners[int(h)] != owner for h in hits):
                return False
        return True


class _Networks:
    """Total length of the path, water, rail or power network each line belongs to."""

    def __init__(self, features: list[MapFeature], tolerance_m: float) -> None:
        self.length: dict[tuple[int, int], float] = {}  # (feature, part) -> metres
        for symbols in NETWORKS:
            keys, geoms = [], []
            for i, f in enumerate(features):
                if f.symbol.split(".")[0] not in symbols:
                    continue
                for j, part in enumerate(_parts(f.geometry)):
                    if part.geom_type != "Point":
                        keys.append((i, j))
                        geoms.append(part)
            if not geoms:
                continue
            root = list(range(len(geoms)))

            def find(k: int, root: list[int] = root) -> int:
                while root[k] != k:
                    root[k] = root[root[k]]
                    k = root[k]
                return k

            pairs = STRtree(geoms).query(geoms, predicate="dwithin", distance=tolerance_m)
            for a, b in pairs.T.tolist():
                root[find(a)] = find(b)
            total: defaultdict[int, float] = defaultdict(float)
            for k, g in enumerate(geoms):
                # A line that meets a lake or a paved area is joined, whatever its length.
                total[find(k)] += math.inf if g.geom_type == "Polygon" else g.length
            self.length |= {key: total[find(k)] for k, key in enumerate(keys)}


def _check_area(
    f: MapFeature, part: Polygon, rule: AreaRule, m_per_mm: float, report: ComplianceReport
) -> MapFeature | None:
    flags = list(f.flags)
    thin = bool(rule.min_width_mm) and _too_narrow(part, (rule.min_width_mm or 0.0) * m_per_mm)
    if part.area < rule.min_area_mm2 * m_per_mm**2 or (thin and rule.narrow == "act"):
        if rule.action == "drop":
            report.dropped[f.symbol] += 1
            return None
        if rule.action == "convert" and rule.to:
            report.converted[f"{f.symbol} -> {rule.to}"] += 1
            tags = dict(f.tags) | {"mapgen:compliance": f"from {f.symbol}"}
            if rule.to_area:
                return MapFeature(rule.to, part, tags, flags, f.rotation_deg)
            return MapFeature(rule.to, _inside_point(part), tags, flags, _long_axis_deg(part))
        report.flagged[f.symbol] += 1
        return MapFeature(f.symbol, part, dict(f.tags), [*flags, FLAG_AREA], f.rotation_deg)
    if thin:
        report.flagged[f.symbol] += 1
        flags.append(FLAG_WIDTH)
    return MapFeature(f.symbol, part, dict(f.tags), flags, f.rotation_deg)


def _check_line(
    f: MapFeature,
    part: LineString,
    rule: LengthRule,
    m_per_mm: float,
    isolated: bool,
    report: ComplianceReport,
) -> MapFeature | None:
    minimum = rule.min_length_mm
    if rule.min_open_mm is not None and not part.is_ring:
        minimum = rule.min_open_mm
    if part.length >= minimum * m_per_mm or (rule.isolated and not isolated):
        return MapFeature(f.symbol, part, dict(f.tags), list(f.flags), f.rotation_deg)
    if rule.action == "drop":
        report.dropped[f.symbol] += 1
        return None
    if rule.action == "convert" and rule.to:
        report.converted[f"{f.symbol} -> {rule.to}"] += 1
        tags = dict(f.tags) | {"mapgen:compliance": f"from {f.symbol}"}
        if not rule.to_point:
            return MapFeature(rule.to, part, tags, list(f.flags), f.rotation_deg)
        # Line symbols put cliff tags right of the drawing direction; the
        # minimum-size point draws them on its +y side, so turn it half a turn.
        coords = part.coords
        rotation = _angle(coords[0], coords[-1]) + 180.0
        return MapFeature(
            rule.to, part.interpolate(0.5, normalized=True), tags, list(f.flags), rotation
        )
    report.flagged[f.symbol] += 1
    return MapFeature(f.symbol, part, dict(f.tags), [*f.flags, rule.flag], f.rotation_deg)


def _drop_small_rings(
    features: list[MapFeature], rule: RingRule, m_per_mm: float, report: ComplianceReport
) -> list[MapFeature]:
    """Drop contour rings too small to read (ISOM 101) and count them.

    ISOM lets a prominent small knoll become 109 or 110, but lidar can't tell it
    from noise: of about 50 such rings inside two club maps, 2 were near a mapped
    knoll symbol and none near a mapped pit.
    """
    out: list[MapFeature] = []
    for f in features:
        g = f.geometry
        if f.symbol in ISOM_CONTOURS and isinstance(g, LineString) and g.is_ring:
            depression = f.tags.get("depression") in ("True", "true", "1")
            need = rule.depression_mm if depression else rule.knoll_mm
            length, width, _ = _box_axes(g)
            if (
                min(
                    length - (need[0] - rule.line_mm) * m_per_mm,
                    width - (need[1] - rule.line_mm) * m_per_mm,
                )
                < 0
            ):
                report.dropped[f"{f.symbol} {RING_NOTE}"] += 1
                continue
        out.append(f)
    return out


def check_compliance(
    features: list[MapFeature],
    scale: int,
    frame: BaseGeometry | None = None,
    map_type: str = "sprint",
) -> tuple[list[MapFeature], ComplianceReport]:
    """Apply minimum areas, widths and lengths; return features and counts.

    ``map_type`` (Area.map) picks the tables: ISSprOM 2019-2 for sprint maps,
    ISOM 2017-2 for forest maps, ISMTBOM 2022 for MTBO maps. Features touching
    the frame edge are exempt:
    they continue off the map.
    """
    tables = TABLES[map_type]
    m_per_mm = tables.m_per_mm(scale)
    report = ComplianceReport(scale, features_in=len(features))
    edge = frame.boundary.buffer(0.01) if frame is not None else None
    if tables.rings is not None:
        features = _drop_small_rings(features, tables.rings, m_per_mm, report)
    joins = _Joins(features, JOIN_GAP_MM * m_per_mm, tables.connectors)
    networks = _Networks(features, JOIN_GAP_MM * m_per_mm)
    out: list[MapFeature] = []
    for i, f in enumerate(features):
        area_rule, length_rule = tables.area.get(f.symbol), tables.length.get(f.symbol)
        if (area_rule is None and length_rule is None) or (
            edge is not None and f.geometry.intersects(edge)
        ):
            out.append(f)
            continue
        for j, part in enumerate(_parts(f.geometry)):
            checked: MapFeature | None
            if area_rule is not None and isinstance(part, Polygon):
                checked = _check_area(f, part, area_rule, m_per_mm, report)
                plain = area_rule.to_area and checked is not None and checked.symbol != f.symbol
                if checked is not None and plain:  # the plain area has its own minimum
                    checked = _check_area(
                        checked, part, tables.area[checked.symbol], m_per_mm, report
                    )
            elif length_rule is not None and isinstance(part, LineString):
                lonely = (
                    length_rule.isolated
                    and joins.isolated(part, i)
                    and networks.length.get((i, j), 0.0) < length_rule.min_length_mm * m_per_mm
                )
                checked = _check_line(f, part, length_rule, m_per_mm, lonely, report)
            else:
                checked = MapFeature(f.symbol, part, dict(f.tags), list(f.flags), f.rotation_deg)
            if checked is not None:
                out.append(checked)
    if tables.standard != "ISSprOM":  # the flag texts name the standard
        out = [
            MapFeature(
                f.symbol,
                f.geometry,
                f.tags,
                [fl.replace("ISSprOM", tables.standard) for fl in f.flags],
                f.rotation_deg,
            )
            if any(fl in (FLAG_AREA, FLAG_WIDTH, FLAG_LENGTH) for fl in f.flags)
            else f
            for f in out
        ]
    report.features_out = len(out)
    return out, report

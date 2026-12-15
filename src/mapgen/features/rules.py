"""Turn source features into ISSprOM MapFeatures using an ordered rules file.

Rules file (YAML): a list of rules. For each source row, the FIRST rule whose
source, layer and conditions all match decides the result. A rule with
`symbol: null` drops the feature on purpose (and is counted as dropped, not
unmapped). Rows no rule matches are counted as unmapped, by their main tag.

Rule options:
    flags           field-check flags copied to the feature
    min_area_m2     drop areas (each part) below this size
    min_length_m    drop lines (each part) below this length
    keep_tags       extra properties kept as object tags
    report: true    on a catch-all drop: count the rows it catches as unmapped
                    (by main tag), so the report shows real rule gaps
    continue: true  add this rule's flags and keep matching; the next matching
                    rule decides the symbol (no symbol needed)

Closed OSM ways tagged both as an area and as a barrier (a fenced pitch)
are classified twice: as the area, and their outline as a barrier line.

Condition values:
    "x"          property equals "x"
    ["x", "y"]   property is one of them
    "*"          property is present (non-empty)
    "!x"         property is present and not "x" (or absent)
    ">=15"       property is a number >= 15 (also ">", "<", "<=")
    null         property is absent
"""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from shapely.geometry.base import BaseGeometry

from mapgen.features.model import MapFeature

Condition = str | list[str] | None

# Tag keys tried in order to name an unmapped feature in the report.
REPORT_KEYS = (
    "cls",
    "highway",
    "building",
    "barrier",
    "natural",
    "landuse",
    "leisure",
    "amenity",
    "man_made",
    "waterway",
    "railway",
    "power",
    "golf",
    "playground",
    "shop",
    "tourism",
    "historic",
    "indoor",
    "kind",
    "layer",
)
NO_MAIN_TAG = "(no main tag)"
# Properties an area's barrier outline keeps when it is classified as a line.
BARRIER_OUTLINE_KEYS = ("barrier", "osm_id", "osm_type", "height", "material")


@dataclass(frozen=True)
class Rule:
    source: str
    layer: str
    when: Mapping[str, Condition]
    symbol: str | None
    flags: tuple[str, ...] = ()
    min_area_m2: float = 0.0
    min_length_m: float = 0.0
    keep_tags: tuple[str, ...] = ()
    report: bool = False  # a catch-all drop whose rows count as unmapped
    cont: bool = False  # "continue": add flags and keep matching

    def matches(self, source: str, layer: str, props: Mapping[str, str]) -> bool:
        if self.source != source or (self.layer != "*" and self.layer != layer):
            return False
        return all(_check(props.get(k, ""), cond) for k, cond in self.when.items())


@dataclass
class RuleReport:
    mapped: Counter[str] = field(default_factory=Counter)  # symbol -> count
    dropped: Counter[str] = field(default_factory=Counter)  # reason -> count
    unmapped: Counter[str] = field(default_factory=Counter)  # source/layer key=value -> count

    def merge(self, other: RuleReport) -> None:
        self.mapped.update(other.mapped)
        self.dropped.update(other.dropped)
        self.unmapped.update(other.unmapped)


def _check(value: str, cond: Condition) -> bool:
    if cond is None:
        return value == ""
    if isinstance(cond, list):
        return value in cond
    if cond == "*":
        return value != ""
    if cond.startswith("!"):
        return value != cond[1:]
    for op in (">=", "<=", ">", "<"):
        if cond.startswith(op):
            return _compare(value, op, cond[len(op) :])
    return value == cond


def _compare(value: str, op: str, limit: str) -> bool:
    try:
        v, lim = float(value), float(limit)
    except ValueError:
        return False  # missing or non-numeric values never match a comparison
    if op == ">=":
        return v >= lim
    if op == "<=":
        return v <= lim
    return v > lim if op == ">" else v < lim


def _as_text(value: Any) -> str:
    # YAML 1.1 reads a bare yes/no/true as a bool: OSM spells it "yes"/"no".
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def _as_condition(value: Any) -> Condition:
    if value is None:
        return None
    if isinstance(value, list):
        return [_as_text(v) for v in value]
    return _as_text(value)


def rules_from_list(data: Iterable[Mapping[str, Any]]) -> list[Rule]:
    rules = []
    for i, item in enumerate(data):
        cont = bool(item.get("continue", False))
        if "source" not in item or "layer" not in item or ("symbol" not in item and not cont):
            raise ValueError(f"rule {i}: needs source, layer and symbol (null to drop)")
        when = {str(k): _as_condition(v) for k, v in (item.get("when") or {}).items()}
        symbol = None if cont else item["symbol"]
        rules.append(
            Rule(
                source=str(item["source"]),
                layer=str(item["layer"]),
                when=when,
                symbol=None if symbol is None else str(symbol),
                flags=tuple(str(f) for f in item.get("flags", ())),
                min_area_m2=float(item.get("min_area_m2", 0.0)),
                min_length_m=float(item.get("min_length_m", 0.0)),
                keep_tags=tuple(str(t) for t in item.get("keep_tags", ())),
                report=bool(item.get("report", False)),
                cont=cont,
            )
        )
    return rules


def load_rules(path: Path) -> list[Rule]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise ValueError(f"{path}: expected a mapping with a 'rules' list")
    return rules_from_list(data["rules"])


def row_properties(row: Mapping[str, Any]) -> dict[str, str]:
    """Flatten one source row into string properties.

    Plain columns come first; a JSON `tags` column (OSM) is merged on top so
    every OSM tag is matchable, not only the ones copied into columns.
    """
    props: dict[str, str] = {}
    for key, value in row.items():
        if key in ("geometry", "tags") or value is None:
            continue
        if isinstance(value, float) and math.isnan(value):
            continue
        props[str(key)] = str(value)
    raw = row.get("tags")
    if isinstance(raw, str) and raw:
        tags = json.loads(raw)
        if isinstance(tags, dict):
            props.update({str(k): str(v) for k, v in tags.items()})
    return props


def _describe(source: str, layer: str, props: Mapping[str, str]) -> str:
    for key in REPORT_KEYS:
        if props.get(key):
            return f"{source}/{layer} {key}={props[key]}"
    return f"{source}/{layer} {NO_MAIN_TAG}"


def match(
    rules: list[Rule], source: str, layer: str, props: Mapping[str, str]
) -> tuple[Rule | None, list[str]]:
    """The first deciding rule, and the flags of the `continue` rules before it."""
    extra: list[str] = []
    for r in rules:
        if r.matches(source, layer, props):
            if not r.cont:
                return r, extra
            extra += [f for f in r.flags if f not in extra]
    return None, extra


def _single_parts(geom: BaseGeometry) -> list[BaseGeometry]:
    if geom.geom_type.startswith("Multi") or geom.geom_type == "GeometryCollection":
        return [g for g in getattr(geom, "geoms", []) if not g.is_empty]
    return [geom]


def _barrier_outline(
    rule: Rule | None, source: str, layer: str, props: Mapping[str, str]
) -> dict[str, str] | None:
    """Line properties for the outline of an OSM area that also carries a barrier.

    Only when the area rule did not use the barrier itself (a hedge area is
    410), and not for buildings, whose outline is the building edge.
    """
    if source != "osm" or layer != "polygons" or not props.get("barrier"):
        return None
    if (rule is not None and "barrier" in rule.when) or props.get("building"):
        return None
    return {k: props[k] for k in BARRIER_OUTLINE_KEYS if props.get(k)}


def _emit(
    rule: Rule,
    source: str,
    props: Mapping[str, str],
    geom: BaseGeometry,
    extra: list[str],
    out: tuple[list[MapFeature], RuleReport],
) -> None:
    """One feature per part that passes the size limits; counted once per row."""
    features, report = out
    symbol = rule.symbol
    if symbol is None:
        return
    tags = {"source": source}
    for key in ("osm_id", "osm_type", "building_id", *rule.keep_tags):
        if props.get(key):
            tags[key] = props[key]
    flags = list(rule.flags) + [f for f in extra if f not in rule.flags]
    kept = 0
    for part in _single_parts(geom):
        if rule.min_area_m2 and part.area < rule.min_area_m2:
            report.dropped[f"{symbol} below {rule.min_area_m2} m2"] += 1
        elif rule.min_length_m and part.length < rule.min_length_m:
            report.dropped[f"{symbol} below {rule.min_length_m} m"] += 1
        else:
            features.append(MapFeature(symbol, part, dict(tags), list(flags)))
            kept += 1
    if kept:
        report.mapped[symbol] += 1


def classify(
    rules: list[Rule],
    source: str,
    layer: str,
    rows: Iterable[tuple[Mapping[str, Any], BaseGeometry]],
) -> tuple[list[MapFeature], RuleReport]:
    """Apply rules to (properties-row, geometry) pairs from one source layer.

    Multi-part geometries are split first, so the size limits apply per part.
    """
    out: tuple[list[MapFeature], RuleReport] = ([], RuleReport())
    report = out[1]
    for row, geom in rows:
        if geom is None or geom.is_empty:
            continue
        props = row_properties(row)
        rule, extra = match(rules, source, layer, props)
        name = _describe(source, layer, props)
        # A catch-all with report: true counts rule gaps, but rows with no main
        # tag (address nodes, untagged members) are not gaps a rule could fill.
        if rule is None or (rule.symbol is None and rule.report and NO_MAIN_TAG not in name):
            report.unmapped[name] += 1
        elif rule.symbol is None:
            report.dropped[name] += 1
        else:
            _emit(rule, source, props, geom, extra, out)
        outline = _barrier_outline(rule, source, layer, props)
        if outline is not None:
            line_rule, line_extra = match(rules, source, "lines", outline)
            if line_rule is not None:
                _emit(line_rule, source, outline, geom.boundary, line_extra, out)
    return out

"""Turn source features into ISSprOM MapFeatures using an ordered rules file.

Rules file (YAML): a list of rules. For each source row, the FIRST rule whose
source, layer and conditions all match decides the result. A rule with
`symbol: null` drops the feature on purpose (and is counted as dropped, not
unmapped). Rows no rule matches are counted as unmapped, by their main tag.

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
    "highway",
    "building",
    "barrier",
    "natural",
    "landuse",
    "leisure",
    "amenity",
    "man_made",
    "waterway",
    "kind",
    "layer",
)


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


def _as_condition(value: Any) -> Condition:
    if value is None:
        return None
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def rules_from_list(data: Iterable[Mapping[str, Any]]) -> list[Rule]:
    rules = []
    for i, item in enumerate(data):
        if "source" not in item or "layer" not in item or "symbol" not in item:
            raise ValueError(f"rule {i}: needs source, layer and symbol (null to drop)")
        when = {str(k): _as_condition(v) for k, v in (item.get("when") or {}).items()}
        symbol = item["symbol"]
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
            )
        )
    return rules


def load_rules(path: Path) -> list[Rule]:
    data = yaml.safe_load(path.read_text())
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
    return f"{source}/{layer} (no main tag)"


def classify(
    rules: list[Rule],
    source: str,
    layer: str,
    rows: Iterable[tuple[Mapping[str, Any], BaseGeometry]],
) -> tuple[list[MapFeature], RuleReport]:
    """Apply rules to (properties-row, geometry) pairs from one source layer."""
    features: list[MapFeature] = []
    report = RuleReport()
    for row, geom in rows:
        if geom is None or geom.is_empty:
            continue
        props = row_properties(row)
        rule = next((r for r in rules if r.matches(source, layer, props)), None)
        if rule is None:
            report.unmapped[_describe(source, layer, props)] += 1
            continue
        if rule.symbol is None:
            report.dropped[_describe(source, layer, props)] += 1
            continue
        if rule.min_area_m2 and geom.area < rule.min_area_m2:
            report.dropped[f"{rule.symbol} below {rule.min_area_m2} m2"] += 1
            continue
        if rule.min_length_m and geom.length < rule.min_length_m:
            report.dropped[f"{rule.symbol} below {rule.min_length_m} m"] += 1
            continue
        tags = {"source": source}
        for key in ("osm_id", "osm_type", "building_id", *rule.keep_tags):
            if props.get(key):
                tags[key] = props[key]
        features.append(MapFeature(rule.symbol, geom, tags, list(rule.flags)))
        report.mapped[rule.symbol] += 1
    return features, report

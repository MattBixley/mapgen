"""Markdown and JSON reports for calibration scores."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from mapgen.calibrate.score import Scores


def _f(value: float, digits: int = 3) -> str:
    return "-" if value is None or math.isnan(value) else f"{value:.{digits}f}"


def _clean(obj: Any) -> Any:
    """NaN -> None, so the JSON is standard."""
    if isinstance(obj, float):
        return None if math.isnan(obj) else obj
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [_clean(v) for v in obj]
    return obj


def to_json(scores: list[Scores]) -> str:
    return json.dumps(_clean([s.to_dict() for s in scores]), indent=2)


def _single(s: Scores) -> list[str]:
    minx, miny, maxx, maxy = s.region
    lines = [
        f"- reference: `{Path(s.reference).name}` ({s.objects.get('reference', 0)} objects)",
        f"- built: `{Path(s.built).name}` ({s.objects.get('built', 0)} objects)",
        f"- region (NZTM): {minx:.0f}, {miny:.0f} - {maxx:.0f}, {maxy:.0f} ({s.km2:.3f} km²)",
        f"- cell {s.cell} m; lines drawn at 1:{s.line_scale:.0f}; line tolerance {s.tolerance_m} m",
        "",
        "| score | all cells | areas only |",
        "|---|---:|---:|",
        f"| overall accuracy | {_f(s.accuracy)} | {_f(s.area_accuracy)} |",
        f"| Cohen's kappa | {_f(s.kappa)} | {_f(s.area_kappa)} |",
        "",
        "### Per class (all cells)",
        "",
        "| class | precision | recall | F1 | reference share | built share |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name, c in s.per_class.items():
        lines.append(
            f"| {name} | {_f(c.precision)} | {_f(c.recall)} | {_f(c.f1)} "
            f"| {_f(c.reference_share)} | {_f(c.built_share)} |"
        )
    lines += [
        "",
        f"### Lines within {s.tolerance_m} m",
        "",
        "| class | precision | recall | F1 | reference km | built km |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name, ls in s.lines.items():
        lines.append(
            f"| {name} | {_f(ls.precision)} | {_f(ls.recall)} | {_f(ls.f1)} "
            f"| {_f(ls.reference_km, 2)} | {_f(ls.built_km, 2)} |"
        )
    lines += [
        "",
        "### Density (counts per km², lengths in km/km²)",
        "",
        "| metric | reference | built | built / reference |",
        "|---|---:|---:|---:|",
    ]
    for name, d in s.density.items():
        ratio = d["built"] / d["reference"] if d["reference"] else math.nan
        lines.append(f"| {name} | {_f(d['reference'], 1)} | {_f(d['built'], 1)} | {_f(ratio, 2)} |")
    lines += ["", "### Confusion matrix (cells; rows reference, columns built)", ""]
    lines.append("| reference \\ built | " + " | ".join(s.classes) + " |")
    lines.append("|---|" + "---:|" * len(s.classes))
    for name, row in zip(s.classes, s.confusion, strict=True):
        lines.append(f"| {name} | " + " | ".join(str(v) for v in row) + " |")
    return lines


def to_markdown(scores: list[Scores], title: str = "Calibration") -> str:
    lines = [f"# {title}", ""]
    if len(scores) > 1:
        lines += [
            "## Variants (best area kappa first)",
            "",
            "| built | accuracy | kappa | area kappa | mean line F1 |",
            "|---|---:|---:|---:|---:|",
        ]
        for s in sorted(scores, key=lambda s: -_key(s.area_kappa)):
            f1s = [v.f1 for v in s.lines.values() if not math.isnan(v.f1)]
            mean = sum(f1s) / len(f1s) if f1s else math.nan
            lines.append(
                f"| `{Path(s.built).name}` | {_f(s.accuracy)} | {_f(s.kappa)} "
                f"| {_f(s.area_kappa)} | {_f(mean)} |"
            )
        lines.append("")
    for s in scores:
        if len(scores) > 1:
            lines += [f"## `{Path(s.built).name}`", ""]
        lines += [*_single(s), ""]
    return "\n".join(lines)


def _key(value: float) -> float:
    return -math.inf if math.isnan(value) else value


def write_report(scores: list[Scores], out: Path, title: str = "Calibration") -> Path:
    """Write ``out`` (markdown) and the same scores as JSON beside it; returns the JSON path."""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(to_markdown(scores, title), encoding="utf-8")
    json_path = out.with_suffix(".json")
    json_path.write_text(to_json(scores), encoding="utf-8")
    return json_path

"""The georeferencing report, as markdown and as one self-contained web page."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from html import escape

import numpy as np
import shapely

from mapgen.calibrate.model import Kind, MapData
from mapgen.regeo.match import CLASSES
from mapgen.regeo.result import GEOREF_ONLY, Result
from mapgen.regeo.warp import XY

SVG_WIDTH = 1000.0
COLOURS = {"reference": "#2563eb", "old": "#dc2626", "new": "#16a34a"}
STYLE = """
body { font: 16px/1.5 system-ui, sans-serif; color: #1d2a1f; max-width: 960px; margin: 2rem auto;
       padding: 0 1rem; }
table { border-collapse: collapse; margin: .5rem 0 1rem; font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: .35rem .9rem .35rem 0; border-bottom: 1px solid #d5dcd6; }
figure { margin: 1rem 0; } svg { width: 100%; height: auto; border: 1px solid #d5dcd6; }
figcaption span { margin-right: 1.2rem; white-space: nowrap; }
figcaption i { display: inline-block; width: 20px; border-top: 3px solid; vertical-align: middle;
               margin-right: .4rem; }
"""


@dataclass(frozen=True)
class Section:
    title: str
    text: str = ""
    header: tuple[str, ...] = ()
    rows: Sequence[tuple[str, ...]] = ()
    bullets: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Report:
    title: str
    intro: str
    findings: list[str]
    sections: list[Section]


def summary(r: Result) -> list[str]:
    """The result in plain lines, for the terminal and the web page."""
    way = "anticlockwise" if r.warp.rotation_deg >= 0 else "clockwise"
    shift = float(np.hypot(*r.warp.shift))
    far = f"{shift:.1f} m" if shift < 10_000 else f"{shift / 1000:.0f} km"
    local = f", local shifts up to {r.warp.max_local_shift:.1f} m" if r.warp.grid else ""
    out = [
        f"old map turned {abs(r.warp.rotation_deg):.2f}° {way}, "
        f"scaled {(r.warp.scale - 1) * 100:+.2f} %, "
        f"middle moved {far}{local}"
    ]
    for name, after in r.after.items():
        b = r.before.get(name)
        was = f"{b.median_m:.1f} m" if b else "no match"
        out.append(f"{name}: median distance {was} -> {after.median_m:.1f} m")
    if r.contours:
        out.append(
            f"contours against the elevation model: {r.contours.before_m:.2f} m "
            f"-> {r.contours.after_m:.2f} m height difference along a contour"
        )
    if r.beyond > 0.05:
        out.append(
            f"{r.beyond:.0%} of the old map lies beyond the lines it was fitted to: "
            "moved, but not checked"
        )
    return out + list(r.notes)


def _distances(r: Result) -> Section:
    rows = []
    for name, a in r.after.items():
        b = r.before.get(name)
        median, share = (f"{b.median_m:.1f} m", f"{b.within_5m:.0%}") if b else ("-", "-")
        rows.append((name, median, f"{a.median_m:.1f} m", share, f"{a.within_5m:.0%}"))
    header = ("Features", "Median before", "Median after", "Within 5 m before", "Within 5 m after")
    return Section(f"Distance to: {r.label}", header=header, rows=rows)


def _objects(r: Result) -> Section:
    if r.model == GEOREF_ONLY:
        return Section("Objects", "The drawing is unchanged.")
    return Section(
        "Objects",
        bullets=[
            f"{r.counts.moved} ground objects moved",
            f"{r.counts.layout} layout objects (north lines, text) left in place on the paper",
            f"{r.counts.backgrounds} background images moved with the drawing",
        ],
    )


def build_report(r: Result, old_name: str) -> Report:
    old, new = r.old_sheet, r.sheet
    sheet = [
        ("Easting", f"{old.easting:.2f}", f"{new.easting:.2f}"),
        ("Northing", f"{old.northing:.2f}", f"{new.northing:.2f}"),
        ("Angle (°)", f"{old.angle_deg:.2f}", f"{new.angle_deg:.2f}"),
    ]
    sections = [Section("Georeferencing", header=("", "Old", "New"), rows=sheet), _distances(r)]
    if r.held_out:
        text = "Mean distance on squares left out of the fit:"
        tried = [f"{k}: {v:.2f} m" for k, v in r.held_out.items()]
        sections.append(Section("Choice of fit", text, bullets=tried))
    sections.append(_objects(r))
    intro = f"Corrected copy: {r.path.name}. Fitted to: {r.source}. Fit: {r.model}."
    return Report(f"Georeferencing: {old_name}", intro, summary(r), sections)


def to_markdown(doc: Report) -> str:
    lines = [f"# {doc.title}", "", doc.intro, "", *(f"- {s}" for s in doc.findings), ""]
    for s in doc.sections:
        lines += [f"## {s.title}", ""]
        if s.text:
            lines += [s.text, ""]
        if s.rows:
            lines += ["| " + " | ".join(s.header) + " |", "|" + "---|" * len(s.header)]
            lines += ["| " + " | ".join(row) + " |" for row in s.rows] + [""]
        if s.bullets:
            lines += [f"- {b}" for b in s.bullets] + [""]
    return "\n".join(lines)


def _list(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{escape(i)}</li>" for i in items) + "</ul>"


def _table(s: Section) -> str:
    head = "".join(f'<th scope="col">{escape(h)}</th>' for h in s.header)
    rows = "".join(
        f'<tr><th scope="row">{escape(row[0])}</th>'
        + "".join(f"<td>{escape(c)}</td>" for c in row[1:])
        + "</tr>"
        for row in s.rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>"


def to_html(doc: Report, figure: str = "") -> str:
    parts = [f"<h1>{escape(doc.title)}</h1>", f"<p>{escape(doc.intro)}</p>", _list(doc.findings)]
    parts.append(figure)
    for s in doc.sections:
        parts.append(f"<h2>{escape(s.title)}</h2>")
        if s.text:
            parts.append(f"<p>{escape(s.text)}</p>")
        if s.rows:
            parts.append(_table(s))
        if s.bullets:
            parts.append(_list(s.bullets))
    body = "\n".join(p for p in parts if p)
    return (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{escape(doc.title)}</title>\n<style>{STYLE}</style>\n</head>\n"
        f"<body>\n{body}\n</body>\n</html>\n"
    )


def ground_lines(data: MapData) -> list[XY]:
    """Lines to show on a map: tracks, fences, power lines, buildings."""
    codes = frozenset().union(*CLASSES.values())
    out = []
    for o in data.objects:
        if o.kind is Kind.POINT or o.code.split(".")[0] not in codes:
            continue
        geom = o.geometry if o.kind is Kind.LINE else o.geometry.boundary
        for part in shapely.get_parts(geom.simplify(0.5)):
            out.append(shapely.get_coordinates(part))
    return out


def overlay_svg(r: Result) -> str:
    """Old, corrected and new lines over each other, where both maps have lines."""
    lines = {"reference": r.reference, "old": r.old, "new": r.new}
    drawn = {k: ground_lines(v) for k, v in lines.items()}
    if not drawn["new"] or not drawn["reference"]:
        return ""
    new, ref = np.vstack(drawn["new"]), np.vstack(drawn["reference"])
    lo = np.maximum(new.min(axis=0), ref.min(axis=0)) - 30
    hi = np.minimum(new.max(axis=0), ref.max(axis=0)) + 30
    if (hi <= lo).any():
        return ""
    k = SVG_WIDTH / (hi[0] - lo[0])
    layers, legend = [], []
    labels = {"reference": r.label, "old": "Old map, as it was", "new": "Old map, corrected"}
    for key, colour in COLOURS.items():
        d = []
        for xy in drawn[key]:
            if (xy.max(axis=0) < lo).any() or (xy.min(axis=0) > hi).any():
                continue
            pts = np.column_stack([xy[:, 0] - lo[0], hi[1] - xy[:, 1]]) * k
            d.append("M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in pts))
        layers.append(f'<path d="{"".join(d)}" stroke="{colour}"/>')
        legend.append(f'<span><i style="border-color:{colour}"></i>{escape(labels[key])}</span>')
    height = (hi[1] - lo[1]) * k
    return (
        f'<figure><svg viewBox="0 0 {SVG_WIDTH:.0f} {height:.0f}" role="img" '
        'aria-label="Old, corrected and reference lines over each other" '
        f'fill="none" stroke-width="1.5">{"".join(layers)}</svg>'
        f"<figcaption>{''.join(legend)}</figcaption></figure>"
    )

"""Symbol codes -> comparable classes, from a YAML file (default: classes.yaml beside this)."""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CLASSES = Path(__file__).with_name("classes.yaml")
KINDS = ("area", "line", "both", "point")


@dataclass(frozen=True)
class SymbolClass:
    index: int  # raster value
    name: str
    kind: str  # area, line, both or point
    priority: int
    codes: tuple[str, ...]
    width_mm: float = 0.25
    line_score: bool = False

    @property
    def fills(self) -> bool:
        return self.kind in ("area", "both")

    @property
    def draws_lines(self) -> bool:
        return self.kind in ("line", "both")


def code_matches(code: str, pattern: str) -> bool:
    """``pattern`` matches ``code`` exactly, as its main number ("406" ~ "406.1"), or by
    fnmatch wildcards."""
    code = code.strip()
    if code == pattern or code.split(".", 1)[0] == pattern:
        return True
    return any(ch in pattern for ch in "*?[") and fnmatch.fnmatchcase(code, pattern)


@dataclass
class ClassConfig:
    classes: list[SymbolClass]
    background: SymbolClass
    fallback: SymbolClass
    density_counts: dict[str, tuple[str, ...]] = field(default_factory=dict)
    density_lengths: dict[str, tuple[str, ...]] = field(default_factory=dict)
    _lookup: dict[str, SymbolClass] = field(default_factory=dict, repr=False)

    @property
    def names(self) -> list[str]:
        return [c.name for c in self.classes]

    def by_name(self, name: str) -> SymbolClass:
        for c in self.classes:
            if c.name == name:
                return c
        raise KeyError(f"no class named {name!r}")

    def classify(self, code: str) -> SymbolClass:
        """The first class with a matching code, else the fallback class."""
        found = self._lookup.get(code)
        if found is None:
            found = next(
                (c for c in self.classes if any(code_matches(code, p) for p in c.codes)),
                self.fallback,
            )
            self._lookup[code] = found
        return found


def _codes(value: Any) -> tuple[str, ...]:
    return tuple(str(v).strip() for v in (value or []))


def parse_classes(data: dict[str, Any]) -> ClassConfig:
    classes = []
    for i, item in enumerate(data.get("classes") or []):
        kind = str(item.get("kind", "area"))
        if kind not in KINDS:
            raise ValueError(f"class {item.get('name')!r}: kind must be one of {KINDS}")
        classes.append(
            SymbolClass(
                index=i,
                name=str(item["name"]),
                kind=kind,
                priority=int(item.get("priority", i)),
                codes=_codes(item.get("codes")),
                width_mm=float(item.get("width_mm", 0.25)),
                line_score=bool(item.get("line_score", False)),
            )
        )
    if not classes:
        raise ValueError("no classes defined")
    names = [c.name for c in classes]
    if len(set(names)) != len(names):
        raise ValueError("class names must be unique")
    density = data.get("density") or {}
    config = ClassConfig(
        classes=classes,
        background=classes[0],
        fallback=classes[0],
        density_counts={k: _codes(v) for k, v in (density.get("counts") or {}).items()},
        density_lengths={k: _codes(v) for k, v in (density.get("lengths") or {}).items()},
    )
    config.background = config.by_name(str(data.get("background", names[0])))
    config.fallback = config.by_name(str(data.get("fallback", names[0])))
    return config


def load_classes(path: Path | None = None) -> ClassConfig:
    data = yaml.safe_load(Path(path or DEFAULT_CLASSES).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a mapping")
    return parse_classes(data)

"""Files that ship with mapgen: symbol rules, council and layer configs, pullauta settings.

They live inside the package so that an installed mapgen finds them from any
folder. (The folder is not called ``data``: .gitignore skips that name, and the
wheel build leaves out whatever git ignores.)
"""

from __future__ import annotations

from pathlib import Path

RESOURCES = Path(__file__).resolve().parent
RULES_DIR = RESOURCES / "rules"
CONFIG_DIR = RESOURCES / "config"
COUNCIL_DIR = CONFIG_DIR / "council"

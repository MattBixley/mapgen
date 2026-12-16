"""The feature stage in pipeline order, and the rules file against the symbol set."""

from __future__ import annotations

from pathlib import Path

import pytest
from shapely.geometry import LineString, box

from mapgen.features.clean import clean
from mapgen.features.compliance import check_compliance
from mapgen.features.gaps import fill_gaps
from mapgen.features.merge import add_greens, merge_landcover
from mapgen.features.model import MapFeature
from mapgen.features.rules import load_rules
from mapgen.omap.symbols import find_symbol_set, load_symbol_set
from mapgen.resources import RULES_DIR
from mapgen.terrain.barriers import cliffs_to_retaining_walls

RULES = RULES_DIR / "issprom2019.yaml"
# The default OpenOrienteering Mapper install, as WSL sees it.
OOM_SETS = Path("/mnt/c/Program Files (x86)/OpenOrienteering Mapper 0.9.6/symbol sets")


def _symbol_set_path() -> Path | None:
    for root in (None, OOM_SETS):
        try:
            return find_symbol_set(root, 4000)
        except FileNotFoundError:
            continue
    return None


@pytest.mark.skipif(_symbol_set_path() is None, reason="no ISSprOM symbol set installed")
def test_every_rule_symbol_exists_in_the_symbol_set() -> None:
    path = _symbol_set_path()
    assert path is not None
    sset = load_symbol_set(path)  # with mapgen's own extra symbols
    missing = sorted({r.symbol for r in load_rules(RULES) if r.symbol} - set(sset.by_code))
    assert missing == []


def f(symbol: str, geom: object, source: str, flags: list[str] | None = None) -> MapFeature:
    return MapFeature(symbol, geom, {"source": source}, flags or [])


def test_feature_stage_in_pipeline_order() -> None:
    """private -> merge -> greens -> cliffs -> clean -> compliance -> gaps.

    Finds features.md #1 (lidar 513.2 beside an OSM wall), #4/#13 (gap fill
    and impassable vegetation) and M1 (landcover over water) together.
    """
    frame = box(0, 0, 100, 100)
    mapped = [
        f("521", box(10, 10, 30, 30), "lds"),
        f("515", LineString([(10, 40), (60, 40)]), "osm"),
        f("520", box(60, 60, 100, 100), "property"),
        f("301", box(0, 70, 30, 100), "osm"),  # a pond
        f("410", box(40, 0, 60, 8), "osm"),
    ]
    landcover = [
        f("501.5", box(0, 60, 40, 100), "landcover", ["paved?"]),  # over the pond
        f("405", box(70, 10, 100, 40), "landcover"),
    ]
    greens = [f("406", box(0, 80, 20, 100), "pullauta")]  # in the pond
    terrain = [f("202", LineString([(12, 40.6), (58, 40.6)]), "terrain")]  # along the wall

    feats = merge_landcover(mapped + terrain, landcover)
    feats = add_greens(feats, greens)
    feats = cliffs_to_retaining_walls(feats)
    feats, _ = clean(feats, frame)
    feats, _ = check_compliance(feats, 4000, frame)
    feats, _ = fill_gaps(feats, frame)

    pond = box(0, 70, 30, 100)
    over_pond = [x for x in feats if x.symbol != "301" and x.geometry.intersection(pond).area > 1]
    assert over_pond == []
    assert not any(x.symbol in ("202", "513.2") for x in feats)  # duplicate of the 515
    impassable = sum(x.geometry.area for x in feats if x.symbol == "410")
    assert impassable == pytest.approx(160)  # never grown by gap fill

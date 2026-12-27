"""Map types (sprint / forest): validation, rules files and symbol sets."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from mapgen.area import STANDARDS, Area, area_from_dict, rules_path_for
from mapgen.features.rules import load_rules
from mapgen.fetch.council import CLASSES
from mapgen.omap.symbols import (
    ISOM_ALIASES,
    NSMAP,
    SymbolSet,
    find_symbol_set,
    load_symbol_set,
    symbol_set_for,
    symbols_dir_from_env,
)
from mapgen.pipeline import load_lds_layers
from mapgen.resources import CONFIG_DIR, RULES_DIR

RULES = RULES_DIR
BASE: dict[str, Any] = {"name": "t", "bbox": [1409558, 4920935, 1410555, 4922285]}

# Council classes (config/council/*.yaml, column cls) every rules file must map.
COUNCIL_CLASSES = sorted(CLASSES)


def test_sprint_defaults() -> None:
    a = area_from_dict(BASE)
    assert (a.map, a.scale, a.contour_interval_m) == ("sprint", 4000, 2.5)
    assert a.standard.standard == "ISSprOM 2019-2"
    assert rules_path_for(a, RULES).name == "issprom2019.yaml"


def test_forest_defaults() -> None:
    a = area_from_dict({**BASE, "map": "forest"})
    assert (a.scale, a.contour_interval_m) == (15000, 5.0)
    assert a.standard.symbol_scale(a.scale) == 15000
    assert rules_path_for(a, RULES).name == "isom2017.yaml"
    b = area_from_dict({**BASE, "map": "forest", "scale": 10000, "contour_interval_m": 2.5})
    assert b.standard.symbol_scale(10000) == 10000


def test_sprint_3000_uses_the_4000_set() -> None:
    a = area_from_dict({**BASE, "scale": 3000, "contour_interval_m": 2})
    assert a.standard.symbol_scale(a.scale) == 4000
    assert a.standard.symbol_enlargement(3000) == pytest.approx(4 / 3)
    assert a.standard.symbol_enlargement(4000) == 1.0
    assert STANDARDS["forest"].symbol_enlargement(10000) == 1.0  # OOM has that set


def test_sprint_allows_5_m_contours_for_steep_areas() -> None:
    assert area_from_dict({**BASE, "contour_interval_m": 5}).contour_interval_m == 5


@pytest.mark.parametrize(
    ("patch", "message"),
    [
        ({"scale": 10000}, "1:10000 is a forest scale, use map: forest"),
        ({"map": "forest", "scale": 4000}, "1:4000 is a sprint scale, use map: sprint"),
        ({"scale": 6000}, r"sprint map \(ISSprOM 2019-2\) is 1:4000 or 1:3000, not 1:6000$"),
        ({"scale": 5000}, "1:5000 is a mtbo scale, use map: mtbo"),
        ({"map": "mtbo", "scale": 12500}, "is 1:15000 or 1:10000 or 1:7500 or 1:5000"),
        ({"map": "mtbo", "scale": 5000, "contour_interval_m": 2}, "mtbo map uses 5 m or 2.5 m"),
        ({"map": "trail"}, "map must be one of sprint, forest"),
        ({"contour_interval_m": 4}, "sprint map uses 2.5 m or 2 m or 5 m contours, not 4 m"),
        ({"map": "forest", "contour_interval_m": 2}, "uses 5 m or 2.5 m contours"),
    ],
)
def test_bad_map_type_scale_or_contours(patch: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        area_from_dict({**BASE, **patch})


def test_rules_path_missing(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="ISOM 2017-2 rules file"):
        rules_path_for(
            Area("t", (0, 0, 1, 1), map="forest", scale=15000, contour_interval_m=5), tmp_path
        )


def _fake_sets(root: Path) -> None:
    for scale, name in (
        (4000, "ISSprOM 2019_4000.omap"),
        (10000, "ISOM 2017-2_10000.omap"),
        (15000, "ISOM 2017-2_15000.omap"),
    ):
        (root / str(scale)).mkdir()
        (root / str(scale) / name).write_text("x", encoding="utf-8")


def test_symbol_set_for(tmp_path: Path) -> None:
    _fake_sets(tmp_path)
    sprint = area_from_dict({**BASE, "scale": 3000})
    forest10 = area_from_dict({**BASE, "map": "forest", "scale": 10000})
    forest15 = area_from_dict({**BASE, "map": "forest"})
    assert symbol_set_for(sprint, tmp_path).name == "ISSprOM 2019_4000.omap"
    assert symbol_set_for(forest10, tmp_path).name == "ISOM 2017-2_10000.omap"
    assert symbol_set_for(forest15, tmp_path).name == "ISOM 2017-2_15000.omap"
    (tmp_path / "10000" / "ISOM 2017-2_10000.omap").unlink()
    with pytest.raises(FileNotFoundError, match=r"1:10000 .*15000/ISOM 2017-2_15000\.omap"):
        symbol_set_for(forest10, tmp_path)


@pytest.mark.parametrize("map_type", list(STANDARDS))
def test_rules_map_every_council_class(map_type: str) -> None:
    std = STANDARDS[map_type]
    rules = [r for r in load_rules(RULES / std.rules_file) if r.source == "council"]

    def covers(cond: object, cls: str) -> bool:
        return cond == cls or (isinstance(cond, list) and cls in cond)

    for cls in COUNCIL_CLASSES:
        assert any(covers(r.when.get("cls"), cls) for r in rules), f"{std.rules_file}: no {cls}"


@pytest.mark.parametrize("map_type", list(STANDARDS))
def test_rules_decide_every_lds_layer(map_type: str) -> None:
    """Every layer in config/lds_layers.yaml has a rule; sprint maps draw no Topo50."""
    std = STANDARDS[map_type]
    rules = [r for r in load_rules(RULES / std.rules_file) if r.source == "lds"]
    config = CONFIG_DIR / "lds_layers.yaml"
    names = [layer.name for layer in load_lds_layers(config)]
    assert {"streams", "tracks", "crown_land"} <= set(names)
    for name in names:
        mine = [r for r in rules if r.layer == name]
        assert mine, f"{std.rules_file}: no rule for lds layer {name}"
        if map_type == "sprint":
            assert all(r.symbol is None for r in mine), f"{name} drawn on sprint maps"


# --- real OOM symbol sets (need MAPGEN_OOM_SYMBOLS) --------------------------------------------


def _real_dir() -> Path | None:
    root = symbols_dir_from_env()
    try:
        find_symbol_set(root, 10000, "ISOM 2017-2")
        find_symbol_set(root, 4000, "ISSprOM 2019")
    except FileNotFoundError:
        return None
    return root


needs_oom = pytest.mark.skipif(_real_dir() is None, reason="OOM symbol sets not available")


@needs_oom
@pytest.mark.parametrize(
    ("map_type", "scale"),
    [("sprint", 4000), ("sprint", 3000), ("forest", 10000), ("forest", 15000)],
)
def test_every_rule_symbol_exists(map_type: str, scale: int) -> None:
    std = STANDARDS[map_type]
    contour = std.default_contour_m
    area = Area("t", (0, 0, 1, 1), map=map_type, scale=scale, contour_interval_m=contour)
    sset = load_symbol_set(symbol_set_for(area, _real_dir()))
    assert sset.set_id == std.symbol_prefix
    missing = sorted(
        {
            r.symbol
            for r in load_rules(RULES / std.rules_file)
            if r.symbol and not sset.get(r.symbol)
        }
    )
    assert missing == [], f"{std.rules_file}: symbols not in {sset.path.name}: {missing}"


@needs_oom
def test_isom_set_extras_and_aliases() -> None:
    root = _real_dir()
    assert root is not None
    for scale, spacing in ((10000, 30000), (15000, 20000)):
        sset = load_symbol_set(find_symbol_set(root, scale, "ISOM 2017-2"))
        assert sset.north_line_spacing_um() == spacing
        for code in ("900", "901", "902"):
            assert sset.get(code) is not None
        for old, new in ISOM_ALIASES.items():
            info = sset.get(old)
            assert info is not None and info.code == new
        assert sset.get("410.1") is not None and sset.get("410.1").code == "410.1"  # type: ignore[union-attr]
    sprint = load_symbol_set(find_symbol_set(root, 4000, "ISSprOM 2019"))
    assert sprint.aliases == {}
    assert sprint.north_line_spacing_um() == 30000


def test_renumbered_isom_symbols_resolve(tmp_path: Path) -> None:
    """A symbol set with ISOM 2017-2 Revision 6 numbers has 105.1 and 513.1, not 105 and 513."""
    codes = ("105.1", "513.1", "513.2")
    symbols = "".join(f'<symbol type="2" id="{i}" code="{c}"/>' for i, c in enumerate(codes))
    path = tmp_path / "ISOM 2017-2_15000.omap"
    path.write_text(
        '<map xmlns="http://openorienteering.org/apps/mapper/xml/v2" version="9">'
        f'<colors/><barrier><symbols id="ISOM 2017-2">{symbols}</symbols></barrier></map>',
        encoding="utf-8",
    )
    sset = load_symbol_set(path, add_extras=False)
    got = {c: info.code for c in ("105", "513", "513.1", "513.2") if (info := sset.get(c))}
    assert got == {"105": "105.1", "513": "513.1", "513.1": "513.1", "513.2": "513.2"}


def test_symbol_enlargement_by_standard() -> None:
    """Only 1:3000 scales Mapper's set: the ISOM 1:10000 set is already at 150 %."""
    got = {
        (name, scale): std.symbol_enlargement(scale)
        for name, std in STANDARDS.items()
        for scale in std.scales
    }
    assert got.pop(("sprint", 3000)) == pytest.approx(4 / 3)
    assert set(got.values()) == {1.0}


@needs_oom
def test_1_3000_enlarges_every_symbol() -> None:
    path = find_symbol_set(_real_dir(), 4000, "ISSprOM 2019")
    plain, big = load_symbol_set(path), load_symbol_set(path, enlargement=4 / 3)
    assert big.north_line_spacing_um() == 40000  # 120 m on the ground at 1:3000

    def width(sset: SymbolSet, code: str) -> str | None:
        elem = sset.symbol_element(code)
        assert elem is not None
        return elem.find("o:line_symbol", NSMAP).get("line_width")  # type: ignore[union-attr]

    assert (width(plain, "101"), width(big, "101")) == ("210", "280")
    assert (width(plain, "411.1"), width(big, "411.1")) == ("400", "533")
    assert width(plain, "900") == width(big, "900")  # mapgen's frame is not a map symbol


@needs_oom
def test_uncrossable_vegetation_keeps_other_colours() -> None:
    """Dark green goes in the middle of the colour list: references must follow."""
    path = find_symbol_set(_real_dir(), 4000, "ISSprOM 2019")
    plain, full = load_symbol_set(path, add_extras=False), load_symbol_set(path)

    def names(sset: SymbolSet) -> list[str]:
        colors = sset.colors.findall("o:color", NSMAP)
        assert [int(c.get("priority", "-1")) for c in colors] == list(range(len(colors)))
        return [c.get("name", "") for c in colors]

    def used(sset: SymbolSet, code: str) -> list[str]:
        elem, table = sset.symbol_element(code), names(sset)
        assert elem is not None
        refs = [e.get(k) for e in elem.iter() for k in ("color", "inner_color", "outer_color")]
        return [table[int(r)] for r in refs if r not in (None, "-1")]

    for info in plain.infos:
        assert used(plain, info.code) == used(full, info.code), info.code
    assert used(full, "411") != used(full, "411.1") != used(full, "410.1")
    assert all("Dark green" in used(full, c)[0] for c in ("411", "411.1"))
    order = names(full)
    assert order.index(used(full, "411.1")[0]) < order.index("Brown 100%")
    assert order.index("Brown 100%") < order.index(used(full, "411")[0])
    assert order.index(used(full, "411")[0]) < order.index("Green 100% for area features")

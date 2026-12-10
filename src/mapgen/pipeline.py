"""The full build: fetch -> terrain -> classify -> clean -> .omap.

Each stage caches its outputs under data/cache/<area>/, so a rebuild after a
rules change only re-runs classify, clean and write.
"""

from __future__ import annotations

import json
import logging
import shutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import geopandas as gpd
import pyogrio
import yaml
from shapely.geometry.base import BaseGeometry

from mapgen.aids import AccessNote, access_notes, property_template
from mapgen.area import Area
from mapgen.cache import Workspace
from mapgen.features.clean import NarrowPassage, clean
from mapgen.features.compliance import ComplianceReport, check_compliance
from mapgen.features.gaps import fill_gaps
from mapgen.features.merge import add_greens, merge_landcover
from mapgen.features.model import MapFeature
from mapgen.features.private import private_land
from mapgen.features.rules import Rule, RuleReport, classify, load_rules
from mapgen.fetch.basemaps import fetch_aerial
from mapgen.fetch.council import fetch_council, load_council
from mapgen.fetch.elevation import fetch_dem
from mapgen.fetch.lds import fetch_buildings, fetch_lds_layer
from mapgen.fetch.lidar import fetch_lidar
from mapgen.fetch.osm import fetch_osm
from mapgen.omap.georef import georef_for_area
from mapgen.omap.surround import build_surround, frame_polygon
from mapgen.omap.symbols import find_symbol_set, load_symbol_set
from mapgen.omap.writer import Template, WriteReport, write_omap
from mapgen.terrain.barriers import cliffs_to_retaining_walls, detect_barriers
from mapgen.terrain.demxyz import dem_to_xyz
from mapgen.terrain.dxf import read_terrain
from mapgen.terrain.landcover import derive_landcover
from mapgen.terrain.lastools import prepare_points
from mapgen.terrain.pullauta import run_pullauta
from mapgen.terrain.pullauta_vege import (
    greens_from_shapefiles,
    vegetation_levels,
    write_level_shapefiles,
)
from mapgen.terrain.rasters import hillshade, local_relief, steepness
from mapgen.tools import TOOLS, locate

log = logging.getLogger(__name__)

DEFAULT_RULES = Path("rules/issprom2019.yaml")
DEFAULT_PULLAUTA_INI = Path("config/pullauta-sprint.ini")
DEFAULT_LDS_LAYERS = Path("config/lds_layers.yaml")


@dataclass(frozen=True)
class LdsLayer:
    id: int
    name: str
    columns: tuple[str, ...] | None = None


def load_lds_layers(path: Path = DEFAULT_LDS_LAYERS) -> list[LdsLayer]:
    """Extra LINZ layers to fetch, from config/lds_layers.yaml."""
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text()) or {}
    layers = []
    for item in data.get("layers") or []:
        cols = item.get("columns")
        layers.append(LdsLayer(int(item["id"]), str(item["name"]), tuple(cols) if cols else None))
    names = [layer.name for layer in layers]
    if "buildings" in names or len(set(names)) != len(names):
        raise ValueError(f"{path}: layer names must be unique and not 'buildings'")
    return layers


@dataclass
class Sources:
    """Cached inputs for one area; None where a source wasn't fetched."""

    osm: Path | None = None
    lds: Path | None = None
    terrain: Path | None = None
    aerial: Path | None = None
    hillshade: Path | None = None
    steepness: Path | None = None
    relief: Path | None = None
    property: Path | None = None
    vegetation: Path | None = None
    pullauta_map: Path | None = None  # pullauta's rendered base map (lidar runs)
    vege_bitmap: Path | None = None  # pullauta vegetation_bit.png (lidar runs)
    vege_pgw: Path | None = None
    council: Path | None = None
    landcover: list[MapFeature] = field(default_factory=list)
    landcover_tif: Path | None = None
    credits: list[str] = field(default_factory=list)


@dataclass
class BuildResult:
    omap: Path
    report_path: Path
    write: WriteReport
    rules: RuleReport
    passages: list[NarrowPassage]
    flags: Counter[str]
    compliance: ComplianceReport | None = None


def _tool(name: str) -> Path:
    spec = next(s for s in TOOLS if s.name == name)
    status = locate(spec)
    if status.path is None:
        raise RuntimeError(f"{name} not found: set {spec.env_var} in .env (run `mapgen doctor`)")
    return status.path


def _lidar_credit(metadata: Path) -> str:
    """'Lidar 2021: <licensors> via OpenTopography (<licence>)', from the dataset citation."""
    meta = json.loads(metadata.read_text())
    year = str(meta.get("temporal_coverage", ""))[:4]
    licensors = str(meta.get("citation", "")).split(" (")[0] or str(meta.get("source", ""))
    licence = meta.get("licence", "CC BY 4.0")
    return f"Lidar {year}: {licensors}, via OpenTopography ({licence})"


def _dem_credit(dem: Path) -> str:
    """'Elevation <year>: <licensors>, Toitū Te Whenua LINZ (CC BY 4.0)', from dem.json."""
    meta_path = dem.with_suffix(".json")
    if not meta_path.exists():
        return "Elevation: Toitū Te Whenua LINZ (CC BY 4.0)"
    sources = json.loads(meta_path.read_text()).get("sources", [])
    licensors = sorted(
        {
            p.removesuffix(" (licensor)")
            for s in sources
            for p in s.get("providers", [])
            if p.endswith("(licensor)")
        }
    )
    years = sorted({str(s.get("end", ""))[:4] for s in sources if s.get("end")})
    who = ", ".join([*licensors, "Toitū Te Whenua LINZ"])
    return f"Elevation {'/'.join(years)}: {who} (CC BY 4.0)".replace("Elevation :", "Elevation:")


def _landcover(area: Area, ws: Workspace, dem: Path, src: Sources) -> None:
    """Trees, vegetation, grass and paved candidates from lidar heights + imagery."""
    log.info("landcover: LINZ DSM + aerial/near-infrared imagery")
    try:
        dsm = fetch_dem(area, ws, kind="dsm")
        if src.aerial is None:
            raise RuntimeError("no aerial imagery")
        result = derive_landcover(area, ws, dem, dsm, src.aerial, src.lds)
    except Exception as err:  # no DSM or imagery here: map without landcover
        log.warning("landcover skipped for %s: %s", area.name, err)
        return
    src.landcover = result.features
    src.landcover_tif = result.classes
    log.info(
        "landcover: %d features (greenness from %s)", len(result.features), result.greenness_source
    )


def uses_lidar(area: Area, lidar: bool) -> bool:
    """Lidar terrain unless switched off or the area has no point cloud."""
    return lidar and area.lidar.source not in ("none", "dem")


def fetch_all(area: Area, ws: Workspace, *, lidar: bool = True) -> Sources:
    """Download every source and run the terrain stage (lidar, or the DEM without it)."""
    src = Sources()
    log.info("fetch: OpenStreetMap")
    src.osm = fetch_osm(area, ws)
    src.credits.append("© OpenStreetMap contributors (ODbL)")
    log.info("fetch: LINZ building outlines")
    src.lds = fetch_buildings(area, ws)
    for layer in load_lds_layers():
        log.info("fetch: LINZ layer %d (%s)", layer.id, layer.name)
        try:
            fetch_lds_layer(area, ws, layer.id, layer.name, columns=layer.columns)
        except Exception as err:  # one bad layer shouldn't stop the map
            log.warning("LINZ layer %d (%s) skipped: %s", layer.id, layer.name, err)
    if area.council:
        council = load_council(area.council)
        log.info("fetch: council data (%s)", council.name)
        try:
            src.council = fetch_council(area, ws, council)
            src.credits.append(council.credit)
        except Exception as err:  # council servers come and go; the map still builds
            log.warning("council data (%s) skipped: %s", council.name, err)
    log.info("fetch: LINZ aerial imagery")
    src.aerial = fetch_aerial(area, ws)
    src.credits.append("Buildings, imagery: Toitū Te Whenua LINZ (CC BY 4.0)")
    log.info("fetch: LINZ 1 m DEM + hillshade")
    lidar_terrain = uses_lidar(area, lidar)
    try:
        dem: Path | None = fetch_dem(area, ws)
    except RuntimeError as err:
        if lidar_terrain:
            raise
        log.warning("no 1 m elevation for %s (%s): map has no contours or cliffs", area.name, err)
        dem = None
    if dem is not None:
        src.hillshade = hillshade(dem, ws.cache("terrain") / "hillshade.tif")
        _landcover(area, ws, dem, src)
        src.steepness = steepness(dem, ws.cache("terrain") / "steepness.tif")
        src.relief = local_relief(dem, ws.cache("terrain") / "local-relief.tif")
    if dem is None:
        return src
    pullauta = _tool("karttapullautin")
    if lidar_terrain:
        log.info("fetch: lidar point cloud")
        got = fetch_lidar(area, ws)
        src.credits.insert(0, _lidar_credit(got.metadata))
        log.info("terrain: LAStools clip and clean (%d tiles)", len(got.tiles))
        points = prepare_points(got.tiles, area, ws, _tool("las2las"), _tool("lasinfo"))
        log.info("terrain: karttapullautin (lidar)")
        outputs = run_pullauta(points.laz, ws, pullauta, DEFAULT_PULLAUTA_INI)
        src.vegetation = outputs.png.get("vegetation")
        src.pullauta_map = outputs.png.get("pullautus")
        src.vege_bitmap = outputs.png.get("vegetation_bit")
        src.vege_pgw = outputs.pgw.get("vegetation")
    else:
        src.credits.insert(0, _dem_credit(dem))
        log.info("terrain: DEM to ground points (no lidar point cloud)")
        xyz = dem_to_xyz(dem, ws.cache("terrain") / "dem.xyz")
        log.info("terrain: karttapullautin (DEM)")
        outputs = run_pullauta(xyz, ws, pullauta, DEFAULT_PULLAUTA_INI)
        # No vegetation template: a bare DEM has no canopy returns.
    src.terrain = read_terrain(outputs, area, ws)
    return src


def _explode(features: list[MapFeature]) -> list[MapFeature]:
    """Split multi-part geometries so every feature has one simple geometry."""
    out = []
    for f in features:
        parts: list[BaseGeometry] = list(getattr(f.geometry, "geoms", [f.geometry]))
        for g in parts:
            if not g.is_empty:
                out.append(MapFeature(f.symbol, g, dict(f.tags), list(f.flags), f.rotation_deg))
    return out


def _layers(path: Path) -> list[str]:
    return [str(name) for name, _ in pyogrio.list_layers(path)]


def on_interval(df: gpd.GeoDataFrame, interval_m: float) -> gpd.GeoDataFrame:
    """Keep contours whose height is a whole multiple of the contour interval.

    With form lines off, pullauta still writes its half-interval lines to the
    plain contour layer; they are dropped here. Rows without a height stay.
    """
    if "elevation" not in df.columns:
        return df
    ratio = df["elevation"] / interval_m
    off = (ratio - ratio.round()).abs() > 0.01
    return df[~off.fillna(False).astype(bool)]


def classify_sources(
    src: Sources, rules: list[Rule], contour_interval_m: float = 2.5
) -> tuple[list[MapFeature], RuleReport]:
    report = RuleReport()
    features: list[MapFeature] = []
    inputs = [
        ("lds", src.lds),
        ("osm", src.osm),
        ("council", src.council),
        ("terrain", src.terrain),
    ]
    for source, path in inputs:
        if path is None:
            continue
        for layer in _layers(path):
            if source == "terrain" and layer == "cliff_tick":
                continue  # raw pullauta ticks; the clustered "cliff" layer is used
            df = gpd.read_file(path, layer=layer)
            if source == "terrain" and layer == "contour":
                df = on_interval(df, contour_interval_m)
            records: list[dict[str, Any]] = df.drop(columns="geometry").to_dict("records")
            feats, rep = classify(rules, source, layer, zip(records, df.geometry, strict=True))
            features += feats
            report.merge(rep)
    return _explode(features), report


def _credits_text(src: Sources) -> str:
    return "Draft by mapgen — field check required. " + "; ".join(src.credits)


def _copy_template(path: Path | None, out_dir: Path) -> Path | None:
    if path is None or not path.exists():
        return None
    target = out_dir / path.name
    shutil.copy2(path, target)
    for sidecar in (".pgw", ".tfw", ".aux.xml"):
        side = path.with_suffix(sidecar) if sidecar != ".aux.xml" else Path(str(path) + sidecar)
        if side.exists():
            shutil.copy2(side, out_dir / side.name)
    return target


# Orienteering Australia, "Making a map" / "Printing orienteering maps"
# (docs/research/oa_making_a_map.md).
PRINTING = [
    "- Export a PDF from OOM (File > Export as > PDF) and print that, not from OOM directly.",
    "- Sprint maps: 150 lpi screen; test the printer with the IOF PrintTech sheet first.",
    "- Paper: 100-120 gsm white colour-laser paper (or Pretex/Teslin for waterproof).",
    "- Australian practice prints sprint yellow at 75 % of the spec value.",
]


def write_report(
    path: Path,
    area: Area,
    write: WriteReport,
    rules: RuleReport,
    passages: list[NarrowPassage],
    flags: Counter[str],
    notes: list[AccessNote] | None = None,
    compliance: ComplianceReport | None = None,
) -> None:
    """A Markdown summary of what was mapped, dropped and needs checking."""
    lines = [f"# mapgen build report: {area.name}", ""]
    if notes:
        lines += ["## Check race-day access", ""]
        lines += [f"- {n.kind}: {n.name}" + (f" ({n.detail})" if n.detail else "") for n in notes]
        lines += [""]
    lines += ["## Objects written", ""]
    lines += [f"- {code}: {n}" for code, n in sorted(write.written.items())]
    if write.skipped:
        lines += ["", "## Skipped by the writer", ""]
        lines += [f"- {k}: {n}" for k, n in write.skipped.most_common()]
    lines += ["", "## Field-check flags", ""]
    lines += [f"- {k}: {n}" for k, n in flags.most_common()]
    lines += ["", f"## Narrow passages (< 1.6 m): {len(passages)}", ""]
    lines += [
        f"- {p.width_m} m between {p.symbols[0]} and {p.symbols[1]} "
        f"at E{p.location.x:.0f} N{p.location.y:.0f}"
        for p in passages[:200]
    ]
    if compliance is not None:
        lines += ["", "## Compliance (ISSprOM 2019-2 minimum sizes)", ""]
        lines += compliance.markdown()
    lines += ["", "## Unmapped source features (no rule)", ""]
    lines += [f"- {k}: {n}" for k, n in rules.unmapped.most_common(50)]
    lines += ["", "## Dropped on purpose", ""]
    lines += [f"- {k}: {n}" for k, n in rules.dropped.most_common(50)]
    lines += ["", "## Printing", ""]
    lines += PRINTING
    path.write_text("\n".join(lines) + "\n")


def build(
    area: Area,
    ws: Workspace,
    *,
    rules_path: Path = DEFAULT_RULES,
    symbols_dir: Path | None = None,
    lidar: bool = True,
    sources: Sources | None = None,
) -> BuildResult:
    src = sources or fetch_all(area, ws, lidar=lidar)
    features, rule_report = classify_sources(src, load_rules(rules_path), area.contour_interval_m)

    symbol_set = load_symbol_set(find_symbol_set(symbols_dir, area.scale))
    georef = georef_for_area(area)
    frame = frame_polygon(area, georef)
    if area.private_land:
        private = private_land(src.lds, src.osm)
        log.info("private land: %d olive (520) blocks", len(private))
        features += private
    landcover = src.landcover
    greens: list[MapFeature] = []
    if src.vege_bitmap is not None and src.vege_pgw is not None:
        # Pullauta vegetation -> level shapefiles (no landcover mask); the
        # map greens are read back from them, so the .omap matches the .shp.
        levels = vegetation_levels(src.vege_bitmap, src.vege_pgw)
        shp_dir = write_level_shapefiles(levels, ws.output / "vegetation")
        greens = greens_from_shapefiles(shp_dir)
        log.info("pullauta vegetation: %d green areas -> %s", len(greens), shp_dir)
        # Lidar undergrowth density replaces the landcover shrub patches.
        landcover = [f for f in landcover if f.symbol != "408"]
    features = merge_landcover(features, landcover)
    features = add_greens(features, greens)
    features = cliffs_to_retaining_walls(features)
    if src.landcover_tif is not None and src.landcover_tif.with_name("ndsm.tif").exists():
        ndsm = src.landcover_tif.with_name("ndsm.tif")
        features += detect_barriers(ndsm, src.landcover_tif, features)
    features, passages = clean(features, frame)
    features, compliance = check_compliance(features, area.scale, frame)
    log.info("compliance: %d -> %d features", compliance.features_in, compliance.features_out)
    features, _gaps = fill_gaps(features, frame, src.landcover_tif)
    flags: Counter[str] = Counter(flag for f in features for flag in f.flags)

    src.property = property_template(src.lds, area.buffered_bbox, ws.cache("lds") / "property.tif")
    notes = access_notes(src.lds, frame)
    out = ws.output
    templates = [
        Template(path=p, visible=visible, opacity=opacity)
        for p, visible, opacity in [
            (_copy_template(src.aerial, out), True, 0.6),
            (_copy_template(src.hillshade, out), False, 0.5),
            (_copy_template(src.steepness, out), False, 0.5),
            (_copy_template(src.relief, out), False, 0.6),
            (_copy_template(src.property, out), False, 1.0),
            (_copy_template(src.landcover_tif, out), False, 0.6),
            (_copy_template(src.vegetation, out), False, 0.6),
            (_copy_template(src.pullauta_map, out), False, 0.6),
        ]
        if p is not None
    ]
    surround = build_surround(area, georef, symbol_set, credits=_credits_text(src))
    omap = out / f"{area.name}.omap"
    report = write_omap(
        omap,
        features,
        symbol_set,
        georef,
        templates=templates,
        surround=surround,
        notes=f"Draft generated by mapgen from lidar, LINZ and OSM. {_credits_text(src)}",
    )
    report_path = out / "report.md"
    write_report(report_path, area, report, rule_report, passages, flags, notes, compliance)
    return BuildResult(omap, report_path, report, rule_report, passages, flags, compliance)

"""The full build: fetch -> terrain -> classify -> clean -> .omap.

Each stage caches its outputs under data/cache/<area>/, so a rebuild after a
rules change only re-runs classify, clean and write. Every cache folder records
the extent and settings it was fetched for (cache.Workspace.cache_for); a
change, or ``refresh``, refetches it.

Everything is fetched and processed over the printed frame's envelope plus
buffer (mapgen.extent), not just the area bbox: the frame is turned to magnetic
north, so its corners reach past the bbox.
"""

from __future__ import annotations

import inspect
import json
import logging
import math
import os
import re
import shutil
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import geopandas as gpd
import pyogrio
import rasterio
import requests
import yaml
from rasterio.errors import RasterioError
from shapely.geometry.base import BaseGeometry

from mapgen.aids import AccessNote, access_notes, property_template
from mapgen.area import Area, BBox, rules_path_for
from mapgen.cache import Workspace, atomic_write_text
from mapgen.coverage import coverage_notes, dem_share, lidar_share
from mapgen.extent import data_area
from mapgen.features.checks import CHECK_CODE, check_marks
from mapgen.features.clean import MIN_PASSAGE_MM, NarrowPassage, clean, clip_to_extent
from mapgen.features.compliance import ComplianceReport, check_compliance
from mapgen.features.disagree import DISAGREE_CODE, disagreements
from mapgen.features.gaps import fill_gaps
from mapgen.features.merge import add_greens, merge_landcover
from mapgen.features.model import MapFeature
from mapgen.features.mtbo import adopt_doc_grades, cut_no_entry, near_misses, overprint, to_mtbo
from mapgen.features.openings import MIN_OPENING_MM, narrow_openings, place_crossings
from mapgen.features.private import private_land
from mapgen.features.rideability import with_ride
from mapgen.features.rules import Rule, RuleReport, classify, load_rules
from mapgen.features.symbols import StageCodes, stage_codes
from mapgen.fetch.basemaps import aerial_resolution, capped_resolution, fetch_aerial
from mapgen.fetch.council import fetch_councils, load_council
from mapgen.fetch.declination import with_declination
from mapgen.fetch.doc import CREDIT as DOC_CREDIT
from mapgen.fetch.doc import TRACKS as DOC_TRACKS
from mapgen.fetch.doc import fetch_doc
from mapgen.fetch.elevation import fetch_dem
from mapgen.fetch.lds import fetch_lds
from mapgen.fetch.lidar import METADATA_FILE, TILES_DIR, fetch_lidar
from mapgen.fetch.osm import fetch_osm
from mapgen.omap.georef import Georef, georef_for_area
from mapgen.omap.keep import choose_target, record_built
from mapgen.omap.mtbo_symbols import LIMITATIONS, adapt_to_ismtbom
from mapgen.omap.surround import build_surround, map_polygon
from mapgen.omap.symbols import UNCROSSABLE_HEDGE, load_symbol_set, symbol_set_for
from mapgen.omap.writer import Template, WriteReport, write_omap
from mapgen.resources import CONFIG_DIR
from mapgen.terrain.barriers import cliffs_to_retaining_walls, detect_barriers, detect_shelterbelts
from mapgen.terrain.boulders import walls_to_boulders
from mapgen.terrain.cliff_side import orient_cliffs
from mapgen.terrain.demxyz import dem_to_xyz
from mapgen.terrain.dxf import read_terrain
from mapgen.terrain.generalise import scaled_cleanup
from mapgen.terrain.landcover import derive_landcover, landcover_nir, paved_as
from mapgen.terrain.landforms import landform_template
from mapgen.terrain.lastools import prepare_points
from mapgen.terrain.lidar_grid import Bool2D, LidarRasters, grid_lidar, write_intensity_template
from mapgen.terrain.lidar_vege import DEFAULT_DENSITY, lidar_greens
from mapgen.terrain.pullauta import remove_temp_files, run_pullauta
from mapgen.terrain.pullauta_vege import (
    greens_from_shapefiles,
    vegetation_levels,
    write_level_shapefiles,
)
from mapgen.terrain.rasters import hillshade, local_relief, steepness, vegetation_height
from mapgen.terrain.rock import steep_rock, write_roughness_template
from mapgen.terrain.surfaces import pitches_by_ground, sprint_surfacer
from mapgen.terrain.water import sunlit_ndvi, water_mask, write_water_mask
from mapgen.tools import TOOLS, locate

log = logging.getLogger(__name__)

DEFAULT_PULLAUTA_INI = CONFIG_DIR / "pullauta-sprint.ini"
DEFAULT_LDS_LAYERS = CONFIG_DIR / "lds_layers.yaml"


@dataclass(frozen=True)
class LdsLayer:
    id: int
    name: str
    columns: tuple[str, ...] | None = None


def load_lds_layers(path: Path = DEFAULT_LDS_LAYERS) -> list[LdsLayer]:
    """Extra LINZ layers to fetch, from config/lds_layers.yaml."""
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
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
    dem: Path | None = None  # LINZ 1 m DEM
    dem_contours: bool = False  # contours and cliffs drawn from the DEM, not the lidar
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
    doc: Path | None = None  # DOC visitor tracks
    landcover: list[MapFeature] = field(default_factory=list)
    landcover_tif: Path | None = None
    credits: list[str] = field(default_factory=list)
    extent: BBox | None = None  # NZTM bbox everything was fetched for (frame + buffer)
    grid: LidarRasters | None = None  # lidar point grids (density, canopy, DEM, intensity)
    water: Bool2D | None = None  # water mask on the lidar grid
    water_tif: Path | None = None
    nir: Path | None = None  # landcover/nir.tif fetched in this build (RGBNIR imagery)
    intensity: Path | None = None  # lidar intensity template
    roughness: Path | None = None  # lidar ground roughness template (rock hints)
    skipped: list[str] = field(default_factory=list)  # "<stage> skipped: <reason>", for report.md

    def add_notes(self, notes: list[str]) -> None:
        """Log notes and list them in report.md."""
        for note in notes:
            log.warning("%s", note)
        self.skipped += notes


@dataclass
class BuildResult:
    omap: Path
    report_path: Path
    write: WriteReport
    rules: RuleReport
    passages: list[NarrowPassage]
    flags: Counter[str]
    compliance: ComplianceReport | None = None
    kept: Path | None = None  # an edited map this build left alone
    backup: Path | None = None  # copy of the edited map this build replaced


def _tool(name: str) -> Path:
    spec = next(s for s in TOOLS if s.name == name)
    status = locate(spec)
    if status.path is None:
        raise RuntimeError(
            f"{name} not found: {status.why_missing} (`mapgen doctor` shows what is missing)"
        )
    return status.path


def _lidar_credit(metadata: Path) -> str:
    """'Lidar 2021: <licensors> via OpenTopography (<licence>)', from the dataset citation."""
    meta = json.loads(metadata.read_text(encoding="utf-8"))
    year = str(meta.get("temporal_coverage", ""))[:4]
    licensors = str(meta.get("citation", "")).split(" (")[0] or str(meta.get("source", ""))
    licence = meta.get("licence", "CC BY 4.0")
    return f"Lidar {year}: {licensors}, via OpenTopography ({licence})"


def _dem_credit(dem: Path) -> str:
    """'Elevation <year>: <licensors>, Toitū Te Whenua LINZ (CC BY 4.0)', from dem.json."""
    meta_path = dem.with_suffix(".json")
    if not meta_path.exists():
        return "Elevation: Toitū Te Whenua LINZ (CC BY 4.0)"
    sources = json.loads(meta_path.read_text(encoding="utf-8")).get("sources", [])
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


# Failures that mean "no landcover here" (no DSM or imagery, a server down), as
# opposed to a bug in the landcover code.
EXPECTED_LANDCOVER_ERRORS: tuple[type[BaseException], ...] = (
    RuntimeError,
    LookupError,
    OSError,
    ValueError,
    requests.RequestException,
    RasterioError,
)


# Failures that mean "no DEM this build": no survey covers the area (RuntimeError),
# or the network or an S3 COG read failed. Lidar terrain doesn't need the DEM.
EXPECTED_DEM_ERRORS: tuple[type[BaseException], ...] = (
    RuntimeError,
    OSError,
    requests.RequestException,
    RasterioError,
)


def _landcover(area: Area, ws: Workspace, dem: Path, src: Sources) -> None:
    """Trees, vegetation, grass and paved candidates from lidar heights + imagery.

    The map still builds without landcover, but the reason goes in report.md,
    and anything other than an expected "no data here" failure is logged with
    its traceback, so a bug can't hide as a quiet warning.
    """
    log.info("landcover: LINZ DSM + aerial/near-infrared imagery")
    try:
        dsm = fetch_dem(area, ws, kind="dsm")
        if src.aerial is None:
            raise RuntimeError("no aerial imagery")
        # NIR first, so the lidar water mask (which landcover reads) gets its NDVI test.
        src.nir = landcover_nir(area, ws, dem, dsm)
        _water(ws, src)
        result = derive_landcover(
            area,
            ws,
            dem,
            dsm,
            src.aerial,
            src.lds,
            use_nir=src.nir is not None,
            water=src.water_tif,
            surfacer=sprint_surfacer(src.osm, src.grid) if area.map == "sprint" else None,
        )
    except Exception as err:  # the map builds without landcover; the report says why
        reason = f"landcover skipped: {type(err).__name__}: {err}"
        if isinstance(err, EXPECTED_LANDCOVER_ERRORS):
            log.warning("%s (%s)", reason, area.name)
        else:
            log.exception("%s (%s): unexpected error", reason, area.name)
        src.skipped.append(reason)
        return
    src.landcover = result.features
    src.landcover_tif = result.classes
    log.info(
        "landcover: %d features (greenness from %s)", len(result.features), result.greenness_source
    )


def uses_lidar(area: Area, lidar: bool) -> bool:
    """Lidar terrain unless switched off or the area has no point cloud."""
    return lidar and area.lidar.source not in ("none", "dem")


# Forest maps: pullauta settings that replace the sprint ini's. Tuned on two
# field-checked club maps, Kuriheka and Waikaia (docs/CALIBRATION.md).
FOREST_PULLAUTA: dict[str, str] = {
    # Form line mode 2 ("5m interval, with some dashed form lines in between if
    # needed"). The half-interval lines become *_intermed contours (dropped by
    # the rules); the selected pieces go to formlines.dxf, drawn as 103.
    "formline": "2",
    # Greens: limits for 406/408/410 (bit codes 2/3/4) and what counts as green.
    "greenshades": "0.8|4.0|5.5",
    "greendetectsize": "3",
    "medianboxsize": "13",
    "topweight": "0",
    "greenground": "0.3",
    "firstandlastreturnasground": "1",
    # Rock faces: lower and less steep ones than the sprint ini, which is set to
    # ignore urban banks. cliffthin 0.7 keeps the tick count (and time) down.
    "cliff1": "1.0",
    "cliff2": "2.0",
    "cliffsteepfactor": "0.2",
    "cliffthin": "0.7",
}


def pullauta_ini(area: Area, ws: Workspace, base: Path = DEFAULT_PULLAUTA_INI) -> Path:
    """A copy of the pullauta ini with the area's contour interval (index = 5 intervals).

    pullauta draws contours at its own ``contour_interval``; classify keeps only
    whole multiples of the area's interval, so an interval that isn't a multiple
    of the ini's silently dropped most contours. The copy is only rewritten when
    its text changes, so pullauta's cache (keyed by the ini's hash) stays valid.
    """
    interval = area.contour_interval_m
    if not (math.isfinite(interval) and interval > 0):
        raise ValueError(f"area {area.name}: contour_interval_m must be > 0, got {interval}")
    text = base.read_text(encoding="utf-8")
    settings = {"contour_interval": f"{interval:g}", "indexcontours": f"{5 * interval:g}"}
    if area.map == "forest":
        settings |= FOREST_PULLAUTA
    elif area.map == "mtbo":  # same terrain, but ISMTBOM has no form lines
        settings |= {k: v for k, v in FOREST_PULLAUTA.items() if k != "formline"}
    for key, value in settings.items():
        text, n = re.subn(rf"^{key}\s*=.*$", f"{key}={value}", text, count=1, flags=re.M)
        if n == 0:
            raise ValueError(f"{base}: no {key}= line to set")
    out = ws.cache("terrain") / "pullauta-build.ini"
    if not out.exists() or out.read_text(encoding="utf-8") != text:
        atomic_write_text(out, text)
    return out


def _stamp(extent: BBox, **settings: Any) -> dict[str, Any]:
    """What a cache folder is made for: the fetch extent (to 0.1 m) and settings."""
    return {"extent": [round(v, 1) for v in extent], **settings}


def _scale_kw(fn: Callable[..., Any], scale: int) -> dict[str, Any]:
    """``{"scale": scale}`` if fn takes a ``scale`` keyword, else nothing."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return {}
    return {"scale": scale} if "scale" in params else {}


def fetch_all(
    area: Area,
    ws: Workspace,
    *,
    lidar: bool = True,
    refresh: bool = False,
    georef: Georef | None = None,
) -> Sources:
    """Download every source and run the terrain stage (lidar, or the DEM without it).

    Everything covers the printed frame plus buffer (mapgen.extent), so the
    declination is looked up first if the area has none. ``refresh`` refetches every source, lidar
    tiles included.
    """
    if georef is None:
        area = with_declination(area, ws, refresh=refresh)
    g = georef if georef is not None else georef_for_area(area)
    darea = data_area(area, g)
    extent = darea.buffered_bbox
    src = Sources(extent=extent)
    base = _stamp(extent)
    log.info("fetch extent (frame + %.0f m): %s", area.buffer_m, [round(v) for v in extent])

    log.info("fetch: OpenStreetMap")
    ws.cache_for("osm", base, refresh=refresh)
    src.osm = fetch_osm(darea, ws)
    src.credits.append("© OpenStreetMap contributors (ODbL)")

    log.info("fetch: LINZ building outlines and layers")
    layers = load_lds_layers()
    stamp = [[layer.id, layer.name, list(layer.columns or [])] for layer in layers]
    ws.cache_for("lds", {**base, "layers": stamp}, refresh=refresh)
    lds = fetch_lds(darea, ws, [(layer.id, layer.name, layer.columns) for layer in layers])
    src.lds = lds.gpkg
    src.skipped += lds.skipped

    log.info("fetch: DOC tracks")
    ws.cache_for("doc", {**base, "url": DOC_TRACKS.url}, refresh=refresh)
    try:
        src.doc, notes = fetch_doc(darea, ws)
        if src.doc is not None:
            src.credits.append(DOC_CREDIT)
        src.skipped += notes
    except Exception as err:  # the DOC server can be down; the map still builds
        reason = f"DOC tracks skipped: {err}"
        log.warning("%s", reason)
        src.skipped.append(reason)

    if area.councils:  # council open data: one or more configs into one council.gpkg
        log.info("fetch: council data (%s)", ", ".join(area.councils))
        ws.cache_for("council", {**base, "council": list(area.councils)}, refresh=refresh)
        try:
            councils = [load_council(name) for name in area.councils]
            # council.gpkg is rebuilt from the cached layers; failed configs are skipped.
            src.council, credits, skipped = fetch_councils(darea, ws, councils)
            src.credits += credits
            src.skipped += skipped
        except Exception as err:  # council servers come and go; the map still builds
            reason = f"council data ({', '.join(area.councils)}) skipped: {err}"
            log.warning("%s", reason)
            src.skipped.append(reason)

    log.info("fetch: LINZ aerial imagery")
    # Tiles are keyed by zoom/col/row and the tile matrices never change: keep them.
    target_res = aerial_resolution(area.scale)  # coarser for forest scales
    basemaps = {**base, "target_res": target_res}
    ws.cache_for("basemaps", basemaps, refresh=refresh, keep=("tiles", "*.json"))
    src.aerial = fetch_aerial(darea, ws, target_res=target_res)
    src.credits.append("Buildings, imagery: Toitū Te Whenua LINZ (CC BY 4.0)")

    log.info("fetch: LINZ 1 m DEM + hillshade")
    lidar_terrain = uses_lidar(area, lidar)
    ws.cache_for("elevation", base, refresh=refresh, keep=("stac",))
    ws.cache_for("landcover", base, refresh=refresh)
    try:
        dem: Path | None = fetch_dem(darea, ws)
    except EXPECTED_DEM_ERRORS as err:
        # Lidar terrain doesn't need the DEM: only its templates and landcover are lost.
        effect = "no hillshade or landcover" if lidar_terrain else "no contours or cliffs"
        log.warning("no 1 m elevation for %s (%s): map has %s", area.name, err, effect)
        src.skipped.append(f"LINZ 1 m DEM skipped: {err}")
        dem = None
    if dem is not None:
        src.dem = dem
        src.hillshade = hillshade(dem, ws.cache("terrain") / "hillshade.tif")
        src.steepness = steepness(dem, ws.cache("terrain") / "steepness.tif")
        src.relief = local_relief(dem, ws.cache("terrain") / "local-relief.tif")
    frame = map_polygon(area, g)
    dem_cover = dem_share(dem, frame) if dem is not None else None
    # With both, `contours: dem` runs pullauta twice: lidar for greens, DEM for the ground.
    src.dem_contours = dem is not None and (area.contours == "dem" or not lidar_terrain)
    if not lidar_terrain:
        src.add_notes(coverage_notes(None, dem_cover, dem_contours=True))
    if lidar_terrain or src.dem_contours:
        pullauta = _tool("karttapullautin")
        ini = pullauta_ini(area, ws)
    if lidar_terrain:
        las2las, lasinfo = _tool("las2las"), _tool("lasinfo")  # before a long download
        log.info("fetch: lidar point cloud")
        lidar_stamp = {**base, "source": area.lidar.source, "dataset": area.lidar.dataset}
        ws.cache_for(
            "lidar",
            lidar_stamp,
            refresh=refresh,
            # Tiles live per dataset (lidar/tiles/<dataset>/), so they survive
            # extent and dataset changes; --refresh refetches them. Flat *.laz
            # from older caches are kept until fetch_lidar migrates them.
            keep=("*_TileIndex.zip", METADATA_FILE, TILES_DIR, "*.laz"),
        )
        got = fetch_lidar(darea, ws)
        src.credits.insert(0, _lidar_credit(got.metadata))
        lidar_cover = lidar_share(got.footprint, frame) if got.footprint is not None else None
        src.add_notes(
            coverage_notes(lidar_cover, dem_cover, got.dataset, dem_contours=src.dem_contours)
        )
        log.info("terrain: LAStools clip and clean (%d tiles)", len(got.tiles))
        points = prepare_points(got.tiles, darea, ws, las2las, lasinfo)
        log.info("terrain: karttapullautin (lidar)")
        outputs = run_pullauta(points.laz, ws, pullauta, ini)
        src.vegetation = outputs.png.get("vegetation")
        src.pullauta_map = outputs.png.get("pullautus")
        src.vege_bitmap = outputs.png.get("vegetation_bit")
        src.vege_pgw = outputs.pgw.get("vegetation")
        _lidar_grid(points.laz, ws, src)
    if src.dem_contours and dem is not None:
        src.credits.insert(0, _dem_credit(dem))
        log.info("terrain: DEM to ground points for the contours")
        xyz = dem_to_xyz(dem, ws.cache("terrain") / "dem.xyz")
        log.info("terrain: karttapullautin (DEM)")
        # Beside the lidar run, whose greens this build also uses.
        folder = "pullauta-dem" if lidar_terrain else "pullauta"
        outputs = run_pullauta(xyz, ws, pullauta, ini, folder=folder)
        # No vegetation template: a bare DEM has no canopy returns.
    if dem is not None:  # after lidar, so landcover can use the lidar water mask
        _landcover(darea, ws, dem, src)
    _water(ws, src)  # no-op if landcover made it; else without NDVI
    if lidar_terrain or dem is not None:
        src.terrain = read_terrain(outputs, darea, ws)
    return src


def _lidar_grid(points: Path, ws: Workspace, src: Sources) -> None:
    """Grid the point cloud once: water mask, vegetation density, intensity,
    shelterbelts and steep rock all read it. Skipped (with a report line) on error."""
    try:
        grid = grid_lidar(points, ws.cache("terrain") / "grid", _tool("las2las"))
    except Exception as err:  # the map still builds from pullauta alone
        reason = f"lidar grid skipped: {type(err).__name__}: {err}"
        log.exception("%s", reason)
        src.skipped.append(reason)
        return
    src.grid = grid
    src.intensity = write_intensity_template(grid, ws.cache("terrain") / "intensity.tif")
    src.roughness = write_roughness_template(grid, ws.cache("terrain") / "roughness.tif")
    log.info("lidar grid: %.1f returns/m2", grid.density)


def _water(ws: Workspace, src: Sources) -> None:
    """The lidar water mask, once per build, after this build's NIR fetch.

    It uses the NDVI test only with ``src.nir`` (fetched in this build), never a
    nir.tif an earlier build left behind, so the first build, a ``--refresh``
    and a plain rebuild of the same area all get the same water (review B3).
    """
    if src.grid is None or src.water is not None:
        return
    grid = src.grid
    ndvi = sunlit_ndvi(src.nir, grid.transform, grid.returns.shape) if src.nir else None
    src.water = water_mask(grid, ndvi)
    src.water_tif = write_water_mask(src.water, grid.transform, ws.cache("terrain") / "water.tif")
    log.info("lidar water mask: %d cells (NDVI: %s)", int(src.water.sum()), ndvi is not None)


def _greens_and_belts(
    features: list[MapFeature],
    greens: list[MapFeature],
    grid: LidarRasters | None,
    *,
    codes: StageCodes,
    scale: int,
) -> list[MapFeature]:
    """Lidar shelterbelts, then the greens: add_greens cuts every 405 (a belt's
    white fill too) where green lies, so a belt never hides a green (review B12)."""
    if grid is not None:
        belts = detect_shelterbelts(grid, features)
        log.info("lidar shelterbelts and tall hedges: %d", len(belts))
        features = features + belts
    return add_greens(features, greens, codes=codes, **_scale_kw(add_greens, scale))


def _cliffs_downhill(features: list[MapFeature], src: Sources) -> list[MapFeature]:
    """Cliff tags to the low side, from the ground model the cliffs were drawn from."""
    if src.grid is not None and not src.dem_contours:
        return orient_cliffs(features, src.grid.dem, src.grid.fine_transform)
    if src.dem is not None and src.dem.exists():
        with rasterio.open(src.dem) as dem:
            heights = dem.read(1, masked=True).astype("float32").filled(math.nan)
            return orient_cliffs(features, heights, dem.transform)
    return features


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
    plain contour layer; they are dropped here. Rows without a height, and
    form lines (which sit between contours by design), stay.
    """
    if "elevation" not in df.columns:
        return df
    ratio = df["elevation"] / interval_m
    off = (ratio - ratio.round()).abs() > 0.01
    if "kind" in df.columns:
        off &= df["kind"] != "formline"
    return df[~off.fillna(False).astype(bool)]


def classify_sources(
    src: Sources, rules: list[Rule], contour_interval_m: float = 2.5, *, mtbo: bool = False
) -> tuple[list[MapFeature], RuleReport]:
    report = RuleReport()
    features: list[MapFeature] = []
    inputs = [
        ("lds", src.lds),
        ("osm", src.osm),
        ("council", src.council),
        ("doc", src.doc),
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
            if mtbo:  # track width, speed and bike access, for the ride rules
                records = [with_ride(source, layer, r) for r in records]
            feats, rep = classify(rules, source, layer, zip(records, df.geometry, strict=True))
            features += feats
            report.merge(rep)
    return _explode(features), report


def _credits_text(src: Sources) -> str:
    return "Draft by mapgen — field check required. " + "; ".join(src.credits)


def _map_facts(area: Area) -> str:
    """Scale, contour interval and specification: ISOM 2.13 wants them on the map."""
    return f"{area.standard.standard}, 1:{area.scale}, contours {area.contour_interval_m:g} m. "


def _height_template(src: Sources, ws: Workspace) -> Path | None:
    """The vegetation height template, if landcover made its height raster."""
    if src.landcover_tif is None:
        return None
    ndsm = src.landcover_tif.with_name("ndsm.tif")
    if not ndsm.exists():
        return None
    out = ws.cache("terrain") / "vegetation-height.tif"
    return vegetation_height(ndsm, src.landcover_tif, out)


def _disagreements(
    features: list[MapFeature], src: Sources, frame: BaseGeometry
) -> list[MapFeature]:
    """Areas where building outlines and lidar heights do not match, inside the map."""
    ndsm = src.landcover_tif.with_name("ndsm.tif") if src.landcover_tif else None
    if src.landcover_tif is None or ndsm is None or not ndsm.exists():
        return []
    found = disagreements(features, ndsm, src.landcover_tif, _survey_year(src.dem))
    log.info("buildings and heights disagree: %d places", len(found))
    return clip_to_extent(found, frame)


def _survey_year(dem: Path | None) -> str:
    """The year of the height data, when all of it is from one year."""
    meta = dem.with_name("dsm.json") if dem is not None else None
    if meta is None or not meta.exists():
        return ""
    sources = json.loads(meta.read_text(encoding="utf-8")).get("sources", [])
    years = {str(s.get("end", ""))[:4] for s in sources}
    return years.pop() if len(years) == 1 else ""


def _landform_template(area: Area, src: Sources, ws: Workspace) -> Path | None:
    """Knoll and pit candidates to check in the field. Forest maps only."""
    if area.map != "forest" or src.dem is None:
        return None
    return landform_template(
        src.dem, ws.cache("terrain") / "landform-candidates.tif", src.landcover_tif
    )


def _copy_template(path: Path | None, out_dir: Path) -> Path | None:
    if path is None or not path.exists():
        return None
    target = out_dir / path.name
    for sidecar in (".pgw", ".tfw", ".aux.xml"):
        side = path.with_suffix(sidecar) if sidecar != ".aux.xml" else Path(str(path) + sidecar)
        if side.exists():
            _copy_atomic(side, out_dir / side.name)
    _copy_atomic(path, target)
    return target


def _copy_atomic(path: Path, target: Path) -> None:
    """Copy via ``<name>.part`` and a rename, so a half-copied template never stays."""
    tmp = target.with_name(target.name + ".part")
    shutil.copy2(path, tmp)
    os.replace(tmp, target)


# Orienteering Australia, "Making a map" / "Printing orienteering maps"
# (docs/research/oa_making_a_map.md).
PRINTING = [
    "- Export a PDF from OOM (File > Export as > PDF) and print that, not from OOM directly.",
    "- Sprint maps: 150 lpi screen; test the printer with the IOF PrintTech sheet first.",
    "- Paper: 100-120 gsm white colour-laser paper (or Pretex/Teslin for waterproof).",
    "- Australian practice prints sprint yellow at 75 % of the spec value.",
]


FLAT_CONTOURS_NOTE = (
    "Contours at 2.5 m: ISOM 2.10 allows them only where the whole map is flat (slope under "
    "5 %, or 5 m contours more than 7 mm apart). Use contour_interval_m: 5 elsewhere."
)

# ISOM 2017-2 hedge: stages emit the ISSprOM line code 410.1, which in ISOM is
# an area symbol with another meaning, so it can't be aliased by code alone.
ISOM_LINE_CODES = {"410.1": "410.4"}


def isom_lines(features: list[MapFeature]) -> list[MapFeature]:
    """Recode ISSprOM line symbols to ISOM 2017-2 for forest maps (lines only)."""
    out = []
    for f in features:
        code = ISOM_LINE_CODES.get(f.symbol)
        if code and f.geometry.geom_type in ("LineString", "MultiLineString"):
            f = MapFeature(code, f.geometry, dict(f.tags), list(f.flags))
        out.append(f)
    return out


def mtbo_notes(features: list[MapFeature], dropped: Counter[str], gaps: int) -> list[str]:
    """The MTBO section of report.md: what is estimated, and what does not comply."""
    tracks = [f for f in features if f.tags.get("mapgen:ride")]
    basis = Counter(f.tags.get("mapgen:ride-data", "default") for f in tracks)
    access = Counter(f.tags.get("mapgen:bike", "unknown") for f in tracks)
    lines = ["This is an ISMTBOM 2022 DRAFT. It does not fully comply with ISMTBOM 2022:", ""]
    lines += [f"- {text}" for text in LIMITATIONS]
    lines += [
        "",
        "Rideability is an estimate, never a measurement: ride every track before the event.",
        "",
        f"- Speed estimated from tags or grades: {basis['estimated']} tracks",
        f"- No speed data, drawn with a default: {basis['default']} tracks",
        f"- Riding allowed by the data: {access['yes']}; forbidden: {access['no']}; "
        f"walk the bike: {access['dismount']}; not recorded: {access['unknown']}",
        f"- Track ends just short of another track (check for a real gap): {gaps}",
        "- Left out, no ISMTBOM symbol or an optional one: "
        + (", ".join(f"{k}: {n}" for k, n in sorted(dropped.items())) or "nothing"),
        "- Off-track riding is taken as forbidden. State the rule on the map or in the event "
        "bulletin, and add 824-830 by hand where riding off the tracks is permitted.",
        "- Print by laser at 150 lpi or finer (IOF printing definitions, February 2022).",
        "- The laws and access rules of the land still apply: a track on this map is not "
        "evidence that bikes may use it.",
    ]
    return lines


def sprint_lines(features: list[MapFeature]) -> list[MapFeature]:
    """Hedge lines to ISSprOM 2019-2: stage code 410.1 -> 411.1 uncrossable vegetation."""
    return [replace(f, symbol=UNCROSSABLE_HEDGE) if f.symbol == "410.1" else f for f in features]


def write_report(
    path: Path,
    area: Area,
    write: WriteReport,
    rules: RuleReport,
    passages: list[NarrowPassage],
    flags: Counter[str],
    notes: list[AccessNote] | None = None,
    compliance: ComplianceReport | None = None,
    skipped: list[str] | None = None,
    mtbo: list[str] | None = None,
    openings: list[NarrowPassage] | None = None,
) -> None:
    """A Markdown summary of what was mapped, dropped and needs checking."""
    lines = [f"# mapgen build report: {area.name}", ""]
    if skipped:
        lines += ["## Skipped or incomplete sources and config fixes (check these)", ""]
        lines += [f"- {reason}" for reason in skipped]
        lines += [""]
    if mtbo:
        lines += ["## Mountain bike map: estimates and symbol set", "", *mtbo, ""]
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
    if marks := write.written.get(CHECK_CODE):
        lines += [
            f"{marks} red rings on the map (symbol {CHECK_CODE}) show where to look. Select a "
            "ring in Mapper to read why, in its tags. Flags that every tree or green carries "
            "are only counted here. To hide the rings, right-click the symbol and choose "
            "**Hide objects with this symbol**; delete them before you print for an event.",
            "",
        ]
    if disputed := write.written.get(DISAGREE_CODE):
        lines += [
            f"{disputed} red hatched areas (symbol {DISAGREE_CODE}): the building outlines and "
            "the lidar heights disagree there.",
            "",
        ]
    lines += [f"- {k}: {n}" for k, n in flags.most_common()]
    min_gap = MIN_PASSAGE_MM * area.standard.m_per_mm(area.scale)
    lines += ["", f"## Narrow passages (< {min_gap:g} m): {len(passages)}", ""]
    lines += [
        f"- {p.width_m} m between {p.symbols[0]} and {p.symbols[1]} "
        f"at E{p.location.x:.0f} N{p.location.y:.0f}"
        for p in passages[:200]
    ]
    if openings:
        min_open = MIN_OPENING_MM * area.standard.m_per_mm(area.scale)
        lines += ["", f"## Narrow openings in barriers (< {min_open:g} m): {len(openings)}", ""]
        lines += ["Widen each one that runners may use to 1.0 mm, close the others.", ""]
        lines += [
            f"- {p.width_m} m between {p.symbols[0]} and {p.symbols[1]} "
            f"at E{p.location.x:.0f} N{p.location.y:.0f}"
            for p in openings[:200]
        ]
    if compliance is not None:
        lines += ["", f"## Compliance ({area.standard.standard} minimum sizes)", ""]
        lines += compliance.markdown()
        if area.map == "forest" and area.contour_interval_m < 5:
            lines += ["", f"- {FLAT_CONTOURS_NOTE}"]
    lines += ["", "## Unmapped source features (no rule)", ""]
    lines += [f"- {k}: {n}" for k, n in rules.unmapped.most_common(50)]
    lines += ["", "## Dropped on purpose", ""]
    lines += [f"- {k}: {n}" for k, n in rules.dropped.most_common(50)]
    lines += ["", "## Printing", ""]
    lines += PRINTING
    atomic_write_text(path, "\n".join(lines) + "\n")


def build(
    area: Area,
    ws: Workspace,
    *,
    rules_path: Path | None = None,
    symbols_dir: Path | None = None,
    lidar: bool = True,
    sources: Sources | None = None,
    refresh: bool = False,
    force: bool = False,
) -> BuildResult:
    """Fetch, classify, clean and write the map.

    A map edited since the last build is kept and the new one written beside it;
    ``force`` replaces it after a backup (mapgen.omap.keep).
    """
    # Settings errors (no declination, unknown paper, no symbol set) fail
    # before minutes of downloads, not after.
    area = with_declination(area, ws, refresh=refresh)
    georef = georef_for_area(area)
    frame = map_polygon(area, georef)
    symbol_set = load_symbol_set(
        symbol_set_for(area, symbols_dir),
        enlargement=area.standard.symbol_enlargement(area.scale),
    )
    mtbo = area.map == "mtbo"
    if mtbo:
        symbol_set = adapt_to_ismtbom(symbol_set, area.scale)
    src = sources or fetch_all(area, ws, lidar=lidar, refresh=refresh, georef=georef)
    features, rule_report = classify_sources(
        src, load_rules(rules_path or rules_path_for(area)), area.contour_interval_m, mtbo=mtbo
    )
    if mtbo:
        features = adopt_doc_grades(features)

    scale = area.scale
    # Paper sizes convert to ground at the standard's m per mm (review B8): the
    # stages take that as a "scale" (15000 for ISOM at 1:10000 and 1:15000).
    size_scale = round(1000 * area.standard.m_per_mm(scale))
    codes = stage_codes(area.map)  # symbol groups of the map's standard (review B4)
    if area.private_land:
        private = private_land(
            src.lds, src.osm, extent=src.extent, **_scale_kw(private_land, size_scale)
        )
        log.info("private land: %d olive (520) blocks", len(private))
        features += private
    if area.map == "sprint":
        features = pitches_by_ground(features, src.landcover_tif)
    landcover = paved_as(src.landcover, codes.guessed_paved)
    greens: list[MapFeature] = []
    if src.grid is not None and area.vegetation_source == "lidar":
        # Lidar undergrowth density on a 1 m grid (Trier NDVD); pullauta's
        # undergrowth uses 18 m cells, too coarse for 1:4000.
        greens = lidar_greens(
            src.grid,
            landcover=src.landcover_tif,
            nir=src.nir,
            water=src.water,
            params=replace(DEFAULT_DENSITY, ndvd_thresholds=area.standard.ndvd_thresholds),
            cleanup=scaled_cleanup(area.green_smoothing),
        )
        log.info("lidar density vegetation: %d green areas", len(greens))
        landcover = [f for f in landcover if f.symbol != "408"]
    elif src.vege_bitmap is not None and src.vege_pgw is not None:
        # Pullauta vegetation -> level shapefiles (no landcover mask); the
        # map greens are read back from them, so the .omap matches the .shp.
        levels = vegetation_levels(src.vege_bitmap, src.vege_pgw)
        shp_dir = write_level_shapefiles(levels, ws.output / "vegetation")
        greens = greens_from_shapefiles(shp_dir)
        log.info("pullauta vegetation: %d green areas -> %s", len(greens), shp_dir)
        # Lidar undergrowth density replaces the landcover shrub patches.
        landcover = [f for f in landcover if f.symbol != "408"]
    features = merge_landcover(
        features, landcover, scale=size_scale, extent=src.extent, overlays=codes.overlays
    )
    features = _greens_and_belts(features, greens, src.grid, codes=codes, scale=size_scale)
    features = cliffs_to_retaining_walls(
        features, codes=codes, **_scale_kw(cliffs_to_retaining_walls, size_scale)
    )
    if src.landcover_tif is not None and src.landcover_tif.with_name("ndsm.tif").exists():
        ndsm = src.landcover_tif.with_name("ndsm.tif")
        features += detect_barriers(
            ndsm,
            src.landcover_tif,
            features,
            codes=codes,
            **_scale_kw(detect_barriers, size_scale),
        )
    if src.grid is not None:
        rock = steep_rock(src.grid, features, codes=codes)
        log.info("lidar steep rock: %d features", len(rock))
        features += rock
    disputed = _disagreements(features, src, frame)
    features, passages = clean(features, frame, codes=codes, **_scale_kw(clean, size_scale))
    openings: list[NarrowPassage] = []
    if area.map == "sprint":
        features = place_crossings(features)
        openings = narrow_openings(features, size_scale)
    features = _cliffs_downhill(features, src)  # before short cliffs become points
    left_out: Counter[str] = Counter()
    if mtbo:  # compliance and the writer see ISMTBOM codes only
        features, left_out = to_mtbo(cut_no_entry(features, area.standard.m_per_mm(scale)))
    features, compliance = check_compliance(features, scale, frame, map_type=area.map)
    log.info("compliance: %d -> %d features", compliance.features_in, compliance.features_out)
    features, _gaps = fill_gaps(
        features,
        frame,
        src.landcover_tif,
        scale=size_scale,
        pullauta_greens=bool(greens),
        no_fill=codes.no_fill,
        guessed_paved=codes.guessed_paved,
    )
    if mtbo:
        features, _ = to_mtbo(features)  # gap fill emits landcover codes
        near = near_misses(features, area.standard.m_per_mm(scale))
        features += overprint(features, area.standard.m_per_mm(scale))
        ride_notes = mtbo_notes(features, left_out, near)
    else:  # ISMTBOM draws boulders only as an optional symbol
        features = walls_to_boulders(features, scale=size_scale, forest=codes.forest)
        ride_notes = None
    if area.map == "forest":
        features = isom_lines(features)
    elif area.map == "sprint":
        features = sprint_lines(features)
    flags: Counter[str] = Counter(flag for f in features for flag in f.flags)
    flags.update(flag for f in disputed for flag in f.flags)
    features = features + check_marks(features, area.standard.m_per_mm(scale)) + disputed

    extent = src.extent if src.extent is not None else data_area(area, georef).buffered_bbox
    property_res = capped_resolution(max(0.5, aerial_resolution(area.scale)), extent)
    src.property = property_template(
        src.lds, extent, ws.cache("lds") / "property.tif", property_res
    )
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
            (_copy_template(_height_template(src, ws), out), False, 0.6),
            (_copy_template(_landform_template(area, src, ws), out), False, 1.0),
            (_copy_template(src.vegetation, out), False, 0.6),
            (_copy_template(src.pullauta_map, out), False, 0.6),
            (_copy_template(src.intensity, out), False, 0.6),
            (_copy_template(src.roughness, out), False, 0.6),
        ]
        if p is not None
    ]
    surround = build_surround(
        area, georef, symbol_set, credits=_map_facts(area) + _credits_text(src)
    )
    target = choose_target(out / f"{area.name}.omap", force=force)
    omap = target.path
    report = write_omap(
        omap,
        features,
        symbol_set,
        georef,
        templates=templates,
        surround=surround,
        notes=f"Draft generated by mapgen from lidar, LINZ and OSM. {_credits_text(src)}",
    )
    record_built(omap)
    report_path = out / "report.md"
    write_report(
        report_path,
        area,
        report,
        rule_report,
        passages,
        flags,
        notes,
        compliance,
        skipped=src.skipped,
        mtbo=ride_notes,
        openings=openings,
    )
    if freed := remove_temp_files(ws.cache("terrain")):
        log.info("deleted %.0f MB of karttapullautin temporary files", freed / 1e6)
    return BuildResult(
        omap,
        report_path,
        report,
        rule_report,
        passages,
        flags,
        compliance,
        kept=target.kept,
        backup=target.backup,
    )

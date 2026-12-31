"""What to fit an old map to: the map mapgen built of the area, or, without one, LINZ,
OpenStreetMap and council data fetched for the ground the old map covers."""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import requests
from pyproj import Transformer
from rasterio.errors import RasterioError

from mapgen.area import NZTM, WGS84, Area
from mapgen.cache import Workspace, atomic_write_json
from mapgen.calibrate.model import Kind, MapData, MapObject
from mapgen.calibrate.score import read_map
from mapgen.features.clean import (
    BUILDING,
    clip_to_extent,
    drop_duplicate_lines,
    prefer_lds_buildings,
)
from mapgen.features.model import MapFeature
from mapgen.features.rules import load_rules
from mapgen.fetch.council import council_for_district, district_at, fetch_councils, load_council
from mapgen.fetch.declination import declination, with_declination
from mapgen.fetch.elevation import fetch_dem
from mapgen.fetch.lds import fetch_lds
from mapgen.fetch.osm import fetch_osm
from mapgen.pipeline import Sources, classify_sources, load_lds_layers
from mapgen.regeo.drawing import Drawing, ground_points
from mapgen.regeo.match import CLASSES
from mapgen.regeo.warp import XY
from mapgen.resources import RULES_DIR

log = logging.getLogger(__name__)

FOLDER = "old-maps"  # data/cache/old-maps/<map> and output/old-maps/<map>
MARGIN_M = 400.0  # around the old map: old datums are up to about 200 m out
PLACED_MARGIN_M = 1000.0  # around a place the user pointed at
MAX_SIDE_M = 15_000.0
MAX_DEM_KM2 = 80.0  # the 1 m model of a larger area doesn't fit comfortably in memory
NZ = (1_050_000.0, 4_700_000.0, 2_150_000.0, 6_250_000.0)  # NZTM
ENOUGH_M = 3000.0  # of precise lines and building walls: Topo50 is not needed
LDS_LAYERS = frozenset({"tracks", "fences", "powerlines"})
FETCH_ERRORS = (RuntimeError, OSError, ValueError, requests.RequestException, RasterioError)
_TO_WGS = Transformer.from_crs(NZTM, WGS84, always_xy=True)
_TO_NZTM = Transformer.from_crs(WGS84, NZTM, always_xy=True)


class NoPlaceError(ValueError):
    """The old map doesn't say where it is, and nor did the user."""


@dataclass(frozen=True)
class Reference:
    data: MapData
    label: str  # for legends: "New map" or "LINZ and OSM"
    source: str  # for the report: the file, or the data and its credits
    declination_deg: float
    dem: Path | None
    out_dir: Path
    notes: tuple[str, ...] = ()


def built_reference(area: Area, path: Path | None = None) -> Reference:
    area = with_declination(area, Workspace(area.name), online=False)
    if area.declination_deg is None:
        raise ValueError(f"area {area.name} has no declination_deg")
    path = path or Path("output") / area.name / f"{area.name}.omap"
    if not path.is_file():
        raise ValueError(
            f"no built map at {path}: run `mapgen build {area.name}` first, or fit the old map "
            "to LINZ and OpenStreetMap data by leaving the area out"
        )
    dem = Path("data/cache") / area.name / "elevation" / "dem.tif"
    out = Path("output") / area.name / "georef"
    return Reference(read_map(path), "New map", path.as_posix(), area.declination_deg, dem, out)


def map_slug(path: Path) -> str:
    """A folder name for an old map file."""
    return re.sub(r"[^a-z0-9]+", "-", path.stem.lower()).strip("-")[:60] or "map"


def workspace(path: Path) -> Workspace:
    return Workspace(map_slug(path), Path("data/cache") / FOLDER, Path("output") / FOLDER)


def place(lat: float, lon: float) -> tuple[float, float]:
    """A latitude and longitude as NZTM, if it is in New Zealand."""
    e, n = _TO_NZTM.transform(lon, lat)
    if not (NZ[0] < e < NZ[2] and NZ[1] < n < NZ[3]):
        raise ValueError(f"{lat:g}, {lon:g} is not in New Zealand: give latitude, longitude")
    return float(e), float(n)


def search_area(drawing: Drawing, at: tuple[float, float] | None) -> Area:
    """The ground to fetch: the old map plus a margin, or around the place given for it."""
    pts = ground_points(drawing.data)
    lo, hi = np.percentile(pts, [0.5, 99.5], axis=0)  # a stray object far off doesn't count
    if at is not None:
        half = float(np.hypot(*(hi - lo))) / 2  # whichever way the map is turned
        lo, hi, margin = np.array(at) - half, np.array(at) + half, PLACED_MARGIN_M
    else:
        margin = MARGIN_M
        mid = (lo + hi) / 2
        if not (NZ[0] < mid[0] < NZ[2] and NZ[1] < mid[1] < NZ[3]):
            raise NoPlaceError(
                "the old map's coordinates are not in New Zealand: say where its middle is, "
                "or which grid it uses"
            )
    if (hi - lo).max() > MAX_SIDE_M:
        raise ValueError(
            f"the old map covers {(hi - lo).max() / 1000:.0f} km: too large, or its scale is wrong"
        )
    # Whole tens of metres, so a small change doesn't fetch everything again.
    x0, y0 = np.floor((lo - margin) / 10) * 10
    x1, y1 = np.ceil((hi + margin) / 10) * 10
    box = (float(x0), float(y0), float(x1), float(y1))
    return Area(map_slug(drawing.path), box, map="forest", scale=15000, contour_interval_m=5.0,
                buffer_m=0.0)  # fmt: skip


def precise_lines(features: list[MapFeature]) -> tuple[list[MapFeature], bool]:
    """Without the LINZ Topo50 lines (1:50 000, about 22 m out), unless little else is there.
    True when they were needed."""
    precise = [f for f in features if f.tags.get("source") != "lds" or f.symbol == BUILDING]
    if sum(o.geometry.length for o in as_map_data(precise).objects) >= ENOUGH_M:
        return precise, False
    full = drop_duplicate_lines(features)
    return full, len(full) > len(precise)


def as_map_data(features: list[MapFeature]) -> MapData:
    """The features an old map can be fitted to, like a map that was read from a file."""
    codes = frozenset().union(*CLASSES.values())
    kinds = {"LineString": Kind.LINE, "Polygon": Kind.AREA}
    objects = []
    for f in features:
        kind = kinds.get(f.geometry.geom_type.removeprefix("Multi"))
        if kind and f.symbol.split(".")[0] in codes:
            objects.append(MapObject(f.symbol, kind, f.geometry))
    return MapData("LINZ and OpenStreetMap", "public", 15000, objects)


def _councils(area: Area, ws: Workspace, stamp: dict[str, object]) -> list[str]:
    """The council configs for the middle of the area (looked up once)."""
    ws.cache_for("district", stamp)
    path = ws.cache("district") / "district.json"
    if not path.is_file():
        x0, y0, x1, y1 = area.bbox
        lon, lat = _TO_WGS.transform((x0 + x1) / 2, (y0 + y1) / 2)
        atomic_write_json(path, {"district": district_at(lat, lon)})
    district = json.loads(path.read_text(encoding="utf-8"))["district"]
    return council_for_district(district) if district else []


def fetch_lines(area: Area, ws: Workspace) -> tuple[MapData, list[str], list[str]]:
    """(tracks, fences, power lines and buildings; credits; notes)."""
    stamp: dict[str, object] = {"extent": list(area.bbox)}
    src = Sources()
    skipped: list[str] = []

    def attempt(what: str, fetch: Callable[[], None]) -> None:
        try:
            fetch()
        except FETCH_ERRORS as err:
            log.warning("%s skipped: %s", what, err)
            skipped.append(f"{what} could not be fetched: {err}")

    def osm() -> None:
        ws.cache_for("osm", stamp)
        src.osm = fetch_osm(area, ws)
        src.osm = src.osm if src.osm.is_file() else None
        src.credits.append("© OpenStreetMap contributors (ODbL)")

    def lds() -> None:
        ws.cache_for("lds", stamp)
        layers = [x for x in load_lds_layers() if x.name in LDS_LAYERS]
        got = fetch_lds(area, ws, [(x.id, x.name, x.columns) for x in layers])
        src.lds = got.gpkg
        skipped.extend(got.skipped)
        src.credits.append("Toitū Te Whenua LINZ (CC BY 4.0)")

    def council() -> None:
        names = _councils(area, ws, stamp)
        if names:
            ws.cache_for("council", {**stamp, "council": names})
            src.council, credit, missed = fetch_councils(area, ws, [load_council(n) for n in names])
            src.credits.extend(credit)
            skipped.extend(missed)

    attempt("OpenStreetMap", osm)
    attempt("LINZ data", lds)
    attempt("Council data", council)
    if src.osm is None and src.lds is None:
        raise RuntimeError("no data to fit the old map to. " + " ".join(skipped))
    features, _ = classify_sources(src, load_rules(RULES_DIR / "isom2017.yaml"))
    # Sources return whole lines: a power line can run on for 100 km.
    here = clip_to_extent(prefer_lds_buildings(features), area.bbox)
    used, rough = precise_lines(here)
    if rough:
        skipped.append(
            "Few precise lines here, so LINZ Topo50 lines were used too (about 22 m accuracy)."
        )
    return as_map_data(used), src.credits, skipped


def _heights(area: Area, ws: Workspace) -> Path | None:
    x0, y0, x1, y1 = area.bbox
    if (x1 - x0) * (y1 - y0) / 1e6 > MAX_DEM_KM2:
        return None
    ws.cache_for("elevation", {"extent": list(area.bbox)}, keep=("stac",))
    try:
        return fetch_dem(area, ws)
    except FETCH_ERRORS as err:  # only a check is lost
        log.warning("no elevation model: %s", err)
        return None


def public_reference(
    drawing: Drawing, at: tuple[float, float] | None = None, *, ws: Workspace | None = None
) -> Reference:
    """LINZ, OpenStreetMap and council data for the old map's ground (cached)."""
    ws = ws or workspace(drawing.path)
    area = search_area(drawing, at)
    data, credit, skipped = fetch_lines(area, ws)
    x0, y0, x1, y1 = area.bbox
    lon, lat = _TO_WGS.transform((x0 + x1) / 2, (y0 + y1) / 2)
    try:
        decl = declination(lat, lon)
    except FETCH_ERRORS as err:
        raise RuntimeError(f"could not look up the magnetic declination: {err}") from None
    source = f"{'; '.join(credit)}, fetched for {dt.date.today().isoformat()}"
    dem = _heights(area, ws)
    return Reference(data, "LINZ and OSM", source, round(decl, 2), dem, ws.output, tuple(skipped))


def middle(data: MapData) -> XY:
    out: XY = ground_points(data).mean(axis=0)
    return out

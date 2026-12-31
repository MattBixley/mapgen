"""Map areas: the YAML files in areas/ that say what to map and where."""

from __future__ import annotations

import difflib
import logging
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml
from pyproj import Transformer
from shapely.geometry import Polygon

from mapgen.cache import folder_name
from mapgen.resources import RULES_DIR

log = logging.getLogger(__name__)

NZTM = "EPSG:2193"
WGS84 = "EPSG:4326"
DATASET_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")  # e.g. "NZ21_OtagoCC"

BBox = tuple[float, float, float, float]  # minx, miny, maxx, maxy


@dataclass(frozen=True)
class MapStandard:
    """One IOF mapping standard: its scales, contour intervals, rules file and symbol set."""

    map_type: str  # the area YAML's ``map:`` value
    standard: str  # e.g. "ISSprOM 2019-2"
    symbol_prefix: str  # OOM symbol-set file prefix, e.g. "ISSprOM 2019"
    rules_file: str  # under rules/
    scales: tuple[int, ...]  # allowed map scales, the default first
    contour_intervals: tuple[float, ...]  # allowed intervals (m), the default first
    symbol_scales: tuple[tuple[int, int], ...]  # map scale -> symbol-set scale
    vegetation: str  # default green source: "pullauta" or "lidar" (density grid)
    # Lidar density greens: NDVD limits for 406/408/410, and the map scale at
    # which the 1:4000-tuned smoothing is multiplied by 1 (None: never scaled).
    ndvd_thresholds: tuple[float, float, float] = (-0.2, 0.20, 0.60)
    green_smooth_scale: int | None = None
    # Scale the symbol dimensions are specified at, when the map enlarges them
    # at other scales (ISOM: 1:15000; 1:10000 prints every symbol at 150 %).
    # None: paper millimetres are map millimetres at every allowed scale.
    spec_scale: int | None = None
    # Map scale -> symbol enlargement, where it is not spec_scale/scale (ISMTBOM:
    # 150 % at 1:10000, 1:7500 and 1:5000).
    enlargement: tuple[tuple[int, float], ...] = ()

    @property
    def default_contour_m(self) -> float:
        return self.contour_intervals[0]

    def m_per_mm(self, scale: int) -> float:
        """Ground metres per paper millimetre of the standard's symbol sizes.

        ISSprOM: 4 m at 1:4000 and at 1:3000, whose symbols are enlarged to
        133 %. ISOM: 15 m at 1:15000 and at 1:10000 (150 %). Every legibility size
        (gaps, merges, slivers, minimum areas) converts through this.

        ISMTBOM: scale/1000 times the enlargement, 7.5 m at 1:5000.
        """
        factor = dict(self.enlargement).get(scale)
        if factor is not None:
            return scale * factor / 1000
        return (self.spec_scale or scale) / 1000

    def symbol_scale(self, scale: int) -> int:
        """Scale of the OOM symbol set that a map at ``scale`` uses."""
        return dict(self.symbol_scales)[scale]

    def symbol_enlargement(self, scale: int) -> float:
        """How much to enlarge the symbol set for a map at ``scale``.

        1:3000 sprint maps are the 1:4000 map enlarged (ISSprOM 3.1), and OOM has
        no 1:3000 set, so the 1:4000 symbols are drawn at 4/3 of their size.
        MTBO maps at 1:7500 and 1:5000 already get their 150 % from the 1:10000 set.
        """
        drawn = self.symbol_scale(scale)
        if self.enlargement:
            sizes = dict(self.enlargement)
            return sizes.get(scale, 1.0) / sizes.get(drawn, 1.0)
        return drawn / scale


# ISSprOM 2019-2: 1:4000, or 1:3000 with the 1:4000 symbol set enlarged to 133 %.
# ISOM 2017-2: 1:15000; a 1:10000 map enlarges every symbol to 150 %, which is
# what OOM's "ISOM 2017-2_10000" set holds.
VEGETATION_SOURCES = ("auto", "pullauta", "lidar")
CONTOUR_SOURCES = ("auto", "dem")

STANDARDS: dict[str, MapStandard] = {
    "sprint": MapStandard(
        map_type="sprint",
        standard="ISSprOM 2019-2",
        symbol_prefix="ISSprOM 2019",
        rules_file="issprom2019.yaml",
        scales=(4000, 3000),
        contour_intervals=(2.5, 2.0, 5.0),  # 5 m: steep areas only (ISSprOM 3.2)
        symbol_scales=((4000, 4000), (3000, 4000)),
        vegetation="lidar",  # 1 m density: pullauta's 18 m undergrowth cells are too coarse
        ndvd_thresholds=(-0.2, 0.20, 0.60),  # Trier, 2 pts/m²
        spec_scale=4000,
    ),
    "forest": MapStandard(
        map_type="forest",
        standard="ISOM 2017-2",
        symbol_prefix="ISOM 2017-2",
        rules_file="isom2017.yaml",
        scales=(15000, 10000),
        contour_intervals=(5.0, 2.5),
        symbol_scales=((15000, 15000), (10000, 10000)),
        # Tuned pullauta greens beat lidar density on both club maps, Kuriheka
        # and Waikaia (docs/CALIBRATION.md, 2026-12-16).
        vegetation="pullauta",
        # For ``vegetation: lidar``. Calibrated on Waikaia (7.4 pts/m²): 406 sits
        # at NDVD -0.38 (median), 405 at -0.82.
        ndvd_thresholds=(-0.6, -0.1, 0.3),
        green_smooth_scale=2500,  # 4x at 1:10000, 6x at 1:15000
        spec_scale=15000,
    ),
    # ISMTBOM 2022: long 1:15000, middle and relay 1:10000 or 1:7500, sprint
    # 1:7500 or 1:5000, all symbols at 150 % from 1:10000 up. (1:12500 needs 120 %
    # symbols, which no installed set has.) Mapper has no 2022 symbol set: the
    # ISOM 2017-2 one is adapted (omap/mtbo_symbols.py).
    "mtbo": MapStandard(
        map_type="mtbo",
        standard="ISMTBOM 2022",
        symbol_prefix="ISOM 2017-2",
        rules_file="ismtbom2022.yaml",
        scales=(15000, 10000, 7500, 5000),
        contour_intervals=(5.0, 2.5, 10.0),  # 2.5 m flat, 10 m very hilly terrain
        symbol_scales=((15000, 15000), (10000, 10000), (7500, 10000), (5000, 10000)),
        vegetation="pullauta",
        ndvd_thresholds=(-0.6, -0.1, 0.3),
        green_smooth_scale=2500,
        spec_scale=15000,
        enlargement=((10000, 1.5), (7500, 1.5), (5000, 1.5)),
    ),
}


@dataclass(frozen=True)
class LidarSpec:
    source: str = "opentopography"
    dataset: str | None = None  # e.g. "NZ21_Dunedin"; None means look it up


@dataclass(frozen=True)
class Area:
    name: str
    bbox: BBox  # NZTM metres, the area to map (before buffer)
    map: str = "sprint"  # a key of STANDARDS: "sprint", "forest" or "mtbo"
    scale: int = 4000
    paper: str = "A3"
    buffer_m: float = 100.0
    crs: str = NZTM
    lidar: LidarSpec = field(default_factory=LidarSpec)
    declination_deg: float | None = None  # magnetic, east positive; None = not set
    contour_interval_m: float = 2.5
    # config/council/<name>.yaml: "dcc", or several, e.g. ["dcc", "uoo"] (see councils)
    council: str | tuple[str, ...] | None = None
    private_land: bool = True  # private residential lots as 520 (urban sprint)
    # Point-mode paper frame (w, h) in mm, centred on the bbox; None = fit the bbox.
    frame_mm: tuple[float, float] | None = None
    # Drawn rectangle (w, h) in ground metres, magnetic north up, centred on the
    # bbox. It is mapped exactly as drawn: paper size never cuts it.
    frame_m: tuple[float, float] | None = None
    # Drawn outline: NZTM corners of the area to map. The frame is the box round it,
    # magnetic north up; what lies between the two stays empty.
    outline: tuple[tuple[float, float], ...] | None = None
    # Green source: "pullauta", "lidar" or "auto" (the map type's default).
    vegetation: str = "auto"
    # Contours, form lines, cliffs and knolls: "auto" (lidar when the build has it)
    # or "dem": the LINZ 1 m DEM, for lidar that covers only part of the map.
    contours: str = "auto"
    title: str = ""

    def __post_init__(self) -> None:
        # These become file and folder names, and area files come from other people.
        folder_name(self.name, "area name")
        for council in self.councils:
            folder_name(council, f"area {self.name}: council")
        dataset = self.lidar.dataset
        if dataset is not None and not DATASET_RE.fullmatch(dataset):
            raise ValueError(
                f"area {self.name}: lidar dataset {dataset!r} is not an OpenTopography dataset name"
            )
        minx, miny, maxx, maxy = self.bbox
        if minx >= maxx or miny >= maxy:
            raise ValueError(f"area {self.name}: bbox must be minx<maxx, miny<maxy")
        if self.crs != NZTM:
            raise ValueError(f"area {self.name}: only {NZTM} is supported, got {self.crs}")
        if self.frame_m is not None and self.frame_mm is not None:
            raise ValueError(f"area {self.name}: set frame_m or frame_mm, not both")
        if self.outline is not None:
            if self.frame_m is not None or self.frame_mm is not None:
                raise ValueError(f"area {self.name}: set outline or a frame size, not both")
            check_outline(self.outline, f"area {self.name}: outline")
        self._check_standard()

    def _check_standard(self) -> None:
        std = STANDARDS.get(self.map)
        if std is None:
            raise ValueError(
                f"area {self.name}: map must be one of {', '.join(STANDARDS)}, got {self.map!r}"
            )
        if self.scale not in std.scales:
            hint = "".join(
                f"; 1:{self.scale} is a {o.map_type} scale, use map: {o.map_type}"
                for o in STANDARDS.values()
                if o is not std and self.scale in o.scales
            )
            scales = " or ".join(f"1:{s}" for s in std.scales)
            raise ValueError(
                f"area {self.name}: a {self.map} map ({std.standard}) is {scales}, "
                f"not 1:{self.scale}{hint}"
            )
        if self.vegetation not in VEGETATION_SOURCES:
            raise ValueError(
                f"area {self.name}: vegetation must be one of {', '.join(VEGETATION_SOURCES)}, "
                f"got {self.vegetation!r}"
            )
        if self.contours not in CONTOUR_SOURCES:
            raise ValueError(
                f"area {self.name}: contours must be one of {', '.join(CONTOUR_SOURCES)}, "
                f"got {self.contours!r}"
            )
        if self.contour_interval_m not in std.contour_intervals:
            allowed = " or ".join(f"{c:g} m" for c in std.contour_intervals)
            raise ValueError(
                f"area {self.name}: contour_interval_m: a {self.map} map uses {allowed} contours, "
                f"not {self.contour_interval_m:g} m"
            )

    @property
    def vegetation_source(self) -> str:
        """Where the greens come from: the area's choice, else the map type's."""
        return self.standard.vegetation if self.vegetation == "auto" else self.vegetation

    @property
    def green_smoothing(self) -> float:
        """Multiplier for the lidar greens' generalisation radii and areas."""
        ref = self.standard.green_smooth_scale
        return 1.0 if ref is None else self.scale / ref

    @property
    def standard(self) -> MapStandard:
        """The IOF standard for this area's map type."""
        return STANDARDS[self.map]

    @property
    def councils(self) -> tuple[str, ...]:
        """The council config names: a list, or one name ("a,b" also works)."""
        if not self.council:
            return ()
        if isinstance(self.council, str):
            return tuple(c.strip() for c in self.council.split(",") if c.strip())
        return self.council

    @property
    def buffered_bbox(self) -> BBox:
        """The bbox plus buffer: everything is fetched and processed over this."""
        b = self.buffer_m
        minx, miny, maxx, maxy = self.bbox
        return (minx - b, miny - b, maxx + b, maxy + b)

    def bbox_wgs84(self, buffered: bool = True) -> BBox:
        """(min_lon, min_lat, max_lon, max_lat) covering the NZTM bbox."""
        minx, miny, maxx, maxy = self.buffered_bbox if buffered else self.bbox
        t = Transformer.from_crs(NZTM, WGS84, always_xy=True)
        lons, lats = t.transform([minx, minx, maxx, maxx], [miny, maxy, miny, maxy])
        return (min(lons), min(lats), max(lons), max(lats))


def _council(value: Any) -> str | tuple[str, ...] | None:
    if not value:
        return None
    if isinstance(value, list | tuple):
        return tuple(str(v) for v in value)
    return str(value)


def check_outline(points: Sequence[tuple[float, float]], what: str = "outline") -> None:
    """Raise ValueError unless the corners make one polygon that does not cross itself."""
    if len(points) < 3:
        raise ValueError(f"{what} needs at least 3 corners")
    if not all(math.isfinite(v) for p in points for v in p):
        raise ValueError(f"{what} corners must be numbers")
    shape = Polygon(points)
    if not shape.is_valid or shape.area < 1:
        raise ValueError(f"{what} crosses itself or has no size: move its corners")


def _outline(value: Any) -> tuple[tuple[float, float], ...] | None:
    if value is None:
        return None
    if not isinstance(value, list | tuple) or not all(
        isinstance(p, list | tuple) and len(p) == 2 for p in value
    ):
        raise ValueError(f"outline must be a list of [easting, northing] corners, got {value!r}")
    return tuple((float(e), float(n)) for e, n in value)


def outline_bbox(points: Sequence[tuple[float, float]]) -> BBox:
    """The outline's bounds, rounded outwards to whole metres."""
    es, ns = [p[0] for p in points], [p[1] for p in points]
    return (
        float(math.floor(min(es))),
        float(math.floor(min(ns))),
        float(math.ceil(max(es))),
        float(math.ceil(max(ns))),
    )


AREA_SETTINGS = tuple(f.name for f in fields(Area))
LIDAR_SETTINGS = tuple(f.name for f in fields(LidarSpec))


def area_from_dict(data: dict[str, Any]) -> Area:
    lidar = data.get("lidar") or {}
    outline = _outline(data.get("outline"))
    if outline is not None:
        check_outline(outline)
    bbox = data["bbox"] if outline is None else outline_bbox(outline)
    if len(bbox) != 4:
        raise ValueError("bbox needs 4 numbers: minx, miny, maxx, maxy")
    map_type = str(data.get("map", "sprint"))
    std = STANDARDS.get(map_type)  # unknown types are rejected by Area itself
    scale = data.get("scale", std.scales[0] if std else 4000)
    contour = data.get("contour_interval_m", std.default_contour_m if std else 2.5)
    return Area(
        name=str(data["name"]),
        bbox=(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])),
        map=map_type,
        scale=int(scale),
        paper=str(data.get("paper", "A3")),
        buffer_m=float(data.get("buffer_m", 100.0)),
        crs=str(data.get("crs", NZTM)),
        declination_deg=(
            float(data["declination_deg"]) if data.get("declination_deg") is not None else None
        ),
        title=str(data.get("title", "")),
        contour_interval_m=float(contour),
        council=_council(data.get("council")),
        # Off by default on forest and MTBO maps: no OSM residential mask out there, so
        # title type and size alone would decide (review B6).
        private_land=bool(data.get("private_land", map_type not in ("forest", "mtbo"))),
        frame_mm=_frame_size(data.get("frame_mm"), "frame_mm", "mm"),
        frame_m=_frame_size(data.get("frame_m"), "frame_m", "metres"),
        outline=outline,
        vegetation=str(data.get("vegetation", "auto")),
        contours=str(data.get("contours", "auto")),
        lidar=LidarSpec(
            source=str(lidar.get("source", "opentopography")),
            dataset=str(lidar["dataset"]) if lidar.get("dataset") else None,
        ),
    )


def load_area(name_or_path: str, areas_dir: Path = Path("areas")) -> Area:
    """Load an area by name (areas/<name>.yaml) or by path to a YAML file."""
    path = Path(name_or_path)
    if not path.suffix:
        path = areas_dir / f"{name_or_path}.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"no area file at {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a mapping")
    needed = ("name",) if data.get("outline") else ("name", "bbox")
    if missing := [key for key in needed if data.get(key) is None]:
        raise ValueError(f"{path}: needs a value for {' and '.join(missing)}")
    for note in unknown_settings(data):
        log.warning("%s: %s", path, note)
    return area_from_dict(data)


def unknown_settings(data: dict[str, Any]) -> list[str]:
    """Settings mapgen does not know, which would otherwise be ignored in silence."""
    lidar = data.get("lidar")
    groups = [(data, AREA_SETTINGS, ""), (lidar, LIDAR_SETTINGS, "lidar ")]
    notes = []
    for group, known, where in groups:
        for key in group if isinstance(group, dict) else ():
            if key not in known:
                close = difflib.get_close_matches(str(key), known, n=1)
                hint = f", did you mean {close[0]!r}?" if close else ""
                notes.append(f"unknown {where}setting {str(key)!r} is ignored{hint}")
    return notes


def _frame_size(value: Any, key: str, unit: str) -> tuple[float, float] | None:
    if value is None:
        return None
    if not isinstance(value, list | tuple) or len(value) != 2:
        raise ValueError(f"{key} must be [width, height] in {unit}, got {value!r}")
    w, h = float(value[0]), float(value[1])
    if not (0 < w < math.inf and 0 < h < math.inf):
        raise ValueError(f"{key} must be positive, got {value!r}")
    return (w, h)


def rules_path_for(area: Area, rules_dir: Path = RULES_DIR) -> Path:
    """The symbol rules file for the area's map type, e.g. rules/isom2017.yaml."""
    path = rules_dir / area.standard.rules_file
    if not path.is_file():
        raise FileNotFoundError(f"no {area.standard.standard} rules file at {path}")
    return path

"""Map areas: the YAML files in areas/ that say what to map and where."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pyproj import Transformer

NZTM = "EPSG:2193"
WGS84 = "EPSG:4326"

BBox = tuple[float, float, float, float]  # minx, miny, maxx, maxy


@dataclass(frozen=True)
class LidarSpec:
    source: str = "opentopography"
    dataset: str | None = None  # e.g. "NZ21_Dunedin"; None means look it up


@dataclass(frozen=True)
class Area:
    name: str
    bbox: BBox  # NZTM metres, the area to map (before buffer)
    map: str = "sprint"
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
    title: str = ""

    def __post_init__(self) -> None:
        minx, miny, maxx, maxy = self.bbox
        if minx >= maxx or miny >= maxy:
            raise ValueError(f"area {self.name}: bbox must be minx<maxx, miny<maxy")
        if self.crs != NZTM:
            raise ValueError(f"area {self.name}: only {NZTM} is supported, got {self.crs}")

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


def area_from_dict(data: dict[str, Any]) -> Area:
    lidar = data.get("lidar") or {}
    bbox = data["bbox"]
    if len(bbox) != 4:
        raise ValueError("bbox needs 4 numbers: minx, miny, maxx, maxy")
    return Area(
        name=str(data["name"]),
        bbox=(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])),
        map=str(data.get("map", "sprint")),
        scale=int(data.get("scale", 4000)),
        paper=str(data.get("paper", "A3")),
        buffer_m=float(data.get("buffer_m", 100.0)),
        crs=str(data.get("crs", NZTM)),
        declination_deg=(
            float(data["declination_deg"]) if data.get("declination_deg") is not None else None
        ),
        title=str(data.get("title", "")),
        contour_interval_m=float(data.get("contour_interval_m", 2.5)),
        council=_council(data.get("council")),
        private_land=bool(data.get("private_land", True)),
        lidar=LidarSpec(
            source=str(lidar.get("source", "opentopography")),
            dataset=lidar.get("dataset"),
        ),
    )


def load_area(name_or_path: str, areas_dir: Path = Path("areas")) -> Area:
    """Load an area by name (areas/<name>.yaml) or by path to a YAML file."""
    path = Path(name_or_path)
    if not path.suffix:
        path = areas_dir / f"{name_or_path}.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"no area file at {path}")
    data = yaml.safe_load(path.read_text())
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a mapping")
    return area_from_dict(data)

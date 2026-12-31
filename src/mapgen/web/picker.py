"""`mapgen pick`: a local web page to choose a map area and write areas/<name>.yaml.

Runs a small HTTP server on 127.0.0.1 only. The page (picker.html, Leaflet)
draws a rectangle turned to magnetic north (or places a paper frame), and
`mapgen build` maps exactly that rectangle. The server keeps API keys: LINZ
aerial tiles are proxied through /tiles, so the key never reaches the page.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import re
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, quote

import requests
from pyproj import Transformer

from mapgen.area import (
    DATASET_RE,
    NZTM,
    STANDARDS,
    Area,
    MapStandard,
    area_from_dict,
    check_outline,
    load_area,
    outline_bbox,
)
from mapgen.cache import session
from mapgen.fetch.council import council_for_district, district_at, load_council
from mapgen.fetch.declination import declination
from mapgen.fetch.lidar import query_catalog
from mapgen.omap.georef import georef_for_area
from mapgen.omap.surround import (
    PAPER_MM,
    frame_polygon,
    frame_size_mm,
    map_polygon,
    usable_paper_um,
)
from mapgen.resources import COUNCIL_DIR
from mapgen.settings import get_key
from mapgen.web import georef

log = logging.getLogger(__name__)

PAGE = Path(__file__).with_name("picker.html")
STATIC = {  # address -> (file beside this one, content type)
    "/": ("picker.html", "text/html; charset=utf-8"),
    "/index.html": ("picker.html", "text/html; charset=utf-8"),
    "/georef": ("georef.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/common.js": ("common.js", "text/javascript; charset=utf-8"),
}
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
BASEMAPS_URL = "https://basemaps.linz.govt.nz/v1/tiles/aerial/WebMercatorQuad/{z}/{x}/{y}.webp"
TILE_RE = re.compile(r"^/tiles/aerial/(\d{1,2})/(\d{1,7})/(\d{1,7})$")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
BOX_BOTTOM = ("╰", "└", "+-")  # corner of a traceback box: UTF-8, legacy Windows, ASCII
WGS84 = "EPSG:4326"
_TO_NZTM = Transformer.from_crs(WGS84, NZTM, always_xy=True)
_TO_WGS = Transformer.from_crs(NZTM, WGS84, always_xy=True)


def _lonlat(points: list[tuple[float, float]]) -> list[list[float]]:
    """NZTM points -> [[lat, lon], ...] (Leaflet order)."""
    out = []
    for e, n in points:
        lon, lat = _TO_WGS.transform(e, n)
        out.append([round(lat, 7), round(lon, 7)])
    return out


def _standard(req: dict[str, Any]) -> MapStandard:
    """The map type ("sprint", "forest" or "mtbo") of a request."""
    map_type = str(req.get("map") or "sprint")
    if map_type not in STANDARDS:
        raise ValueError(f"map must be one of {', '.join(STANDARDS)}")
    return STANDARDS[map_type]


def _paper(req: dict[str, Any]) -> str:
    paper = str(req.get("paper") or "A3").upper()
    if paper not in PAPER_MM:
        raise ValueError(f"paper must be one of {', '.join(sorted(PAPER_MM))}")
    return paper


def _declination(req: dict[str, Any]) -> float:
    """The declination the page looked up or the user typed: required, never a 0 default."""
    value = req.get("declination")
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError("declination is required (degrees east; looked up if left blank)")
    decl = float(value)
    if not math.isfinite(decl) or abs(decl) > 90:
        raise ValueError(f"declination must be a number of degrees, got {value!r}")
    return decl


def _probe(req: dict[str, Any], bbox: tuple[float, float, float, float], paper: str) -> Area:
    """A throwaway Area with the request's map type, scale and paper."""
    std = _standard(req)
    scale = int(req.get("scale") or std.scales[0])
    return Area(
        name="pick",
        bbox=bbox,
        map=std.map_type,
        scale=scale,
        paper=paper,
        contour_interval_m=std.default_contour_m,
    )


def frame_for(req: dict[str, Any]) -> dict[str, Any]:
    """The paper frame centred on (lat, lon): ground ring, bbox and sizes.

    The bbox written to the area file is the envelope of the frame, so the
    build's frame (box around bbox, cut to the paper, centred) matches it.
    """
    lat, lon = float(req["lat"]), float(req["lon"])
    paper = _paper(req)
    landscape = bool(req.get("landscape", True))
    decl = _declination(req)
    e, n = _TO_NZTM.transform(lon, lat)
    probe = _probe(req, (e - 1, n - 1, e + 1, n + 1), paper)
    scale = probe.scale
    georef = georef_for_area(probe, declination_deg=decl)
    max_w, max_h = usable_paper_um(probe, landscape)
    w = min(round(float(req.get("width_mm") or max_w / 1000) * 1000), max_w)
    h = min(round(float(req.get("height_mm") or max_h / 1000) * 1000), max_h)
    cx, cy = georef.to_map_array([[e, n]])[0]
    rect = [[cx - w / 2, cy - h / 2], [cx + w / 2, cy - h / 2], [cx + w / 2, cy + h / 2]]
    rect.append([cx - w / 2, cy + h / 2])
    ring = [(float(x), float(y)) for x, y in georef.to_ground_array(rect)]
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    bbox = [round(min(xs)), round(min(ys)), round(max(xs)), round(max(ys))]
    return {
        "ring": _lonlat(ring),
        "bbox": bbox,
        "frame_mm": [w / 1000, h / 1000],
        "ground_m": [round(w / 1000 * scale / 1000), round(h / 1000 * scale / 1000)],
        "grivation_deg": georef.grivation_deg,
        "centre_nztm": [round(e), round(n)],
    }


def fit_for(req: dict[str, Any]) -> dict[str, Any]:
    """Two opposite corners of a drawn rectangle -> the area the build will map.

    The page draws the rectangle turned to magnetic north, so its sides are the
    map's sides. The ring comes from the build's own frame_polygon, so the page
    shows exactly what gets mapped. Paper size plays no part.
    """
    corners = [(float(lat), float(lon)) for lat, lon in req["corners"]]
    if len(corners) != 2:
        raise ValueError("corners must be two opposite [lat, lon] points")
    decl = _declination(req)
    es, ns = _TO_NZTM.transform([c[1] for c in corners], [c[0] for c in corners])
    e, n = round(sum(es) / 2), round(sum(ns) / 2)
    probe = _probe(req, (e - 1, n - 1, e + 1, n + 1), "A3")
    georef = georef_for_area(probe, declination_deg=decl)
    (x0, y0), (x1, y1) = georef.to_map_array(list(zip(es, ns, strict=True)))
    k = georef.metres_per_mm / 1000
    size = (round(abs(int(x1) - int(x0)) * k), round(abs(int(y1) - int(y0)) * k))
    if min(size) < 1:
        raise ValueError("draw a rectangle with some size")
    area = dataclasses.replace(probe, frame_m=(float(size[0]), float(size[1])))
    frame = frame_polygon(area, georef)
    minx, miny, maxx, maxy = frame.bounds
    # Whole metres either side of the centre, so the saved bbox keeps the frame's centre.
    half_w, half_h = math.ceil((maxx - minx) / 2), math.ceil((maxy - miny) / 2)
    w_mm, h_mm = frame_size_mm(area, georef)
    return {
        "bbox": [e - half_w, n - half_h, e + half_w, n + half_h],
        "frame_m": list(size),
        "ring": _lonlat([(float(x), float(y)) for x, y in frame.exterior.coords[:-1]]),
        "frame_mm": [round(w_mm), round(h_mm)],
        "grivation_deg": georef.grivation_deg,
        "centre": [(corners[0][0] + corners[1][0]) / 2, (corners[0][1] + corners[1][1]) / 2],
    }


def outline_for(req: dict[str, Any]) -> dict[str, Any]:
    """The corners of a drawn outline -> the area to save, and the frame round it."""
    points = [(float(lat), float(lon)) for lat, lon in req["corners"]]
    es, ns = _TO_NZTM.transform([p[1] for p in points], [p[0] for p in points])
    outline = tuple((float(round(e)), float(round(n))) for e, n in zip(es, ns, strict=True))
    check_outline(outline)
    bbox = outline_bbox(outline)
    area = dataclasses.replace(_probe(req, bbox, "A3"), outline=outline)
    georef = georef_for_area(area, declination_deg=_declination(req))
    w_mm, h_mm = frame_size_mm(area, georef)
    frame = frame_polygon(area, georef)
    centre = _lonlat([((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2)])[0]
    return {
        "bbox": [int(v) for v in bbox],
        "outline": [[int(e), int(n)] for e, n in outline],
        "frame_ring": _lonlat([(float(x), float(y)) for x, y in frame.exterior.coords[:-1]]),
        "frame_mm": [round(w_mm), round(h_mm)],
        "km2": round(map_polygon(area, georef).area / 1e6, 3),
        "grivation_deg": georef.grivation_deg,
        "centre": centre,
    }


def valid_name(name: object) -> str:
    """An area name safe as a file name and a CLI argument (no paths, no options)."""
    text = str(name)
    if not NAME_RE.fullmatch(text):
        raise ValueError("name: lowercase letters, digits and dashes (2-41 characters)")
    return text


def _one_line(value: object, limit: int = 200) -> str:
    """Free text for a YAML comment or value: no line breaks or control characters."""
    return "".join(c if c.isprintable() else " " for c in str(value))[:limit].strip()


def area_yaml(req: dict[str, Any]) -> str:
    """areas/<name>.yaml text; validates by parsing it back into an Area."""
    name = valid_name(req["name"])
    req = {
        **req,
        **{k: _one_line(req[k]) for k in ("title", "frame_note", "date_note") if k in req},
    }
    std = _standard(req)
    dataset = str(req.get("lidar_dataset") or "")
    if dataset and not DATASET_RE.fullmatch(dataset):
        raise ValueError(f"lidar dataset {dataset!r} is not an OpenTopography dataset name")
    data: dict[str, Any] = {
        "name": name,
        "title": str(req.get("title") or name),
        "map": std.map_type,
        "scale": int(req.get("scale") or std.scales[0]),
        "crs": NZTM,
        "bbox": [int(v) for v in req["bbox"]],
        "buffer_m": float(req.get("buffer_m", 100)),
        "contour_interval_m": float(req.get("contour_interval_m") or std.default_contour_m),
        "declination_deg": round(_declination(req), 2),
        "lidar": {"source": "opentopography" if dataset else "none"},
        "private_land": bool(req.get("private_land", True)),
    }
    if dataset:
        data["lidar"]["dataset"] = dataset
    if req.get("outline"):  # draw mode: the drawn outline's corners
        data["outline"] = [[round(float(v)) for v in corner] for corner in req["outline"]]
    elif req.get("frame_m"):  # draw mode: the drawn rectangle, centred on the bbox
        data["frame_m"] = [round(float(v)) for v in req["frame_m"]]
    else:
        data["paper"] = _paper(req)
    if req.get("frame_mm"):  # point mode: the paper frame, centred on the bbox
        data["frame_mm"] = [round(float(v), 1) for v in req["frame_mm"]]
    if req.get("council"):
        data["council"] = str(req["council"])
    area_from_dict(data)  # raises on a bad bbox or setting
    lines = [
        f"# {data['title']}: made with `mapgen pick`.",
        f"# Map frame: {req.get('frame_note', '')}".rstrip(),
        f"# Declination: WMM2025 (BGS) at the frame centre, {req.get('date_note', 'today')}.",
    ]
    lines += [f"{k}: {json.dumps(v)}" for k, v in data.items() if k != "lidar"]
    lines.append("lidar:")
    lines += [f"  {k}: {json.dumps(v)}" for k, v in data["lidar"].items()]
    return "\n".join(lines) + "\n"


def lidar_options(bbox: list[float], http: requests.Session | None = None) -> list[dict[str, Any]]:
    """OpenTopography point clouds whose extent overlaps the bbox, newest first."""
    lons, lats = _TO_WGS.transform([bbox[0], bbox[2]], [bbox[1], bbox[3]])
    found = query_catalog((min(lons), min(lats), max(lons), max(lats)), http=http)
    rows = [
        {
            "dataset": ds["alternateName"],
            "name": ds.get("name", ""),
            "dates": str(ds.get("temporalCoverage", "")),
        }
        for ds in found
    ]
    return sorted(rows, key=lambda r: r["dates"], reverse=True)


def council_at(
    lat: float,
    lon: float,
    http: requests.Session | None = None,
    folder: Path = COUNCIL_DIR,
) -> dict[str, Any]:
    """The district at a point and the council configs that cover it. "council"
    joins them with commas ("dcc,uoo"; None if none), as the page's select and
    the area file's `council:` take them."""
    district = district_at(lat, lon, http)
    names = council_for_district(district, folder) if district else []
    return {"district": district, "council": ",".join(names) or None, "councils": names}


def _mapped_ring(area: Area) -> list[tuple[float, float]]:
    """What a build of the area maps, in NZTM; its bbox if it has no declination."""
    x0, y0, x1, y1 = area.bbox
    if area.declination_deg is None:
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    frame = map_polygon(area, georef_for_area(area))
    return [(float(x), float(y)) for x, y in frame.exterior.coords[:-1]]


def existing_areas(folder: Path = Path("areas")) -> list[dict[str, Any]]:
    out = []
    for path in sorted(folder.glob("*.yaml")):
        try:
            a = load_area(str(path))
        except (ValueError, KeyError, OSError) as err:
            log.warning("skipping %s: %s", path, err)
            continue
        out.append({"name": a.name, "title": a.title, "ring": _lonlat(_mapped_ring(a))})
    return out


def councils(folder: Path = COUNCIL_DIR) -> list[str]:
    """Each config, plus "a,b" for districts that several configs cover."""
    names = sorted(p.stem for p in folder.glob("*.yaml"))
    by_district: dict[str, list[str]] = {}
    for name in names:
        for district in load_council(name, folder).districts:
            by_district.setdefault(district, []).append(name)
    return names + sorted({",".join(v) for v in by_district.values() if len(v) > 1})


def _redact(text: str) -> str:
    """Remove the LINZ Basemaps key from text bound for a log or the page."""
    key = get_key("LINZ_BASEMAPS_KEY")
    return text.replace(key, "<key>") if key else text


def _error_text(lines: list[str]) -> str:
    """The error under the last traceback box of a build log, on one line."""
    lines = [ANSI_RE.sub("", line) for line in lines]  # coloured when a CI or user forces it
    ends = [i for i, line in enumerate(lines) if line.startswith(BOX_BOTTOM)]
    return " ".join(line.strip() for line in lines[ends[-1] + 1 :])[:600] if ends else ""


@dataclass
class BuildJob:
    """One background `mapgen build` at a time; log in output/<area>/build.log."""

    proc: subprocess.Popen[bytes] | None = None
    log_path: Path | None = None
    area: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock)

    def start(self, area: str, lidar: bool, areas_dir: Path = Path("areas")) -> None:
        area = valid_name(area)
        if not (areas_dir / f"{area}.yaml").is_file():
            raise ValueError(f"no saved area {area!r}: save it first")
        with self.lock:
            if self.proc is not None and self.proc.poll() is None:
                raise RuntimeError(f"a build of {self.area} is still running")
            out = Path("output") / area
            out.mkdir(parents=True, exist_ok=True)
            self.log_path, self.area = out / "build.log", area
            # -P: a yaml.py in the maps folder must not be imported instead of the library.
            cmd = [sys.executable, "-P", "-m", "mapgen", "-v", "build", area]
            if not lidar:
                cmd.append("--no-lidar")
            with self.log_path.open("wb") as fh:
                self.proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT)

    def status(self) -> dict[str, Any]:
        if self.proc is None or self.log_path is None:
            return {"state": "idle"}
        code = self.proc.poll()
        lines = self.log_path.read_text(errors="replace", encoding="utf-8").splitlines()
        state = "running" if code is None else ("done" if code == 0 else "failed")
        out: dict[str, Any] = {"state": state, "area": self.area, "log": lines[-25:]}
        if state == "done":
            # The build names its map: beside an edited one, not over it.
            out["map"] = next(
                (x[4:].strip() for x in reversed(lines) if x.startswith("map:")),
                f"output/{self.area}/{self.area}.omap",
            )
            out["kept"] = any(x.startswith("kept your edits:") for x in lines)
        if state == "failed":
            out["error"] = _error_text(lines)
        return out


class PickerHandler(BaseHTTPRequestHandler):
    job = BuildJob()
    http = session()
    areas_dir = Path("areas")

    def log_message(self, fmt: str, *args: Any) -> None:
        log.debug(fmt, *args)

    def _send(
        self,
        code: int,
        body: bytes,
        ctype: str = "application/json",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        # Only tiles are cached: an old page must not talk to a newer server.
        self.send_header(
            "Cache-Control", "max-age=3600" if ctype.startswith("image/") else "no-store"
        )
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data: Any, code: int = 200) -> None:
        self._send(code, json.dumps(data).encode())

    def _local_request(self) -> bool:
        """Only this page may use the API: blocks DNS rebinding (Host) and
        cross-site requests (Origin, and JSON content type, which a plain
        cross-site form cannot send without a CORS preflight we never answer).
        """
        port = cast("tuple[str, int]", self.server.server_address)[1]
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if self.headers.get("Host", "") not in allowed:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin in {f"http://{h}" for h in allowed}

    def _body(self) -> dict[str, Any]:
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise ValueError("expected Content-Type: application/json")
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 <= n <= georef.MAX_BODY:
            raise ValueError("the file is too large")
        data = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return data

    def do_GET(self) -> None:
        path = self.path.partition("?")[0]
        if not self._local_request():
            self._json({"error": "forbidden"}, 403)
            return
        try:
            if path in STATIC:
                name, ctype = STATIC[path]
                self._send(200, PAGE.with_name(name).read_bytes(), ctype)
            elif path == "/api/georef/areas":
                self._json({"areas": georef.built_areas(self.areas_dir)})
            elif path == "/api/georef/file":
                self._corrected_map()
            elif path == "/api/areas":
                self._json({"areas": existing_areas(self.areas_dir), "councils": councils()})
            elif path == "/api/build":
                self._json(self.job.status())
            elif m := TILE_RE.match(path):
                self._tile(*m.groups())
            else:
                self._json({"error": "not found"}, 404)
        except Exception as err:  # report to the page; the server keeps running
            log.warning("GET %s failed: %s", path, _redact(str(err)))
            self._json({"error": _redact(str(err))}, 500)

    def do_POST(self) -> None:
        if not self._local_request():
            self._json({"error": "forbidden"}, 403)
            return
        try:
            req = self._body()
            if self.path == "/api/frame":
                self._json(frame_for(req))
            elif self.path == "/api/fit":
                self._json(fit_for(req))
            elif self.path == "/api/outline":
                self._json(outline_for(req))
            elif self.path == "/api/declination":
                self._json({"declination": declination(float(req["lat"]), float(req["lon"]))})
            elif self.path == "/api/council":
                self._json(council_at(float(req["lat"]), float(req["lon"]), self.http))
            elif self.path == "/api/lidar":
                self._json({"datasets": lidar_options(req["bbox"], self.http)})
            elif self.path == "/api/save":
                self._json({"path": str(self._save(req))})
            elif self.path == "/api/georef/preview":
                self._json(georef.preview(req))
            elif self.path == "/api/georef/fit":
                self._json(georef.fit(req, self.areas_dir))
            elif self.path == "/api/build":
                self.job.start(req["name"], bool(req.get("lidar", True)), self.areas_dir)
                self._json(self.job.status())
            else:
                self._json({"error": "not found"}, 404)
        except (ValueError, KeyError, TypeError, RuntimeError, FileExistsError) as err:
            self._json({"error": _redact(str(err))}, 400)
        except Exception as err:  # network errors etc.
            log.warning("POST %s failed: %s", self.path, _redact(str(err)))
            self._json({"error": _redact(str(err))}, 502)

    def _save(self, req: dict[str, Any]) -> Path:
        text = area_yaml(req)
        path = self.areas_dir / f"{valid_name(req['name'])}.yaml"
        if path.exists() and not req.get("overwrite"):
            raise FileExistsError(f"{path} exists; tick 'overwrite' to replace it")
        self.areas_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def _corrected_map(self) -> None:
        query = parse_qs(self.path.partition("?")[2])
        try:
            path = georef.corrected_file(query["folder"][0], query["name"][0])
        except (KeyError, ValueError) as err:
            self._json({"error": str(err)}, 404)
            return
        if path.suffix == ".html":
            # Our own report: static, so nothing in it may run or load.
            policy = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"}
            self._send(200, path.read_bytes(), "text/html; charset=utf-8", policy)
            return
        name = f"attachment; filename*=UTF-8''{quote(path.name)}"
        ctype = "application/octet-stream"
        self._send(200, path.read_bytes(), ctype, {"Content-Disposition": name})

    def _tile(self, z: str, x: str, y: str) -> None:
        key = get_key("LINZ_BASEMAPS_KEY")
        if not key:
            error = {"error": "LINZ_BASEMAPS_KEY not set: run `mapgen keys set basemaps`"}
            self._send(404, json.dumps(error).encode(), headers={"X-Mapgen-No-Key": "1"})
            return
        try:
            resp = self.http.get(
                BASEMAPS_URL.format(z=z, x=x, y=y), params={"api": key}, timeout=30
            )
        except requests.RequestException as err:
            # The error text holds the request URL, key included: never pass it on.
            log.warning("basemaps tile %s/%s/%s failed: %s", z, x, y, type(err).__name__)
            self._json({"error": "basemaps unreachable"}, 502)
            return
        if resp.status_code != 200:
            self._json({"error": f"basemaps {resp.status_code}"}, resp.status_code)
            return
        self._send(200, resp.content, resp.headers.get("Content-Type", "image/webp"))


def make_server(port: int = 8765, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), PickerHandler)

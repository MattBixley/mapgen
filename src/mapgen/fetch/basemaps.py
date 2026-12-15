"""LINZ Basemaps aerial imagery as a georeferenced GeoTIFF template.

Tiles come from the NZTM2000Quad tile matrix set, so they are already in
EPSG:2193 and only need stitching and cropping; nothing is resampled. The tile
matrix definitions are read from the WMTS capabilities, not hard-coded.

Tiles are cached under ``<cache>/basemaps/tiles/<z>/<col>/<row>.jpeg``. The key
is sent as a query parameter and never appears in filenames or errors.

Imagery: Toitū Te Whenua LINZ Basemaps, CC BY 4.0.
"""

from __future__ import annotations

import json
import logging
import math
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
import requests
from dotenv import load_dotenv
from lxml import etree
from pyproj import CRS
from rasterio.errors import NotGeoreferencedWarning
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from mapgen.area import NZTM, Area
from mapgen.cache import (
    Workspace,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    env_key,
    session,
)
from mapgen.fetch.osm import Sleep, request_with_retry

log = logging.getLogger(__name__)

KEY_VAR = "LINZ_BASEMAPS_KEY"
LAYER = "aerial"
TILE_MATRIX_SET = "NZTM2000Quad"
BASE = "https://basemaps.linz.govt.nz/v1/tiles"
CAPS_URL = BASE + "/{layer}/{tms}/WMTSCapabilities.xml"
TILE_URL = BASE + "/{layer}/{tms}/{z}/{col}/{row}.jpeg"
TARGET_RES_M = 0.3  # aerial resolution at sprint scale (1:4000)
MAX_RES_M = 1.0  # coarsest aerial: landcover averages it onto a 1 m grid
RES_PER_SCALE = 1 / 13000  # metres per pixel per unit of scale: 0.3 m at 1:4000
MAX_PIXELS = 150_000_000  # one template band; RGB aerial ~450 MB in memory
WORKERS = 4
EPS = 1e-6  # pixels: absorbs float error so exact edges don't add a pixel
PIXEL_SIZE_M = 0.00028  # OGC standardized rendering pixel: metres per pixel per scale

NS = {"w": "http://www.opengis.net/wmts/1.0", "o": "http://www.opengis.net/ows/1.1"}


@dataclass(frozen=True)
class TileMatrix:
    zoom: str
    resolution: float  # metres per pixel
    left: float  # easting of the top-left corner
    top: float  # northing of the top-left corner
    tile_size: int
    matrix_width: int
    matrix_height: int

    @property
    def tile_span(self) -> float:
        return self.resolution * self.tile_size


def _basemaps_key() -> str:
    load_dotenv(Path.cwd() / ".env")
    return env_key(KEY_VAR)


def parse_tile_matrices(xml: bytes, tms: str = TILE_MATRIX_SET) -> list[TileMatrix]:
    """Tile matrices of one tile matrix set from WMTS capabilities XML."""
    root = etree.fromstring(xml)
    for node in root.iterfind(".//w:Contents/w:TileMatrixSet", NS):
        if node.findtext("o:Identifier", namespaces=NS) != tms:
            continue
        crs = CRS.from_user_input(node.findtext("o:SupportedCRS", namespaces=NS) or NZTM)
        if crs.to_epsg() != 2193:
            raise ValueError(f"{tms} is not in EPSG:2193 (got {crs.to_string()})")
        northing_first = crs.axis_info[0].direction.lower() == "north"
        matrices = []
        for tm in node.iterfind("w:TileMatrix", NS):
            a, b = (float(v) for v in (tm.findtext("w:TopLeftCorner", namespaces=NS) or "").split())
            top, left = (a, b) if northing_first else (b, a)
            matrices.append(
                TileMatrix(
                    zoom=tm.findtext("o:Identifier", namespaces=NS) or "",
                    resolution=float(tm.findtext("w:ScaleDenominator", namespaces=NS) or "nan")
                    * PIXEL_SIZE_M,
                    left=left,
                    top=top,
                    tile_size=int(tm.findtext("w:TileWidth", namespaces=NS) or 256),
                    matrix_width=int(tm.findtext("w:MatrixWidth", namespaces=NS) or 0),
                    matrix_height=int(tm.findtext("w:MatrixHeight", namespaces=NS) or 0),
                )
            )
        return matrices
    raise ValueError(f"tile matrix set {tms} not found in capabilities")


def aerial_resolution(scale: int) -> float:
    """Target aerial resolution for a map scale: about 0.3 m at 1:4000, 0.8 m
    at 1:10000 and 1 m (the cap) at 1:15000. A forest map doesn't need sprint
    pixels, and at 0.3 m an A2 forest extent is a 3 GB mosaic."""
    return min(max(TARGET_RES_M, scale * RES_PER_SCALE), MAX_RES_M)


def capped_resolution(res: float, bbox: tuple[float, float, float, float]) -> float:
    """res, coarsened so a raster over bbox has at most MAX_PIXELS pixels."""
    minx, miny, maxx, maxy = bbox
    pixels = (maxx - minx) * (maxy - miny) / res**2
    return res if pixels <= MAX_PIXELS else math.sqrt((maxx - minx) * (maxy - miny) / MAX_PIXELS)


def choose_matrix(matrices: list[TileMatrix], target_res: float = TARGET_RES_M) -> TileMatrix:
    """The coarsest matrix at least as fine as target_res (or the finest there is)."""
    fine_enough = [m for m in matrices if m.resolution <= target_res * 1.05]
    if fine_enough:
        return max(fine_enough, key=lambda m: m.resolution)
    return min(matrices, key=lambda m: m.resolution)


def tile_range(tm: TileMatrix, bbox: tuple[float, float, float, float]) -> tuple[range, range]:
    """(cols, rows) of the tiles that cover an NZTM bbox."""
    minx, miny, maxx, maxy = bbox
    span = tm.tile_span
    c0 = max(0, math.floor((minx - tm.left) / span))
    c1 = min(tm.matrix_width - 1, math.floor((maxx - tm.left) / span))
    r0 = max(0, math.floor((tm.top - maxy) / span))
    r1 = min(tm.matrix_height - 1, math.floor((tm.top - miny) / span))
    return range(c0, c1 + 1), range(r0, r1 + 1)


def _load_matrices(
    folder: Path, http: requests.Session, key: str, sleep: Sleep
) -> list[TileMatrix]:
    # Only the parsed matrices are cached: the raw XML has the key in its URLs.
    cached = folder / f"{TILE_MATRIX_SET}.json"
    if cached.exists():
        return [TileMatrix(**m) for m in json.loads(cached.read_text())]
    resp = request_with_retry(
        http,
        "GET",
        CAPS_URL.format(layer=LAYER, tms=TILE_MATRIX_SET),
        what="Basemaps WMTS capabilities",
        params={"api": key},
        sleep=sleep,
    )
    matrices = parse_tile_matrices(resp.content)
    atomic_write_json(cached, [asdict(m) for m in matrices], indent=1)
    return matrices


def _fetch_tile(
    http: requests.Session, key: str, tm: TileMatrix, col: int, row: int, dest: Path, sleep: Sleep
) -> Path | None:
    """Download one tile (cached). None when the tile is outside the imagery."""
    if dest.exists():
        return dest if dest.stat().st_size else None
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = TILE_URL.format(layer=LAYER, tms=TILE_MATRIX_SET, z=tm.zoom, col=col, row=row)
    try:
        resp = request_with_retry(
            http,
            "GET",
            url,
            what=f"Basemaps tile {tm.zoom}/{col}/{row}",
            params={"api": key},
            sleep=sleep,
        )
    except RuntimeError as exc:
        if "HTTP 404" in str(exc) or "HTTP 204" in str(exc):
            atomic_write_bytes(dest, b"")  # remember the gap
            return None
        raise
    atomic_write_bytes(dest, resp.content)
    return dest


def _decode(path: Path, size: int) -> np.ndarray[Any, np.dtype[np.uint8]]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        with MemoryFile(path.read_bytes()) as mem, mem.open() as src:
            data = src.read(out_shape=(src.count, size, size))
    if data.shape[0] == 1:
        data = np.repeat(data, 3, axis=0)
    return np.asarray(data[:3], dtype=np.uint8)


def fetch_aerial(
    area: Area,
    ws: Workspace,
    *,
    target_res: float = TARGET_RES_M,
    http: requests.Session | None = None,
    force: bool = False,
    sleep: Sleep = time.sleep,
) -> Path:
    """Aerial GeoTIFF (RGB, EPSG:2193) over the buffered bbox at about target_res."""
    folder = ws.cache("basemaps")
    out = folder / "aerial.tif"
    if out.exists() and not force:
        return out
    client = http or session()
    key = _basemaps_key()
    matrices = _load_matrices(folder, client, key, sleep)
    tm = choose_matrix(matrices, target_res)
    cols, rows = tile_range(tm, area.buffered_bbox)
    # The whole tile mosaic is held in memory: coarser zooms until it fits.
    while len(cols) * len(rows) * tm.tile_size**2 > MAX_PIXELS:
        coarser = [m for m in matrices if m.resolution > tm.resolution * 1.05]
        if not coarser:
            break
        tm = min(coarser, key=lambda m: m.resolution)
        cols, rows = tile_range(tm, area.buffered_bbox)
    size = tm.tile_size
    mosaic = np.zeros((3, len(rows) * size, len(cols) * size), dtype=np.uint8)
    jobs = [(c, r) for r in rows for c in cols]
    log.info("Basemaps: %d tiles at zoom %s (%.3f m/px)", len(jobs), tm.zoom, tm.resolution)

    def get(job: tuple[int, int]) -> tuple[int, int, Path | None]:
        c, r = job
        dest = folder / "tiles" / tm.zoom / str(c) / f"{r}.jpeg"
        return c, r, _fetch_tile(client, key, tm, c, r, dest, sleep)

    with ThreadPoolExecutor(WORKERS) as pool:
        for c, r, path in pool.map(get, jobs):
            if path is None:
                continue
            y0, x0 = (r - rows.start) * size, (c - cols.start) * size
            mosaic[:, y0 : y0 + size, x0 : x0 + size] = _decode(path, size)

    # Crop the stitched tiles to the buffered bbox (whole pixels, outward).
    res = tm.resolution
    origin_x = tm.left + cols.start * tm.tile_span
    origin_y = tm.top - rows.start * tm.tile_span
    minx, miny, maxx, maxy = area.buffered_bbox
    x0 = max(0, math.floor((minx - origin_x) / res + EPS))
    x1 = min(mosaic.shape[2], math.ceil((maxx - origin_x) / res - EPS))
    y0 = max(0, math.floor((origin_y - maxy) / res + EPS))
    y1 = min(mosaic.shape[1], math.ceil((origin_y - miny) / res - EPS))
    crop = mosaic[:, y0:y1, x0:x1]
    transform = from_origin(origin_x + x0 * res, origin_y - y0 * res, res, res)

    tmp = out.with_name("aerial.part.tif")
    with rasterio.open(
        tmp,
        "w",
        driver="GTiff",
        width=crop.shape[2],
        height=crop.shape[1],
        count=3,
        dtype="uint8",
        crs=NZTM,
        transform=transform,
        tiled=True,
        compress="jpeg",
        photometric="ycbcr",
        jpeg_quality=90,
    ) as dst:
        dst.write(crop)
    _write_world_file(out.with_suffix(".tfw"), res, transform.c, transform.f)
    tmp.replace(out)
    return out


def _write_world_file(path: Path, res: float, left: float, top: float) -> None:
    """World file so OOM (and anything else) can place the image without GeoTIFF tags."""
    # World files give the centre of the top-left pixel.
    lines = [res, 0.0, 0.0, -res, left + res / 2, top - res / 2]
    atomic_write_text(path, "\n".join(f"{v:.10f}" for v in lines) + "\n")

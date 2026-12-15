"""Per-cell lidar statistics on 1 m and 0.5 m grids, straight from the points.

The vegetation density, water, shelterbelt, steep-rock and intensity steps
all need counts per height band, which pullauta does not export at sprint
resolution. LAStools has ``lasheight``/``lasgrid``/``lascanopy`` for this,
but those are closed-source and, unlicensed, put diagonal-line distortions
into any output from more than 1.5 million points (their READMEs, "Evaluation
and demo mode"); mapgen's merged clouds hold 10-50 million. So the open
``las2las`` only decompresses the LAZ to plain LAS, which is read here with a
numpy memmap in chunks, and everything is gridded in numpy.

Two passes over the points:

1. counts that need no height: all returns, first returns (pulses), ground
   (class 2), water (class 9) and building (class 6) returns per 1 m cell,
   mean intensity of last returns per 1 m cell, and the ground DEM (mean
   class-2 z per 0.5 m cell; holes filled by GDAL inverse-distance fill);
2. heights above that DEM: the canopy height model (max height per 1 m
   cell), voxel counts below and inside the vegetation band, and the mean
   intensity of ground and low points per 0.5 m cell (the intensity template).

**Voxel thinning** (cassini ``VOXEL_SIZE 0.5``): below-band and band points
are counted once per occupied 0.5 m voxel, so overlapping flight lines and
dense surveys do not inflate the counts. The thinning keeps voxels, not
single returns, so a pulse's returns are never split across the decision.
"""

from __future__ import annotations

import json
import logging
import shutil
import tempfile
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import rasterio
from affine import Affine
from rasterio.fill import fillnodata

from mapgen.area import NZTM
from mapgen.terrain.lastools import run_logged

log = logging.getLogger(__name__)

F32 = npt.NDArray[np.float32]
I32 = npt.NDArray[np.int32]
Bool2D = npt.NDArray[np.bool_]

GROUND, BUILDING_CLASS, WATER_CLASS = 2, 6, 9
NOISE_CLASSES = (7, 18)


@dataclass(frozen=True)
class GridParams:
    """Grid sizes and height bands (metres). Tunable by the calibration harness."""

    cell_m: float = 1.0  # vegetation grid (cassini VEGETATION_BLOCK_SIZE)
    fine_m: float = 0.5  # DEM and intensity grid (cassini DEM_BLOCK_SIZE)
    voxel_m: float = 0.5  # thinning voxel (cassini VOXEL_SIZE)
    band_low_m: float = 0.2  # Trier 2015: 0.2-2.0 m, 0-2 m gave strip artefacts
    band_high_m: float = 2.0
    below_min_m: float = -1.0  # Blaze: points from -1 m count as "below the band"
    low_max_m: float = 0.3  # intensity template: ground and low points
    max_height_m: float = 60.0  # higher returns are birds or noise
    chunk_points: int = 4_000_000


@dataclass
class LidarRasters:
    """Gridded lidar statistics. 1 m arrays share ``transform``; 0.5 m arrays
    share ``fine_transform`` (same origin, twice the rows and columns)."""

    transform: Affine
    fine_transform: Affine
    returns: I32  # all returns per cell
    pulses: I32  # first returns per cell
    ground: I32  # class 2 returns
    water: I32  # class 9 returns
    building: I32  # class 6 returns
    below: I32  # occupied voxels from below_min_m to band_low_m above ground
    band: I32  # occupied voxels in the band
    chm: F32  # highest non-building return above ground; NaN where none
    last_intensity: F32  # mean intensity of last returns; NaN where none
    dem: F32  # 0.5 m ground elevation, holes filled
    dem_support: Bool2D  # 0.5 m cells with ground points of their own
    intensity: F32  # 0.5 m mean intensity of ground and low points; NaN where none
    density: float = 0.0  # returns per m² over cells with any return
    params: GridParams = field(default_factory=GridParams)

    @property
    def shape(self) -> tuple[int, int]:
        return (int(self.returns.shape[0]), int(self.returns.shape[1]))

    @property
    def cell_m(self) -> float:
        return float(abs(self.transform.a))


# --- LAS reading ---------------------------------------------------------------


@dataclass(frozen=True)
class LasHeader:
    point_format: int
    record_length: int
    offset_to_points: int
    count: int
    scale: tuple[float, float, float]
    offset: tuple[float, float, float]
    bounds: tuple[float, float, float, float]  # minx, miny, maxx, maxy


def read_header(path: Path) -> LasHeader:
    """The fields of a LAS 1.0-1.4 public header block that the reader needs."""
    with path.open("rb") as f:
        raw = f.read(375)
    if raw[:4] != b"LASF":
        raise ValueError(f"{path} is not a LAS file (compressed LAZ must be decompressed)")
    minor = raw[25]
    h = np.frombuffer
    offset_to_points = int(h(raw, "<u4", 1, 96)[0])
    fmt = int(raw[104]) & 0x3F
    rec_len = int(h(raw, "<u2", 1, 105)[0])
    count = int(h(raw, "<u4", 1, 107)[0])
    if minor >= 4 and len(raw) >= 255:
        count = max(count, int(h(raw, "<u8", 1, 247)[0]))
    scale = tuple(float(v) for v in h(raw, "<f8", 3, 131))
    offset = tuple(float(v) for v in h(raw, "<f8", 3, 155))
    maxx, minx, maxy, miny = (float(v) for v in h(raw, "<f8", 4, 179))
    return LasHeader(
        fmt, rec_len, offset_to_points, count,
        (scale[0], scale[1], scale[2]), (offset[0], offset[1], offset[2]),
        (minx, miny, maxx, maxy),
    )  # fmt: skip


def _record_dtype(fmt: int, rec_len: int) -> np.dtype[Any]:
    if fmt <= 5:
        names = ["X", "Y", "Z", "intensity", "bits", "cls"]
        offsets = [0, 4, 8, 12, 14, 15]
    elif fmt <= 10:
        names = ["X", "Y", "Z", "intensity", "bits", "cls"]
        offsets = [0, 4, 8, 12, 14, 16]
    else:
        raise ValueError(f"unsupported LAS point format {fmt}")
    formats = ["<i4", "<i4", "<i4", "<u2", "u1", "u1"]
    return np.dtype({"names": names, "formats": formats, "offsets": offsets, "itemsize": rec_len})


@dataclass
class PointChunk:
    x: npt.NDArray[np.float64]
    y: npt.NDArray[np.float64]
    z: npt.NDArray[np.float64]
    intensity: npt.NDArray[np.float32]
    ret: npt.NDArray[np.uint8]  # return number, 1-based
    nret: npt.NDArray[np.uint8]  # number of returns of the pulse
    cls: npt.NDArray[np.uint8]


def iter_points(path: Path, chunk: int = 4_000_000) -> Iterator[PointChunk]:
    """Points of an uncompressed LAS file in chunks (noise classes dropped)."""
    hdr = read_header(path)
    dtype = _record_dtype(hdr.point_format, hdr.record_length)
    data = np.memmap(path, dtype=dtype, mode="r", offset=hdr.offset_to_points, shape=(hdr.count,))
    legacy = hdr.point_format <= 5
    for start in range(0, hdr.count, chunk):
        rec = np.asarray(data[start : start + chunk])
        bits = rec["bits"]
        if legacy:
            ret, nret, cls = bits & 7, (bits >> 3) & 7, rec["cls"] & 31
        else:
            ret, nret, cls = bits & 15, bits >> 4, rec["cls"]
        keep = ~np.isin(cls, NOISE_CLASSES)
        yield PointChunk(
            (rec["X"][keep] * hdr.scale[0] + hdr.offset[0]),
            (rec["Y"][keep] * hdr.scale[1] + hdr.offset[1]),
            (rec["Z"][keep] * hdr.scale[2] + hdr.offset[2]),
            rec["intensity"][keep].astype(np.float32),
            ret[keep].astype(np.uint8),
            nret[keep].astype(np.uint8),
            cls[keep].astype(np.uint8),
        )


# --- gridding --------------------------------------------------------------------


class _Grid:
    def __init__(self, bounds: tuple[float, float, float, float], cell: float) -> None:
        minx, miny, maxx, maxy = bounds
        self.x0 = float(np.floor(minx))
        self.y0 = float(np.ceil(maxy))
        self.cell = cell
        self.cols = max(1, int(np.ceil((maxx - self.x0) / cell)))
        self.rows = max(1, int(np.ceil((self.y0 - miny) / cell)))
        self.transform = Affine(cell, 0, self.x0, 0, -cell, self.y0)

    @property
    def size(self) -> int:
        return self.rows * self.cols

    def index(
        self, x: npt.NDArray[np.float64], y: npt.NDArray[np.float64]
    ) -> tuple[npt.NDArray[np.int64], npt.NDArray[np.bool_]]:
        c = np.floor((x - self.x0) / self.cell).astype(np.int64)
        r = np.floor((self.y0 - y) / self.cell).astype(np.int64)
        inside = (c >= 0) & (c < self.cols) & (r >= 0) & (r < self.rows)
        return r * self.cols + c, inside

    def count(self, idx: npt.NDArray[np.int64], weights: Any = None) -> npt.NDArray[Any]:
        """Points (int64) or summed weights (float64) per cell, no extra copy."""
        return np.bincount(idx, weights=weights, minlength=self.size)

    def shape2d(self, flat: npt.NDArray[Any]) -> npt.NDArray[Any]:
        return flat.reshape(self.rows, self.cols)


def zero(grid: _Grid) -> npt.NDArray[np.float64]:
    return np.zeros(grid.size, dtype=np.float64)


def counter(grid: _Grid) -> npt.NDArray[np.int64]:
    return np.zeros(grid.size, dtype=np.int64)


def _mean(total: npt.NDArray[np.float64], n: npt.NDArray[Any]) -> F32:
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(n > 0, total / n, np.nan).astype(np.float32)


def fill_holes(values: F32, support: Bool2D, max_px: int = 400) -> F32:
    """Fill NaN/unsupported cells by GDAL inverse-distance fill, then the mean."""
    if not support.any():
        return np.zeros(values.shape, dtype=np.float32)
    filled = np.where(support, values, 0).astype(np.float32)
    filled = np.asarray(
        fillnodata(filled, mask=support.astype(np.uint8), max_search_distance=max_px),
        dtype=np.float32,
    )
    # fillnodata leaves cells beyond max_px unchanged (0); use the mean there.
    # Only a filled 0 can be such a cell, so the second fill (to tell them from
    # true zeros) runs only when there is one: most areas have none.
    if not (~support & (filled == 0)).any():
        return filled
    reached = (
        np.asarray(
            fillnodata(
                support.astype(np.float32),
                mask=support.astype(np.uint8),
                max_search_distance=max_px,
            )
        )
        > 0.5
    )
    return np.where(reached | support, filled, float(values[support].mean())).astype(np.float32)


def grid_points(
    las: Path,
    params: GridParams | None = None,
    bounds: tuple[float, float, float, float] | None = None,
) -> LidarRasters:
    """Grid an uncompressed LAS file (see the module docstring)."""
    p = params or GridParams()
    hdr = read_header(las)
    g = _Grid(bounds or hdr.bounds, p.cell_m)
    fine = _Grid((g.x0, g.y0 - g.rows * p.cell_m, g.x0 + g.cols * p.cell_m, g.y0), p.fine_m)
    returns, pulses, ground, water, building = (counter(g) for _ in range(5))
    last_i, last_n = zero(g), counter(g)
    gz, gn = zero(fine), counter(fine)

    # Pass 1: counts and the ground DEM.
    for ch in iter_points(las, p.chunk_points):
        idx, inside = g.index(ch.x, ch.y)
        idx, cls = idx[inside], ch.cls[inside]
        returns += g.count(idx)
        pulses += g.count(idx[ch.ret[inside] <= 1])
        ground += g.count(idx[cls == GROUND])
        water += g.count(idx[cls == WATER_CLASS])
        building += g.count(idx[cls == BUILDING_CLASS])
        last = ch.ret[inside] >= ch.nret[inside]
        last_i += g.count(idx[last], ch.intensity[inside][last])
        last_n += g.count(idx[last])
        isg = ch.cls == GROUND
        fidx, finside = fine.index(ch.x[isg], ch.y[isg])
        gz += fine.count(fidx[finside], ch.z[isg][finside])
        gn += fine.count(fidx[finside])

    support = fine.shape2d(gn > 0)
    dem = fill_holes(fine.shape2d(_mean(gz, gn)), support)
    dem_flat = dem.ravel()

    # Pass 2: heights above the DEM.
    chm = np.full(g.size, -np.inf, dtype=np.float64)
    low_i, low_n = zero(fine), counter(fine)
    vox = _Grid((g.x0, g.y0 - g.rows * p.cell_m, g.x0 + g.cols * p.cell_m, g.y0), p.voxel_m)
    layers = int(np.ceil((p.band_high_m - p.band_low_m) / p.voxel_m))
    below_layers = int(np.ceil((p.band_low_m - p.below_min_m) / p.voxel_m))
    # Occupancy flags per voxel (one byte each), set as the chunks stream by;
    # far cheaper than collecting voxel ids and np.unique over all of them.
    below_occ = np.zeros((below_layers, vox.size), dtype=np.bool_)
    band_occ = np.zeros((layers, vox.size), dtype=np.bool_)
    for ch in iter_points(las, p.chunk_points):
        fidx, inside = fine.index(ch.x, ch.y)
        x, y, cls, inten = ch.x[inside], ch.y[inside], ch.cls[inside], ch.intensity[inside]
        fidx = fidx[inside]
        h = ch.z[inside] - dem_flat[fidx]
        idx, _ = g.index(x, y)
        veg = (cls != BUILDING_CLASS) & (cls != WATER_CLASS) & (h < p.max_height_m)
        np.maximum.at(chm, idx[veg], h[veg])
        low = h < p.low_max_m
        low_i += fine.count(fidx[low], inten[low])
        low_n += fine.count(fidx[low])
        vidx, vinside = vox.index(x, y)
        nb = (cls != BUILDING_CLASS) & vinside
        b = nb & (h >= p.below_min_m) & (h < p.band_low_m)
        layer = np.floor((h[b] - p.below_min_m) / p.voxel_m).astype(np.int64)
        below_occ[np.clip(layer, 0, below_layers - 1), vidx[b]] = True
        v = nb & (h >= p.band_low_m) & (h < p.band_high_m)
        layer = np.floor((h[v] - p.band_low_m) / p.voxel_m).astype(np.int64)
        band_occ[np.clip(layer, 0, layers - 1), vidx[v]] = True

    below = _voxel_cells(below_occ, vox, g)
    del below_occ
    band = _voxel_cells(band_occ, vox, g)
    del band_occ
    chm2 = g.shape2d(np.where(np.isfinite(chm), np.maximum(chm, 0.0), np.nan).astype(np.float32))
    n_ret = g.shape2d(returns)
    covered = max(1, int((n_ret > 0).sum()))
    return LidarRasters(
        transform=g.transform,
        fine_transform=fine.transform,
        returns=n_ret.astype(np.int32),
        pulses=g.shape2d(pulses).astype(np.int32),
        ground=g.shape2d(ground).astype(np.int32),
        water=g.shape2d(water).astype(np.int32),
        building=g.shape2d(building).astype(np.int32),
        below=below,
        band=band,
        chm=chm2,
        last_intensity=g.shape2d(_mean(last_i, last_n)),
        dem=dem,
        dem_support=support,
        intensity=fine.shape2d(_mean(low_i, low_n)),
        density=float(n_ret.sum()) / (covered * p.cell_m**2),
        params=p,
    )


def _voxel_cells(occupied: npt.NDArray[np.bool_], vox: _Grid, g: _Grid) -> I32:
    """Occupied voxels per grid cell (``occupied`` is layers x voxel columns)."""
    per_column = occupied.sum(axis=0, dtype=np.int32).reshape(vox.rows, vox.cols)
    k = round(g.cell / vox.cell)
    if vox.rows == g.rows * k and vox.cols == g.cols * k:  # the usual exact nesting
        blocks = per_column.reshape(g.rows, k, g.cols, k).sum(axis=(1, 3), dtype=np.int32)
        return np.asarray(blocks, dtype=np.int32)
    r, c = np.nonzero(per_column)
    inside = (r // k < g.rows) & (c // k < g.cols)
    cell = (r[inside] // k) * g.cols + (c[inside] // k)
    counts = np.bincount(cell, weights=per_column[r, c][inside], minlength=g.size)
    return g.shape2d(counts).astype(np.int32)


# --- files -----------------------------------------------------------------------

COARSE_BANDS = (
    "returns", "pulses", "ground", "water", "building", "below", "band", "chm", "last_intensity",
)  # fmt: skip
FINE_BANDS = ("dem", "dem_support", "intensity")
COARSE_NAME, FINE_NAME, STAMP_NAME = "lidar_1m.tif", "lidar_05m.tif", "lidar_grid.json"


def _write_stack(
    path: Path, arrays: list[npt.NDArray[Any]], names: tuple[str, ...], t: Affine
) -> None:
    h, w = arrays[0].shape
    with rasterio.open(
        path, "w", driver="GTiff", width=w, height=h, count=len(arrays), dtype="float32",
        crs=NZTM, transform=t, nodata=np.nan, compress="deflate", tiled=True,
        num_threads="ALL_CPUS",
    ) as dst:  # fmt: skip
        for i, (a, name) in enumerate(zip(arrays, names, strict=True), start=1):
            dst.write(a.astype(np.float32), i)
            dst.set_band_description(i, name)


def write_rasters(r: LidarRasters, folder: Path) -> tuple[Path, Path]:
    """lidar_1m.tif and lidar_05m.tif (float32 band stacks, named bands)."""
    folder.mkdir(parents=True, exist_ok=True)
    coarse, fine = folder / COARSE_NAME, folder / FINE_NAME
    _write_stack(coarse, [getattr(r, n) for n in COARSE_BANDS], COARSE_BANDS, r.transform)
    _write_stack(fine, [getattr(r, n) for n in FINE_BANDS], FINE_BANDS, r.fine_transform)
    return coarse, fine


def read_rasters(folder: Path, params: GridParams | None = None) -> LidarRasters:
    """Read what write_rasters wrote."""
    with rasterio.open(folder / COARSE_NAME) as src:
        c = {n: src.read(i + 1) for i, n in enumerate(COARSE_BANDS)}
        t = src.transform
    with rasterio.open(folder / FINE_NAME) as src:
        f = {n: src.read(i + 1) for i, n in enumerate(FINE_BANDS)}
        ft = src.transform
    ints = {n: np.nan_to_num(c[n]).astype(np.int32) for n in COARSE_BANDS[:7]}
    n_ret = ints["returns"]
    covered = max(1, int((n_ret > 0).sum()))
    return LidarRasters(
        transform=t,
        fine_transform=ft,
        **ints,
        chm=c["chm"].astype(np.float32),
        last_intensity=c["last_intensity"].astype(np.float32),
        dem=f["dem"].astype(np.float32),
        dem_support=np.nan_to_num(f["dem_support"]) > 0.5,
        intensity=f["intensity"].astype(np.float32),
        density=float(n_ret.sum()) / (covered * abs(t.a) ** 2),
        params=params or GridParams(),
    )


LAS_PER_LAZ = 12  # decompressed LAS is ~6-7x its LAZ; headroom for the estimate


def scratch_dir(points: Path, fallback: Path) -> Path:
    """Where to decompress ``points``: the system temp folder (``TMPDIR``) when
    it has room, else ``fallback``. Under WSL the repo usually sits on a
    Windows drive (drvfs), where writing and re-reading a multi-GB LAS is
    6x slower than on the Linux filesystem that holds /tmp."""
    tmp = Path(tempfile.gettempdir())
    try:
        free = shutil.disk_usage(tmp).free
    except OSError:
        return fallback
    return tmp if free > LAS_PER_LAZ * points.stat().st_size else fallback


def grid_lidar(
    points: Path,
    folder: Path,
    las2las: Path | None = None,
    *,
    params: GridParams | None = None,
    bounds: tuple[float, float, float, float] | None = None,
    force: bool = False,
) -> LidarRasters:
    """Grid a LAS/LAZ point cloud into ``folder`` (cached by file size, mtime,
    bounds and parameters). A LAZ is decompressed to a temporary LAS with the
    open-source ``las2las`` first (in the system temp folder if it has room,
    see :func:`scratch_dir`), and the temporary file is removed."""
    p = params or GridParams()
    st = points.stat()
    recipe = {
        "points": str(points.name),
        "size": st.st_size,
        "mtime": int(st.st_mtime),
        "bounds": list(bounds) if bounds else None,
        "params": asdict(p),
    }
    stamp = folder / STAMP_NAME
    cached = (folder / COARSE_NAME).exists() and (folder / FINE_NAME).exists()
    if not force and cached and stamp.exists() and json.loads(stamp.read_text()) == recipe:
        return read_rasters(folder, p)
    folder.mkdir(parents=True, exist_ok=True)
    if points.suffix.lower() == ".laz":
        if las2las is None:
            raise ValueError("a .laz needs las2las to decompress it")
        with tempfile.TemporaryDirectory(dir=scratch_dir(points, folder)) as tmp:
            las = Path(tmp) / "points.las"
            run_logged([str(las2las), "-i", str(points), "-o", str(las)], folder / "decompress.log")
            rasters = grid_points(las, p, bounds)
    else:
        rasters = grid_points(points, p, bounds)
    write_rasters(rasters, folder)
    stamp.write_text(json.dumps(recipe))
    log.info("lidar grid: %d x %d cells, %.1f returns/m²", *rasters.shape, rasters.density)
    return rasters


# --- small raster helpers shared by the lidar modules ------------------------------


def disc_offsets(radius: int) -> list[tuple[int, int]]:
    return [
        (dr, dc)
        for dr in range(-radius, radius + 1)
        for dc in range(-radius, radius + 1)
        if dr * dr + dc * dc <= radius * radius + radius
    ]


def _shift_reduce(mask: Bool2D, radius: int, *, grow: bool) -> Bool2D:
    if radius <= 0:
        return mask.copy()
    pad = np.pad(mask, radius, constant_values=not grow)
    h, w = mask.shape
    out = np.zeros((h, w), dtype=bool) if grow else np.ones((h, w), dtype=bool)
    for dr, dc in disc_offsets(radius):
        part = pad[radius + dr : radius + dr + h, radius + dc : radius + dc + w]
        out = (out | part) if grow else (out & part)
    return out


def dilate(mask: Bool2D, radius: int) -> Bool2D:
    """Binary dilation with a disc of ``radius`` cells (no scipy)."""
    return _shift_reduce(mask, radius, grow=True)


def erode(mask: Bool2D, radius: int) -> Bool2D:
    """Binary erosion with a disc; cells outside the array count as set, so
    edges of the area do not eat in."""
    return _shift_reduce(mask, radius, grow=False)


def opening(mask: Bool2D, radius: int) -> Bool2D:
    return dilate(erode(mask, radius), radius)


def closing(mask: Bool2D, radius: int) -> Bool2D:
    return erode(dilate(mask, radius), radius)


def box_sum(values: npt.NDArray[Any], r: int) -> npt.NDArray[np.float64]:
    """Sum over the (2r+1)² window (summed-area table; zero outside)."""
    k = 2 * r + 1
    s = np.pad(values.astype(np.float64), ((r + 1, r), (r + 1, r))).cumsum(0).cumsum(1)
    return np.asarray(s[k:, k:] - s[:-k, k:] - s[k:, :-k] + s[:-k, :-k])


def taper_kernel(full_m: float, zero_m: float, cell_m: float) -> npt.NDArray[np.float64]:
    """Trier 2015 weights: 1 inside ``full_m``, falling linearly to 0 at ``zero_m``."""
    r = int(np.ceil(zero_m / cell_m))
    yy, xx = np.mgrid[-r : r + 1, -r : r + 1] * cell_m
    d = np.hypot(xx, yy)
    w = np.clip((zero_m - d) / max(zero_m - full_m, 1e-9), 0.0, 1.0)
    return np.asarray(w)


def convolve(values: npt.NDArray[Any], kernel: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    """2-D convolution by shifted sums (small kernels; zero outside)."""
    r = kernel.shape[0] // 2
    pad = np.pad(values.astype(np.float64), r)
    h, w = values.shape
    out = np.zeros((h, w), dtype=np.float64)
    for dr in range(-r, r + 1):
        for dc in range(-r, r + 1):
            k = kernel[dr + r, dc + r]
            if k:
                out += k * pad[r + dr : r + dr + h, r + dc : r + dc + w]
    return out


def masked_blur(
    values: npt.NDArray[Any], valid: Bool2D, kernel: npt.NDArray[np.float64]
) -> npt.NDArray[np.float64]:
    """Normalised convolution blur(v·m)/blur(m) (cassini): invalid cells
    (roofs, water, voids) neither dilute nor inflate their neighbours."""
    m = valid.astype(np.float64)
    num = convolve(np.where(valid, values, 0.0), kernel)
    den = convolve(m, kernel)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > 1e-9, num / den, np.nan)


# --- intensity template ------------------------------------------------------------

INTENSITY_FILL_M = 2.0  # close gaps up to this far from a cell with ground returns
INTENSITY_STRETCH = (2.0, 98.0)  # percentiles mapped to grey 1 and 255


def write_intensity_template(r: LidarRasters, path: Path) -> Path:
    """Lidar intensity of ground and low points (0.5 m) as a greyscale GeoTIFF
    for a hidden OOM template (research idea 8, PDAL-Basemaps). It separates
    asphalt, concrete, grass and painted lines under canopy and in shade,
    where the aerial photo fails. uint8, 0 = no data, stretched 2-98 %."""
    values = r.intensity
    have = np.isfinite(values)
    out = np.zeros(values.shape, dtype=np.uint8)
    if have.any():
        cell = float(abs(r.fine_transform.a))
        px = max(1, round(INTENSITY_FILL_M / cell))
        filled = np.asarray(
            fillnodata(np.where(have, values, 0).astype(np.float32), have.astype(np.uint8), px),
            dtype=np.float32,
        )
        reach = (
            np.asarray(fillnodata(have.astype(np.float32), have.astype(np.uint8), px)) > 0.5
        ) | have
        lo, hi = np.percentile(values[have], INTENSITY_STRETCH)
        scaled = 1 + 254 * np.clip((filled - lo) / max(float(hi - lo), 1e-9), 0, 1)
        out = np.where(reach, scaled, 0).astype(np.uint8)
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        path, "w", driver="GTiff", width=out.shape[1], height=out.shape[0], count=1,
        dtype="uint8", crs=NZTM, transform=r.fine_transform, nodata=0, compress="deflate",
        num_threads="ALL_CPUS",
    ) as dst:  # fmt: skip
        dst.write(out, 1)
    return path

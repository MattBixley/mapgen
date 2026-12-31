"""Hillshade and slope GeoTIFFs from a DEM (numpy only), used as OOM templates."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import rasterio

from mapgen.area import NZTM
from mapgen.terrain.landcover import BUILDING

Array = np.ndarray[Any, np.dtype[np.float64]]


def _read(dem: Path) -> tuple[Array, np.ndarray[Any, np.dtype[np.bool_]], dict[str, Any]]:
    with rasterio.open(dem) as src:
        z = src.read(1, masked=True).astype(np.float64)
        profile = dict(src.profile)
        if src.crs is None or src.crs.to_epsg() != 2193:
            raise ValueError(f"{dem}: expected a DEM in {NZTM}, got {src.crs}")
    mask = np.ma.getmaskarray(z)
    filled = z.filled(np.nan)
    if mask.any() and not mask.all():
        # Fill holes with the mean so edges don't blow up the gradient; masked after.
        filled[mask] = np.nanmean(filled)
    return filled, mask, profile


def _gradients(z: Array, profile: dict[str, Any]) -> tuple[Array, Array]:
    """(dz/dx east, dz/dy north), in metres per metre."""
    transform = profile["transform"]
    res_x, res_y = abs(transform.a), abs(transform.e)
    if min(z.shape) < 2:
        return np.zeros_like(z), np.zeros_like(z)
    d_rows, d_cols = np.gradient(z, res_y, res_x)
    return np.asarray(d_cols), -np.asarray(d_rows)  # rows run south, so flip for north


def _write(
    out: Path,
    data: np.ndarray[Any, Any],
    profile: dict[str, Any],
    nodata: float,
    palette: dict[int, tuple[int, int, int, int]] | None = None,
) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    meta = {
        "driver": "GTiff",
        "width": data.shape[1],
        "height": data.shape[0],
        "count": 1,
        "dtype": data.dtype.name,
        "crs": profile["crs"],
        "transform": profile["transform"],
        "nodata": nodata,
        "compress": "deflate",
        "tiled": data.shape[0] >= 256 and data.shape[1] >= 256,
    }
    with rasterio.open(out, "w", **meta) as dst:
        if palette is not None:
            dst.write_colormap(1, palette)  # before the data, or GDAL refuses
        dst.write(data, 1)
    return out


def hillshade(dem: Path, out: Path, azimuth: float = 315.0, altitude: float = 45.0) -> Path:
    """Shaded relief as uint8 (1 = dark, 255 = lit; 0 = no data).

    ``azimuth`` is the light direction in degrees clockwise from north,
    ``altitude`` its height above the horizon in degrees.
    """
    z, mask, profile = _read(dem)
    dzdx, dzdy = _gradients(z, profile)
    az, alt = np.radians(azimuth), np.radians(altitude)
    light = (np.sin(az) * np.cos(alt), np.cos(az) * np.cos(alt), np.sin(alt))
    # Unit surface normal is (-dz/dx, -dz/dy, 1) / norm.
    norm = np.sqrt(dzdx**2 + dzdy**2 + 1.0)
    shade = (-dzdx * light[0] - dzdy * light[1] + light[2]) / norm
    shade = np.clip(shade, 0.0, 1.0)
    result = (1 + np.round(shade * 254)).astype(np.uint8)
    result[mask] = 0
    return _write(out, result, profile, nodata=0)


def slope(dem: Path, out: Path) -> Path:
    """Slope in degrees (float32; -9999 = no data)."""
    z, mask, profile = _read(dem)
    dzdx, dzdy = _gradients(z, profile)
    result = np.degrees(np.arctan(np.hypot(dzdx, dzdy))).astype(np.float32)
    result[mask] = -9999.0
    return _write(out, result, profile, nodata=-9999.0)


# Height above ground: (upper limit in metres, colour). Low cover, bushes a
# runner fights through, small trees, tall trees.
HEIGHT_BANDS: tuple[tuple[float, tuple[int, int, int, int]], ...] = (
    (0.3, (255, 255, 255, 255)),
    (1.0, (255, 230, 90, 255)),
    (2.5, (240, 150, 40, 255)),
    (8.0, (130, 210, 110, 255)),
    (np.inf, (0, 110, 50, 255)),
)
BUILDING_GREY = (90, 90, 90, 255)


def vegetation_height(ndsm: Path, landcover: Path, out: Path) -> Path:
    """Colour template of height above ground (uint8 with a palette; 0 = no data).

    ``ndsm`` is the surface minus the ground, so buildings stand out as well:
    they are grey, from the ``landcover`` classes on the same grid.
    """
    with rasterio.open(ndsm) as src:
        height = src.read(1, masked=True)
        profile = dict(src.profile)
    with rasterio.open(landcover) as src:
        classes = src.read(1)
    limits = [upper for upper, _ in HEIGHT_BANDS[:-1]]
    bands = np.digitize(height.filled(0.0), limits) + 1
    grey = len(HEIGHT_BANDS) + 1
    bands[classes == BUILDING] = grey
    bands[np.ma.getmaskarray(height)] = 0
    palette = {i: colour for i, (_, colour) in enumerate(HEIGHT_BANDS, start=1)}
    palette |= {0: (0, 0, 0, 0), grey: BUILDING_GREY}
    return _write(out, bands.astype(np.uint8), profile, nodata=0, palette=palette)

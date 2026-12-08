"""Turn a DEM raster into an XYZ point file karttapullautin can read.

For areas with no lidar point cloud (e.g. Cromwell), the LINZ 1 m DEM is the
ground surface. pullauta reads `.xyz` text with columns
`x y z classification number_of_returns return_number`; every DEM cell
becomes one ground point (class 2) at the cell centre. That is enough for
contours, knolls and cliffs; vegetation needs real lidar returns.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio

GROUND_CLASS = 2


def dem_to_xyz(dem: Path, out: Path, *, force: bool = False) -> Path:
    """Write every valid DEM cell as a ground point; skip nodata. Cached."""
    if out.exists() and not force and out.stat().st_mtime >= dem.stat().st_mtime:
        return out
    with rasterio.open(dem) as src:
        z = src.read(1, masked=True)
        transform = src.transform
    rows, cols = np.nonzero(~np.ma.getmaskarray(z))
    if rows.size == 0:
        raise ValueError(f"{dem}: no valid elevation cells")
    xs = transform.c + (cols + 0.5) * transform.a + (rows + 0.5) * transform.b
    ys = transform.f + (cols + 0.5) * transform.d + (rows + 0.5) * transform.e
    zs = np.asarray(z[rows, cols], dtype=np.float64)
    points = np.column_stack(
        [xs, ys, zs, np.full(rows.size, GROUND_CLASS), np.ones(rows.size), np.ones(rows.size)]
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".part")
    np.savetxt(tmp, points, fmt="%.2f %.2f %.3f %d %d %d")
    tmp.replace(out)
    return out

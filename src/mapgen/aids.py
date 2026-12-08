"""Mapping aids from LINZ layers that are not map symbols.

LINZ has no large-scale vegetation or urban detail (Topo50 is 1:50k, about
±22 m), but its property, facility and reserve layers help the field check:

- property boundaries become a transparent template (they often follow fences);
- school/hospital grounds and DOC reserves become access notes in the report.

See docs/research/linz_vector_layers.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
import pyogrio
import rasterio
from rasterio.features import rasterize
from rasterio.transform import from_origin
from shapely.geometry.base import BaseGeometry

from mapgen.area import NZTM, BBox

# Parcels that aren't private land: road and river reserve.
PUBLIC_PARCEL_SOURCES = ("NZ Primary Parcels - Road", "NZ Primary Parcels - Hydro")
LINE_RGB = (220, 0, 0)


@dataclass(frozen=True)
class AccessNote:
    kind: str  # "facility" or "reserve"
    name: str
    detail: str


def _has_layer(gpkg: Path | None, layer: str) -> bool:
    return (
        gpkg is not None
        and gpkg.exists()
        and layer in [str(n) for n, _ in pyogrio.list_layers(gpkg)]
    )


def property_template(
    gpkg: Path | None, bbox: BBox, out: Path, resolution_m: float = 0.5
) -> Path | None:
    """Draw private property boundaries as red lines on a transparent GeoTIFF."""
    if not _has_layer(gpkg, "property"):
        return None
    df = gpd.read_file(gpkg, layer="property")
    if "source" in df.columns:
        df = df[~df["source"].isin(PUBLIC_PARCEL_SOURCES)]
    lines = [g.boundary for g in df.geometry if g is not None and not g.is_empty]
    if not lines:
        return None
    minx, miny, maxx, maxy = bbox
    width = int(np.ceil((maxx - minx) / resolution_m))
    height = int(np.ceil((maxy - miny) / resolution_m))
    transform = from_origin(minx, maxy, resolution_m, resolution_m)
    mask = rasterize(
        [(g, 1) for g in lines],
        out_shape=(height, width),
        transform=transform,
        fill=0,
        all_touched=True,
        dtype="uint8",
    ).astype(bool)
    rgba = np.zeros((4, height, width), dtype=np.uint8)
    for band, value in enumerate(LINE_RGB):
        rgba[band][mask] = value
    rgba[3][mask] = 255
    out.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        out,
        "w",
        driver="GTiff",
        width=width,
        height=height,
        count=4,
        dtype="uint8",
        crs=NZTM,
        transform=transform,
        photometric="RGB",
        alpha="YES",
        compress="deflate",
    ) as dst:
        dst.write(rgba)
    return out


def _present(value: object) -> bool:
    """False for None, empty strings and NaN (missing values in GeoPackage columns)."""
    if value is None or value == "":
        return False
    return not (isinstance(value, float) and np.isnan(value))


def access_notes(gpkg: Path | None, frame: BaseGeometry) -> list[AccessNote]:
    """School/hospital grounds and public reserves inside the map frame."""
    notes: list[AccessNote] = []
    specs = [
        ("facilities", "facility", ("use", "use_type")),
        ("reserves", "reserve", ("type", "reserve_purpose")),
    ]
    for layer, kind, detail_cols in specs:
        if not _has_layer(gpkg, layer):
            continue
        df = gpd.read_file(gpkg, layer=layer)
        for _, row in df[df.intersects(frame)].iterrows():
            detail = ", ".join(
                str(row[c]) for c in detail_cols if c in df.columns and _present(row[c])
            )
            notes.append(AccessNote(kind, str(row.get("name") or "(unnamed)"), detail))
    return sorted(set(notes), key=lambda n: (n.kind, n.name))

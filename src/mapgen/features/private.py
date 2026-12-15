"""Private residential land as 520 (area that shall not be entered).

Urban sprint maps generalise private yards to olive green (IOF sprint best
practice: don't map private yards). Lots come from LINZ NZ Property
Boundaries: private titles of house-lot size inside residential land,
excluding public land (reserves, school/hospital/university grounds, parks,
car parks). Adjacent lots merge into continuous blocks; buildings are drawn
on top and yard detail is removed by the 520 cleanup step, except green
vegetation, which stays in the draft for the field check.
"""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import pyogrio
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from mapgen.area import BBox
from mapgen.features.model import MapFeature
from mapgen.features.symbols import DEFAULT_SCALE, ground_m, ground_m2

PRIVATE_TITLES = frozenset({"Freehold", "Unit", "Cross Lease", "Leasehold"})
PUBLIC_SOURCES = frozenset({"NZ Primary Parcels - Road", "NZ Primary Parcels - Hydro"})
MAX_LOT_M2 = 5000.0  # bigger parcels are campuses, schools, commercial blocks
MIN_RESIDENTIAL_SHARE = 0.5
MAX_PUBLIC_SHARE = 0.3
MERGE_GAP_MM = 0.15  # close slivers between lots: the minimum same-colour gap
MIN_BLOCK_MM2 = 1.25  # 20 m2 at 1:4000


PUBLIC_OSM = {
    "amenity": {"university", "school", "college", "hospital", "kindergarten", "parking"},
    "leisure": {"park", "pitch", "playground", "sports_centre", "stadium", "garden"},
    "landuse": {"recreation_ground", "cemetery", "religious"},
}


def _layers(gpkg: Path | None) -> list[str]:
    if gpkg is None or not gpkg.exists():
        return []
    return [str(n) for n, _ in pyogrio.list_layers(gpkg)]


def _osm_masks(osm: Path | None) -> tuple[BaseGeometry | None, BaseGeometry | None]:
    """(residential land, public land) from OSM polygons."""
    if "polygons" not in _layers(osm):
        return None, None
    df = gpd.read_file(osm, layer="polygons")
    residential, public = [], []
    for raw, geom in zip(df["tags"], df.geometry, strict=True):
        tags = json.loads(raw) if isinstance(raw, str) else {}
        if tags.get("landuse") == "residential":
            residential.append(geom)
        if any(tags.get(k) in values for k, values in PUBLIC_OSM.items()):
            public.append(geom)
    return (
        unary_union(residential) if residential else None,
        unary_union(public) if public else None,
    )


def _share(geom: BaseGeometry, mask: BaseGeometry | None) -> float:
    if mask is None or geom.area == 0:
        return 0.0
    return float(geom.intersection(mask).area / geom.area)


def private_land(
    lds: Path | None,
    osm: Path | None,
    *,
    max_lot_m2: float = MAX_LOT_M2,
    scale: int = DEFAULT_SCALE,
    extent: BBox | BaseGeometry | None = None,
) -> list[MapFeature]:
    """Merged 520 blocks of private residential lots; [] without property data.

    Lots closer than the minimum same-colour gap at `scale` are merged.
    Multi-part titles are split into their parts first, and parts outside
    ``extent`` are left out: a title can hold land hundreds of km apart, so
    the lot size and land-use shares are judged per contiguous part.
    """
    layers = _layers(lds)
    if "property" not in layers:
        return []
    lots = gpd.read_file(lds, layer="property")
    if "source" in lots.columns:
        lots = lots[~lots["source"].isin(PUBLIC_SOURCES)]
    if "title_type" in lots.columns:
        lots = lots[lots["title_type"].isin(PRIVATE_TITLES)]
    lots = lots[lots.geometry.notna()].explode(index_parts=False)
    if extent is not None:
        area = box(*extent) if isinstance(extent, tuple) else extent
        lots = lots[lots.intersects(area)]
    lots = lots[lots.area <= max_lot_m2]

    residential, public = _osm_masks(osm)
    public_parts = [public] if public is not None else []
    for layer in ("reserves", "facilities"):
        if layer in layers:
            public_parts += list(gpd.read_file(lds, layer=layer).geometry)
    public_all = unary_union(public_parts) if public_parts else None

    keep = []
    for geom in lots.geometry:
        if geom is None or geom.is_empty:
            continue
        # Without OSM residential land use, size and title alone decide.
        if residential is not None and _share(geom, residential) < MIN_RESIDENTIAL_SHARE:
            continue
        if _share(geom, public_all) > MAX_PUBLIC_SHARE:
            continue
        keep.append(geom)
    if not keep:
        return []
    half = ground_m(MERGE_GAP_MM, scale) / 2
    blocks = unary_union([g.buffer(half, join_style="mitre") for g in keep]).buffer(
        -half, join_style="mitre"
    )
    min_block = ground_m2(MIN_BLOCK_MM2, scale)
    return [
        MapFeature("520", poly, {"source": "property"})
        for poly in getattr(blocks, "geoms", [blocks])
        if poly.geom_type == "Polygon" and poly.area >= min_block
    ]

"""Department of Conservation (DOC) visitor tracks.

DOC publishes every track it manages (Great Walks, tramping tracks, routes,
short walks) as a public ArcGIS layer: keyless, NZTM, CC BY 4.0. It covers
conservation land, where OpenStreetMap can be thin and Topo50 tracks are only
±22 m. Features go to data/cache/<area>/doc/doc.gpkg, layer "tracks", with
columns name, category, status, accuracy and mtb_grade ("Grade 2,Grade 3";
empty where DOC gives no mountain bike grade); rules/*.yaml map category to a
symbol (source "doc").

The layer is a generic asset table: an attribute's name is in CharNameN and
its value in CharValueN, and the slot numbers are not fixed, so status is
looked up by name.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import geopandas as gpd
import requests

from mapgen.area import NZTM, Area
from mapgen.cache import Workspace, atomic_write_json, session
from mapgen.fetch.council import CouncilLayer, _query, resolve_layer
from mapgen.fetch.osm import Sleep

log = logging.getLogger(__name__)

TRACKS = CouncilLayer(
    name="doc_tracks",
    url="https://services1.arcgis.com/3JjYDyG3oajxU6HO/arcgis/rest/services/DOC_Tracks_Open_Data/FeatureServer/0",
    title="INFRASTRUCTURE_EAM_AssetLns_Raw",
    # every field (outFields=*): the CharNameN/CharValueN slots vary in number
)
CREDIT = "Contains data from the Department of Conservation (DOC), © Crown copyright (CC BY 4.0)"
GONE = frozenset({"CLSD", "REMD"})  # closed, removed


def _attribute(props: dict[str, Any], name: str) -> str:
    """The value of a CharNameN/CharValueN pair, by attribute name."""
    for key, value in props.items():
        if key.startswith("CharName") and str(value).strip().upper() == name:
            return str(props.get("CharValue" + key[len("CharName") :]) or "").strip()
    return ""


def _category(text: Any) -> str:
    """'Easy Tramping Track' -> 'easy_tramping_track'; the rules key on this."""
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")


def tracks_frame(features: list[dict[str, Any]]) -> gpd.GeoDataFrame:
    """DOC GeoJSON features (NZTM) as named, categorised lines; closed and
    removed tracks dropped."""
    rows = []
    geoms = []
    for f in features:
        props = f.get("properties") or {}
        status = _attribute(props, "USER_STATUS").upper()
        if not f.get("geometry") or status in GONE:
            continue
        rows.append(
            {
                "name": str(props.get("TechObjectName") or "").strip(),
                "category": _category(props.get("SubObjectType")),
                "status": status.lower(),
                "accuracy": str(props.get("DataCaptureAccuracyStr") or "").strip(),
                "mtb_grade": _attribute(props, "WEB_MTB_CATEGORY"),
            }
        )
        geoms.append(f["geometry"])
    if not rows:
        return gpd.GeoDataFrame(
            {"name": [], "category": [], "status": [], "accuracy": [], "mtb_grade": []},
            geometry=gpd.GeoSeries([], crs=NZTM),
        )
    shapes = gpd.GeoDataFrame.from_features(
        [{"type": "Feature", "properties": {}, "geometry": g} for g in geoms], crs=NZTM
    ).geometry
    return gpd.GeoDataFrame(rows, geometry=shapes.values, crs=NZTM)


def fetch_doc(
    area: Area,
    ws: Workspace,
    *,
    http: requests.Session | None = None,
    force: bool = False,
    sleep: Sleep = time.sleep,
) -> tuple[Path | None, list[str]]:
    """DOC tracks over the buffered bbox into doc.gpkg (layer "tracks").

    The raw GeoJSON is cached; the layer is checked against the service's
    layer list before a download (fetch.council.resolve_layer). Returns
    doc.gpkg (None when the area has no DOC tracks) and any note about the
    layer having moved, for report.md. A server error raises.
    """
    folder = ws.cache("doc")
    raw = folder / "tracks.geojson"
    notes: list[str] = []
    if force or not raw.exists():
        client = http or session()
        layer, note = resolve_layer(
            TRACKS, client, sleep, what="DOC layer", fix="TRACKS in fetch/doc.py"
        )
        if note:
            log.warning("%s", note)
            notes.append(note)
        feats = _query(layer, area.buffered_bbox, client, sleep)
        atomic_write_json(raw, {"type": "FeatureCollection", "features": feats})
    frame = tracks_frame(json.loads(raw.read_text(encoding="utf-8"))["features"])
    out = folder / "doc.gpkg"
    out.unlink(missing_ok=True)
    log.info("DOC tracks: %d", len(frame))
    if frame.empty:
        return None, notes
    frame.to_file(out, layer="tracks", driver="GPKG")
    return out, notes

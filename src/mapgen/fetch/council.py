"""Council open data from public ArcGIS REST FeatureServer layers.

Councils hold detail LINZ doesn't: park garden beds, street trees, park
fences. Each council is a config file (config/council/<name>.yaml) listing
layer URLs; an area opts in with `council: <name>`. Features go to
data/cache/<area>/council/council.gpkg, one layer per config entry.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import geopandas as gpd
import requests
import yaml

from mapgen.area import NZTM, Area
from mapgen.cache import Workspace, session
from mapgen.fetch.osm import Sleep, request_with_retry

log = logging.getLogger(__name__)

COUNCIL_DIR = Path("config/council")
PAGE_SIZE = 1000


@dataclass(frozen=True)
class CouncilLayer:
    name: str
    url: str
    fields: tuple[str, ...] = ()
    where: str = "1=1"


@dataclass(frozen=True)
class Council:
    name: str
    credit: str
    layers: tuple[CouncilLayer, ...]


def load_council(name: str, folder: Path = COUNCIL_DIR) -> Council:
    path = folder / f"{name}.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"no council config at {path}")
    data = yaml.safe_load(path.read_text()) or {}
    layers = tuple(
        CouncilLayer(
            name=str(item["name"]),
            url=str(item["url"]).rstrip("/"),
            fields=tuple(str(f) for f in item.get("fields", ())),
            where=str(item.get("where", "1=1")),
        )
        for item in data.get("layers", [])
    )
    return Council(name, str(data.get("credit", f"{name} council data")), layers)


def _query(
    layer: CouncilLayer,
    bbox: tuple[float, float, float, float],
    http: requests.Session,
    sleep: Sleep,
) -> list[dict[str, Any]]:
    """All features in the bbox, as GeoJSON features in NZTM, paging as needed."""
    features: list[dict[str, Any]] = []
    offset = 0
    while True:
        params = {
            "where": layer.where,
            "geometry": ",".join(str(v) for v in bbox),
            "geometryType": "esriGeometryEnvelope",
            "inSR": "2193",
            "outSR": "2193",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": ",".join(layer.fields) or "*",
            "resultOffset": str(offset),
            "resultRecordCount": str(PAGE_SIZE),
            "f": "geojson",
        }
        resp = request_with_retry(
            http,
            "GET",
            f"{layer.url}/query",
            what=f"council {layer.name}",
            sleep=sleep,
            params=params,
            timeout=60,
        )
        data = resp.json()
        if "error" in data:
            raise RuntimeError(f"council layer {layer.name}: {data['error']}")
        page = data.get("features", [])
        features += page
        more = data.get("exceededTransferLimit") or data.get("properties", {}).get(
            "exceededTransferLimit"
        )
        if not more or not page:
            return features
        offset += len(page)


def fetch_council(
    area: Area,
    ws: Workspace,
    council: Council,
    *,
    http: requests.Session | None = None,
    force: bool = False,
    sleep: Sleep = time.sleep,
) -> Path:
    """Fetch every configured layer over the buffered bbox into council.gpkg."""
    folder = ws.cache("council")
    out = folder / "council.gpkg"
    client = http or session()
    for layer in council.layers:
        raw = folder / f"{council.name}-{layer.name}.geojson"
        if force or not raw.exists():
            feats = _query(layer, area.buffered_bbox, client, sleep)
            tmp = raw.with_name(raw.name + ".part")
            tmp.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
            tmp.replace(raw)
        feats = [f for f in json.loads(raw.read_text())["features"] if f.get("geometry")]
        if feats:
            frame = gpd.GeoDataFrame.from_features(feats, crs=NZTM)
        else:
            frame = gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=NZTM)
        frame.to_file(out, layer=layer.name, driver="GPKG")
        log.info("council %s/%s: %d features", council.name, layer.name, len(frame))
    return out

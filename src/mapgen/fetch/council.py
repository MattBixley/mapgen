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
import pandas as pd
import requests
import yaml

from mapgen.area import NZTM, Area
from mapgen.cache import Workspace, session
from mapgen.fetch.osm import Sleep, _run_overpass, request_with_retry

log = logging.getLogger(__name__)

COUNCIL_DIR = Path("config/council")
PAGE_SIZE = 1000


# Common classes every council config maps its own values to; rules use these.
CLASSES = frozenset(
    {
        "tree",
        "notable_tree",
        "garden",
        "turf",
        "paved",
        "water",
        "fence",
        "wall",
        "hedge",
        "playground",
        "sport",
    }
)


@dataclass(frozen=True)
class CouncilLayer:
    """One ArcGIS layer and how its values map to the common classes.

    kind: every feature has this class (e.g. "tree" for a street tree layer).
    class_field + classes: class per field value ({class: [values]} in YAML).
    height_field / maturity_field + mature_values: tree height (m) and
    maturity, copied to the common columns tree_height and mature.
    """

    name: str
    url: str
    fields: tuple[str, ...] = ()
    where: str = "1=1"
    typename: str | None = None  # set for an OGC WFS (GeoServer) layer instead of ArcGIS
    kind: str | None = None
    class_field: str | None = None
    classes: tuple[tuple[str, str], ...] = ()  # (field value, class)
    height_field: str | None = None
    height_values: tuple[tuple[str, float], ...] = ()  # size class text -> height m
    maturity_field: str | None = None
    mature_values: tuple[str, ...] = ()

    def class_of(self, props: dict[str, Any]) -> str | None:
        if self.kind:
            return self.kind
        if self.class_field:
            value = str(props.get(self.class_field) or "").strip()
            for v, cls in self.classes:
                if v.lower() == value.lower():
                    return cls
        return None


@dataclass(frozen=True)
class Council:
    name: str
    credit: str
    layers: tuple[CouncilLayer, ...]
    districts: tuple[str, ...] = ()  # OSM admin_level 6 names this config covers


def _classes(raw: dict[str, Any] | None) -> tuple[tuple[str, str], ...]:
    out = []
    for cls, values in (raw or {}).items():
        if cls not in CLASSES:
            raise ValueError(f"unknown council class {cls!r}; use one of {sorted(CLASSES)}")
        out += [(str(v), str(cls)) for v in values]
    return tuple(out)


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
            typename=item.get("typename"),
            kind=item.get("kind"),
            class_field=item.get("class_field"),
            classes=_classes(item.get("classes")),
            height_field=item.get("height_field"),
            height_values=tuple(
                (str(k), float(v)) for k, v in (item.get("height_values") or {}).items()
            ),
            maturity_field=item.get("maturity_field"),
            mature_values=tuple(str(v) for v in item.get("mature_values", ())),
        )
        for item in data.get("layers", [])
    )
    if any(layer.kind and layer.kind not in CLASSES for layer in layers):
        raise ValueError(f"council {name}: unknown kind; use one of {sorted(CLASSES)}")
    return Council(
        name,
        str(data.get("credit", f"{name} council data")),
        layers,
        tuple(str(d) for d in data.get("districts", ())),
    )


def council_for_district(district: str, folder: Path = COUNCIL_DIR) -> str | None:
    """The council config (file stem) whose `districts` lists this district."""
    for path in sorted(folder.glob("*.yaml")):
        if district in load_council(path.stem, folder).districts:
            return path.stem
    return None


def district_at(lat: float, lon: float, http: requests.Session | None = None) -> str | None:
    """The NZ territorial authority (OSM admin_level 6 boundary) at a point."""
    query = (
        f"[out:json][timeout:60];is_in({lat:.6f},{lon:.6f})->.a;"
        'area.a[boundary=administrative][admin_level="6"];out tags;'
    )
    data = _run_overpass(query, http or session(), time.sleep)
    names = [e.get("tags", {}).get("name") for e in data.get("elements", [])]
    return next((n for n in names if n), None)


def _annotate(frame: gpd.GeoDataFrame, layer: CouncilLayer) -> gpd.GeoDataFrame:
    """Add the common columns cls, tree_height and mature used by the rules."""
    rows = frame.drop(columns="geometry").to_dict("records") if len(frame) else []
    frame["cls"] = [layer.class_of(r) for r in rows]
    if layer.height_field and layer.height_field in frame.columns:
        if layer.height_values:
            heights = {k.lower(): v for k, v in layer.height_values}
            frame["tree_height"] = [
                heights.get(str(v).strip().lower()) for v in frame[layer.height_field]
            ]
        else:
            frame["tree_height"] = pd.to_numeric(frame[layer.height_field], errors="coerce")
    if layer.maturity_field and layer.maturity_field in frame.columns:
        mature = {v.lower() for v in layer.mature_values}
        frame["mature"] = [
            "yes" if str(v).strip().lower() in mature else "" for v in frame[layer.maturity_field]
        ]
    return frame


def _query_wfs(
    layer: CouncilLayer,
    bbox: tuple[float, float, float, float],
    http: requests.Session,
    sleep: Sleep,
) -> list[dict[str, Any]]:
    """GeoServer WFS 1.0.0: bbox and output in NZTM, easting first."""
    params = {
        "service": "WFS",
        "version": "1.0.0",
        "request": "GetFeature",
        "typeName": str(layer.typename),
        "outputFormat": "application/json",
        "srsName": NZTM,
        "bbox": ",".join(str(v) for v in bbox) + f",{NZTM}",
    }
    resp = request_with_retry(
        http, "GET", layer.url, what=f"council {layer.name}", sleep=sleep, params=params, timeout=60
    )
    try:
        data = resp.json()
    except ValueError:
        raise RuntimeError(f"council layer {layer.name}: WFS reply was not GeoJSON") from None
    features: list[dict[str, Any]] = data.get("features", [])
    return features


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
            query = _query_wfs if layer.typename else _query
            feats = query(layer, area.buffered_bbox, client, sleep)
            tmp = raw.with_name(raw.name + ".part")
            tmp.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
            tmp.replace(raw)
        feats = [f for f in json.loads(raw.read_text())["features"] if f.get("geometry")]
        if feats:
            frame = gpd.GeoDataFrame.from_features(feats, crs=NZTM)
        else:
            frame = gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=NZTM)
        frame = _annotate(frame, layer)
        frame.to_file(out, layer=layer.name, driver="GPKG")
        log.info("council %s/%s: %d features", council.name, layer.name, len(frame))
    return out

"""Council open data from public ArcGIS REST FeatureServer layers.

Councils hold detail LINZ doesn't: park garden beds, street trees, park
fences. Each council is a config file (config/council/<name>.yaml) listing
layer URLs; an area opts in with `council: <name>` or a list of names (e.g.
DCC plus the University of Otago in Dunedin). Features go to
data/cache/<area>/council/council.gpkg, one layer per config entry, named
<config>_<layer> so two configs never collide.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import geopandas as gpd
import numpy as np
import pandas as pd
import requests
import shapely
import yaml
from shapely.geometry import LineString, MultiPoint, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import linemerge

from mapgen.area import NZTM, Area
from mapgen.cache import Workspace, atomic_write_json, fetch_pages, session
from mapgen.fetch.osm import Sleep, _run_overpass, request_with_retry
from mapgen.resources import COUNCIL_DIR

log = logging.getLogger(__name__)

PAGE_SIZE = 1000
MAX_PAGES = 200  # 200k features: far more than any area needs; stops a runaway loop
MAX_LINE_WIDTH_M = 6.0  # as_lines: polygons wider than this keep their outline
RECT_FILL = 0.6  # as_lines: a polygon filling its bounding rectangle this much is straight


# Common classes every council config maps its own values to; rules use these
# (rules/issprom2019.yaml, "council open data").
CLASSES = frozenset(
    {
        "tree",
        "notable_tree",
        "tree_group",
        "garden",
        "turf",
        "paved",
        "water",
        "drain",
        "watercourse",
        "fence",
        "wall",
        "retaining_wall",
        "seawall",
        "hedge",
        "playground",
        "softfall",
        "sport",
        "steps",
        "bollard",
        "gate",
        "bridge",
        "boardwalk",
    }
)

LAYER_KEYS = frozenset(
    {
        "name",
        "url",
        "title",
        "fields",
        "where",
        "typename",
        "kind",
        "class_field",
        "classes",
        "height_field",
        "height_values",
        "height_scale",
        "maturity_field",
        "mature_values",
        "status_field",
        "exclude_values",
        "as_lines",
        "max_width_m",
    }
)


def _text(value: Any) -> str:
    """A field value as text: None/NaN -> "", 3.0 -> "3" (coded domains)."""
    if value is None:
        return ""
    if isinstance(value, float):
        if value != value:  # NaN
            return ""
        if value.is_integer():
            return str(int(value))
    return str(value).strip()


@dataclass(frozen=True)
class CouncilLayer:
    """One ArcGIS layer and how its values map to the common classes.

    kind: every feature has this class (e.g. "tree" for a street tree layer).
    class_field + classes: class per field value ({class: [values]} in YAML).
    height_field (+ height_values for text bands): height in metres of any
    class, copied to the common column height_m (<= 0 means unknown).
    maturity_field + mature_values: tree maturity, copied to column mature.
    status_field + exclude_values: rows to drop (removed, out of service).
    as_lines: polygons become centrelines (walls, steps drawn as polygons).
    title: the layer's name as the portal publishes it. Checked against the
    service's layer list before a download, so a renumbered layer is found
    again by name instead of silently fetching some other layer (or nothing).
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
    height_scale: float = 1.0  # field units to metres (0.001 for millimetres)
    maturity_field: str | None = None
    mature_values: tuple[str, ...] = ()
    status_field: str | None = None
    exclude_values: tuple[str, ...] = ()
    as_lines: bool = False
    max_width_m: float = MAX_LINE_WIDTH_M
    title: str | None = None  # portal's own layer name (see resolve_layer)

    def class_of(self, props: dict[str, Any]) -> str | None:
        if self.kind:
            return self.kind
        if self.class_field:
            value = _text(props.get(self.class_field)).lower()
            for v, cls in self.classes:
                if v.lower() == value:
                    return cls
        return None

    def excluded(self, props: dict[str, Any]) -> bool:
        if not self.status_field:
            return False
        value = _text(props.get(self.status_field)).lower()
        return value in {v.lower() for v in self.exclude_values}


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
        out += [(_text(v), str(cls)) for v in values]
    return tuple(out)


def _layer(item: dict[str, Any]) -> CouncilLayer:
    unknown = set(item) - LAYER_KEYS
    if unknown:
        raise ValueError(f"layer {item.get('name')}: unknown option(s) {sorted(unknown)}")
    return CouncilLayer(
        name=str(item["name"]),
        url=str(item["url"]).rstrip("/"),
        title=str(item["title"]) if item.get("title") else None,
        fields=tuple(str(f) for f in item.get("fields") or ()),
        where=str(item.get("where", "1=1")),
        typename=item.get("typename"),
        kind=item.get("kind"),
        class_field=item.get("class_field"),
        classes=_classes(item.get("classes")),
        height_field=item.get("height_field"),
        height_values=tuple(
            (str(k), float(v)) for k, v in (item.get("height_values") or {}).items()
        ),
        height_scale=float(item.get("height_scale", 1.0)),
        maturity_field=item.get("maturity_field"),
        mature_values=tuple(str(v) for v in item.get("mature_values") or ()),
        status_field=item.get("status_field"),
        exclude_values=tuple(_text(v) for v in item.get("exclude_values") or ()),
        as_lines=bool(item.get("as_lines", False)),
        max_width_m=float(item.get("max_width_m", MAX_LINE_WIDTH_M)),
    )


def load_council(name: str, folder: Path = COUNCIL_DIR) -> Council:
    path = folder / f"{name}.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"no council config at {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    layers = tuple(_layer(item) for item in data.get("layers", []))
    if any(layer.kind and layer.kind not in CLASSES for layer in layers):
        raise ValueError(f"council {name}: unknown kind; use one of {sorted(CLASSES)}")
    names = [layer.name for layer in layers]
    if len(set(names)) != len(names):
        raise ValueError(f"council {name}: layer names must be unique")
    return Council(
        name,
        str(data.get("credit", f"{name} council data")),
        layers,
        tuple(str(d) for d in data.get("districts", ())),
    )


def council_for_district(district: str, folder: Path = COUNCIL_DIR) -> list[str]:
    """Every council config (file stem) whose `districts` lists this district."""
    return [
        path.stem
        for path in sorted(folder.glob("*.yaml"))
        if district in load_council(path.stem, folder).districts
    ]


def district_at(lat: float, lon: float, http: requests.Session | None = None) -> str | None:
    """The NZ territorial authority (OSM admin_level 6 boundary) at a point."""
    query = (
        f"[out:json][timeout:60];is_in({lat:.6f},{lon:.6f})->.a;"
        'area.a[boundary=administrative][admin_level="6"];out tags;'
    )
    data = _run_overpass(query, http or session(), time.sleep)
    names = [e.get("tags", {}).get("name") for e in data.get("elements", [])]
    return next((n for n in names if n), None)


# ------------------------------------------------------------ polygons to lines


def _long_axis(rect: BaseGeometry) -> BaseGeometry:
    """The line joining the middles of a rectangle's short sides."""
    if not isinstance(rect, Polygon):
        return rect  # a degenerate (collinear) polygon's rectangle is a line or point
    p = np.asarray(rect.exterior.coords)[:4]
    if np.hypot(*(p[1] - p[0])) >= np.hypot(*(p[2] - p[1])):
        a, b = (p[3] + p[0]) / 2, (p[1] + p[2]) / 2
    else:
        a, b = (p[0] + p[1]) / 2, (p[2] + p[3]) / 2
    return LineString([a, b])


def _medial_axis(poly: Polygon, width: float) -> BaseGeometry | None:
    """Approximate centreline: Voronoi edges of the densified outline that lie
    inside the polygon, with short dead-end spurs (from corners) removed."""
    outline = shapely.segmentize(poly.boundary, max(width / 2, 0.2))
    pts = np.unique(shapely.get_coordinates(outline).round(3), axis=0)
    edges = shapely.voronoi_polygons(MultiPoint(pts), only_edges=True)
    inner = [e for e in shapely.get_parts(edges) if poly.contains(e)]
    if not inner:
        return None
    merged = linemerge(inner)
    lines = list(shapely.get_parts(merged))
    if len(lines) > 1:
        ends = np.round([c for ln in lines for c in (ln.coords[0], ln.coords[-1])], 3)
        _, counts = np.unique(ends, axis=0, return_counts=True)
        shared = {tuple(e) for e, n in zip(np.unique(ends, axis=0), counts, strict=True) if n > 1}

        def spur(ln: BaseGeometry) -> bool:
            dead = [tuple(np.round(c, 3)) not in shared for c in (ln.coords[0], ln.coords[-1])]
            return any(dead) and not all(dead) and ln.length < 2 * width

        kept = [ln for ln in lines if not spur(ln)]
        merged = linemerge(kept) if kept else merged
    return merged


def centreline(poly: Polygon, max_width: float = MAX_LINE_WIDTH_M) -> BaseGeometry:
    """A thin polygon's centreline; the outline of one wider than max_width."""
    if poly.is_empty or poly.area <= 0:
        return poly.boundary
    width = 2 * poly.area / poly.length  # mean width of a long thin shape
    if width > max_width:
        return poly.exterior
    rect = poly.minimum_rotated_rectangle
    if poly.area >= RECT_FILL * rect.area:
        return _long_axis(rect)
    return _medial_axis(poly, width) or _long_axis(rect)


def _as_lines(geom: BaseGeometry, max_width: float) -> BaseGeometry:
    if geom.geom_type not in ("Polygon", "MultiPolygon"):
        return geom
    parts = [centreline(p, max_width) for p in shapely.get_parts(geom)]
    return parts[0] if len(parts) == 1 else shapely.union_all(parts)


def _shape(geom: BaseGeometry | None) -> str:
    kind = geom.geom_type if geom is not None else ""
    if "Point" in kind:
        return "point"
    return "line" if ("LineString" in kind or "LinearRing" in kind) else "area"


# ----------------------------------------------------------------- annotate


def _heights(values: pd.Series, layer: CouncilLayer) -> list[float | None]:
    if layer.height_values:
        bands = {k.lower(): v for k, v in layer.height_values}
        out: list[float | None] = [bands.get(_text(v).lower()) for v in values]
    else:
        out = [None if pd.isna(v) else float(v) for v in pd.to_numeric(values, errors="coerce")]
    scaled = [h * layer.height_scale if h is not None else None for h in out]
    return [h if h is not None and h > 0 else None for h in scaled]  # 0 = not measured


def _annotate(frame: gpd.GeoDataFrame, layer: CouncilLayer) -> gpd.GeoDataFrame:
    """Drop excluded rows, convert polygons if asked, and add the common
    columns used by the rules: cls, height_m, mature and shape."""
    rows = frame.drop(columns="geometry").to_dict("records") if len(frame) else []
    if layer.status_field and len(frame):
        keep = [not layer.excluded(r) for r in rows]
        frame = frame[keep].reset_index(drop=True)
        rows = [r for r, k in zip(rows, keep, strict=True) if k]
    if len(frame):  # some servers repeat a feature many times (Waimakariri drains)
        keys = [
            (g.wkb if g is not None else b"", json.dumps(r, sort_keys=True, default=str))
            for g, r in zip(frame.geometry, rows, strict=True)
        ]
        keep = (~pd.Series(keys).duplicated()).tolist()
        frame = frame[keep].reset_index(drop=True)
        rows = [r for r, k in zip(rows, keep, strict=True) if k]
    if layer.as_lines and len(frame):
        frame["geometry"] = [_as_lines(g, layer.max_width_m) for g in frame.geometry]
    frame["cls"] = [layer.class_of(r) for r in rows]
    if layer.height_field and layer.height_field in frame.columns:
        frame["height_m"] = _heights(frame[layer.height_field], layer)
    if layer.maturity_field and layer.maturity_field in frame.columns:
        mature = {v.lower() for v in layer.mature_values}
        frame["mature"] = [
            "yes" if _text(v).lower() in mature else "" for v in frame[layer.maturity_field]
        ]
    frame["shape"] = [_shape(g) for g in frame.geometry]
    return frame


# ------------------------------------------------------------------- fetch


def _query_wfs(
    layer: CouncilLayer,
    bbox: tuple[float, float, float, float],
    http: requests.Session,
    sleep: Sleep,
) -> list[dict[str, Any]]:
    """GeoServer WFS 1.0.0: bbox and output in NZTM, easting first, paged with
    GeoServer's startIndex so a server feature cap can't truncate the layer."""

    def page(offset: int) -> tuple[list[dict[str, Any]], bool]:
        params = {
            "service": "WFS",
            "version": "1.0.0",
            "request": "GetFeature",
            "typeName": str(layer.typename),
            "outputFormat": "application/json",
            "srsName": NZTM,
            "bbox": ",".join(str(v) for v in bbox) + f",{NZTM}",
            "maxFeatures": str(PAGE_SIZE),
            "startIndex": str(offset),
        }
        resp = request_with_retry(
            http,
            "GET",
            layer.url,
            what=f"council {layer.name}",
            sleep=sleep,
            params=params,
            timeout=60,
        )
        try:
            data = resp.json()
        except ValueError:
            raise RuntimeError(f"council layer {layer.name}: WFS reply was not GeoJSON") from None
        features: list[dict[str, Any]] = data.get("features", [])
        total = data.get("numberMatched", data.get("totalFeatures"))
        if isinstance(total, int):
            return features, offset + len(features) < total
        return features, len(features) >= PAGE_SIZE

    return fetch_pages(page, f"council {layer.name}", MAX_PAGES)


def _query(
    layer: CouncilLayer,
    bbox: tuple[float, float, float, float],
    http: requests.Session,
    sleep: Sleep,
) -> list[dict[str, Any]]:
    """All features in the bbox, as GeoJSON features in NZTM, paging as needed."""

    def page(offset: int) -> tuple[list[dict[str, Any]], bool]:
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
        more = data.get("exceededTransferLimit") or data.get("properties", {}).get(
            "exceededTransferLimit"
        )
        return data.get("features", []), bool(more)

    return fetch_pages(page, f"council {layer.name}", MAX_PAGES)


# ------------------------------------------------------- layer-list checks

# Service URL -> its layer list (ArcGIS id -> name, WFS typename -> title), or
# None when the list could not be read. One request per service per run.
Catalogues = dict[str, dict[Any, str] | None]


def _norm(text: str) -> str:
    """Layer names compared ignoring case, underscores and spacing."""
    return " ".join(text.replace("_", " ").lower().split())


def _arcgis_layers(service: str, http: requests.Session, sleep: Sleep) -> dict[Any, str]:
    resp = request_with_retry(
        http, "GET", service, what=f"layer list {service}", sleep=sleep,
        params={"f": "json"}, timeout=60,
    )  # fmt: skip
    data = resp.json()
    if "error" in data:
        raise RuntimeError(f"layer list {service}: {data['error']}")
    entries = [*data.get("layers", []), *data.get("tables", [])]
    return {int(e["id"]): str(e.get("name", "")) for e in entries if "id" in e}


def _wfs_layers(url: str, http: requests.Session, sleep: Sleep) -> dict[Any, str]:
    resp = request_with_retry(
        http, "GET", url, what=f"layer list {url}", sleep=sleep,
        params={"service": "WFS", "version": "1.0.0", "request": "GetCapabilities"},
        timeout=60,
    )  # fmt: skip
    root = ElementTree.fromstring(resp.content)
    out: dict[Any, str] = {}
    for ft in root.iter():
        if not str(ft.tag).endswith("FeatureType"):
            continue
        name = next((c.text for c in ft if str(c.tag).endswith("Name")), None)
        title = next((c.text for c in ft if str(c.tag).endswith("Title")), None)
        if name:
            out[name.strip()] = (title or "").strip()
    return out


def _catalogue(
    key: str,
    read: Any,
    http: requests.Session,
    sleep: Sleep,
    catalogues: Catalogues,
) -> dict[Any, str] | None:
    if key not in catalogues:
        try:
            catalogues[key] = read(key, http, sleep)
        except Exception as err:  # the check is a safeguard; the fetch can still go ahead
            log.warning(
                "council: layer list of %s unavailable (%s); layer ids not checked", key, err
            )
            catalogues[key] = None
    return catalogues[key]


def resolve_layer(
    layer: CouncilLayer,
    http: requests.Session,
    sleep: Sleep = time.sleep,
    catalogues: Catalogues | None = None,
    what: str = "council layer",
    fix: str = "its config",
) -> tuple[CouncilLayer, str | None]:
    """Check a layer against its service's layer list before downloading it.

    Returns the layer to query and, when it had moved, a note saying where to.
    A layer whose title is found under another id (or WFS typename) is fetched
    from there; one that cannot be found raises, rather than quietly fetching
    another layer or an empty one. An unreadable layer list skips the check.
    what and fix name the layer and where to correct it, in notes and errors.
    """
    catalogues = {} if catalogues is None else catalogues
    if layer.typename:
        return _resolve_wfs(layer, http, sleep, catalogues, what, fix)
    service, _, tail = layer.url.rpartition("/")
    if not tail.isdigit():
        return layer, None
    names = _catalogue(service, _arcgis_layers, http, sleep, catalogues)
    if names is None:
        return layer, None
    lid = int(tail)
    have = names.get(lid)
    if layer.title is None:
        if have is None:
            raise RuntimeError(f"{what} {layer.name}: {service} has no layer {lid}")
        return layer, None
    if have is not None and _norm(have) == _norm(layer.title):
        return layer, None
    found = [i for i, n in names.items() if _norm(n) == _norm(layer.title)]
    if len(found) == 1:
        note = (
            f"{what} {layer.name}: {layer.title!r} is now layer {found[0]}, not {lid}; "
            f"fetched from there (update the url in {fix})"
        )
        return replace(layer, url=f"{service}/{found[0]}"), note
    now = f" (layer {lid} is now {have!r})" if have is not None else f" (no layer {lid} either)"
    if not found:
        raise RuntimeError(f"{what} {layer.name}: no layer named {layer.title!r}{now}")
    raise RuntimeError(
        f"{what} {layer.name}: layers {found} are all named {layer.title!r}{now}; "
        "set the right id in the url"
    )


def _resolve_wfs(
    layer: CouncilLayer,
    http: requests.Session,
    sleep: Sleep,
    catalogues: Catalogues,
    what: str,
    fix: str,
) -> tuple[CouncilLayer, str | None]:
    types = _catalogue(layer.url, _wfs_layers, http, sleep, catalogues)
    if types is None:
        return layer, None
    typename = str(layer.typename)
    bare = typename.split(":")[-1]
    if typename in types or any(t.split(":")[-1] == bare for t in types):
        return layer, None
    found = [t for t, title in types.items() if layer.title and _norm(title) == _norm(layer.title)]
    if len(found) == 1:
        note = (
            f"{what} {layer.name}: {layer.title!r} is now typename {found[0]}, "
            f"not {typename}; fetched from there (update the typename in {fix})"
        )
        return replace(layer, typename=found[0]), note
    raise RuntimeError(
        f"{what} {layer.name}: {layer.url} has no feature type {typename}"
        + (f" and none titled {layer.title!r}" if layer.title and not found else "")
        + (f"; {found} are all titled {layer.title!r}" if len(found) > 1 else "")
    )


def _query_key(layer: CouncilLayer) -> str:
    """Short hash of a layer's query-side settings: the raw cache file is named
    after it, so editing url, where, fields or typename refetches the layer
    (class mappings are applied after the fetch and need no refetch)."""
    query = [layer.url, layer.where, list(layer.fields), layer.typename]
    return hashlib.sha256(json.dumps(query).encode()).hexdigest()[:10]


def _fetch_one(
    area: Area,
    folder: Path,
    out: Path,
    council: Council,
    client: requests.Session,
    force: bool,
    sleep: Sleep,
    catalogues: Catalogues,
) -> list[str]:
    """Download every layer of one config (cached as GeoJSON), then write them
    all to out; a failed download raises before anything is written. Each
    layer is checked against its service's layer list first (resolve_layer);
    returns a note per layer that had moved."""
    raws = []
    notes = []
    for layer in council.layers:
        stem = f"{council.name}-{layer.name}"
        raw = folder / f"{stem}.{_query_key(layer)}.geojson"
        if force or not raw.exists():
            where, note = resolve_layer(layer, client, sleep, catalogues)
            if note:
                log.warning("%s", note)
                notes.append(note)
            query = _query_wfs if where.typename else _query
            feats = query(where, area.buffered_bbox, client, sleep)
            # Files for older query settings (or the old unhashed name) go.
            for old in [folder / f"{stem}.geojson", *folder.glob(f"{stem}.*.geojson")]:
                if old != raw:
                    old.unlink(missing_ok=True)
            atomic_write_json(raw, {"type": "FeatureCollection", "features": feats})
        raws.append((layer, raw))
    for layer, raw in raws:
        feats = [
            f for f in json.loads(raw.read_text(encoding="utf-8"))["features"] if f.get("geometry")
        ]
        if feats:
            frame = gpd.GeoDataFrame.from_features(feats, crs=NZTM)
        else:
            frame = gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=NZTM)
        frame = _annotate(frame, layer)
        frame.to_file(out, layer=f"{council.name}_{layer.name}", driver="GPKG")
        log.info("council %s/%s: %d features", council.name, layer.name, len(frame))
    return notes


def _start(ws: Workspace) -> tuple[Path, Path]:
    """The council cache folder and a fresh council.gpkg path (layers of an
    earlier run, maybe with other configs or names, must not linger)."""
    folder = ws.cache("council")
    out = folder / "council.gpkg"
    out.unlink(missing_ok=True)
    return folder, out


def fetch_council(
    area: Area,
    ws: Workspace,
    council: Council | Sequence[Council],
    *,
    http: requests.Session | None = None,
    force: bool = False,
    sleep: Sleep = time.sleep,
) -> Path:
    """Fetch every layer of one or more configs over the buffered bbox into
    council.gpkg (layers <config>_<layer>). Any server error raises."""
    councils = [council] if isinstance(council, Council) else list(council)
    folder, out = _start(ws)
    client = http or session()
    catalogues: Catalogues = {}
    for c in councils:
        _fetch_one(area, folder, out, c, client, force, sleep, catalogues)
    return out


def fetch_councils(
    area: Area,
    ws: Workspace,
    councils: Sequence[Council],
    *,
    http: requests.Session | None = None,
    force: bool = False,
    sleep: Sleep = time.sleep,
) -> tuple[Path | None, list[str], list[str]]:
    """Like fetch_council, but a config whose server fails is skipped with a
    warning (council servers come and go; the map still builds). Returns
    council.gpkg (None if no config was fetched), the fetched credits and one
    "council data (<name>) skipped: <reason>" line per failed config, plus one
    line per layer found under a new id, for report.md."""
    folder, out = _start(ws)
    client = http or session()
    catalogues: Catalogues = {}
    credits = []
    skipped = []
    for c in councils:
        try:
            skipped += _fetch_one(area, folder, out, c, client, force, sleep, catalogues)
            credits.append(c.credit)
        except Exception as err:
            reason = f"council data ({c.name}) skipped: {err}"
            log.warning("%s", reason)
            skipped.append(reason)
    return (out if out.exists() else None), credits, skipped

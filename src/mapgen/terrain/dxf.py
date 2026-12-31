"""Read karttapullautin DXFs into GeoDataFrames and one terrain GeoPackage.

pullauta DXFs carry no CRS: coordinates are the LAZ coordinates, NZTM2000
(EPSG:2193) metres. Geometry is old-style POLYLINE/VERTEX and POINT, with a
fixed set of lowercase layer names. Contour heights are the POLYLINE
elevation (or the vertex z).

Output ``terrain.gpkg`` layers (all EPSG:2193, clipped to the buffered bbox):

- ``contour``: LineString; ``layer`` (pullauta layer), ``kind``, ``elevation``
  (m, NaN for form lines without height), ``depression`` (bool), ``source``.
- ``cliff``: LineString, one straight piece (<= 40 m) per group of pullauta
  cliff ticks; ``layer`` (cliff2/cliff3/cliff4, the biggest in the group),
  ``kind`` (small/large/large_steep), ``length_m``, ``ticks`` (segments in
  the group), ``cluster`` (group id; pieces of one cliff share it).
- ``cliff_tick``: LineString, the raw 2-point pullauta cliff ticks;
  ``layer``, ``kind``.
- ``knoll``: Point; ``layer``, ``kind`` (knoll/depression), ``ugly`` (bool:
  pullauta judged it too weak to render), ``elevation`` (m; NaN as pullauta writes none).
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import shapely
from ezdxf.lldxf import tagger
from shapely import STRtree
from shapely.geometry import LineString, Point, box

from mapgen.area import NZTM, Area
from mapgen.cache import Workspace
from mapgen.terrain.pullauta import PullautaOutputs

GPKG_NAME = "terrain.gpkg"
CLIFF_CLUSTER_M = 2.0  # ticks whose midpoints are this close form one cliff
CLIFF_PIECE_M = 40.0  # longest straight cliff piece
CLIFF_MIN_TICKS = 3  # smaller tick groups are dropped as noise

CONTOUR_KINDS = {
    "contour": "contour",
    "contour_index": "index",
    "contour_intermed": "intermediate",
    "contour_index_intermed": "index_intermediate",
    "depression": "contour",
    "depression_index": "index",
    "depression_intermed": "intermediate",
    "depression_index_intermed": "index_intermediate",
    "formline": "formline",
    "formline_depression": "formline",
    "cont": "contour",
}
CLIFF_KINDS = {"cliff2": "small", "cliff3": "large", "cliff4": "large_steep"}
KNOLL_KINDS = {
    "dotknoll": "knoll",
    "uglydotknoll": "knoll",
    "udepression": "depression",
    "uglyudepression": "depression",
}

CONTOUR_COLUMNS = ["layer", "kind", "elevation", "depression", "source"]
CLIFF_COLUMNS = ["layer", "kind", "length_m", "ticks", "cluster"]
KNOLL_COLUMNS = ["layer", "kind", "ugly", "elevation"]


@dataclass
class DxfEntity:
    kind: str  # POLYLINE, LINE or POINT
    layer: str
    coords: list[tuple[float, float, float]]
    elevation: float  # group 38, or the POLYLINE's own z; NaN if absent


def _float(value: str) -> float:
    try:
        return float(value)
    except ValueError:
        return math.nan


def read_entities(path: Path) -> Iterator[DxfEntity]:
    """Stream POLYLINE (with VERTEX), LINE and POINT entities from ENTITIES.

    Uses ezdxf's tag reader rather than ezdxf.readfile: ezdxf drops group 38
    (elevation) on POLYLINE, which is where pullauta puts contour heights,
    and the tag stream is much faster on the 90k-segment cliff files.
    """
    current: DxfEntity | None = None
    in_entities = False
    section_name_next = False
    with path.open(encoding="utf-8", errors="replace") as fh:
        for tag in tagger.ascii_tags_loader(fh):
            code, value = tag.code, str(tag.value).strip()
            if code == 0:
                if current is not None and current.kind != "POLYLINE":
                    yield current
                    current = None
                if value == "SECTION":
                    section_name_next = True
                elif value == "ENDSEC":
                    in_entities = False
                elif not in_entities:
                    pass
                elif value in ("POLYLINE", "LINE", "POINT"):
                    if current is not None:  # POLYLINE without SEQEND
                        yield current
                    current = DxfEntity(value, "0", [], math.nan)
                elif value == "VERTEX" and current is not None:
                    current.coords.append((math.nan, math.nan, math.nan))
                elif value == "SEQEND" and current is not None:
                    yield current
                    current = None
                continue
            if section_name_next and code == 2:
                in_entities = value == "ENTITIES"
                section_name_next = False
                continue
            if current is None:
                continue
            in_vertex = current.kind == "POLYLINE" and bool(current.coords)
            if code == 8 and not in_vertex:
                current.layer = value.lower()
            elif code == 38:
                current.elevation = _float(value)
            elif code in (10, 20, 30, 11, 21, 31):
                _set_coord(current, code, _float(value), in_vertex)
    if current is not None:
        yield current


def _set_coord(entity: DxfEntity, code: int, value: float, in_vertex: bool) -> None:
    axis = {10: 0, 20: 1, 30: 2, 11: 0, 21: 1, 31: 2}[code]
    if entity.kind == "POLYLINE":
        if not in_vertex:
            if axis == 2 and math.isnan(entity.elevation) and value != 0.0:
                entity.elevation = value  # ezdxf-style 2D polyline elevation
            return
        target = len(entity.coords) - 1
    else:
        target = 1 if code in (11, 21, 31) else 0
        while len(entity.coords) <= target:
            entity.coords.append((math.nan, math.nan, math.nan))
    xyz = list(entity.coords[target])
    xyz[axis] = value
    entity.coords[target] = (xyz[0], xyz[1], xyz[2])


def _elevation(entity: DxfEntity) -> float:
    if not math.isnan(entity.elevation):
        return entity.elevation
    zs = {round(c[2], 3) for c in entity.coords if not math.isnan(c[2])}
    if len(zs) == 1 and next(iter(zs)) != 0.0:
        return float(next(iter(zs)))
    return math.nan


def iter_lines(path: Path) -> Iterator[tuple[str, list[tuple[float, float]], float]]:
    """(layer, xy vertices, elevation) for each POLYLINE and LINE."""
    for e in read_entities(path):
        if e.kind == "POINT":
            continue
        xy = [(x, y) for x, y, _ in e.coords if not (math.isnan(x) or math.isnan(y))]
        if len(xy) >= 2:
            yield e.layer, xy, _elevation(e)


def iter_points(path: Path) -> Iterator[tuple[str, tuple[float, float, float]]]:
    for e in read_entities(path):
        if e.kind == "POINT" and e.coords:
            yield e.layer, e.coords[0]


def _frame(records: list[dict[str, Any]], columns: list[str]) -> gpd.GeoDataFrame:
    geoms = [r.pop("geometry") for r in records]
    return gpd.GeoDataFrame(records, columns=columns, geometry=geoms, crs=NZTM)


def read_contours(paths: Iterable[tuple[str, Path]]) -> gpd.GeoDataFrame:
    """Contours and form lines from (source name, DXF path) pairs."""
    records: list[dict[str, Any]] = []
    for source, path in paths:
        for layer, coords, elev in iter_lines(path):
            records.append(
                {
                    "geometry": LineString(coords),
                    "layer": layer,
                    "kind": CONTOUR_KINDS.get(layer, layer),
                    "elevation": elev,
                    "depression": "depression" in layer,
                    "source": source,
                }
            )
    return _frame(records, CONTOUR_COLUMNS)


def read_cliff_ticks(paths: Iterable[Path]) -> gpd.GeoDataFrame:
    """Every pullauta cliff segment as drawn (2-point ticks across the slope)."""
    records: list[dict[str, Any]] = []
    for path in paths:
        for layer, coords, _elev in iter_lines(path):
            line = LineString(coords)
            if line.length > 0:
                records.append(
                    {"geometry": line, "layer": layer, "kind": CLIFF_KINDS.get(layer, layer)}
                )
    return _frame(records, ["layer", "kind"])


def cluster_labels(points: np.ndarray, distance: float) -> np.ndarray:
    """Connected components of points closer than distance (single linkage).

    Points in one small cell are always within ``distance`` of each other, so
    only the cells are compared. Comparing the points needs memory for every
    close pair: over 15 GB for a map with dense cliffs.
    """
    n = len(points)
    if n < 2:
        return np.arange(n)
    side = 0.999 * distance / math.sqrt(2)  # the diagonal is just under distance
    keys = np.floor((points - points.min(axis=0)) / side).astype(np.int64)
    _, first, cell = np.unique(
        keys[:, 0] * (keys[:, 1].max() + 1) + keys[:, 1], return_index=True, return_inverse=True
    )
    rank = np.empty(len(first), dtype=np.int64)  # cells numbered by their first point
    rank[np.argsort(first)] = np.arange(len(first))
    cell = rank[cell]
    order = np.argsort(cell, kind="stable")
    groups = shapely.multipoints(shapely.points(points[order]), indices=cell[order])
    left, right = STRtree(groups).query(groups, predicate="dwithin", distance=distance)
    labels = np.arange(len(groups))
    while True:
        low = np.minimum(labels[left], labels[right])
        new = labels.copy()
        np.minimum.at(new, left, low)
        np.minimum.at(new, right, low)
        new = new[new]  # pointer jumping
        if np.array_equal(new, labels):
            break
        labels = new
    _, dense = np.unique(labels, return_inverse=True)
    return np.asarray(dense[cell])


def _axis_lines(mid: np.ndarray, ends: np.ndarray, max_len: float) -> list[LineString]:
    """Straight lines along a cluster's main axis, cut into pieces <= max_len."""
    centre = mid.mean(axis=0)
    if len(mid) > 1:
        _, _, vt = np.linalg.svd(mid - centre, full_matrices=False)
        axis = vt[0]
    else:
        tick = ends[0, 1] - ends[0, 0]
        axis = np.array([-tick[1], tick[0]]) / (np.hypot(*tick) or 1.0)
    proj = (mid - centre) @ axis
    lo, hi = float(proj.min()), float(proj.max())
    pieces = max(1, math.ceil((hi - lo) / max_len))
    edges = np.linspace(lo, hi, pieces + 1)
    out: list[LineString] = []
    for a, b in itertools.pairwise(edges):
        sel = (proj >= a) & (proj <= b)
        if not sel.any():
            continue
        sub = mid[sel]
        c = sub.mean(axis=0)
        if len(sub) > 1:
            _, _, vt = np.linalg.svd(sub - c, full_matrices=False)
            ax = vt[0]
        else:
            ax = axis
        t = (sub - c) @ ax
        start, stop = c + ax * t.min(), c + ax * t.max()
        if np.hypot(*(stop - start)) > 0:
            out.append(LineString([tuple(start), tuple(stop)]))
    return out


def cluster_cliffs(
    ticks: gpd.GeoDataFrame,
    distance: float = CLIFF_CLUSTER_M,
    max_len: float = CLIFF_PIECE_M,
    min_ticks: int = CLIFF_MIN_TICKS,
) -> gpd.GeoDataFrame:
    """Turn clouds of cliff ticks into cliff lines.

    pullauta draws a cliff as many short ticks across the slope, which do not
    share endpoints, so joining by endpoints (linemerge) cannot rebuild the
    line. Instead tick midpoints within ``distance`` are grouped, small groups
    (fewer than ``min_ticks``) dropped, and each group drawn as straight
    pieces along its main axis, cut every ``max_len`` metres (the approach of
    pullauta's own vectortiles export). Small (cliff2) and large
    (cliff3/cliff4) cliffs are grouped separately; a large group takes the
    biggest class in it.
    """
    records: list[dict[str, Any]] = []
    if ticks.empty:
        return _frame(records, CLIFF_COLUMNS)
    rank = {"cliff2": 0, "cliff3": 1, "cliff4": 2}
    groups = ticks["layer"].map(lambda v: "small" if v == "cliff2" else "large")
    for _group, part in ticks.groupby(groups):
        coords = shapely.get_coordinates(part.geometry.values)
        ends = coords.reshape(-1, 2, 2) if len(coords) == 2 * len(part) else None
        if ends is None:  # not all 2-point ticks: use first/last vertex
            ends = np.array([[ln.coords[0], ln.coords[-1]] for ln in part.geometry])
        mid = ends.mean(axis=1)
        labels = cluster_labels(mid, distance)
        layers = part["layer"].to_numpy()
        members = np.split(np.argsort(labels, kind="stable"), np.cumsum(np.bincount(labels))[:-1])
        for lab, sel in enumerate(members):
            count = len(sel)
            if count < min_ticks:
                continue
            layer = max(layers[sel], key=lambda v: rank.get(str(v), -1))
            for line in _axis_lines(mid[sel], ends[sel], max_len):
                records.append(
                    {
                        "geometry": line,
                        "layer": str(layer),
                        "kind": CLIFF_KINDS.get(str(layer), str(layer)),
                        "length_m": round(line.length, 2),
                        "ticks": count,
                        "cluster": int(lab),
                    }
                )
    return _frame(records, CLIFF_COLUMNS)


def read_knolls(path: Path | None) -> gpd.GeoDataFrame:
    records: list[dict[str, Any]] = []
    if path is not None:
        for layer, (x, y, z) in iter_points(path):
            records.append(
                {
                    "geometry": Point(x, y),
                    "layer": layer,
                    "kind": KNOLL_KINDS.get(layer, layer),
                    "ugly": layer.startswith("ugly"),
                    "elevation": z,
                }
            )
    return _frame(records, KNOLL_COLUMNS)


def clip(gdf: gpd.GeoDataFrame, bbox: tuple[float, float, float, float]) -> gpd.GeoDataFrame:
    """Clip to bbox, exploding any multi-part results back to single parts."""
    if gdf.empty:
        return gdf
    clipped = gdf.clip(box(*bbox))
    clipped = clipped[~clipped.geometry.is_empty]
    out = clipped.explode(index_parts=False, ignore_index=True)
    keep = [g.geom_type in ("LineString", "Point") for g in out.geometry]
    return gpd.GeoDataFrame(out[keep].reset_index(drop=True), geometry="geometry", crs=gdf.crs)


def _write(gdf: gpd.GeoDataFrame, path: Path, layer: str, geom_type: str) -> None:
    gdf.to_file(path, layer=layer, driver="GPKG", geometry_type=geom_type)


def read_terrain(outputs: PullautaOutputs, area: Area, ws: Workspace) -> Path:
    """Convert pullauta DXFs to terrain.gpkg (layers contour, cliff, knoll)."""
    if "contours" not in outputs.dxf:
        raise FileNotFoundError(f"no contour DXF in pullauta outputs at {outputs.workdir}")
    bbox = area.buffered_bbox
    contour_sources = [(k, outputs.dxf[k]) for k in ("contours", "formlines") if k in outputs.dxf]
    contours = clip(read_contours(contour_sources), bbox)
    cliff_paths = [outputs.dxf[k] for k in ("cliffs_small", "cliffs_large") if k in outputs.dxf]
    ticks = clip(read_cliff_ticks(cliff_paths), bbox)
    cliffs = clip(cluster_cliffs(ticks), bbox)
    cliffs["length_m"] = cliffs.geometry.length.round(2)  # after clipping
    knolls = clip(read_knolls(outputs.dxf.get("dotknolls")), bbox)

    path = ws.cache("terrain") / GPKG_NAME
    path.unlink(missing_ok=True)
    _write(contours, path, "contour", "LineString")
    _write(cliffs, path, "cliff", "LineString")
    _write(knolls, path, "knoll", "Point")
    _write(ticks, path, "cliff_tick", "LineString")
    return path

# LINZ (and other NZ official) vector layers for sprint mapping

Checked 2026-12-09 against the live LDS catalogue API and WFS, using the repo
key. Test areas use the area-file bbox plus `buffer_m` (100 m), in NZTM:

- otago-campus: `1406386,4917106,1407909,4918460` (1.52 x 1.35 km)
- cromwell-test: `1299802,5004883,1300651,5006049` (0.85 x 1.17 km)

## Short answer

LDS SHP, DXF, GPKG exports and the WFS serve the same layers, so anything
below can be fetched with `fetch_lds_layer(area, ws, layer_id, name)`
(typeName `layer-<id>`, full name `data.linz.govt.nz:layer-<id>`). The SHP/DXF
route only adds an async export step (`POST /services/api/v1.x/exports/`); for
areas this size the WFS is simpler.

LINZ has **no large-scale (1:1k-1:10k) topographic vector data** for
mainland NZ. The 1:1k/2k/5k/10k "Tile Index" layers (104692, 106966, 104691,
104690) are sheet grids, not features. Apart from building outlines, the
large-scale vector data LINZ publishes is **cadastral and property data**
(parcels, titles, property boundaries, addresses), plus NZ Facilities (school
and hospital grounds) and DOC Protected Areas. All vegetation and urban
detail layers are Topo50 (1:50k), positional accuracy **±22 m for 90 % of
well-defined features** (LINZ, [About topographic data](https://www.linz.govt.nz/node/6029)).
In both test areas almost every Topo50 vegetation and structure layer
returns **0 features**. Fences, cliffs, embankments, swamp, sports fields,
scrub, exotic forest, orchards and vineyards are all empty.

The user's belief holds for buildings and property boundaries, but not for
vegetation boundaries or urban features at sprint scale: those don't exist in
LINZ data at better than 1:50k.

## 1. Catalogue search

Method: `GET https://data.linz.govt.nz/services/api/v1.x/layers/?q=<term>`
(keyless), about 40 terms (vegetation, forest, scrub, shelter belt, orchard,
vineyard, fence, wall, embankment, cliff, swamp, sports field, cemetery, golf,
sand, shingle, landcover, urban, park, tree, hedge, kerb, footpath, 1:10k,
large scale, topographic, building, parcels, property, road, address,
facilities, coastline...). Then `GET /layers/<id>/` for fields, geometry,
feature count and licence. All LDS layers below are **CC BY 4.0**, EPSG:2193.

### Larger-scale (non-Topo50) LDS layers

| id | Title | Geom | Accuracy / capture | Key fields | Status |
|---|---|---|---|---|---|
| 101290 | NZ Building Outlines | polygon | roof outlines from latest aerial imagery, ≥10 m² | building_id, name, use, capture_source_name, capture_source_from/to | current (pub. 2026-11-17), **already used** |
| 101292 | NZ Building Outlines (All Sources) | polygon | as above, all imagery years | + building_outline_lifecycle (Current/Removed) | current. Don't use: Cromwell has 710 `Removed` outlines |
| 122657 | NZ Property Boundaries | multipolygon | built from rating units, titles and parcels | source, title_type, legal_description, title_no, valuation_reference, parcel_id | current (2026-12-03) |
| 50772 | NZ Primary Parcels | multipolygon | nominal 0.1-1 m urban, 1-100 m rural | appellation, parcel_intent (Road, Hydro, Fee Simple Title, DCDB...), titles | current |
| 50823 / 51571 / 50782 | NZ Primary Land Parcels / NZ Parcels (all) / Non-Primary Parcels | multipolygon | as above | as above | current; 50772 or 122657 cover the need |
| 50804 | NZ Property Titles | multipolygon | title extents | title_no, type, estate_description | current |
| 113968 | NZ Properties: Unit of Property | multipolygon | rating units | unit_of_property_id, property_name | current (feeds 122657) |
| 123113 | NZ Addresses | point | address points | full_address, address_lifecycle, road_name | current (replaces old NZ Street Address) |
| 123109 | NZ Addresses: Road Sections | linestring | addressing road centrelines | full_road_name, is_land | current (old 53382 "NZ Roads" returns 404) |
| 105588 | NZ Facilities | multipolygon | school and hospital grounds (MoE, MoH, NationalMap) | name, use, use_type | current (2026-02-26) |
| 53564 | Protected Areas (DOC) | multipolygon | from primary parcels, "indicative only" | name, type, reserve_purpose | current |
| 124388 / 124391 | NZ Coastline - Mean High Water Springs (line / polygon) | line / polygon | lidar-derived MHWS | coast_category, source | current (first published May 2026) |
| 50655 | Building, single polygon (Hydro, 1:4k-1:22k) | polygon | nautical chart | n/a | 2023; chart data, no use |
| 50757 | Vegetation polygon (Hydro, 1:4k-1:22k) | polygon | nautical chart | n/a | 0 features in both areas |

### Topo50 (1:50k) layers (all current, re-published 2026-09-30, CC BY 4.0)

Naming: current layers are "NZ <Thing> (Topo, 1:50k)". The 1:250k series
(501xx) is current; the 1:500k series is marked "(Deprecated)". Island
variants (Chatham 500xx, Kermadec, Snares, Niue, Cook Is., Tokelau) are
separate layers and irrelevant here. Fields are only `t50_fid` plus
`name`/`name_ascii`/`macronated` on some layers (building polygons add
`bldg_use`, `status`; roads add `lane_count`, `surface`, `hway_num`).

## 2. WFS feature counts for both test areas

Real `GetFeature` (GeoJSON, paged) over the buffered bboxes.

### Large-scale layers

| id | Layer | campus | Cromwell | Notes |
|---|---|---:|---:|---|
| 101290 | NZ Building Outlines | 1908 | 836 | campus from Dunedin 0.1 m urban imagery 2018-19; Cromwell from Otago 0.3 m **rural** imagery 2019-21 (older, coarser) |
| 101292 | Building Outlines (All Sources) | 1909 | 1546 | 1 / 710 `Removed`; Current only = same as 101290 |
| 122657 | NZ Property Boundaries | 2368 | 807 | campus: 1258 Freehold, 575 Unit, 50 Leasehold, 43 Cross Lease; 298 road parcels, 8 hydro |
| 50772 | NZ Primary Parcels | 2793 | 797 | parcel_intent campus: DCDB 2040, Fee Simple 429, Road 298, Hydro 8 |
| 50823 | NZ Primary Land Parcels | 2487 | 699 | |
| 51571 | NZ Parcels (all) | 3994 | 1136 | |
| 50782 | NZ Non-Primary Parcels | 473 | 215 | easements etc. |
| 50804 | NZ Property Titles | 2300 | 715 | |
| 113968 | Unit of Property | 2004 | 707 | |
| 123113 | NZ Addresses | 2839 | 778 | |
| 123109 | Addresses: Road Sections | 254 | 107 | OSM streets are better |
| 105588 | NZ Facilities | 2 | 2 | campus: Dunedin Hospital, OneSchool Global. Cromwell: Cromwell College, OneSchool Global. **The University is not included** (schools and hospitals only) |
| 53564 | Protected Areas | 9 | 8 | campus: Town Belt (Part), Northern Cemetery, Botanic Gardens, Otago Museum Grounds, University of Otago Recreation Reserve, North Ground, Boat Harbour... Cromwell: Anderson Park Recreation Reserve, greenway and accessway reserves |
| 124388 | Coastline MHWS (line) | 2 | 0 | Otago Harbour edge |
| 124391 | Coastline MHWS (polygon) | 2 | 1 | land polygon |

### Topo50 layers

| id | Layer | campus | Cromwell |
|---|---|---:|---:|
| 50306 | Native Polygons | 4 | 1 |
| 50267 | Exotic Polygons | 0 | 0 |
| 50339 / 50337 | Scrub / Scattered Scrub | 0 / 0 | 0 / 0 |
| 50341 | Shelter Belt Centrelines | 2 | 0 |
| 50365 | Tree Points | 21 | 17 |
| 50307 / 50367 | Orchard / Vineyard | 0 / 0 | 0 / 0 |
| 50268 | Fence Centrelines | 0 | 0 |
| 50257 / 50259 / 50350 | Cliff / Cutting / Slip Edges | 0 | 0 |
| 50266 | Embankment Centrelines | 0 | 0 |
| 50330 | Rock Outcrop Points | 0 | 0 |
| 50359 / 50358 | Swamp Polygons / Points | 0 | 0 |
| 50355 | Sportsfield Polygons | 0 | 0 |
| 50255 / 50254 | Cemetery Polygons / Points | 1 / 0 | 0 / 0 |
| 50281 | Golf Course | 0 | 0 |
| 50344 | Showground | 0 | 0 |
| 50335 / 50342 / 50338 / 50332 / 50305 | Sand / Shingle / Scree / Rock / Mud | 1 / 0 / 0 / 0 / 1 (harbour, outside map) | 0 |
| 50325 | Residential Area Polygons | 3 | 6 |
| 50246 / 50245 | Building Polygons / Points | 135 / 75 | 32 / 20 |
| 50244 | Bridge Centrelines | 8 | 0 |
| 50319 | Railway Centrelines | 2 | 0 |
| 50327 / 50328 | River Centrelines / Polygons | 4 / 0 | 0 / 0 |
| 50293 | Lake Polygons | 0 | 1 (Lake Dunstan) |
| 50311 | Powerline Centrelines | 1 | 2 |
| 50369 | Water Race | 0 | 1 |
| 50329 / 50364 | Road / Track Centrelines | 96 / 3 | 52 / 3 |
| 50262, 50310, 50324, 50313, 50309, 50278, 50283, 50314, 50294, 50315, 50260, 50374, 50362, 50363 | drains, ponds, reservoirs, pylons, pipelines, gates, pits, quarries, landfill, racetrack, dams, weirs, telephone, towers | 0 | 0 |

### Is the geometry good enough for 1:4000?

- **Topo50 native forest (campus, Town Belt/Botanic Gardens):** median
  vertex spacing 16.8 m (p90 56 m). Its boundary sits a median 2.4 m (p90
  13.6 m) from OSM `natural=wood` boundaries, but at least part of NZ OSM
  woodland is a LINZ Topo50 import (Cromwell OSM woods carry
  `LINZ:layer=exotic_poly`, `LINZ:source_version=2012-06-06`). Agreement
  with OSM therefore says nothing about real accuracy. At 1:4000, 22 m is
  5.5 mm on paper. Treat it as a hint only.
- **Topo50 cemetery** vs OSM cemetery: IoU 0.89, Hausdorff 31 m, i.e. about
  8 mm out at 1:4000. OSM already has it.
- **Topo50 tree points:** 21 / 17 points against 1245 / 26 OSM `natural=tree`;
  median distance to the nearest OSM tree is 37 m / 112 m. These are
  cartographic symbols, not real trees. No use.
- **Topo50 building polygons:** 135 generalised blocks (campus) against 1908
  real outlines. No use.
- **Parcels / property boundaries:** survey-based, nominally 0.1-1 m in urban
  areas, so geometry is good enough at 1:4000. But parcel lines are legal
  boundaries, not features on the ground. Many follow fences, walls or hedges,
  and many don't. They tell you about access, not what to draw.
- **Building outlines:** fine (already used). For Cromwell the latest
  outlines come from 2019-21 0.3 m rural imagery, so new houses since then
  are missing. Cross-check against lidar or the aerial template.

## 3. Other NZ official sources (no new account)

- **LCDB v6.0** (Manaaki Whenua, LRIS layer 123148, CC BY 4.0, 542,789
  polygons, published 2026-02). Designed to match Topo50 1:50k; minimum
  mapping unit about 1 ha. WFS needs a separate LRIS key. ORC re-hosts an
  older LCDB (2018 classes, i.e. v5) keyless at
  `https://services6.arcgis.com/ALxeDxaeNjQo1Mf0/arcgis/rest/services/Land_Cover_Database_LCDB/FeatureServer/4`:
  7 polygons on campus (built-up, urban parkland, broadleaved hardwoods,
  deciduous hardwoods) and 11 at Cromwell. **Too coarse; skip.**
- **Dunedin City Council** ArcGIS REST (keyless, NZTM, max 1000 records per
  query): `https://apps.dunedin.govt.nz/arcgis/rest/services/Public/`. The
  service metadata gives no licence; a DCC map credits its GIS layers as
  CC BY 4.0 NZ (unconfirmed per layer). Campus counts:
  - `Recreation/FeatureServer`: 0 Street Trees **628** points (species,
    height, maturity); 19 Parks Asset (areas) **182** (Amenity Planting 100,
    Pedestrian Accessway 28, Amenity Turf 15, Vehicle Accessway 11, Hard
    Surface 6, Steps 2, Ornamental bedding 1...); 18 Parks Asset (linear) 56
    (Fences & Walls 9, Barriers & Bollards 14, Gates 8, Hedge/Shelterbelt 2,
    Boardwalk 1); 12 Parks Management Area 45; sportsfields: cricket 6,
    rugby 10, soccer 29, other 3; 11 Conservation land 29; 21 School
    Grounds 0.
  - `RAMM/MapServer`: 11 Footpath 427 lines, 8 Berms 63, 10 Surface Water
    Channels 449, 0 Street Lights 824, 7 Minor Structures 218.
  - `DP_TreeHeritage/MapServer`: 0 Significant Trees 95.
  - `Grass_Mowing/FeatureServer`: 0 road-reserve grass verges 100 polygons.
  - `Topographic/MapServer`: 12 Vegetation 6 polygons (small scale).
  - `Land_Information`, `Cadastral`: parcels and property (same as LINZ).

  Parks Asset areas ("Amenity Planting" = garden beds), street trees and
  grass verges are the only official sources found with **garden beds,
  individual trees and verges at sprint scale**. They cover DCC-managed land
  only (parks and road reserve, not University grounds).
- **Central Otago DC:** no public ArcGIS REST or open-data portal found
  (the GIS viewer has its own terms). Nothing for Cromwell.
- **Otago Regional Council** ArcGIS Hub
  (`services6.arcgis.com/ALxeDxaeNjQo1Mf0`, 177 services): hazards, water
  and LCDB only. Nothing at urban scale.

## 4. Recommendation

Priority rules (on top of PLAN.md §4: LINZ wins for buildings, OSM for paths
and barriers):

1. OSM stays the main source for land use, vegetation, paved areas and
   barriers. Lidar canopy height decides tree cover.
2. LINZ cadastral and property layers **never draw map symbols**. They only
   make field-check flags (and an optional template layer), in line with
   "private land is not guessed" in `rules/issprom2019.yaml` and the IOF
   sprint best-practice list of things to flag.
3. Topo50 vegetation fills in only where OSM has no vegetation polygon *and*
   lidar canopy agrees; otherwise it is a flag. Skip it entirely when lidar
   exists, which is the usual case.

| Add? | LDS id / typeName | Name (gpkg layer) | Symbol / role | Filter | campus | Cromwell |
|---|---|---|---|---|---:|---:|
| already | 101290 `layer-101290` | buildings | 521 Building | none (min 2 m² in rules) | 1908 | 836 |
| **yes** | 122657 `layer-122657` | property | **flag only**: "private property? candidate 520 / OOB" + template outline for checking fences | `source` not in (`NZ Primary Parcels - Road`, `NZ Primary Parcels - Hydro`); `title_type` in (Freehold, Unit, Cross Lease, Leasehold); drop parcels overlapping 53564 or OSM public land (`amenity=university/school`, `leisure=park`) | 2368 | 807 |
| **yes** | 53564 `layer-53564` | reserves | **flag only / suppress**: public reserve, so clear the private flag; reserve name as a hint | none | 9 | 8 |
| **yes** | 105588 `layer-105588` | facilities | **flag only**: "school/hospital grounds: out of bounds (520) on race day?" | `use` in (School, Hospital) | 2 | 2 |
| optional | 123113 `layer-123113` | addresses | flag support: a property with an address point is occupied, so more likely private | `address_lifecycle = Current` | 2839 | 778 |
| optional | 50772 `layer-50772` | parcels | template only: road reserve (`parcel_intent = Road`) shows the full street width for 501 paved area / verge checks | `parcel_intent` in (Road) | 298 road / 2793 | 97 road / 797 |
| optional | 50306 `layer-50306` | topo_native | 405 Forest **hint only** where no OSM wood and no lidar canopy check | none | 4 | 1 |
| no | 50267, 50339, 50337, 50307, 50367, 50268, 50257, 50266, 50359, 50355, 50281 | Topo50 veg/structures | n/a: 0 features in both areas, ±22 m | | 0 | 0 |
| no | 50365 tree points, 50341 shelter belts, 50255 cemetery, 50325 residential area, 50246/50245 buildings | Topo50 | too generalised; OSM/LINZ outlines better | | 21/2/1/3/135 | 17/0/0/6/32 |
| no | 50329, 50364, 123109 | roads / tracks | OSM better | | 96/3/254 | 52/3/107 |
| no | 101292 | outlines all sources | includes Removed outlines | | 1909 | 1546 |
| no | 124388 / 124391 | MHWS coastline | OSM coastline enough; harbour is outside the campus map | | 2 | 0-1 |

Non-LINZ, Dunedin areas only (a later "council" source, after confirming the
licence with DCC):

| Source | Role | campus |
|---|---|---:|
| DCC Recreation/19 Parks Asset (areas), `Asset_Type = 'Amenity Planting'` or `'Ornamental - Bedding'` | 520 (garden beds, same as the OSM `landuse=flowerbed` rule) | ~101 |
| DCC Recreation/19, `Amenity Turf` / `Ornamental Turf` / `Informal/Wayside Turf` | 401 Open land | 22 |
| DCC Recreation/19, `Hard Surface` / `Pedestrian Accessway` | 501 paved area candidates | 34 |
| DCC Recreation/0 Street Trees | 418/417 candidates (keep only large, `HEIGHT ≥ 15`, per best practice) | 628 |
| DCC Recreation/18 Parks Asset (linear) Fences & Walls, Hedge | 516/518, 410.1 with passability flags | 11 |
| DCC Grass_Mowing/0 verges | 401 strips in the road reserve | 100 |
| DCC RAMM/11 Footpath | cross-check for OSM sidewalks | 427 |

Suggested `config/lds_layers.yaml` entries:

```yaml
layers:
  - {id: 122657, name: property}
  - {id: 53564, name: reserves}
  - {id: 105588, name: facilities}
  # optional
  # - {id: 123113, name: addresses}
  # - {id: 50772, name: parcels}
  # - {id: 50306, name: topo_native}
```

## Sources

- LDS catalogue API: https://data.linz.govt.nz/services/api/v1.x/layers/ (and `/layers/<id>/`)
- LDS WFS: https://data.linz.govt.nz/services;key=KEY/wfs (key in path; not reproduced)
- Topo50 accuracy (±22 m planimetric, ±10 m vertical, 90 %): https://www.linz.govt.nz/node/6029
- Parcel accuracy: layer 50772 description (0.1-1 m urban, 1-100 m rural); https://www.linz.govt.nz/node/6336
- LCDB v6: https://lris.scinfo.org.nz/layer/123148/
- DCC REST: https://apps.dunedin.govt.nz/arcgis/rest/services/Public/Recreation/FeatureServer
- DCC licence hint (map credit, CC BY 4.0 NZ): https://www.dunedin.govt.nz/__data/assets/pdf_file/0004/805108/DCC-Map.pdf
- ORC services: https://services6.arcgis.com/ALxeDxaeNjQo1Mf0/arcgis/rest/services
- CODC GIS: https://codc.govt.nz/services/gis-maps/about-gis

## 5. Full Topo50 catalogue and shapefile download (checked 2026-12-09)

The LINZ catalogue (`/services/api/v1.x/layers/?q=Topo, 1:50k`) lists 142
mainland "NZ <Thing> (Topo, 1:50k)" vector layers (ids 50237-50379, plus
50768 contours, 103476 trig points, 51153 coastline and island polygons,
104687 tile index). These are the layers the NZTopo50 printed maps are drawn from.

Shapefiles:
- By hand: data.linz.govt.nz/layer/<id> -> Export -> "Shapefile", NZGD2000/NZTM,
  crop to a drawn extent or map sheet -> zip by email/download.
- API: `POST /services/api/v1.x/exports/` with
  `{"crs": "EPSG:2193", "items": [{"item": ".../layers/<id>/"}],
  "formats": {"vector": "application/x-zipped-shp"}, "extent": <GeoJSON WGS84 polygon>}`.
  `/exports/validate/` accepts this with the mapgen LDS key; layer sets
  (`/sets/`) need the `sets:read` key scope, which the key lacks.
- WFS (what mapgen uses) gives the same features; geopandas can write SHP.

Features per area from `mapgen topo50` (clipped to the buffered bbox; `resultType=hits` counts were rough, e.g. 42/95 contours, and are replaced here). The other ~120 layers are empty in both:

| id | layer | campus | Cromwell |
|---|---|---:|---:|
| 50768 | Contours (20 m) | 10 | 1 |
| 50329 | Road centrelines | 96 | 52 |
| 50246 | Building polygons | 135 | 32 |
| 50245 | Building points | 75 | 20 |
| 50365 | Tree points | 21 | 17 |
| 50325 | Residential area polygons | 3 | 6 |
| 50306 | Native (forest) polygons | 4 | 1 |
| 50244 | Bridge centrelines | 8 | 0 |
| 50361 | Tank polygons | 6 | 0 |
| 50327 | River centrelines | 4 | 0 |
| 50364 | Track centrelines | 3 | 3 |
| 50311 | Powerline centrelines | 1 | 2 |
| 50319 | Railway centrelines | 2 | 0 |
| 50341 | Shelter belt centrelines | 2 | 0 |
| 50251, 50255, 50305, 50335 | Canal, cemetery, mud, sand polygons | 1 each | 0 |
| 50293, 50369 | Lake polygon, water race | 0 | 1 each |

## 6. District council open data (checked 2026-12-14)

`mapgen pick` looks up the district at the area centre (OSM boundary,
admin_level 6) and selects every `config/council/*.yaml` whose `districts`
lists it (Dunedin: `dcc,uoo`). An area takes `council: dcc` or a list
(`council: [dcc, uoo]`); all configs go into one council.gpkg, with layers
named `<config>_<layer>`. Each config maps its own field values to common
classes; `rules/issprom2019.yaml` has one set of council rules on them:

| Class | Symbol |
|---|---|
| tree / notable_tree | 417 if height_m >= 15 or mature (flagged), else dropped |
| tree_group | 405 (flag: or 402) |
| garden / turf, sport / paved, playground, softfall | 520 / 401 / 501.5 |
| water / watercourse / drain | 301 area / 305 line / 306 line (302 for channel areas) |
| fence | 518 (flag: 516?) |
| wall | 515 if height_m >= 1.5 or unknown (flagged), 513.1 if lower |
| retaining_wall | 515 if height_m >= 1.5, else 513.2 (flagged when height unknown) |
| seawall | 515 (flag: or 201) |
| hedge | 410.1 |
| steps | 532.6 (lines; polygon layers use `as_lines`) |
| bollard | 531 point (flagged: street furniture), 516 for a row |
| gate | 519 crossing point, 516 for a gate line |
| bridge / boardwalk | 512.1 line / 501.6 line, 501.5 deck area |

Layer options: `height_field` (any class, `height_values` for text bands,
`height_scale` for millimetres; 0 means unknown), `status_field` +
`exclude_values` (drop removed or out-of-service rows), `as_lines` (thin
polygons to centrelines; outline if wider than `max_width_m`, default 6 m).

Licences: the user decided (2026-12-14) that every council with accessible
data may be used, whatever the licence wording. Each config's header comment
records the licence or terms, and the credit says what it is.

| District | Config | Source | Licence | What there is |
|---|---|---|---|---|
| Dunedin City | dcc | apps.dunedin.govt.nz ArcGIS (Public/Recreation) | CC BY 4.0 (on DCC maps) | street trees (height), park areas incl. softfall and bush, steps, park lines (fences, bollards, gates, boardwalks, retaining walls, bridges, seawalls, drains), bollard points; no heights |
| Dunedin City | uoo | University of Otago ArcGIS Online, Scheduled & Commemorative | not stated | campus trees (height on ~337), DCC-scheduled trees as notable |
| Queenstown-Lakes District | qldc | ArcGIS Online item ee6454c046504704a2cd64706850416b "QLDC Parks Assets" | CC BY 4.0 | trees (size class), gardens, community planting, grass, carparks, water, playgrounds, sports areas, fences/walls, hedges |
| Central Otago District | codc | data.codc.govt.nz GeoServer WFS | CC BY 4.0 (portal) | District Plan notable trees only (28). No park assets or street trees are published, on ArcGIS or GeoServer |
| Christchurch City | ccc | gis.ccc.govt.nz OpenData ArcGIS Server | CC BY 4.0 (CCCSpatial items) | trees (height, maturity), stands of trees, gardens, turf, hedges, typed fences and walls, retaining walls (height), seawalls, stairs, bollards, footbridges, boardwalks, gates, safety barriers, tracks, carparks, sport, playground surfaces, watercourses, ponds, lakes; ServiceStatus filtered |
| New Plymouth District | npdc | NPDC GeoHub ArcGIS Online (Parks, Transport, Stormwater) | CC BY 4.0 | trees (no height), tree groups, bush, turf, gardens, hard surfaces, playspaces, walls (Height, mostly 0), fences, barrier rails, bollard and gate points, road retaining walls (polygons, HeightMax), footbridges, stormwater channels |
| Wellington City | wcc | gis.wcc.govt.nz ArcGIS (Parks, Asset/WCC_Assets_T1, Asset/Assets) | not stated (CC BY 4.0 only on Parks and Playgrounds items) | trees and significant trees (height), grass, horticulture, hard surface, walls as polygons (retaining, rockfall, shore, other; `as_lines`), fences, safety matting, sport, water, boardwalks, gates, bollards; no steps |
| Tauranga City | tcc | gis.tauranga.govt.nz Parks_Asset_map_view MapServer | not stated ("viewer for contractors") | trees (height bands), gardens, grass, sport, surfaces, safety surface, fences/walls/bollards (height), retaining walls (height), steps, hedges, water features, open drains and streams |
| Lower Hutt City | hutt | Hutt City ArcGIS Online (coded domains) | not stated | trees (height), gardens, hedges, mowing areas, hard surfaces; no walls, fences or steps |
| Waitaki District | waitaki | Waitaki ArcGIS Online, All_Park_Assets | CC BY-NC 4.0 | trees (HEIGHT_M), war memorial trees, gardens, groves, surfaces incl. softfall, fences, bollards, gates, retaining walls and gabions (height), steps, footbridges, boardwalks, hedges, open drains |
| Mackenzie District | mackenzie | Mackenzie ArcGIS Online, public tender views + Stage 4 notable trees | not stated | SH8 and cemetery trees (maturity, no height), notable trees, gardens, mowing areas, playgrounds, fences and chain bollards, tree areas, park footpaths, carparks, open drains; no walls, steps or hedges |
| Selwyn District | selwyn | Selwyn ArcGIS Online, AGOL_INF_Openspace + Water_Race_Network | not stated | trees (no height), horticulture areas, hedges, hard and speciality surfaces, fences, walls, bollards and gates, steps, bridges, water races (MAIN 305, LOCAL/LATERAL 306) |
| Waimakariri District | waimakariri | Waimakariri ArcGIS Online, Drainage_Areas_and_Water_Races | CC BY 4.0 (OpenMaps terms) | water races and drain channels only (drain layer repeats each feature many times; duplicates are dropped). The parks asset MapServer is "approved use only" and is not used |
| Auckland | auckland | Auckland Council ArcGIS Online | CC BY 4.0, no substantial republication | sport extents, carparks, notable trees, stormwater channels and watercourses, stormwater fences |
| Hamilton City | hamilton | Hamilton City Council ArcGIS Online | not stated | lidar tree tops (Height >= 12, includes private trees), notable trees, playgrounds, gates and bollards, channels, streams, rivers, lakes, ponds |
| Palmerston North City | pncc | PNCC GeoHub / WEB_Open_Data | CC BY 4.0 (some layers not stated) | notable trees, walkways (STEPS), carparks, rivers |
| Nelson City | nelson | Nelson City Council ArcGIS Online | CC BY 4.0 (heritage trees); others not stated | heritage trees and woodlands, sports pitches, drains |
| Tasman District | tasman | Tasman District Council ArcGIS Online | CC BY 4.0 (protected trees); drains not stated | protected trees, drains |
| Invercargill City | – | – | – | nothing public (REST roots time out) |

QLDC also serves the same data at gis.qldc.govt.nz/server/rest/services/OpenSpaces/Parks_VIEWER,
labelled only "Suitable for Public Viewing", so the CC BY copy is used.
Only QLDC trees in the Large (12-20 m) and Very Large (>20 m) size classes
are fetched: Wanaka alone has 9000+ trees.
To add a council: write `config/council/<name>.yaml` with `districts`, its
layers and a `classes` mapping; no rule changes are needed.
`tests/test_council.py` loads every config and checks its classes and fields.

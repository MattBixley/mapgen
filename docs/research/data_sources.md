# NZ Orienteering Map App: Data Source Research

Researched 2026-12-08. Items marked **[verified]** were checked live (HTTP probe, API call, or file inspection) during this research. Items marked **[docs]** come from official documentation. Items marked **[unverified]** are from memory or secondary sources, so confirm them before you depend on them.

---

## 0. TL;DR / recommended stack

| Need | Primary source | Fallback |
|---|---|---|
| Classified lidar point cloud (LAZ) | **OpenTopography S3 bulk bucket** `https://opentopography.s3.sdsc.edu/pc-bulk/NZxx_*/` (no auth, LAS 1.4 PDRF 6, NZTM2000/NZVD2016) | LINZ does **not** publish LAZ on AWS |
| Bare-earth DEM / DSM 1 m | **LINZ `s3://nz-elevation`** COG (LERC, Float32), static STAC, no auth | OpenTopography `globaldem` COP30 (30 m) for gaps |
| Vector features (tracks, fences, buildings, water, veg) | **OSM** (Geofabrik PBF / Overpass) + **LINZ LDS Topo50** WFS + **NZ Building Outlines** (101290) | DOC tracks ArcGIS FeatureServer |
| Vegetation classes | Lidar-derived (classes 3/4/5 + height) + **LCDB v6.0** (LRIS layer 123148) + Topo50 Native/Exotic/Scrub polys | |
| Background imagery template | **LINZ Basemaps** aerial (XYZ/WMTS, NZTM2000Quad or WebMercatorQuad) | `s3://nz-imagery` COGs for offline/high-res |

Common CRS: **NZGD2000 / NZTM2000 = EPSG:2193** horizontal, and **NZVD2016 = EPSG:7839** vertical. Every LINZ, OT-NZ, LRIS and DOC source uses EPSG:2193 natively. OSM uses EPSG:4326.

Licences: LINZ, LRIS (LCDB) and OT-hosted LINZ lidar are all **CC BY 4.0**. OSM is **ODbL 1.0** (share-alike applies to derived *databases*, while produced works such as rendered maps need attribution only). DOC licences vary by dataset (CC BY 4.0 or Crown copyright attribution), so check each one.

---

## 1. OpenTopography (OT)

- Portal: https://opentopography.org, API docs (Swagger): https://portal.opentopography.org/apidocs/
- OpenAPI spec **[verified]**: https://portal.opentopography.org/apidocs/openapi.json (server base `https://portal.opentopography.org/API`)
- OT is LINZ's **primary distribution platform for NZ point clouds** under a continuing partnership: https://opentopography.org/news/seven-new-and-updated-new-zealand-lidar-datasets-available

### 1.1 API endpoints (complete list from the spec) [verified]

| Endpoint | Purpose | Key? | Notes |
|---|---|---|---|
| `GET /API/globaldem?demtype=&south=&north=&west=&east=&outputFormat=GTiff&API_Key=` | Global rasters: SRTMGL3, SRTMGL1(_E), AW3D30(_E), SRTM15Plus, NASADEM, **COP30**, COP90, EU_DTM, GEDI_L3, GEBCO*, CA_MRDEM_*, ANADEM, GEDTM30 | **Required** | Area limit 450,000 km² for most types (4,050,000 for SRTMGL3/COP90). bbox in WGS84. Output GTiff/AAIGrid/HFA |
| `GET /API/usgsdem` | US 3DEP only | Required | Not relevant to NZ |
| `GET /API/otCatalog?productFormat=PointCloud&minx=&miny=&maxx=&maxy=&outputFormat=json` | **bbox (or WKT polygon) search of OT-hosted datasets** | **Not required** **[verified]** | Returns name, `alternateName` (= S3 prefix, e.g. `NZ19_Wellington`), DOI, horizontal and vertical EPSG, area, temporal coverage. `detail=true` gives fuller metadata |
| `GET /API/v1/elevation?latitude=&longitude=&dataset=&API_Key=` | Single-point elevation (default COP30) | Required | |

- **No public REST endpoint exists for point-cloud subsetting.** On-demand point-cloud clipping and DEM generation is a portal "job" (web UI with a login), not part of the documented API. For programmatic access, use the **S3 bulk bucket**.
- API key: free through myOpenTopo (portal login). Rate limits **[docs/secondary]**: 50 calls/24 h for non-academic users, 200–250/24 h for academic users. OT+ (US$30/month) raises the limit. Enterprise keys are available from info@opentopography.org. See https://opentopography.org/node/3158 and https://opentopography.org/plus. Terms: https://opentopography.org/usageterms

### 1.2 Point cloud bulk access (the key finding) [verified]

- Bucket listing (S3-compatible MinIO, anonymous): `https://opentopography.s3.sdsc.edu/pc-bulk?prefix=NZ19_Wellington/` (append `&delimiter=/` to list "folders").
- **79 NZ datasets** under prefix `NZ` (Dec 2026), from `NZ10_CAlpine` to `NZ25_Manawatu`. Examples: `NZ16_NAuckland, NZ18_Banks, NZ19_Wellington, NZ20_Canterbury, NZ21_Dunedin, NZ21_Otago, NZ22_Wanaka, NZ23_Hawkes, NZ24_Auckland, NZ24_Waikato`.
- Each dataset folder holds `*.laz` + `*.lax` (LAStools spatial index) tiles and a **`<NAME>_TileIndex.zip`** shapefile, e.g. `NZ19_Wellington/NZ19_Wellington_TileIndex.zip`. Workflow: otCatalog(bbox) → alternateName → download TileIndex → intersect with AOI → fetch the needed LAZ tiles over HTTPS.
  - An S3 client also works: endpoint `https://opentopography.s3.sdsc.edu`, bucket `pc-bulk`, unsigned. Example: `aws s3 ls --endpoint-url https://opentopography.s3.sdsc.edu --no-sign-request s3://pc-bulk/NZ19_Wellington/`
- Tile naming follows LINZ Topo50 1:1000 sub-tiles (480 m × 720 m), e.g. `CL2_BP31_2019_1000_4946.laz` (~25–30 MB each in urban Wellington).
- Sample tile inspection (`NZ19_Wellington/CL2_BP31_2019_1000_4946.laz`, read with laspy) **[verified]**:
  - LAS **1.4, Point Data Record Format 6**, 7.78 M points over 480 × 720 m ≈ **22.5 pts/m²** (urban 2019 capture)
  - Class histogram: 1 = 1.06 M, **2 = 3.07 M (ground)**, **3 = 0.72 M, 4 = 0.39 M, 5 = 1.42 M (veg)**, **6 = 1.11 M (building)**, 7 = 172 (low noise), 18 = 40 (high noise). No class 9 because the tile has no water.
  - Header bounds use NZTM2000 metres (X ≈ 1.75 M, Y ≈ 5.44 M).
- Recency lag: LINZ has 2025 DEMs on AWS (e.g. Wellington City 2025, Hutt 2025), but only `NZ25_Manawatu` is on OT so far. Point clouds reach OT **months to years after** the DEM. Check otCatalog for each AOI.
- Older OT NZ datasets (e.g. `Wellington_2013`, `OTLAS.042017.2193.2`) use non-`NZ` prefixes. Use otCatalog's `alternateName` rather than guessing.

### 1.3 Licence / CRS
- The LINZ-sourced NZ datasets on OT carry **CC BY 4.0**. Attribute LINZ plus the licensor council, and cite the dataset DOI (otCatalog `url`, e.g. https://doi.org/10.5069/G9K935QX).
- CRS from otCatalog **[verified]**: Horizontal **EPSG:2193**, Vertical **NZVD2016 EPSG:7839**.

### 1.4 Python
- `requests` (otCatalog and listing), `laspy[lazrs]` (read LAZ), `pdal` (python-pdal: `readers.las` → `filters.crop` → `filters.range(Classification[2:2])` → `writers.gdal`), `boto3` with a custom `endpoint_url` and `UNSIGNED`.
- The `bmi-topography` package wraps `globaldem` only.

---

## 2. LINZ (Toitū Te Whenua)

### 2a. NZ Elevation on AWS: `s3://nz-elevation` [verified]

- Repo/docs: https://github.com/linz/elevation (usage: https://github.com/linz/elevation/blob/master/docs/usage.md)
- AWS Registry of Open Data, region **ap-southeast-2**, anonymous (`--no-sign-request`).
- Static **STAC catalog**: https://nz-elevation.s3-ap-southeast-2.amazonaws.com/catalog.json (226 child collections, Dec 2026). The catalog is static (no STAC API search endpoint), so read it with `pystac` rather than `pystac-client` search, or filter collections and items by bbox yourself. STAC Browser is linked from the repo.
- Collections by product: `dem_1m` (109), `dsm_1m` (106), hillshades (standard and "igor", DEM and DSM), `dem_8m` (contour-derived, cartographic only, **not for analysis**).
- Path pattern: `{region}/{dataset}/{product}/2193/collection.json`, with each item `.json` beside a `.tiff` of the same name.
  - Regional example: `wellington/wellington-city_2025/dem_1m/2193/`
  - **National mosaics** **[verified]**: `new-zealand/new-zealand/dem_1m/2193/` and `.../dsm_1m/2193/`. These hold 424 items tiled by **Topo50 sheet** (e.g. `BQ31.tiff` is 24,000 × 36,000 px at 1 m), drawn from the best available survey for 2008–2026. **This is the easiest route: one COG per Topo50 sheet, read a window.** Also `new-zealand/new-zealand-contour/dem_8m/`.
  - Coastal: LDS lists "New Zealand Coastal LiDAR 1m DEM" (122508).
- Format **[verified via gdalinfo]**: GeoTIFF **COG**, **LERC** compression, Float32 single band, nodata −9999, 512×512 blocks, internal overviews. Regional tiles are 1:10k sheets (4,800 × 7,200 px). Needs GDAL ≥ 3.3 with LERC (rasterio wheels include it).
- CRS: EPSG:2193. Vertical: **NZVD2016** (LINZ spec. The TIFF CRS is horizontal-only, so assume EPSG:7839 for heights).
- Licence: **CC BY 4.0** (bucket `LICENSE`, and collection `license: "CC-BY-4.0"`). Collection `providers` lists producer and licensor (e.g. "Wellington City Council" as licensor), which you need for attribution. Attribution guidance: https://www.linz.govt.nz/products-services/data/licensing-and-using-data/attributing-elevation-or-aerial-imagery-data
- Each collection has a `capture-area.geojson` asset, useful for coverage checks and choosing the newest survey.
- Access: `rasterio.open("/vsicurl/https://nz-elevation.s3-ap-southeast-2.amazonaws.com/new-zealand/new-zealand/dem_1m/2193/BQ31.tiff")` plus a `window` read. Or set `AWS_NO_SIGN_REQUEST=YES` and use `/vsis3/nz-elevation/...`. Bulk: `s5cmd --no-sign-request cp 's3://nz-elevation/...*.tiff' .`
- No rate limits documented (S3 public bucket).

### 2a'. Is raw LAZ available from LINZ? (answer)
- **Not on AWS.** `s3://nz-elevation` holds rasters only (DEM, DSM, hillshade). LDS ("NZ LiDAR 1m DEM/DSM" layers, e.g. 121859 national DEM, 122082 national DSM, 121943 survey index) also serves rasters only.
- The point clouds are distributed via **OpenTopography** (section 1.2), which LINZ describes as the primary point-cloud distribution channel.

### 2a''. LINZ lidar classification and density (from the LINZ National Aerial LiDAR Base Specification v1.2, Sept 2022) [docs, verified PDF text]
- URL: https://www.linz.govt.nz/system/files/2022-10/New%20Zealand%20National%20Aerial%20LiDAR%20Base%20Specification%20v1.2.pdf
- Deliverable: classified point cloud, **LAS v1.4, PDRF 6/7/8**, NZTM2000 + NZVD2016. Overlap points use the overlap flag.
- **Table 4 classification**: 1 Processed/unclassified (required), **2 Ground (required)**, 3 Low veg (<2 m suggested), 4 Medium veg, 5 High veg (>8 m suggested), **6 Building**, 7 Low noise (required), **9 Water (required)**, 11 Road surface, 17 Bridge deck (required), 18 High noise (required).
  - Veg classes 3/4/5 and building 6 are **not mandatory**, though in practice they are almost always present (confirmed in the Wellington sample). Older pre-spec surveys (2010–2015) may only separate ground from non-ground, so check the class histogram per dataset.
- **Density**: v1.2 minimum aggregate nominal pulse density **≥ 4 pulses/m²** (raised in Sept 2022. Earlier Provincial Growth Fund-era specs required ≥ 2). Typical figures: regional PGF captures 4–8 pts/m² (often ~10+ points/m² counting multiple returns). Urban council captures: 15–30 pts/m² (Wellington City 2019: ~22 pts/m² measured).
- Tiling: 1:1000 Topo50 subtiles 480 m wide × 720 m high (LDS layer 104692). Large point-cloud files may use 1:500 subtiles (LDS 106965).

### 2b. LINZ Data Service (LDS): https://data.linz.govt.nz

- Platform: Koordinates. **Free account + API key** (Account → API keys; scopes: query/WFS, exports).
  - WFS without a key returns **401** **[verified]**. The catalog metadata API works without a key **[verified]**: `https://data.linz.govt.nz/services/api/v1.x/layers/?q=...` and `/layers/{id}/` (title, licence, CRS, feature_count, fields).
- **WFS 2.0** (key goes in the URL path):
  ```
  https://data.linz.govt.nz/services;key=YOUR_KEY/wfs?service=WFS&version=2.0.0&request=GetFeature
    &typeNames=layer-50364&outputFormat=application/json&srsName=EPSG:2193
    &bbox=minY,minX,maxY,maxX,urn:ogc:def:crs:EPSG::2193     # watch axis order for 2193 (N,E) in WFS 2.0
    &count=10000&startIndex=0
  ```
  `cql_filter` is also supported. A safer bbox is `bbox=minLon,minLat,maxLon,maxLat,EPSG:4326` with output `srsName=EPSG:2193`. GDAL: `ogr2ogr -f GPKG out.gpkg "WFS:https://data.linz.govt.nz/services;key=KEY/wfs" layer-50364 -spat ...`. Docs: https://www.linz.govt.nz/guidance/data-service/linz-data-service-guide/web-services
- **Exports API** (for big pulls): `POST https://data.linz.govt.nz/services/api/v1.x/exports/` with `items` (layer URL), `crs`, `formats` (GPKG/SHP/CSV...), and an `extent` GeoJSON. The export is async, then you download the zip. Better than WFS for whole-region pulls.
- Also: Vector Query API (`/services/query/v1/vector.json?key=&layer=&x=&y=&radius=`) for point lookups, and LDS raster/vector XYZ and WMTS tiles.
- Licence: **CC BY 4.0** **[verified on layer 50364 metadata]**. Attribution text: "Sourced from the LINZ Data Service and licensed for reuse under the CC BY 4.0 licence" (https://www.linz.govt.nz/copyright).
- Rate limits: none published as a hard number. Use `count`/`startIndex` paging and the exports API for bulk.

**Topo50 (1:50k) vector layers relevant to orienteering** (EPSG:2193, layer IDs **[verified via API]**):

| Feature | Layer ID | Title |
|---|---|---|
| Roads | 50329 | NZ Road Centrelines (Topo, 1:50k) (fields incl. `hway_num`, `lane_count`, `surface`, `way_count`) [unverified field list] |
| Tracks/paths | 50364 | NZ Track Centrelines: fields `name, status, track_type, track_use` (99,867 features) |
| Railways | 50319 | NZ Railway Centrelines |
| Bridges | 50244 | NZ Bridge Centrelines |
| Buildings | 50246 / 50245 | NZ Building Polygons / Points (Topo) |
| **Buildings (better)** | **101290** | **NZ Building Outlines** (aerial-derived, large-scale; also 101292 All Sources) |
| Rivers | 50327 / 50328 | NZ River Centrelines / River Polygons |
| Drains | 50262 | NZ Drain Centrelines |
| Lakes, ponds, reservoirs | 50293 / 50310 / 50324 | Lake / Pond / Reservoir Polygons |
| Swamp/marsh | 50359 / 50358 | Swamp Polygons / Points |
| Coastline | 50258, 51153 | Coastlines; Coastlines and Islands Polygons |
| Native forest | 50306 | NZ Native Polygons |
| Exotic (plantation) forest | 50267 | NZ Exotic Polygons |
| Scrub | 50339 / 50337 | Scrub / Scattered Scrub Polygons |
| Shelter belts | 50341 | Shelter Belt Centrelines |
| Orchards / vineyards | 50307 / 50367 | Orchard / Vineyard Polygons |
| Sand / shingle / scree / rock / mud | 50335 / 50342 / 50338 / 50332 / 50305 | |
| **Fences** | **50268** | NZ Fence Centrelines (sparse at 1:50k: only significant fences) |
| Gates | 50278 | Gate Points |
| **Powerlines** | **50311** | NZ Powerline Centrelines; Pylon Points 50313; Telephone 50362 |
| Pipelines | 50309 | |
| **Cliffs** | **50257** | NZ Cliff Edges; also Cutting Edges 50259, Slip Edges 50350, Embankment 50266, Rock Outcrop Points 50330 |
| Caves/sinkholes | 50253 / 50345 | |
| Contours | 50768 | NZ Contours (Topo 1:50k, 20 m) (lidar-derived contours are far better) |
| Height/trig points | 50284 / 103476 | |
| Names | 50280 | NZ Geographic Names (Topo) |
| Sheets | 50295 | NZ Linz Map Sheets (Topo50 grid, matches the nz-elevation national tile names) |
| Sports fields, golf, cemetery, quarry | 50355, 50281, 50255, 50314 | |
| Raster maps | 50767 / 52343 | NZ Topo50 Maps / Gridless Maps (raster) |

Note: Topo50 is 1:50k-generalised (±22 m nominal), so use it for **seeding and cross-checking only**. Orienteering maps at 1:10k/1:15k need lidar plus imagery plus field checking. Also: 106965 = Topo50 bridge layer referenced in the lidar spec, and 104692 = 1:1000 tile index.

### 2c. Imagery

**LINZ Basemaps**: https://basemaps.linz.govt.nz, docs https://basemaps.linz.govt.nz/docs/ and https://basemaps.linz.govt.nz/docs/user-guide/technical-documentation/
- XYZ: `https://basemaps.linz.govt.nz/v1/tiles/aerial/{TileMatrixSet}/{z}/{x}/{y}.webp?api=KEY`. TileMatrixSet is `WebMercatorQuad` (EPSG:3857, z0–22) or `NZTM2000Quad` (EPSG:2193, z0–17, aerial only). Formats: webp (recommended), jpeg, png, avif.
- WMTS: `https://basemaps.linz.govt.nz/v1/tiles/aerial/{TileMatrixSet}/WMTSCapabilities.xml?api=KEY`. Individual imagery layers are also exposed by name (e.g. `.../v1/tiles/<layer-name>/NZTM2000Quad/WMTSCapabilities.xml`).
- Topographic vector tiles (MVT, StyleJSON, Web Mercator only): `.../v1/styles/topographic.json?api=KEY` [style path unverified].
- An `elevation` tileset (terrain-RGB pipeline) is reported to exist [unverified].
- **API key**: Standard = dynamic key, no registration, obtained from the website, expires after 90 days. **Developer** = static non-expiring key on request from LINZ (basemaps@linz.govt.nz), can be locked to a domain. A request without a key returns 400 **[verified]**.
- Limits (Standard): **1,000 req/min and 1,000,000 req/month per key+IP**, HTTP 429 when exceeded. Developer: "unlimited*".
- Licence: CC BY 4.0. Visible attribution is required.
- Python: `requests` + `mercantile`/`morecantile` (`morecantile` knows NZTM2000Quad via a custom TMS). `rasterio` via GDAL WMTS/XYZ driver. `contextily` for quick plots.

**`s3://nz-imagery`**: https://github.com/linz/imagery, STAC https://nz-imagery.s3-ap-southeast-2.amazonaws.com/catalog.json
- COG TIFFs in EPSG:2193: urban RGB ~0.04–0.125 m, rural 0.2–0.3 m, NIR (separate RGB and NIR products, ~0.075 m+), historical scans (SN surveys), emergency, Sentinel-2 annual mosaics 10 m. CC BY 4.0, anonymous access. Use it for offline/full-resolution template generation. NIR is handy for vegetation (NDVI) classification.

---

## 3. OpenStreetMap

- **Licence: ODbL 1.0**, attribution "© OpenStreetMap contributors" (https://www.openstreetmap.org/copyright). A rendered map is a "Produced Work" (attribution only). If you redistribute a *derived database* (e.g. an OSM+lidar vector DB), share-alike applies. Keep OSM layers separable from CC BY data if that matters.
- NZ context: much NZ OSM data came from the LINZ Topo50 import (tags `LINZ:*`/`source=LINZ`), so expect overlap and duplication with LDS.

**Geofabrik NZ extract** **[verified]**: https://download.geofabrik.de/australia-oceania/new-zealand.html
- `new-zealand-latest.osm.pbf` (388 MB, updated daily), `-free.shp.zip` (732 MB), `-free.gpkg.zip` (745 MB), daily `.osc.gz` diffs under `/updates`.
- Clip: `osmium extract -b minlon,minlat,maxlon,maxlat nz.osm.pbf -o aoi.osm.pbf`, then `osmium tags-filter` and `ogr2ogr -f GPKG aoi.gpkg aoi.osm.pbf` (GDAL OSM driver; configure `osmconf.ini` to keep `barrier`, `natural`, `power`, `sac_scale`, `trail_visibility`, etc. as columns), or `pyosmium`/`quackosm`.

**Overpass API**: https://overpass-api.de/api/interpreter (mirrors: https://overpass.kumi.systems/api/interpreter, https://maps.mail.ru/osm/tools/overpass/api/interpreter)
- Fair use **[docs]**: ≲10,000 requests/day, ≲1 GB/day, a few concurrent slots per IP, HTTP 429 when over. Defaults: 180 s timeout and 512 MiB (override with `[timeout:..][maxsize:..]`). For heavy or production use, run your own instance or use the Geofabrik PBF. Docs: https://dev.overpass-api.de/overpass-doc/en/preface/commons.html
- bbox query (S,W,N,E order):
  ```
  [out:json][timeout:120];
  ( way["highway"](S,W,N,E); way["barrier"](S,W,N,E); node["barrier"](S,W,N,E);
    way["building"](S,W,N,E); way["natural"](S,W,N,E); node["natural"](S,W,N,E);
    way["waterway"](S,W,N,E); way["landuse"](S,W,N,E); way["leisure"](S,W,N,E);
    way["power"](S,W,N,E); node["power"~"tower|pole"](S,W,N,E); way["man_made"](S,W,N,E);
    way["railway"](S,W,N,E); relation["natural"="water"](S,W,N,E); relation["landuse"](S,W,N,E); );
  (._;>;); out body;
  ```
- Python: `osmnx` (`features_from_bbox(bbox, tags={...})` returns a GeoDataFrame, with Overpass caching), `overpy`, `overpass`, `pyrosm` / `quackosm` (fast PBF to GeoDataFrame), `osmium` (pyosmium).

**Tags that matter for orienteering (ISOM 2017-2 / ISSprOM 2019-2 mapping hints)**

| OSM tag(s) | ISOM symbol (approx.) |
|---|---|
| `highway=motorway/trunk/primary/secondary/tertiary/unclassified/residential/service` | 502–504 roads |
| `highway=track` + `tracktype=grade1..5` | 504/505 vehicle track |
| `highway=path/footway/bridleway/cycleway/steps` + `sac_scale`, `trail_visibility`, `surface`, `width` | 505 footpath / 506 small path / 507 less distinct path |
| `railway=rail/light_rail/abandoned` | 509 railway |
| `power=line` (+ `power=tower`) / `power=minor_line` (+ `power=pole`) | 510 power line / 511 major power line |
| `barrier=fence` (+ `fence_type`), `barrier=wall`, `barrier=retaining_wall`, `barrier=hedge`, `barrier=gate/stile/cattle_grid` | 516 fence / 518 impassable fence, 513 wall / 515 impassable wall, 417 hedge(ish), 519/520 crossing point |
| `building=*` | 521 building (ISSprOM 521/522) |
| `man_made=tower/mast/water_tower/chimney`, `man_made=pipeline` | 524/525 high tower, 533 pipeline |
| `natural=water`, `water=pond/lake/reservoir`, `waterway=river/stream/ditch/drain/canal` | 301 uncrossable water, 304 crossable watercourse, 305 small crossable watercourse, 306 minor water channel |
| `natural=wetland` + `wetland=marsh/swamp/bog` | 307/308/309 marsh |
| `natural=spring`, `man_made=water_well` | 314 spring, 312 well |
| `natural=wood`, `landuse=forest` (+ `leaf_type`, `leaf_cycle`) | 405 forest (density needs lidar) |
| `natural=scrub/heath`, `landuse=meadow/grass`, `natural=grassland` | 406–410 vegetation / 401 open land |
| `landuse=farmland/orchard/vineyard` | 412 cultivated land, 413 orchard, 414 vineyard |
| `landuse=residential/industrial/commercial`, `amenity=parking` | 520 area not to be entered / 501 paved area |
| `natural=cliff`, `natural=rock`, `natural=bare_rock`, `natural=scree`, `natural=stone` | 201 impassable cliff / 202 cliff, 206 boulder, 208 boulder field, 210 stony ground, 214 bare rock |
| `natural=cave_entrance`, `natural=sinkhole` | 205 cave / 113 pit |
| `embankment=yes`, `man_made=embankment`, `cutting=yes` | 107 earth wall / 104 earth bank |
| `leisure=pitch/park/golf_course`, `landuse=quarry`, `amenity=grave_yard` | special areas |
| `access=private/no` | out-of-bounds hints |

---

## 4. Other NZ sources

### 4.1 LCDB v6.0 (Land Cover Database), Manaaki Whenua – Landcare Research [verified]
- LRIS portal (Koordinates): https://lris.scinfo.org.nz. **Layer 123148**: "LCDB v6.0 – Land Cover Database version 6.0, Mainland, New Zealand" (542,789 polygons, EPSG:2193). Also 123145 (Chatham Is), 123147 (Version Trace). v5.0 = 104400 (deprecated).
- Released Oct 2025, with time steps 1996/2001/2008/2012/2018/**2023**. Fields: `Name_2023, Class_2023, Wetland_23, Onshore_23, ...` for each year. 33 mainland classes, e.g. Indigenous Forest (69), Exotic Forest (71), Manuka/Kanuka (52), Broadleaved Indigenous Hardwoods (54), Gorse/Broom (51), Low Producing Grassland (41), High Producing Exotic Grassland (40), Deciduous Hardwoods (68), Forest Harvested (64), Herbaceous Freshwater Vegetation (45), Lake/Pond (20), River (21), Built-up Area (1), Urban Parkland (2), Surface Mine/Dump (6), Gravel/Rock (16), and so on. Class codes are from memory **[unverified]**, so check them against the layer's `Class_2023`/`Name_2023`.
- Minimum mapping unit ~1 ha, so it is coarse. Use it to **label** lidar-derived vegetation-density zones (native vs plantation vs gorse), not for boundaries.
- Licence: **CC BY 4.0** (layer metadata). Access works like LDS: Koordinates WFS `https://lris.scinfo.org.nz/services;key=KEY/wfs` with `typeNames=layer-123148`, or the exports API (free LRIS account and key). An ECan mirror also exists: https://gis.ecan.govt.nz/arcgis/rest/services/Public/SOE_LCDB_2025_v6/MapServer/0

### 4.2 DOC (Department of Conservation)
- Open spatial data portal: https://doc-deptconservation.opendata.arcgis.com (shp/gdb/kml/GPX/GeoJSON/ESRI REST). Maps: https://maps.doc.govt.nz
- **DOC Tracks (EAM)** FeatureServer **[verified]**: https://services1.arcgis.com/3JjYDyG3oajxU6HO/ArcGIS/rest/services/DOC_Tracks_EAM/FeatureServer/0. Polyline, EPSG:2193, 3,255 features, maxRecordCount 2000, refreshed nightly. Query: `/query?geometry=xmin,ymin,xmax,ymax&geometryType=esriGeometryEnvelope&inSR=2193&outFields=*&f=geojson`.
- Also: DOC_Mountain_Bike_Tracks FeatureServer, mapserver.doc.govt.nz `DTO/AllTracks`, `DTO/WalkingAndTramping`. DOC public conservation land layer (useful for access and permission).
- DOC API (https://api.doc.govt.nz, key required) covers huts, campsites, tracks (metadata + geometry) [unverified details].
- Licence: varies. data.govt.nz lists e.g. MTB routes as CC BY 4.0, while some datasets ask for Crown copyright attribution. Check each one.
- **Warning**: DOC is migrating its platform. Service URLs are changing from April 2026, so don't hard-code them and resolve via the portal.
- Python: `requests` to ArcGIS REST (`f=geojson`), `geopandas.read_file(url)`, or `esridump`/`restgdf`.

### 4.3 Regional and city councils
- Most councils publish ArcGIS Hub/REST open data (CC BY 4.0 typical): park tracks, park boundaries, building footprints, stormwater (streams, drains), street trees, sports fields. Examples:
  - Auckland: https://data-aucklandcouncil.opendata.arcgis.com
  - Wellington City: https://data-wcc.opendata.arcgis.com
  - Christchurch: https://opendata-christchurchcity.hub.arcgis.com
  - ECan: https://opendata.canterburymaps.govt.nz
- Councils are the *licensors* of most lidar (see STAC `providers`), so their attribution must be included.
- Also: **data.govt.nz** catalogue (https://catalogue.data.govt.nz) for discovery. Koordinates-hosted portals (LDS, LRIS, Stats NZ, MfE) share the same API style. Stats NZ / MfE LUCAS land use (MfE data service).

### 4.4 Global fallbacks
- OT `globaldem` COP30 (30 m DSM-like) for areas without lidar. ESA WorldCover 10 m and Sentinel-2 (also the `nz-imagery` annual mosaics) for vegetation.

---

## 5. Implementation notes and gotchas

1. **AOI → data**: transform the AOI to EPSG:2193 once. For lidar: otCatalog(bbox WGS84, `productFormat=PointCloud`) → choose the newest dataset by `temporalCoverage` → download `{alternateName}_TileIndex.zip` → intersect → fetch LAZ. For DEM/DSM: the national `new-zealand/dem_1m` COG by Topo50 sheet (layer 50295 gives the sheet polygons), windowed read.
2. **Derived products from LAZ** (PDAL/laspy + numpy): ground DEM (class 2) for 2.5 m / 5 m contours and knolls/depressions. Normalised height = Z − DEM. Vegetation density/runnability from return ratios in height bands, e.g. 0.5–2 m (undergrowth/green) and 2–8 m. Canopy cover from class 5 first returns. Buildings (class 6) give footprints, which you can cross-check with LDS 101290. Cliffs come from slope > ~45° on the ground DEM. Water comes from class 9 or hydro-flattened areas. This is the approach used by Karttapullautin / OCAD lidar workflows.
3. **Vertical datum**: everything LINZ is NZVD2016. Older non-LINZ council data may be on local datums such as Wellington 1953 or Auckland 1946, and differences can be ±0.1–0.5 m. Fine for orienteering contours, but don't mix datums in one DEM.
4. **Axis order**: WFS 2.0 with `urn:ogc:def:crs:EPSG::2193` expects northing,easting. Use EPSG:4326 lon/lat bbox with `CRS:84` or test carefully.
5. **LERC COGs**: need GDAL built with LERC. Current rasterio/GDAL wheels include it, but old system GDAL may not.
6. **Attribution string** (combined): "Contains data sourced from Toitū Te Whenua LINZ (LINZ Data Service, LINZ Basemaps, NZ Elevation) licensed under CC BY 4.0; lidar: <council> / LINZ via OpenTopography (doi:…); LCDB v6.0 © Manaaki Whenua – Landcare Research, CC BY 4.0; © OpenStreetMap contributors (ODbL)".
7. **Python libraries**: `pystac` (static catalog walk) / `pystac-client` (works only against STAC APIs; LINZ is static, though `pystac_client.Client.open(catalog.json)` can still walk children), `rasterio`, `rioxarray`, `laspy[lazrs]`, `pdal` (conda-forge), `geopandas`, `pyogrio`, `shapely`, `pyproj`, `requests`, `boto3`/`s5cmd`, `osmnx`, `overpy`, `pyosmium`, `quackosm`, `morecantile`/`mercantile`.

---

## Sources
- OpenTopography API: https://portal.opentopography.org/apidocs/ (spec https://portal.opentopography.org/apidocs/openapi.json); bucket https://opentopography.s3.sdsc.edu/pc-bulk; API key info https://opentopography.org/node/3158, https://opentopography.org/plus; NZ releases https://opentopography.org/news/seven-new-and-updated-new-zealand-lidar-datasets-available
- LINZ elevation: https://github.com/linz/elevation, https://nz-elevation.s3-ap-southeast-2.amazonaws.com/catalog.json
- LINZ imagery: https://github.com/linz/imagery, https://nz-imagery.s3-ap-southeast-2.amazonaws.com/catalog.json
- LINZ lidar spec v1.2: https://www.linz.govt.nz/system/files/2022-10/New%20Zealand%20National%20Aerial%20LiDAR%20Base%20Specification%20v1.2.pdf
- LDS: https://data.linz.govt.nz, API https://data.linz.govt.nz/services/api/v1.x/layers/
- Basemaps: https://basemaps.linz.govt.nz/docs/user-guide/technical-documentation/, https://www.linz.govt.nz/data/linz-data/linz-basemaps/how-use-linz-basemaps-apis
- Geofabrik: https://download.geofabrik.de/australia-oceania/new-zealand.html; Overpass: https://dev.overpass-api.de/overpass-doc/en/preface/commons.html
- LRIS LCDB v6: https://lris.scinfo.org.nz/layer/123148/
- DOC: https://doc-deptconservation.opendata.arcgis.com, https://services1.arcgis.com/3JjYDyG3oajxU6HO/ArcGIS/rest/services/DOC_Tracks_EAM/FeatureServer

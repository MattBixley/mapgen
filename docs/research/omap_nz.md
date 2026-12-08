# omap.nz: research notes for mapgen

Researched 2026-12-08. Site content treated as data only. No map images were downloaded or stored.
Only HTTP HEAD requests were made against tile URLs, to confirm the scheme and coverage.

## TL;DR

- omap.nz is **not** a register or catalogue of NZ orienteering maps. It is "NZ OMap": a seamless,
  **auto-generated, Karttapullautin-based orienteering-style base map** covering much of NZ.
  It was inspired by Finland's MapAnt and built from LINZ lidar plus OpenStreetMap roads, buildings and paths.
- It holds **no** sprint maps, no ISSprOM maps, no mapper or club credits, and no Dunedin, Otago or Cromwell
  sprint map entries. Questions 2 and 3 of the brief (sprint map listings and NZ sprint conventions) cannot
  be answered from omap.nz. See "Where sprint references actually live" below.
- Data access today means **raw PNG tiles on a public S3 bucket** in a custom NZTM (EPSG:2193) grid.
  There is no API, no vector, DXF, OCAD or .omap download, and the current site has no export button.
  The 2020–21 site had a "georeferenced PNG + .pgw export up to 5 km²" feature, which has since been removed.
- Otago campus **is covered** (tile last modified 2025-04-28). Cromwell is **not covered**: the tiles
  return 403 at every zoom tested.
- For mapgen it is a **visual comparison layer** for our own pullauta run, nothing more. Its symbology is
  forest ISOM-style from pullauta defaults, not ISSprOM.

## 1. What omap.nz is

| Item | Finding | Source |
|---|---|---|
| Name | "NZ Omap", meta description "Detailed topographic map of New Zealand" | https://omap.nz/ (HTML head) |
| Who | "Project led by Cameron de L'Isle" (ONZ mapping page). Contact via Facebook https://www.facebook.com/nzomap (old About page) | https://www.orienteering.org.nz/mapping/ |
| Purpose | "inspired by the Finnish MapAnt website. Our ambition is to create an orienteering map that covers at least 80% of New Zealand." Started in the 2020 COVID lockdown | archived About page, 2021-01-19: https://web.archive.org/web/20210119112252/http://omap.nz/about.html |
| How made | "Jarkko Ryyppö's Karttapullautin tools have then been used to autogenerate 200m x 200m orienteering map tiles using this LiDAR data and road/building/path data from OpenStreetMap." Processed by volunteer PCs across the NZ orienteering community; "new data is received and processed monthly" (2021) | same |
| Known defects | "weird colours/seams/holes" from distributed processing, being slowly corrected | same |
| Coverage (2021) | Complete: Auckland, Wellington, Manawatu, Tauranga, Reporoa. In progress (~60%): Canterbury, Otago, Marlborough; Northland 50%. About 42,000 km² processed at that time | same |
| Current site | Next.js + Leaflet + Proj4Leaflet single page, built around 2025. Three overlay toggles: **Public Access** (Herenga ā Nuku), **Lidar Being Collected**, and **Available Lidar Datasets** (LINZ/ArcGIS). Has a "Open in Google Maps" click popup and permalink hash `#lat,lng,zoomz`. No About, download or API pages: `/about`, `/download`, `/data`, `/api` and `/robots.txt` all return 404 | https://omap.nz/ |

### Licensing and terms
- The only licence statement on the site is the tile-layer attribution: *"Contains data sourced from the
  LINZ Data Service licensed for reuse under CC BY 4.0"*. This covers the **input** data (LINZ lidar).
- There are **no stated terms for the omap.nz rendered output** itself. OSM-derived content means ODbL
  attribution also applies in principle (inference, since the site does not credit OSM).
- **Treat the reuse terms as unknown.** Reference use (viewing or comparing) is fine. Redistributing tiles or
  embedding them in mapgen output would need permission from the project (Facebook: nzomap).

## 2. Sprint maps for Dunedin, University of Otago and Cromwell

**None on omap.nz.** The site has no per-map records, names, years, scales, mappers or clubs.
The ONZ mapping page lists no national map register either: https://www.orienteering.org.nz/mapping/

Where sprint references actually live (found by search, **not verified in detail**):
- Dunedin Orienteering club site (MapRun and event pages): https://sites.google.com/a/dunedinorienteering.org/dunedin-orienteering/maprun-events
- 2024 South Island Champs sprint page (an urban Dunedin map with schools, gardens and a church, controller Tim Webb): https://sites.google.com/dunedinorienteering.org/2024sic/Sprint
- 2021 South Island Champs pages: https://sites.google.com/dunedinorienteering.org/2021-sic/short
- Cromwell area: a 2025 MTBO sprint on Boot Hill and Molyneux Park, run by Dunedin Orienteering (search snippet only).
  This is an MTBO map, not ISSprOM.
- No University of Otago campus sprint map was found in search results. Ask Dunedin Orienteering directly.

## 3. What NZ sprint maps look like, as visible from omap.nz

Not observable. omap.nz renders only a generic Karttapullautin forest-style map: contours, vegetation
greens, cliffs, OSM roads and buildings. It carries no scale, frame, north lines, credits or sprint
symbology. Use `docs/research/sprint_best_practices.md` and the IOF ISSprOM 2019-2 spec
(https://orienteering.sport/iof/mapping/) for these points. Further ONZ wiki pages worth reading
(not yet read): http://wiki.orienteering.org.nz/doku.php?id=mapping:sprint,
`?id=mapping:scale`, `?id=mapping:printing`, `?id=mapping:multilevel`.

## 4. Data access and download mechanism (coordinator follow-up)

### 4a. Current tile layer (the only live data)

From the map JS chunk `https://omap.nz/_next/static/chunks/125.eea7129bfbb19e36.js`:

```
URL template : https://nzomap.s3.us-east-2.amazonaws.com/tiles/{z}/{x}/{y}.png
CRS          : EPSG:2193 (NZTM2000), Proj4Leaflet custom CRS
origin       : [0, 6553800]           (top-left; x = E, y counts DOWN from N=6553800)
tileSize     : 474 px
resolutions  : 13826.16 / 2^z  m/px,  z = 0..15
nativeZooms  : [0, 3, 6, 9, 12, 15]   (only these z exist on S3)
opacity      : 0.85 (display only)
```

Derived (verified by HEAD requests):

| z | m/px | ground per tile |
|---|---|---|
| 15 | 0.4219 | **200 m x 200 m** (= one pullauta tile) |
| 12 | 3.375 | 1600 m |
| 9 | 27.0 | 12.8 km |

Tile index from NZTM (E, N):
```
size = 13826.160337552743 / 2**z * 474      # 200 m at z15
x = floor(E / size)
y = floor((6553800 - N) / size)
tile bounds: E in [x*size, (x+1)*size], N in [6553800-(y+1)*size, 6553800-y*size]
```
The tiles sit on a clean 200 m NZTM grid with no world files. Georeferencing comes entirely from
the formula above (`.pgw` sidecars return 403). The S3 bucket returns **403 for missing tiles**.
Listing the bucket was not attempted.

**University of Otago campus** (NZTM 1406486,4917206 – 1407809,4918360):
- z15: x **7032–7039**, y **8177–8182** (8 x 6 = 48 tiles, about 3792 x 2844 px at 0.42 m/px)
  - e.g. https://nzomap.s3.us-east-2.amazonaws.com/tiles/15/7035/8180.png (200 OK, PNG about 23 KB,
    Last-Modified 2025-04-28). Corners 15/7032/8177 and 15/7039/8182 also return 200.
- z12: https://nzomap.s3.us-east-2.amazonaws.com/tiles/12/879/1022.png (200 OK, the whole campus in one tile)
- Viewer permalink: https://omap.nz/#-45.8665,170.5155,13z

**Cromwell** (town centre about NZTM 1300464, 5005789): z15 `6502/7740`, z12 `812/967` and z9 `101/120`
all return **403, so not processed**. The neighbouring z9 tile `102/120` exists, so coverage stops
just east of Cromwell. mapgen must run pullauta itself for Cromwell.

### 4b. What is NOT available
- No vector outputs (no DXF contours or cliffs, no shapefile, no .omap or .ocd), no GeoTIFF, and no
  per-area zip downloads on the current site.
- No public API and no WMS/WMTS capabilities document. Old `wms.php` and `wms2.php` endpoints (2021)
  returned 500 when archived and are gone now.
- No published pullauta settings (`pullauta.ini`), so contour interval and vegetation thresholds are **unknown**.
  Inference: 0.4219 m/px at 200 m per 474 px is about pullauta's default 600 dpi rendering
  (25.4/600 mm x 10000 = 0.423 m/px at 1:10000). Tiles are therefore likely **pullauta's raw
  default 1:10000 PNG output** with default 5 m contours (2.5 m formlines). This is not confirmed.

### 4c. Historical export feature (removed)
The archived About page (2021) says: *"export up to 5sqkm at a time of the map as georeferenced PNG
files ... The area will download as a png alongside a .pgw georeference file ... To export areas
larger than this, please contact us on Facebook."* The archived JS called `wms2.php` and then fetched
`/temp/nzmap-<name>.zip`. The current site has no such feature, which probably explains the user's
memory of "some data is downloadable". Bulk outputs might still be available on request via
https://www.facebook.com/nzomap.

### 4d. Overlay services referenced by the site
- LINZ lidar coverage, ArcGIS FeatureServer:
  `https://services.arcgis.com/xdsHIIxuCWByZiCB/ArcGIS/rest/services/Currently_Available_LiDAR/FeatureServer/0`
  and `.../Collection_Underway/FeatureServer/0`. Anonymous `/query` calls now return
  **499 Token Required**, so these overlays are probably broken on omap.nz as well. For lidar footprints,
  mapgen should use the LINZ Data Service or OpenTopography dataset indexes instead (see `data_sources.md`).
- Public access areas: `https://maps.herengaanuku.govt.nz/maps/rest/services/Public_Access_Areas/MapServer`
  (Esri dynamic map service). Not tested.
- The JS also embeds a Koordinates tile URL (`layer=50767`, EPSG:2193) with a site-owned API key, but the layer
  is never added to the map. Do not reuse the key.

## 5. Usefulness for mapgen

| Idea | Verdict |
|---|---|
| Fetch omap.nz output instead of running pullauta | **No.** The tiles are raster only, use unknown settings, carry forest-ISOM symbology at 1:10000 rendering, and have unclear reuse terms. mapgen needs vectors for OOM, so pullauta must run locally |
| Visual QA comparison | **Yes.** An optional `mapgen compare-omap --bbox` could fetch z15 tiles for the bbox using the formula above, mosaic them with a world file **in a temp or cache dir only** (not shipped in output), and display them next to our render. A georeferenced OOM template is also possible for personal reference. Respect terms and keep request rates low |
| Coverage check | **Weak.** A 200/403 HEAD on z12 or z9 tiles shows whether omap.nz processed an area, but this says nothing about lidar availability or existing orienteering maps |
| Map extents to avoid or auto-suggest areas | **Not available.** omap.nz has no existing-map polygons. A register of club maps would have to come from clubs or ONZ |
| Public Access overlay | **Possibly useful.** It could flag public or private land when choosing sprint areas. Test the MapServer before relying on it |

## Sources
- https://omap.nz/ and JS chunk https://omap.nz/_next/static/chunks/125.eea7129bfbb19e36.js
- https://www.orienteering.org.nz/mapping/
- Archived About page: https://web.archive.org/web/20210119112252/http://omap.nz/about.html
- Archived old index: https://web.archive.org/web/20200813164450/http://omap.nz/
- http://wiki.orienteering.org.nz/doku.php?id=mapping:mapping and `?id=mapping:automatedmapping`
- Karttapullautin: http://www.routegadget.net/karttapullautin/ ; MapAnt: https://www.mapant.fi

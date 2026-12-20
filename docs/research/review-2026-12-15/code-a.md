# Code review A: fetch, picker, CLI, area/cache/extent, aids, tools, calibrate, config

Scope: `src/mapgen/fetch/*`, `src/mapgen/web/picker.{py,html}`, `cli.py`, `area.py`, `cache.py`,
`extent.py`, `aids.py`, `tools.py`, `src/mapgen/calibrate/*`, `config/` (council YAMLs,
`lds_layers.yaml`). Branch `main` at aea0f4d. Findings already covered by
`docs/research/review-2026-12/` are left out unless the fix is incomplete (A4).

How the findings were checked: by reading each code path, plus small Python snippets against the
real caches in `data/cache/` and the OCAD files on the NAS. The scoped tests pass: 179 tests in
16 files (`test_osm`, `test_lds`, `test_council`, `test_lidar`, `test_elevation`, `test_basemaps`,
`test_topo50`, `test_picker`, `test_cli`, `test_area*`, `test_cache_manifest`, `test_extent`,
`test_aids`, `test_tools`, `test_calibrate`).

Sound: the cache manifest logic (`Workspace.cache_for`), atomic writes, the LDS WFS 2.0 axis
order, the Basemaps tile maths and crop, the Topo50 sheet maths, the OSM area rules, and the
picker's input validation. The `lds_layers.yaml` Topo50 ids match `topo50_layers.yaml`, and every
council config names its class, height, maturity and status fields in `fields`. The LDS paging
returned no duplicate ids in any cached layer, and the OCD reader gives the same extent for the
v11 and v12 copies of Kuriheka.

## Findings

| id | sev | file:line | problem | suggested fix |
|---|---|---|---|---|
| A1 | medium | pipeline.py:307, fetch/council.py:435-441 | The council cache stamp holds only the config names. Editing a layer's `url`, `where`, `fields` or `typename` keeps the old cached GeoJSON. | Add each layer's url, where, fields and typename to the stamp, or name the raw file after a hash of them. |
| A2 | medium | fetch/council.py:497-503, pipeline.py:306-316 | When a council server fails, `fetch_councils` only logs a warning. Nothing goes into `src.skipped`, so report.md doesn't say the council data is missing. | Return the skipped reasons with the credits and add them to `src.skipped`. |
| A3 | medium | fetch/council.py:385-419 | ArcGIS paging loops forever when a server ignores `resultOffset` and keeps returning `exceededTransferLimit`. Verified with a fake server. | Stop when a page repeats the previous page's object ids, or after a maximum page count. Send `orderByFields=OBJECTID`. |
| A4 | medium | pipeline.py:329-336, fetch/elevation.py:113-126, 209-215 | The earlier fix catches only `RuntimeError` from `fetch_dem`. A network error crashes the whole build (`requests.ConnectionError` or `HTTPError` from the STAC getter, `RasterioIOError` from a COG read). The STAC getter has no retry. | Also catch `requests.RequestException` and `RasterioError`/`OSError`. Use `request_with_retry` in `_json_getter`. |
| A5 | medium | fetch/lidar.py:242, pipeline.py:346-352 | All datasets' tiles share one folder, keyed by file name. LINZ names hold only sheet, year and tile (`CL2_CE17_2021_1000_2818.laz`), and NZ21_Dunedin and NZ21_OtagoCC both use `CE17_2021`. After a dataset change, `download()` finds the old dataset's tile and reuses it. `--refresh` keeps `*.laz` too. | Store tiles under `lidar/<dataset>/`, or prefix the file name with the dataset. |
| A6 | medium | fetch/basemaps.py:54, 206; aids.py:49, 61-72 | Aerial imagery is always 0.3 m and the property template always 0.5 m, whatever the map scale. Forest 1:15000 A3: 7968 tiles, a 1.57 GB uint8 mosaic, a 0.9 GB RGBA template. Forest 1:15000 A2: 3.2 GB plus 1.9 GB. | Scale both resolutions with the map, e.g. `target_res = scale / 13000`, about 0.3 m at 1:4000 and 1.2 m at 1:15000. Write the mosaic in windows. |
| A7 | medium | cli.py:406-415 | `calibrate` scores over `area.bbox`, not the printed frame. For point-mode areas and areas cut to the paper, part of the bbox lies outside the frame: 45 % for obhs and bayfield. The built map is empty there and counts as background, which drags down accuracy and kappa. | Clip the region to `frame_polygon(area)`. Mask cells outside it out of the confusion matrix, or at least intersect with the frame's bounds. |
| A8 | low | fetch/osm.py:164-168, 188 | With `retries=0` (every Overpass endpoint) or on the last attempt, a 429 with `Retry-After` sleeps up to 120 s and then gives up anyway. Worst case is 12 such waits, about 24 min, before failing. | Sleep for Retry-After only when another attempt follows. |
| A9 | low | fetch/osm.py:293-295 | `make_valid` on a closed way with a spike gives a GeometryCollection (Polygon + LineString), which goes into the `polygons` layer. Verified. None of the current caches has one. | Keep only the polygonal parts (`shapely.get_parts` filtered to Polygon), or skip the element. |
| A10 | low | fetch/elevation.py:110-126, pipeline.py:327 | `catalog.json` and the collection JSONs are cached under `stac/`, which survives extent changes. A LINZ survey published later is never used unless `--refresh`. The docstring "STAC files never change in place" is wrong for catalog and collections. | Re-fetch catalog.json when it is older than about 7 days. Item JSONs can stay cached. |
| A11 | low | fetch/lidar.py:181-188 | An area with no `lidar.dataset` asks the catalogue on every build. When it is offline the build fails, even with `dataset.json` and all tiles cached. | When the catalogue fails, fall back to good cached metadata whatever the dataset name. |
| A12 | low | fetch/topo50.py:82-89 | `export_topo50` deletes the previous export before fetching. A network failure leaves no export at all. | Fetch first, then delete and write. |
| A13 | low | cli.py:381-401, calibrate/ocd_reader.py:68-74 | OCAD files with grid id 1000 fail with "pass crs= explicitly", but the CLI has no `--crs`. `PortChalmersOCAD12.ocd` has NZTM offsets and reads correctly with `crs="EPSG:2193"`, but can't be scored from the CLI. | Add a `--crs` option and pass it to `read_map`. |
| A14 | low | web/picker.py:267-288 | `existing_areas` doesn't catch `yaml.YAMLError` or `TypeError`, and `councils()` catches nothing. One bad file in `areas/` or `config/council/` makes `/api/areas` return 500, so the page shows no areas and no council list. | Catch `Exception` per file and log it. |
| A15 | low | fetch/council.py:351-375 | WFS (GeoServer) layers are not paged. A server `maxFeatures` cap truncates them silently. Only `codc notable_trees` uses WFS today. | Page with `startIndex`/`count` (WFS 2.0), or warn when the count equals a round cap. |
| A16 | low | fetch/lds.py:95-99 | LDS paging stops at the first page shorter than 1000 and sends no `sortBy`. A server cap below 1000 would truncate silently. No problem seen in the cached data. | Stop on `numberReturned`/`numberMatched`. Add `sortBy`. |
| A17 | low | web/picker.html:241-275, 278-305 | `fit()` and `framePoint()` are async and can resolve out of order, especially while the declination lookup is pending. The last reply wins, so `current.bbox` or `frame_mm` can come from an older rectangle or setting, and Save writes that. | Tag each request with a counter and ignore stale replies, as `lidar()` already does. |
| A18 | low | web/picker.py:116-118 | `width_mm` and `height_mm` are only capped from above. Zero falls back to the full paper, but negative values give an inverted frame, and save then fails with a confusing message. | Reject values below about 20 mm and non-finite values. |
| A19 | low | web/picker.py:446-448 | The tile proxy echoes upstream status codes, including 204, with a JSON body. A 204 must not have a body, so keep-alive connections can break. | Map non-200 replies to 404 or 502 with a body. |
| A20 | low | web/picker.html:326-341 | `councilFor` is set before the lookup, so a failed district lookup is never retried for that place. The manual council choice is also overwritten whenever the centre moves to a new 0.01° cell (about 1 km), not a new district as the comment says. | Set `councilFor` after success. Keep the manual choice while the district is unchanged. |
| A21 | low | web/picker.py:238-241, fetch/lidar.py:56-84 | While OpenTopography is down, Save stays disabled until `query_catalog` gives up: 4 attempts × 60 s timeout plus 65 s backoff, about 5 min. | Pass `retries=0` and a short timeout from the picker. |
| A22 | low | tools.py:278-282, cli.py:438-442 | `doctor` says "set X in .env" when X is already set to a path that doesn't exist. The OOM purpose text names only ISSprOM, though forest maps need the ISOM sets. | Say "X points to a missing path". Update the purpose text. |

Counts: 0 high, 7 medium, 15 low.

## Medium findings

**A1 Council cache ignores config edits.** `fetch_all` stamps the council cache with
`{"extent", "council": [names]}`, and `_fetch_one` reuses `council/<config>-<layer>.geojson`
whenever it exists. Scenario: add `height_field: HEIGHT` to a DCC layer and add `HEIGHT` to its
`fields`, or fix a wrong `where` clause, then rebuild. The cached GeoJSON lacks the new column.
`_annotate` checks `layer.height_field in frame.columns` and quietly writes no `height_m`, or the
old filter stays in force. Nothing tells the user to run `--refresh`. Class mappings are applied
at annotate time, so those edits do take effect. Only query-side settings are stale.

**A2 A failed council is missing from the report.** `fetch_councils` catches every exception per
config and only logs it. The pipeline's `try/except` around it fires only for `load_council`
errors. Scenario: the DCC ArcGIS server is down during a build of an area with
`council: dcc,uoo`. UoO data is fetched, DCC is skipped with a console warning, and report.md's
"skipped" list is empty. A picker build hides the warning in `build.log`. The map has no garden
beds, street trees or park fences, and nothing in the report says why.

**A3 ArcGIS paging can loop forever.** `_query` requests the next page while
`exceededTransferLimit` is true and the page is non-empty. Some servers ignore `resultOffset`:
pre-10.3 ArcGIS, and some hosted views with `supportsPagination: false`. They return the same
first page with the flag set every time. A fake server doing exactly that made `_query` issue
request after request with an ever-larger offset (stopped at 5). In a real build the feature list
grows until memory runs out, and the build hangs with no error. The dedupe in `_annotate` ("some
servers repeat a feature many times") suggests repeated pages have already been seen.

**A4 A DEM network error still aborts lidar builds.** The previous review's W4 fix wraps
`fetch_dem` in `except RuntimeError`, which covers "no survey covers this area". But
`_json_getter` calls `http.get(...).raise_for_status()` with no retry, and `_read_into` opens COGs
through `/vsicurl/`. A dropped connection raises `requests.ConnectionError`, an S3 5xx raises
`HTTPError`, and a COG read failure raises `RasterioIOError`. None of these is a `RuntimeError`,
so a first build of a lidar area on a flaky connection fails outright. Contours and cliffs come
from the point cloud and don't need the DEM.

**A5 Lidar tiles from different datasets collide.** Tiles are saved as
`lidar/<last URL segment>`, and `download()` skips any file that exists. Cached names are
`CL2_<sheet>_<year>_1000_<tile>.laz`. bayfield (NZ21_Dunedin) and piggies (NZ21_OtagoCC) both
have `CL2_CE17_2021_1000_*`, so two 2021 surveys over the same sheet can produce the same name for
different point clouds. When an area's `lidar.dataset` changes, `cache_for` keeps `*.laz`, even on
`--refresh`, by design ("a tile never changes for its name"). The new dataset's tiles are then
silently the old dataset's wherever the names match. The terrain then mixes surveys, and the
credits name the wrong one.

**A6 Raster resolution doesn't scale with the map.** `TARGET_RES_M = 0.3` was chosen for
1:4000. Forest maps reuse it: the code above computed these numbers from the cached
`NZTM2000Quad.json` with a full-paper frame at 26° declination. At 1:15000 A3 the fetch extent is
7.3 × 6.2 km: 7968 tiles and a 1.57 GB `uint8` mosaic held in memory, then a JPEG GeoTIFF of the
same size. At 1:15000 A2 it is 16422 tiles and 3.2 GB. `property_template` adds a 4-band array at
0.5 m: 0.9 GB for A3 and 1.9 GB for A2. Under WSL's default memory limit this risks the process
being killed, and the first fetch takes a long time. A 1:15000 template doesn't need 0.3 m pixels.

**A7 Calibration scores cells outside the printed map.** The region is
`overlap(ref, built) ∩ area.bbox`. For a point-mode area the bbox is the envelope of the rotated
frame. For an area cut to paper, the bbox is larger than the frame. The built map holds nothing
outside the frame, so those cells rasterise as the background class (forest), while the reference
holds real classes. Measured: 45 % of the obhs and bayfield bboxes lies outside their frames. The
forest NDVD thresholds were tuned with this tool. Waikaia and piggies are draw-mode areas with 0 %
outside, so the published thresholds are unaffected. Any point-mode calibration would be
systematically biased.

## Low-risk simplifications

1. Delete `fetch_council` (singular). Only tests use it, and it duplicates `fetch_councils`.
2. Delete `extent.data_extent`. It has no caller in `src/`.
3. `fetch_osm`: `frames` always has 3 keys, so `if frames:` is always true. Drop the `else`
   branch.
4. `osm._AREA_KEYS`: `railway` and `waterway` can never match there, because
   `_AREA_ONLY_VALUES` handles those keys first. Remove them from `_AREA_KEYS`.
5. Move `request_with_retry` and `Sleep` from `fetch/osm.py` to `cache.py` (or `fetch/http.py`).
   lidar, lds, council and basemaps import them from the OSM module today.
6. `council._fetch_one`: use `atomic_write_json` instead of the hand-rolled `.part` +
   `replace`.
7. One helper for "GeoJSON features to a GeoDataFrame, or an empty NZTM frame". It is duplicated
   in `council._fetch_one` and `lds.fetch_lds_layer`.
8. `_lds_key()` and `_basemaps_key()` call `load_dotenv` on every call, but the CLI callback
   already loads `.env`. Read the environment only.
9. `elevation._json_getter`: use `request_with_retry`. This removes the only unretried HTTP call
   in the fetchers and covers half of A4.
10. One paging helper for ArcGIS and LDS, with a stop on `numberMatched` and a guard against
    repeated pages. This fixes A3 and A16 in one place.

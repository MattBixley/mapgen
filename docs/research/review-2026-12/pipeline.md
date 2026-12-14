# mapgen review: fetch / terrain / omap / pipeline / cli / picker

Scope: src/mapgen/{fetch,terrain,omap}/, pipeline.py, cli.py, area.py, cache.py, web/picker.{py,html}, config/, areas/.
Baseline: `uv run mypy` clean (64 files); `uv run pytest` 203 passed. No repo files modified.
Every finding below was checked against the code; the ones marked "(verified)" were reproduced with a script.

Checked and found correct (no finding): georef math (to_map/to_ground are exact inverses of OOM's
`P_ref + R(-g) S(s,-s) map`), grivation sign (decl - convergence; convergence +1.79 deg at Dunedin
verified numerically against a projected true-north bearing), y-down 1/1000 mm, combined scale factor
written as `grid_scale_factor`, paper rotation (`ccw + grivation`), surround text rotation, basemaps
crop/transform and .tfw (pixel centre), pullauta .pgw reader (centre -> corner), dem_to_xyz (cell
centres), hillshade/slope gradient signs, LDS/Basemaps keys kept out of errors by `request_with_retry`,
`download()` .part + os.replace, picker bound to 127.0.0.1, `_save` name regex blocks `/` and `..`.

---

## 1. Picker tile proxy leaks LINZ_BASEMAPS_KEY into the log and the HTTP response
- **Where:** src/mapgen/web/picker.py:345 (call), :301-303 (handler)
- **Severity:** bug (secret leak)
- **What:** `_tile` calls `self.http.get(BASEMAPS_URL..., params={"api": key})` directly, not through
  `request_with_retry`. On a connection/SSL/proxy error, requests raises `ConnectionError` whose text
  contains the full URL with the query string. `do_GET` then does
  `log.warning("GET %s failed: %s", path, err)` and `self._json({"error": str(err)}, 500)`.
- **Failure scenario (verified):** Wi-Fi drops or basemaps.linz.govt.nz is unreachable while the map is
  panned. Reproduced: `requests.get(url, params={'api': 'DUMMYKEY'})` against a closed port raises
  `ConnectionError ... Max retries exceeded with url: /v1/tiles/x.webp?api=DUMMYKEY`. The key is printed
  to the terminal at WARNING (the default level, so the user sees it) and returned in the JSON body to the page.
- **Fix:** wrap the upstream call:
  `except requests.RequestException as exc: self._json({"error": f"basemaps: {type(exc).__name__}"}, 502); return`
  (or reuse `request_with_retry(..., retries=0)`). Do this before the generic handler runs.

## 2. Picker server has no Origin/Host check: any web page can save areas and start builds (CSRF / DNS rebinding)
- **Where:** src/mapgen/web/picker.py:281-286, :305-329
- **Severity:** risk (security)
- **What:** POST handlers accept any body regardless of Content-Type, Origin or Host. A cross-site
  `fetch("http://127.0.0.1:8765/api/save", {method:"POST", mode:"no-cors", body: JSON.stringify({...overwrite:true})})`
  is a "simple" request (text/plain, no preflight) and is processed. DNS rebinding also works for GET
  `/tiles/...` (the attacker uses the user's Basemaps key), because Host is never checked.
- **Failure scenario:** while `mapgen pick` runs, any other open tab can overwrite `areas/obhs.yaml` with a
  different bbox or declination, or start repeated `mapgen build` subprocesses (see finding 3).
- **Fix:** in `do_POST`/`do_GET`, reject requests whose `Host` is not `127.0.0.1:<port>`/`localhost:<port>`
  and whose `Origin` (if present) is not the same origin. Require `Content-Type: application/json` on POST
  (that forces a CORS preflight that the server never answers).

## 3. `/api/build` takes an unvalidated area name: path traversal on the log file and argv injection
- **Where:** src/mapgen/web/picker.py:321 -> :238-249
- **Severity:** bug (security, low impact locally, real with finding 2)
- **What:** `_save` checks `NAME_RE`, but `/api/build` passes `str(req["name"])` straight to
  `BuildJob.start`, which does `out = Path("output") / area; out.mkdir(parents=True); open(out/"build.log","wb")`
  and puts `area` on the subprocess argv.
- **Failure scenario:** `{"name": "../../..<home>/somedir"}` creates that directory and truncates or
  creates `build.log` in it. An absolute name (`"/tmp/x"`) replaces the `output` prefix entirely
  (`Path("output") / "/tmp/x" == "/tmp/x"`). A name that starts with `-` is parsed by Typer as an option.
  A name with a suffix (e.g. `"/path/evil.yaml"`) makes `load_area` load an arbitrary YAML file.
- **Fix:** validate with `NAME_RE.fullmatch(name)` and require `(areas_dir / f"{name}.yaml").is_file()`
  before `start`. Add `"--"` before the positional argument in `cmd`.

## 4. Picker point mode: a custom frame width/height does not match the frame the build draws
- **Where:** src/mapgen/web/picker.py:60-92 (`frame_for`) vs src/mapgen/omap/surround.py:57-71 (`frame_rect_um`)
- **Severity:** bug (picker frame != build frame)
- **What:** `frame_for` saves the bbox as the ground envelope of the rotated W x H paper frame. The build
  then takes the paper-aligned box around that envelope, which is W + H*sin(2*grivation) wide and
  H + W*sin(2*grivation) tall, and only cuts it back to the full usable paper. That round trip is exact
  only when W and H are already the paper maximum. The docstring at :63-64 says "the build's frame ...
  matches it", which is true only for full-paper frames.
- **Failure scenario (verified):** a point-mode frame with width 200 mm and height 150 mm on A3 at 1:4000
  (Dunedin, decl 26.4) shows 200 x 150 mm in the picker; `mapgen build` draws 313 x 261 mm. The map
  shows ground the user never chose, and the frame, north lines, title and clipping all differ.
- **Fix:** store the intended frame explicitly. Option A: add `frame_mm: [w, h]` (and optionally
  `centre`) to the area YAML; have `frame_rect_um` use it when present. Option B: in point mode, save the
  bbox as the box whose paper-aligned envelope equals the frame. That is impossible in general for a
  rotated rectangle, so A is the real fix.

## 5. Every point-mode area logs a false "area is larger than the paper" warning
- **Where:** src/mapgen/omap/surround.py:86-91, :120-128; bbox from picker.py:84
- **Severity:** inconsistency
- **What:** the same envelope inflation means `fits_paper()` is always False for bboxes saved by
  `frame_for`, even when the frame is exactly the paper size.
- **Failure scenario (verified):** for `bayfield` and `obhs`, `fits_paper` is False and
  `frame_size_mm` is (400, 261). Each build warns "map cut to a 400 x 261 mm frame", which trains the user
  to ignore the warning when a drawn area really is cut. The buffered fetch bbox is also about 40% larger
  than needed (extra lidar, imagery and DEM).
- **Fix:** follows from finding 4 (an explicit frame). Short term: skip the warning when the cut frame
  equals the usable paper.

## 6. Caches are keyed by area name and never invalidated on a bbox change; no force flag reaches the CLI
- **Where:** fetch/osm.py:347-352 (overpass.json), fetch/lds.py:370-375 (layer-*.geojson),
  fetch/council.py:422-428, fetch/basemaps.py:193-195 (aerial.tif), fetch/elevation.py:246-248
  (dem.tif/dsm.tif), fetch/topo50.py:54-59, cli.py:31-68 (no `--force`/`--refresh`)
- **Severity:** bug
- **What:** only `points.laz` (terrain/lastools.py:234-239, recipe includes bbox), pullauta (laz
  size/mtime) and `nir.tif` (landcover.py:358-361, grid check) notice a bbox change. Every other source
  is reused as is. Every fetcher has a `force=` parameter, but nothing in cli.py, pipeline.py or
  picker.py passes it.
- **Failure scenario:** the user re-picks `obhs` with "overwrite" ticked and moves the area 500 m (the
  picker explicitly supports this), then builds. Lidar is re-clipped to the new bbox, so contours,
  cliffs and green cover the new area. OSM, buildings, council data, aerial, DEM, DSM, hillshade and
  landcover still cover the old area, so half the map has contours but no roads or buildings, the
  aerial template is offset, and `derive_landcover` runs on the old DEM grid. Nothing warns.
- **Fix:** write a `bbox.json` stamp (buffered bbox plus source parameters) next to each cached product
  and refetch on mismatch, like `prepare_points` does. Alternatively key the cache dir by a bbox hash.
  Add `--refresh [osm|lds|council|aerial|dem|all]` to `fetch`/`build`, wired to the existing `force=`.

## 7. Stale layers survive in lds.gpkg and council.gpkg and are classified
- **Where:** fetch/lds.py:384-385, fetch/council.py:419-435; consumed by pipeline.py:281-293 (iterates *all* layers)
- **Severity:** bug
- **What:** both GeoPackages are only ever appended to or overwritten per layer, never unlinked (unlike
  osm.gpkg at osm.py:356 and terrain.gpkg at dxf.py:364). `classify_sources` reads every layer it finds.
- **Failure scenarios:** (a) an area switches council (re-picked across a district boundary, or the YAML
  is edited from `dcc` to `qldc`). DCC's `street_trees`, `park_areas` and `park_lines` stay in council.gpkg
  next to QLDC's layers and are classified into the map. (b) A layer is removed or renamed in
  config/lds_layers.yaml, and the old layer is still classified. (c) An extra LDS layer fetch fails
  (pipeline.py:187-190 logs and continues), and the previous run's copy of that layer (possibly for an
  old bbox) is used silently.
- **Fix:** build each GeoPackage fresh per run: write to `lds.part.gpkg`/`council.part.gpkg` and
  `os.replace` at the end. For LDS, delete the layer when its fetch fails.

## 8. Picker can save the placeholder text "checking OpenTopography…" as the lidar dataset
- **Where:** src/mapgen/web/picker.html:320 (placeholder `<option>` without `value`), :336 (save), :349 (build)
- **Severity:** bug
- **What:** while the lidar lookup runs, the select holds `<option>checking OpenTopography…</option>`.
  An option with no `value` attribute uses its text as its value, so `$("lidar").value` is non-empty.
- **Failure scenario:** the user draws an area and clicks Save before `/api/lidar` returns (it is slow).
  The YAML gets `lidar: {source: opentopography, dataset: "checking OpenTopography…"}`.
  `choose_dataset` returns a stub for an unknown name (lidar.py:94-98), and the build fails with a 404
  on `.../checking OpenTopography…/..._TileIndex.zip`. The Build button also sends `lidar: true`.
- **Fix:** `<option value="" disabled>checking…</option>`, and disable Save until the lookup settles.

## 9. Clearing the declination box at the same location saves declination 0
- **Where:** src/mapgen/web/picker.html:146-155, :290, :234/:264/:335; server picker.py:72, :125, :162
- **Severity:** bug
- **What:** when the field is emptied, the change handler drops `dataset.auto` and calls refresh.
  `ensureDeclination` treats `""` as auto but skips the lookup because `declFor === key`, so the field
  stays empty. `+""` is 0, which is sent to `/api/fit` and `/api/frame` and saved as `declination_deg: 0.0`.
  The server accepts 0 (and also defaults a missing declination to 0.0 in frame_for/fit_for).
- **Failure scenario:** the user types a declination by mind, then clears it expecting "looked up". The
  map is built with magnetic north 25-26 deg wrong. Only the small "Rotation" stat hints at it.
- **Fix:** in the change handler, `if (value === "") declFor = null;`. On the server, require
  `declination` in fit/frame/save (no 0.0 default) and reject blank or non-finite values.

## 10. `contour_interval_m` that is not a multiple of 2.5 silently drops most contours
- **Where:** pipeline.py:257-267 (`on_interval`), config/pullauta-sprint.ini:59 (`contour_interval=2.5` fixed), picker.html:78 (step 0.5)
- **Severity:** bug
- **What:** pullauta always makes 2.5 m contours. `on_interval` keeps only heights that are whole
  multiples of the area interval, so any interval that is not a multiple of 2.5 keeps just the common
  multiples. Index contours stay at every 12.5 m from the ini.
- **Failure scenario (verified):** heights 100-112.5 every 2.5 m: interval 2.0 keeps only 100 and 110
  (one line per 10 m); interval 1.0 keeps 100, 105, 110. The picker offers any 0.5 step, and
  area_from_dict accepts any float. The map's real interval then differs from the YAML with no warning.
- **Fix:** validate in `Area.__post_init__` that `contour_interval_m / 2.5` is an integer (or write the
  interval and `indexcontours = 5 * interval` into a per-run copy of the ini before `run_pullauta`).
  Restrict the picker input to 2.5 and 5.

## 11. Lidar area aborts the whole build if the LINZ 1 m DEM is missing, though lidar terrain does not need it
- **Where:** pipeline.py:204-210
- **Severity:** inconsistency (fallback gives no output instead of partial output)
- **What:** `if lidar_terrain: raise`. The DEM only feeds hillshade, steepness, relief and landcover.
  Contours and cliffs come from the point cloud.
- **Failure scenario:** a new lidar survey is on OpenTopography before LINZ publishes the matching
  nz-elevation DEM (or the STAC catalogue is down). `mapgen build` fails outright instead of making a
  map without the DEM templates.
- **Fix:** warn and set `dem = None` for lidar areas too. Run the pullauta/lidar branch regardless,
  and skip only the DEM-derived templates and landcover.

## 12. `_landcover` swallows every exception, including programming errors
- **Where:** pipeline.py:157-164
- **Severity:** risk
- **What:** `except Exception` turns a TypeError or IndexError in `derive_landcover`/`classify`, a DSM
  network outage and "no DSM here" into one WARNING line. The build report (report.md) says nothing,
  and the green/paved/barrier layers are silently missing.
- **Failure scenario:** a refactor breaks `spectral_layers`. Every map builds "successfully" with no
  landcover and no lidar barriers (`detect_barriers` needs landcover_tif), and CI is green.
- **Fix:** catch only the expected cases (`RuntimeError` for "no coverage", `requests.RequestException`,
  `rasterio.errors.RasterioError`). Record the reason in Sources and print it in report.md.

## 13. fetch_lidar always queries the OpenTopography catalogue, even with a named dataset and cached tiles
- **Where:** fetch/lidar.py:142-146
- **Severity:** inconsistency
- **What:** `query_catalog` runs on every build without a retry, and `raise_for_status` aborts the build.
  With an unknown/stub dataset, `dataset.json` is overwritten with empty metadata. The credit then
  reads "Lidar : OpenTopography / Toitū Te Whenua LINZ, via OpenTopography" (pipeline.py:126-132).
- **Failure scenario:** OpenTopography's portal API is down or offline. A rebuild after a rules change
  fails even though every tile is cached locally.
- **Fix:** if `area.lidar.dataset` is set and `dataset.json` already names it, skip the catalogue.
  Otherwise wrap the call in `request_with_retry`, and do not overwrite good metadata with a stub.

## 14. Area YAML comment injection from title / frame_note / date_note
- **Where:** src/mapgen/web/picker.py:171-175
- **Severity:** risk
- **What:** the values are json-escaped, but the three comment lines interpolate raw strings. `area_from_dict(data)`
  validates the dict, not the text that is written.
- **Failure scenario (verified):** `frame_note: "x\ncouncil: dcc\nbuffer_m: 5000"` writes a file
  that loads with `council: dcc` (never validated). A title with a newline yields `Bay: made with ...`
  as an extra key. Through finding 2, a foreign page controls these fields.
- **Fix:** strip `\r\n` from comment values (or json.dumps them), and validate with
  `area_from_dict(yaml.safe_load(text))` on the final text.

## 15. NAME_RE accepts a trailing newline
- **Where:** src/mapgen/web/picker.py:43, :150
- **Severity:** nit
- **What:** `$` matches before a final `\n`. Verified: `NAME_RE.match("ab\n")` is truthy. This writes `areas/ab\n.yaml`.
- **Fix:** `NAME_RE.fullmatch(name)` (or `\Z`).

## 16. Symbol-set lookup silently falls back to another scale
- **Where:** src/mapgen/omap/symbols.py:237-242 (called from pipeline.py:376)
- **Severity:** risk
- **What:** if `<dir>/<scale>/ISSprOM*_<scale>.omap` is missing, it takes the last ISSprOM*.omap found
  anywhere (e.g. the 4000 set) with no log line.
- **Failure scenario:** `areas/bethunes.yaml` is `map: sprint, scale: 10000`. Unless a 10000 ISSprOM set
  exists, the 1:4000 set is used at 1:10000. The symbol and north-line spacing come from a set made
  for another scale, and nothing says so.
- **Fix:** log a warning naming the file picked when it falls back, or raise unless the scale matches.
  Have the picker refuse sprint at non-ISSprOM scales (or switch `map`).

## 17. Non-atomic cache writes that poison later runs
- **Where:** fetch/elevation.py:122-123 (STAC JSON), fetch/basemaps.py:140 (NZTM2000Quad.json), fetch/elevation.py:309 (dem.json after dem.tif)
- **Severity:** risk
- **What:** `path.write_text(json.dumps(...))` straight to the cache path. Ctrl+C or a full disk
  mid-write leaves truncated JSON that is "cached" for good. Every later `fetch_dem`/`fetch_aerial`
  then fails in `json.loads` until the user finds and deletes the file. A crash between dem.tif and
  dem.json leaves the credit falling back to the generic text.
- **Fix:** write to `*.part` and `os.replace` (the pattern already used for tiles and geojson).

## 18. Small items (nits)
- picker.py:345: `PickerHandler.http` is one `requests.Session` shared by all ThreadingHTTPServer threads.
  Sessions are not documented thread-safe; use one per thread or a lock.
- picker.html:323: OpenTopography dataset names and dates go into `innerHTML` unescaped (remote data).
  Use `textContent`/`new Option()`.
- surround.py:50: an unknown `paper` (e.g. "A5") silently uses A3 sizes. area_from_dict does not
  validate paper. Validate against PAPER_MM in `Area.__post_init__`.
- pipeline.py:373-377: `build()` fetches everything (minutes of downloads, lidar, pullauta) before
  `georef_for_area` raises on a missing `declination_deg`. Validate first.
- landcover.py:478-479 and barriers.py:174: `int(row)`/`int(col)` truncate toward zero, so points up to
  1 px outside the top/left edge read pixel 0. Use `math.floor`.
- fetch/council.py:395: `resp.json()` is not guarded (an HTML error page with a 200 raises a bare
  JSONDecodeError, unlike `_query_wfs`). `_query_wfs` does not page, so a GeoServer maxFeatures cap
  truncates silently.
- fetch/osm.py:162-165: `Retry-After` is honoured without a cap. A server saying 3600 stalls the build
  for an hour per attempt.
- areas/hwb.yaml: in Dunedin City but no `council: dcc` (made before the auto council pick).
  areas/cromwell-test.yaml has no council although config/council/codc.yaml covers Central Otago.

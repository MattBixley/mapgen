# mapgen review, December 2026

A full review of the code, the built maps, other orienteering pipelines and
New Zealand data sources, after seven maps (obhs, bayfield, otago-campus,
cromwell-test, bethunes, hwb, mac).

| Report | Scope |
|---|---|
| [features.md](features.md) | Rules and feature stage: classify, private land, merge, clean, compliance, gap fill |
| [pipeline.md](pipeline.md) | Fetch, terrain, .omap writer, georeferencing, pipeline, CLI, picker |
| [outputs.md](outputs.md) | The seven built maps: settings, counts, anomalies, unmapped tags |
| [pipelines-research.md](pipelines-research.md) | About 18 other pipelines and papers, with settings (notes-A/B/C.md hold the per-source notes) |
| [nz-sources.md](nz-sources.md) | NZ data not used yet, with verified endpoints and council YAML drafts |

Each finding in those reports has file:line, a failure scenario and a fix.

## What is sound

- **Georeferencing is correct.** The grivation sign, map/ground inverses,
  y-down 1/1000 mm coordinates, scale factor, world files and template georef
  all check out numerically.
- **The .omap files are well formed.** In every map, scale, declination and
  reference point match the area file, and every object's symbol resolves.
- **Declinations are right** for each location.
- **The tests pass** (203), and mypy and ruff are clean.

## 1. Fix now: security (picker)

The picker is a local web server. Any web page open in the same browser can
reach it.

| # | Problem | Where |
|---|---|---|
| S1 | A failed aerial tile request puts the URL, including the LINZ Basemaps key, in the terminal log and in the JSON sent back to the page | web/picker.py tile proxy |
| S2 | No Origin/Host check: a cross-site POST or DNS rebinding can overwrite area files or start builds | web/picker.py do_POST |
| S3 | The `/api/build` name is not validated: path traversal for build.log, and option injection into the subprocess | web/picker.py build route, BuildJob |
| S4 | Newlines in title or notes inject YAML keys; `NAME_RE` with `$` accepts a trailing newline | web/picker.py area_yaml |

## 2. Fix next: errors visible on the maps

| # | Problem | Effect | Where |
|---|---|---|---|
| M1 | Landcover has no water class, and OSM coastline and bay are dropped | bayfield shows 33 ha of Otago Harbour as **paved** (501.5) | terrain/landcover.py, rules |
| M2 | Data is fetched for bbox + 100 m, but the magnetic-north frame's corners reach further | Corners have no contours, greens or walls (mac 24 %, bethunes 27 %) | pipeline fetch extent vs surround frame |
| M3 | OSM park, common and recreation_ground become 401 site-wide and count as "mapped" | Lidar tree canopy inside parks is lost | rules:169, merge.py |
| M4 | Lidar cliffs within 15 m of a building become 513.2 before duplicate removal | Duplicate retaining walls along building edges and OSM walls | barriers.py, clean.py |
| M5 | Buildings merged by `merge_touching` take the union of all buildings' tags and flags | A flag on one building spreads to all of them | clean.py:91-97 |
| M6 | Gap fill uses 406 for shrub, landcover uses 408, and pullauta builds re-add the shrub that was removed on purpose | Inconsistent greens | gaps.py:45 vs landcover.py |
| M7 | The track and unpaved rule order means a track with a surface tag never reaches 505.2 | Wrong track symbol | rules:95-100 |
| M8 | `highway=corridor` and indoor, tunnel or level paths are mapped | Paths drawn across campus buildings | rules:97 |
| M9 | The pullauta sidewalk, crossing and driveway lines are not filtered | Extra 501.6 lines beside every street | rules (OSM) |
| M10 | A contour interval that is not a multiple of 2.5 silently drops contours | A 2 m interval keeps only the 10 m lines | pipeline, pullauta ini |

## 3. Fix next: workflow and consistency

- **W1 Stale caches.** Caches are keyed by area name, and there is no
  `--refresh`. A redrawn area mixes new contours with old OSM, buildings and
  imagery. `lds.gpkg` and `council.gpkg` keep stale layers.
  Fix: store the bbox with each cache and refetch when it changes; add
  `mapgen build --refresh`.
- **W2 Point-mode frames.** A frame smaller than the paper does not match the
  build (200×150 mm becomes 313×261 mm). bayfield and obhs carry a false
  "larger than paper" warning.
- **W3 Picker.** Saving while the lidar lookup is running writes the text
  "checking OpenTopography…" as the dataset. Clearing the declination saves 0.
- **W4 Pipeline.**
  - A lidar area aborts the build if the LINZ DEM is missing, though lidar
    doesn't need it.
  - The landcover step hides errors and the report doesn't say it was
    skipped.
  - The OpenTopography catalogue is queried on every build with no retry, so
    an offline rebuild fails.
- **W5 Scale.**
  - bethunes is a sprint map at 1:10000 with 5 m contours. ISSprOM is
    1:3000/1:4000 only, and the build silently used another scale's symbol
    set.
  - Some cleanup distances are fixed at 1:4000 values.
- **W6 Warnings in every build.** `landcover.py` reads `lds.gpkg` without
  `layer="buildings"`. The NotGeoreferencedWarning on the pullauta PNG is
  harmless; silence it.
- **W7 Writes.** Non-atomic JSON cache writes (elevation, basemaps): a
  partial file breaks later builds.
- **W8 Rules can't report gaps.** Every layer ends in a catch-all drop, so
  "Unmapped source features" is always empty. Make the catch-alls count what
  they catch.

### The maps themselves

- Only **mac** is built on the current pipeline. The other six predate the
  council change.
- **hwb** has no `council: dcc`, and **cromwell-test** has no `council: codc`.
- **otago-campus** really is cut by A3: 86 % of its bbox fits.
- **mac** is missing `aerial.tif` in its output folder.
- **bethunes.omap** was saved in Mapper after the build, so it holds absolute
  template paths. Don't rebuild over it without a backup.

## 4. Add: rules for common features with none

From the cached data of all maps (only a catch-all rule reaches these today):

- **OSM:** `man_made=bridge` 37, `waterway=weir` 32, `natural=shrub` 77,
  `leisure=picnic_table` 52, `man_made=pier` 16, `natural=shingle` 12,
  `man_made=planter` 10, `golf=green` 9, `natural=tree_row` 9,
  `man_made=embankment`, outdoor `leisure=swimming_pool`, `natural=coastline`
  and `natural=bay`.
- **DCC values:** Barriers & Bollards 64, Gates 40, Boardwalk 21, Retaining
  Wall 16, Softfall Surface 12, Steps 10, Pedestrian Bridge 7, Seawall 2.
- **New council classes these need:**
  - steps (532)
  - retaining_wall (513.2 or 515, chosen by height)
  - bollard
  - gate
  - bridge
  - boardwalk

## 5. Adopt from other pipelines

No open pipeline does automated ISSprOM sprint maps with lidar walls; mapgen
is ahead there. Worth taking:

1. **Vegetation density on a 1 m grid.**
   - NDVD = (V−G)/(V+G) on returns 0.2–2 m above ground, with thresholds
     −0.2 / 0.20 / 0.60 for 406/408/410 (Trier).
   - This replaces height-only shrub → green. pullauta's undergrowth uses
     18 m cells, too coarse for 1:4000.
2. **Calibrate against a real NZ club map.**
   - Read it with panmap (NZ-made, reads OCAD) and rasterise it to classes.
   - Score with kappa or F1, and tune thresholds as mapant-germany does.
   - This turns "more detail like Terje" into a number.
3. **Raster cleanup before vectorising** (cassini):
   - Opening and closing with growing kernels.
   - Remove islands and holes in nested class order.
   - Cut classes out of each other.
   - Then `shapely.coverage_simplify`.
4. **Robust density:** blur with a no-data mask (`blur(v·m)/blur(m)`), thin to
   0.5 m voxels, and treat cells with fewer than 8 pulses as no-data.
5. **Shelterbelts and tall hedges:** long, narrow canopy above the 2.5 m
   barrier cap. The ground-return share separates pine belts (405, flagged)
   from macrocarpa hedges (410/410.1).
6. **Lidar intensity template:** separates asphalt, concrete, grass and
   painted lines under canopy.
7. **pullauta ini (test first):** `groundboxsize=3`, `greendetectsize=2`,
   three green shades, `knolls=0.9`, cliff4 treated as impassable.
8. **Steep rock** (slope over 60° on a 0.5 m DEM) split into 205, 206 and 202.
9. **Startup check** that every rule's symbol exists in the symbol set.

## 6. Add: NZ data sources

| Rank | Source | Licence | Value |
|---|---|---|---|
| 1 | Christchurch City Council OpenData | CC BY 4.0 | 186k trees with height, gardens, hedges, turf, fences, retaining walls with height, stairs |
| 2 | University of Otago trees | not stated; ask | 1,813 campus trees where DCC stops |
| 3 | New Plymouth DC parks | CC BY 4.0 | turf, surfaces, gardens, trees, 217 retaining walls with height |
| 4 | Wellington CC trees + walls | unverified; ask | 13.9k trees, 4,455 (mostly retaining) walls |
| 5 | Tauranga CC parks | none; ask | trees, fences, retaining walls, steps, gardens, drains |
| 6 | Waitaki (Oamaru) | CC BY-NC 4.0 | park assets |
| 7 | Selwyn water races | not stated | 5.2k races (305/306) |
| 8 | LINZ urban aerial 7.5 cm (already in the keyless nz-imagery bucket) | CC BY 4.0 | sharper aerial template; pick a collection or epoch |
| 9 | Stats NZ Urban Rural 2026 | CC BY 4.0 | switch urban/rural rules |

Drafts for these councils' configs are in nz-sources.md. They need these code
changes:

- the new classes
- wall polygons converted to lines
- more than one config per district (DCC plus the University)

## Suggested order

1. Security S1–S4 (small, self-contained).
2. Map errors M1–M5, then W1 (refresh) and W6.
3. Rules from section 4, and rebuild all maps (back up bethunes.omap first).
4. The calibration harness against a real club map, then vegetation density
   (5.1–5.4) tuned with it.
5. New councils, starting with Christchurch.

## Status (2026-12-15)

Everything above was done on branch `integrate-review`:

- **Security:** S1–S4 fixed.
- **Map errors:** M1–M10 fixed. Water comes from both lidar and OSM coastline.
  The frame corners are fixed: data is fetched for the printed frame plus the
  buffer.
- **Workflow:** W1–W8 fixed, including cache manifests, `--refresh`, the
  point-mode `frame_mm`, atomic writes, and catch-alls that report what they
  catch.
- **New rules:** the OSM rules from section 4 are added, plus the DCC values
  and new council classes.
- **Ideas from other pipelines (section 5):**
  - 1 m lidar density greens.
  - Raster cleanup with `coverage_simplify`.
  - Masked blur and voxel thinning.
  - Shelterbelts.
  - Intensity template.
  - pullauta ini settings.
  - Steep rock.
  - Symbol existence tests.
  - Calibration harness: `mapgen calibrate`, see docs/CALIBRATION.md.
- **Section 6:** 14 more council and university configs. A district can now
  use several configs.
- **Map types:** `map: sprint` (ISSprOM 2019-2) or `map: forest`
  (ISOM 2017-2, 1:10000 or 1:15000), with their own rules and minimum
  sizes. bethunes is a 1:10000 forest map.

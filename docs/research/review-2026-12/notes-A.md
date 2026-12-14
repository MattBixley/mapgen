# Notes A: cassini, lidar-o, laz2omap (settings to compare against mapgen)

Retrieved 2026-12-14 with `gh api`. Raw downloads are in `<scratch>/dl/a/`. All paths below are relative to each repo's root.

| Repo | Licence | Language | What it outputs | Last push |
|---|---|---|---|---|
| https://github.com/NicoRio42/cassini | GPL-3.0 | Rust | PNG map tiles + **OCAD .ocd** export (no .omap) | 2026-12-12 |
| https://github.com/guiguoz/lidar-o | AGPL-3.0 | Python | **.omap** (OOM template injection), France-only (IGN LiDAR HD + BD TOPO + OSM) | 2026-11-18 |
| https://github.com/laz2omap/laz2omap | none on GitHub; app is PolyForm Noncommercial 1.0.0 | Python (source only in release zip) | .omap | 2026-12-11 (v5.63.1) |

Licence consequence: GPL and AGPL code cannot be copied into mapgen unless mapgen adopts a compatible licence. Reimplementing the ideas and reusing the numbers (thresholds are facts) is fine. laz2omap is non-commercial, see `docs/research/laz2omap_oom.md` A1.

---

## 1. cassini (NicoRio42), the engine behind mapant.fr

### Grids
- `src/constants.rs`: `DEM_BLOCK_SIZE = 0.5` m, `VEGETATION_BLOCK_SIZE = 1.0` m, `BUFFER = 200` m around each tile.
- DEM: mean Z of class-2 points per 0.5 m cell. Empty cells fall back to the 1 m block mean, then `fill_nodata` (100 cells).
  - `specs/plans/2026-11-25-dem-ign-and-vegetation-height.md`: at 6.24 ground pts/m², 83.4 % of 1 m cells have a ground point but only 59.7 % of 0.5 m cells. A 0.5 m DEM finds more cliffs.
- Contours and slopes:
  - The filled DEM is averaged 4×4 to `dem_2m_with_buffer.tif`, then contoured.
  - `src/dem.rs`: `CONTOUR_INTERVAL: f64 = 2.5`, which is half of a 5 m interval and gives the form-line candidates.
  - Slopes are computed at 0.5 m with Horn's method, in degrees, as `gdaldem slope` does.

### Vegetation (`src/lidar.rs`, `src/vegetation.rs`, `src/config.rs`)
- Points are first thinned into **0.5 m cubic voxels** (`VOXEL_SIZE = 0.5`). This removes density bias from overlapping flight lines, which is clever and cheap.
- The points are split into three layers, chosen by the `VegetationLayers` CLI enum `--vegetation-layers height|lidar-class`:
  - `lidar-class` uses ASPRS classes 3, 4 and 5 for low, medium and high.
  - `height` uses `VEGETATION_LAYER_HEIGHTS = [0.0, 1.0, 4.0, 30.0]`: low is 0 to 1 m, medium 1 to 4 m, high 4 to 30 m above the filled DEM. The bounds are `lower < h <= upper`.
- The rasters are 1 m cells of point counts (u8, nodata 255): `low_vegetation.tif`, `medium_vegetation.tif`, `high_vegetation.tif`.
- Config defaults in `src/config.rs` (`config.json`). The docs page `configuration-reference.mdx` is stale: it says 1 and 2.
  ```
  DEFAULT_YELLOW_THRESHOLD = 1.0
  DEFAULT_GREEN_THRESHOLD_1 = 2.0   // 406
  DEFAULT_GREEN_THRESHOLD_2 = 4.0   // 408
  DEFAULT_GREEN_THRESHOLD_3 = 6.0   // 410
  DEFAULT_LOW_VEGETATION_DENSITY_THRESHOLD = 1.0  // undergrowth 406/409 modes
  DEFAULT_CLIFF_THRESHOLD_1 = 60.  // degrees
  DEFAULT_CLIFF_THRESHOLD_2 = 60.
  DEFAULT_DPI_RESOLUTION = 600
  ```
- Classification (`VegetationRasters::densities`):
  - **Forest vs open.** A cell counts as high vegetation when `minimum_3_by_3(high_count) > yellow_threshold`, that is, every cell of the 3×3 neighbourhood has at least 2 thinned high points.
  - **Open land 403.** In the vector path, the open-land field is `distance_to_high_veg - OPEN_LAND_DISTANCE (2.0 m)`, capped at 100. Open land is therefore anything more than 2 m from canopy. This is "rough open" 403, not 401.
  - **Green.** The medium-layer count is Gaussian-blurred with `MEDIUM_DENSITY_BLUR_RADIUS = 2` cells (sigma = radius/2 = 1 m). In `--undergrowth merge` mode (the default the thresholds are tuned for), the blurred low-layer count is added. The result is compared with the thresholds: > 6 gives 410, > 4 gives 408, > 2 gives 406.
  - **Undergrowth.** The low layer is blurred with `LOW_DENSITY_BLUR_RADIUS = 4`. In `--undergrowth 406` mode it is OR-ed into 406. In `--undergrowth 409` mode it becomes 409 (walk, good visibility) when > 1.0.
  - **Nodata.** `NoDataHandling::Excluded` uses a normalised convolution, blur(values × mask) / blur(mask), so lidar holes do not read as dense green. The PNG path still treats nodata as dense.

### Vegetation vectorisation and generalisation (`src/vegetation_areas.rs`), very relevant to mapgen
- Each symbol is the **zero iso-line of a continuous field**, traced with marching squares:
  - 406, 408 and 410: blurred density minus the threshold.
  - 403: distance to canopy minus 2 m.
  - 409: blurred low density minus its threshold.
- The ISOM minimums are applied to the fields **before tracing**:
  - `remove_thin_parts` is a morphological opening, with an erosion radius of `min_width/2` computed by an exact Euclidean distance transform.
  - `remove_small_islands` and `fill_small_holes` then remove small islands and fill small holes.
- **Nesting rule:**
  - Islands are removed from the densest class (410) down, keeping any island that holds a surviving denser area.
  - Holes are filled from the lightest class up, keeping any hole that reaches below the lighter area.
  - The polygons are then cut out of each other, so neighbours share exactly one boundary.
  - Cut slivers smaller than `CUT_SLIVER_FRACTION = 0.5` × min_area are dropped.
- The rules use ISOM 2017-2 ground sizes at 1:15 000:
  ```
  403: min_area 225 m², min_width 6.0 m,  min_hole 110 (forest)
  406: min_area 225,    min_width 6.0,    min_hole 110 (forest)
  408: min_area 110,    min_width 4.5,    min_hole 225 (=406 min)
  410: min_area 64,     min_width 3.75,   min_hole 110 (=408 min)
  409: min_area 225,    min_width 6.0,    min_hole 110
  ```
  A hole's minimum is the minimum area of the symbol that shows through it.
- 403 and 409 are generalised only where there is no green (`allowed = not_green`).
- Tiles are processed with `MARGIN = 50` cells, so features that cross a tile edge are measured whole. `SLIVER_AREA = 1.0` m² (`vectorization.rs`).

### Cliffs (`src/cliffs.rs`, `src/cliff_features.rs`)
- PNG output: a 0.5 m cell with slope > `cliff_threshold_2` (60°) gets a 0.35 mm dot, and one with slope > `cliff_threshold_1` (60°) gets a 0.25 mm dot.
- The vector export works on 8-connected components of cells steeper than threshold_1:
  - Noise: `MIN_COMPONENT_CELLS = 4`.
  - **205 large boulder:**
    - The component must fit within `LARGE_BOULDER_SIZE = 9.0` m.
    - It must stand at least `BOULDER_MIN_HEIGHT = 1.0` m above the surrounding ground on at least `FREE_STANDING_FRACTION = 0.75` of it.
    - The surroundings are the ring 1 to 2 m away (`SURROUNDINGS_MIN/MAX_DISTANCE`).
  - **206 gigantic boulder area**: any part wider than `CLIFF_LINE_WIDTH = 3.75` m.
  - **202 cliff line:**
    - The line is the skeleton of the steep band. Holes under `MIN_HOLE_AREA = 10` m² are filled first.
    - Free-ending spurs shorter than `SPUR_LENGTH = 2.0` m are dropped, as are chains shorter than `MIN_CHAIN_LENGTH = 1.0`.
    - At junctions, chains are joined when the angle between them is at least `JOIN_MIN_ANGLE = 120°`, with directions measured over `JOIN_DIRECTION_CELLS = 4`.
    - Lines are smoothed with a moving average, `SMOOTHING_RADIUS = 2` cells.
    - Cliffs shorter than `MIN_CLIFF_LENGTH = 3.0` m in total are dropped.
- These sizes are for 1:15 000. Sprint would want the boulder and line thresholds scaled down.

### Contours, form lines and depressions (`src/pullautin_*.rs`, a port of karttapullautin)
- Values: `smoothing = 0.7`, `formlineaddition = 17`, `formlinesteepness = 0.37`, `minimumgap = 30`, `dashlength = 60`, `gaplength = 12`. These are KP defaults.
- Depressions are detected by `is_contour_depression`, which compares the DEM inside a closed contour with the contour height.
- There is no separate knoll detector.

### OSM tag to ISOM mapping (`src/vectors.rs`, data from Overpass .osm parsed with an OGR-compatible reader in `src/osm_import/`)
```
natural=wetland -> 308 marsh            natural=water -> 301 uncrossable water
natural=coastline -> 301.1 area + 301.4 bank line (polygonised against tile, islands)
building=* (any) -> 521
landuse in {residential, railway, industrial} -> 520 (unless --skip-520)
highway motorway|motorway_link -> 502 double-track (two overlaid lines)
highway trunk|primary(+_link) -> 502 XXL (inner 0.9 / outer 1.18 mm)
highway secondary|tertiary(+_link) -> 502 XL (0.68 / 0.96)
highway residential|unclassified|living_street|service|pedestrian|bus_guideway|escape|road|busway -> 502 wide (0.45/0.73)
highway track|cycleway -> 503 road (0.35)
highway footway|bridleway|steps|path|footpath -> 505 footpath
tunnel=* -> 502 drawn as 512 bridge/tunnel; 503/505 tunnels omitted
waterway stream|drain|ditch -> 304, or 306 if a `seasonal` column exists
railway=rail -> 509
power=minor_line, aerialway cable_car|gondola|mixed_lift|chair_lift|drag_lift|t-bar|j-bar|platter -> 510
power=line -> 510 (comment says 511, code uses 510)
```
- There are no walls, fences or sprint symbols. Cassini is ISOM 1:10k/15k only.

### OCAD export (`src/ocad_export.rs`, `src/ocd.rs`)
- The writer is a native .ocd writer. It reads its symbols from the template `assets/ocad/isom-2017-2-10000.ocd`. Georeferencing comes from the template's string type **1039** (the `m` field holds the scale) plus a per-tile offset.
- Tiles are merged with `SEAM_JOIN_TOLERANCE = 1.0` m to join lines across seams.
- Each symbol enum lists `ALL` variants, and the template is checked to contain every one of them at startup. This is a good guard.

---

## 2. lidar-o (guiguoz), France IGN to .omap

### Global config (`config_default.yaml`)
```
crs: EPSG:2154   scale: 10000 (10000|15000)   max_area_km2: 9.0
vegetation.resolution_m: 1.0   majority_radius: 3
density_metric.mode: ratio   # count | ratio (HAG/total) | nrd
  n_min: 8                   # NRD min penetrating pulses per cell
  nrd_fill_radius: 2
  band_split: false   low_height_m: 1.3
heights: min_m 0.3, band_max_m 3.0, mid_max_m 4.0
normalization.mode: p95_local   # divide by scene p95
process_hag.gaussian_sigma: 1.0   # was 3.0: sigma 3 m merged blobs into a 75 ha sheet (51% of 406)
process_hag.median_size: 9
sieve_threshold: 50 px   opening_kernel: 3
presets: grimbosq_v0 thresholds [0.20, 0.45, 0.85] (406/408/410 on normalised ratio)
         dense_summer [0.15, 0.40, 0.75]   sparse_winter [0.25, 0.55, 0.80]
         thresholds_low: null  -> if set, hysteresis (skimage-style low/high)
mask: road_buffer_m 5.0, hab_buffer_m 0.0, bat_buffer_m 15.0
      osm.include landuse: farmland, orchard, vineyard, allotments, farmyard, residential
```
- The density metrics are in `src/metrics.py`:
  - `ratio` = band_count (0.3 to 3 m HAG) / total_count.
  - `NRD = band / (band + below)`, the Blaze-style normalised relative density. Canopy is excluded from the denominator, and cells with fewer than `n_min` penetrating pulses are set to NaN and filled from their neighbours.
  - Band split: `nrd_low = low/(low+below)` for 406, and `nrd_mid = mid/(mid+low+below)` for 408 and 410.
- **Generalisation profile** `grimbosq_v0`, calibrated against a real FFCO map:
  ```
  min_area_m2: 406: 100, 408: 100, 410: 75
  min_hole_area_m2: 30 (pre-merge), 100 (post-merge)
  fusion_distance_m: 406: 2, 408: 5, 410: 5     # buffer+dissolve+debuffer
  remove_isolated: max_area_m2 406:60 408:80 410:40; search_distance_m 406:12 408:10 410:8
  min_corridor_width_m: 5   douglas_peucker_tolerance_m: 2.0   chaikin_passes: 2
  qa_targets (FFCO, 323.8 ha hull): 406 cov 19.3%, n 463, median 5.17 mm²; 408 cov 6.9%; 410 cov 8.0%
    406 shape: compacity 4πA/P² median 0.663, % holed 1.1, P/√A median 4.33
  ```
- `docs/iof_generalization_rules.md` sets a **locked order**:
  1. Polygonize.
  2. Dissolve per class.
  3. Remove small holes.
  4. Remove small polygons.
  5. Fuse nearby islands.
  6. Close narrow corridors. This must come **after** fusion, because the debuffer of the fusion creates the filaments.
  7. Douglas-Peucker.
  8. One Chaikin pass.

  The same document gives hysteresis for 406 to 408: enter above 0.45, leave below 0.35. It also proposes adaptive DP: none under 30 vertices, 1 m under 100, 2 m otherwise.
- **Shape QA metrics** (compacity, % holed, P/√A, % of polygons under 1 mm² at map scale) are compared with a human reference map. This is a good regression metric for mapgen.

### Production vegetation path: karttapullautin (`vegetation_source: kp`, `src/kp_raster.py`, `src/kp_vectorize.py`)
- KP ini `assets/pullauta_default.ini` (KP 2.12.1, mostly defaults):
  ```
  undergrowth=0.35 undergrowth2=0.56 greenground=0.9 greenhigh=2 topweight=0.80 greendetectsize=3
  zone1=1.0|2.65|99|1  zone2=2.65|3.4|99|0.1  zone3=3.4|5.5|8|0.2
  thresold1=0.20|3|0.1 ... thresold5=20|99|0.1
  greenshades=0.2|0.35|0.5|0.7|1.3|2.6|4|99|99|99|99
  lightgreentone=200 (lidar-o renders with 160)  medianboxsize=9  medianboxsize2=1 (lidar-o uses 16)
  yellowheight=0.9 yellowthresold=0.9
  cliff1=1.15 cliff2=2.0 cliffthin=1 cliffsteepfactor=0.38 cliffflatplace=3.5 cliffnosmallciffs=5.5
  formline=2 formlinesteepness=0.37 formlineaddition=17 indexcontours=12.5 smoothing=0.7 curviness=1.1
  knolls=0.6 contour_interval=5 depression_length=181 vege_bitmode=0 detectbuildings=0
  ```
- `vege_bitmode` shade index to ISOM (`karttapullautin.vectorization.shade_to_isom`):
  ```
  2 -> 0 (0.2 pts/m², left white on purpose)
  3 -> 406, 4 -> 406, 5 -> 408, 6 -> 408, 7 -> 410, 8 -> 410
  ```
- **Vectorisation:**
  - `rasterio.features.shapes` makes a lossless round trip; there is a test that the polygons re-rasterise to 0 differing pixels.
  - `shapely.coverage_is_valid()` is checked **per class**.
  - Then `shapely.coverage_simplify(tolerance=2.0 m, simplify_boundary=True)` (Visvalingam, topology-preserving) is applied **per class**. Across classes, T-junctions are expected.
  - `vegetation_export_mode` is one of:
    - `faithful`: no filtering.
    - `generalized`: drops components under 16 m².
    - `smoothed`: `src/smooth_veg.py` Gaussian-smooths only the **shared arcs between classes** with `ARC_SIGMA_M = 1.5`, `ARC_STEP_M = 0.5` and `SIMPLIFY_M = 0.5`, then runs coverage_simplify again. Arcs at unknown or nodata edges are locked.
- **KP relief DXF layer to ISOM** (`scripts/mappings/kp_relief.yaml`):
  ```
  contour:101 contour_index:102 contour_intermed:103 depression:101 depression_index:102
  depression_intermed:103 dotknoll:109 udepression:111 formline:103
  skip: cliff2, cliff3, cliff4 ("short ~2.9 m segments = lidar grid artefacts"), cont, 1010 (KP auto paths), ugly*
  ```
  Unknown layers raise an error, which avoids silent drops.
- **Optional supervised mode** (`src/supervised_e.py`, `docs/supervised_e.md`):
  - Input: 9 HAG bins from 0 to 10 m, plus return-order stats, giving 63 descriptors at 2 m per pixel.
  - Model: RandomForest with 300 trees, depth 20 and balanced classes.
  - Scored leave-one-terrain-out on 4 terrains:
    - IoU of vegetation presence is 0.75 to 0.86.
    - Per-class IoU is 406 0.56, **408 0.22 to 0.45** (the hardest class) and 410 0.72.
  - `kp_vectorize.calibrate_thresholds` fits the shade-to-class cut points against ROI polygons by weighted macro-F1.

### Yellow, open land and 520 (`scripts/mask_vegetation.py`)
- **401** comes from OSM `landuse` farmland, orchard or vineyard. **403** comes from `landuse=meadow`. Lidar yellow from KP is ignored on purpose.
- **520** is the union of BD TOPO `zone_d_habitation`, OSM `landuse=residential` and `access=private`, **minus a road buffer** (ISOM: 520 is broken at paths).
- Green is suppressed (masked) inside farmland and residential areas, and within 5 m of roads and 15 m of buildings.

### BD TOPO to ISOM (`scripts/mappings/bdtopo_isom.yaml`), rule = layer + attribute filter + code
```
troncon_de_route (etat == 'En service'): "Route à 2 chaussées"->502, "Route à 1 chaussée"->503,
  "Route empierrée"->504, "Chemin"->504, "Sentier"->505, escalier ignored
batiment -> 521
surface_hydrographique: Mare->302, Retenue->301, Réservoir-bassin->301
troncon_hydrographique (fictif False, en service): width 0-5 m -> 305, unknown -> 305, 5-15 m -> 304
skip: cours_d_eau, zone_de_vegetation (mask only), plan_d_eau
```
- The older `symbols_isom.yaml` has wrong codes: 301/302/303 for contours, 515 railway, 516 power line, hedge as 516. Do not copy it.

### .omap writer (`src/omap_writer.py`)
- **Template injection:**
  - `<colors>` and `<symbols>` are copied verbatim from `assets/ISOM 2017-2_10000.omap`.
  - Only `<georeferencing>`, `<objects>`, `<templates>` and `<view>/<map_view>` are replaced, using regex.
  - The `code_to_id` map skips decimal codes such as "406.1".
- **Coordinates:** `x = round((E - ref_x) * 1e6/scale)` and `y = round(-(N - ref_y) * 1e6/scale)`.
  - **This ignores grivation.** It is only correct while grivation is 0.
  - Their georef XML sets `declination="-2.49"` and says in a comment that this is meridian convergence, which is a semantic error. In OOM, declination is magnetic, and grivation = declination − convergence.
- **Areas:**
  - The outer ring is written with closing flag 2; each hole starts a new part, with its first point flagged 16 (hole) + its closing point flagged 2, i.e. 18.
  - Every area object carries `<pattern rotation="0"><coord x="0" y="0"/></pattern>`.
- **Raster templates:** `<template type="TemplateImage" relpath=... georef="true"><crs_spec>+init=epsg:2154</crs_spec>`, with the opacity set through `<map_view><ref template="i" opacity=.../>`. The KP vegetation.png is kept as a 50 % template for the mapper.
- **Sprint:** nothing. lidar-o is ISOM only, at 1:10k or 1:15k, and has no wall or fence detection.

---

## 3. laz2omap: additions not covered by `map_app/docs/research/laz2omap_oom.md` (that study covers v5.62.0)
- The GitHub repo still holds no source. The source is in the release zip.
- v5.63.0 (2026-12-09) and v5.63.1 changes:
  - **OSM military, private or no-access land and leisure grounds (golf, private parks) are no longer 520.** They become a hatched template `special_land_use_verify_access`, shown over the full map, with a `.txt` list giving kind, name, size and % of map. Runways, rail yards and prisons stay 520.
  - Overpass now also asks for **areas that enclose the map centre**, using is_in and relations. Before, an estate around the whole box was missed or found depending on where the box edges fell.
  - A 520 area that disappears from a later OSM read is removed from the map, so area output stays consistent with the current OSM data.
  - The app forces its own PROJ_DATA and GDAL_DATA, so a stale `PROJ_LIB` from QGIS no longer breaks CRS handling.
- Everything else (bands `--under-bottom/top` 0.5 to 3 m, `--forest-cover 0.5`, `--dens-low 0.15`, `--dens-high 0.30`, cliff > 60° with a ground return within 2 m, sprint `OMAP_CODES_SPRINT`, `SCALES` profiles) is already in the existing study, sections A3 and A4.

---

## 4. Ideas mapgen could adopt (ranked)
1. **Voxel-thin points (0.5 m cubes) before counting vegetation** (cassini). Overlapping flight strips in NZ lidar otherwise inflate density. It is cheap with numpy unique on floored xyz.
2. **Generalise in field or raster space, then trace once and cut out** (cassini `vegetation_areas.rs`):
   - Use an exact EDT opening for min_width, and remove islands densest-first while keeping nested ones.
   - Fill holes lightest-first, where a hole's minimum is the minimum area of the symbol under it.
   - Cut the polygons out of each other so they share one boundary.

   This removes most slivers and gap-filling work downstream.
3. **Normalised convolution for nodata** (cassini): blur(v·mask)/blur(mask). Lidar holes under buildings and water then do not become 410.
4. **Open land = distance-to-canopy > 2 m** rather than a thresholded density (cassini). It is simple and robust for the yellow/white boundary in parks.
5. **Height-band ratios rather than raw counts** (lidar-o):
   - NRD = band/(band+below), with canopy excluded from the denominator and a minimum pulse count, n_min of 4 to 8.
   - Split bands: 0.3 to 1.3 m (406) and 1.3 to 4 m (408/410).
   - Thresholds on the p95-normalised ratio: [0.20, 0.45, 0.85]. Gaussian sigma 1 m, not 3 m, which merged blobs.
6. **Topology-safe simplification:**
   - Apply `shapely.coverage_simplify` per class, with `coverage_is_valid` checked first.
   - Optionally Gaussian-smooth only the shared arcs (sigma 1.5 m, step 0.5 m).
   - Test that the raster-to-polygon round trip is lossless before simplifying.
7. **Generalisation order** (lidar-o): dissolve, holes, small polygons, fuse, corridors, DP, Chaikin ×1. Plus hysteresis thresholds to stop 406/408 flicker.
8. **Shape-QA metrics against a reference map** (lidar-o): coverage %, count, median mm², % under 1 mm², compacity 4πA/P², % holed. These make useful regression targets for the Cromwell test.
9. **Cliff vectorisation** (cassini):
   - Take connected components of cells over 60° at 0.5 m.
   - A component is a boulder when it is under 9 m across and stands at least 1 m above 75 % of a 1 to 2 m ring around it.
   - It is an area (206) when wider than the line, else a skeleton line with spur pruning at 2 m, junction joins at 120° or more, and a minimum of 3 m.
   - For 1:4000, scale the sizes down.
10. **520 hygiene** (lidar-o and laz2omap 5.63):
    - Cut 520 at roads and paths.
    - Do not auto-520 private, military or golf land. Emit a "verify access" template instead.
    - Query OSM areas that enclose the AOI centre as well as those that intersect its box.
11. **Template symbol guard** (cassini): at startup, assert that every symbol code mapgen emits exists in the .omap template.
12. **Gotcha:** if mapgen writes .omap coordinates directly, apply grivation (rotation) or keep it at 0. lidar-o's writer silently ignores it.

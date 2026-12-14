# Automated orienteering base-map pipelines: survey for mapgen (NZ, ISSprOM 2019-2, 1:4000)

Date: 2026-12-14. Scope: code on GitHub and published methods. Detailed per-source notes (quoted settings, file paths inside repos) are in:

- `<scratch>/review/notes-A.md`: cassini, lidar-o, laz2omap 5.63 delta
- `<scratch>/review/notes-B.md`: PDAL-Basemaps, Blaze, mapant-scripts, mapant-germany, mapant-nf, MapantES, mapant.bb, plus ini diffs against upstream
- `<scratch>/review/notes-C.md`: MapAnt sites, OCAD (Schaad thesis), Trier NDVD paper, Petrovič pullauta tuning, LAStools, ONZ/AU sources

Raw downloads are under `<scratch>/dl/`.

This report does not repeat mapgen's existing research. `docs/research/karttapullautin.md` already covers the pullauta pipeline, ini keys and an NZ checklist. `docs/research/laz2omap_oom.md`, `terje_lastools_workflow.md` and `oa_making_a_map.md` cover their subjects. Here the focus is on what is new: algorithm details read from source, other pipelines, published calibrated thresholds, and gaps in mapgen's OSM rules.

Licences matter for re-use. GPL-3 code (karttapullautin, cassini, Blaze, Mapper CRT) can be copied into mapgen, which is GPL-3.0. AGPL (lidar-o, panmap) and unlicensed repos (MapantES, mapant.bb, laz2omap) are for ideas and numbers only.

---

## 1. Summary table

| Pipeline | URL | Licence | Output | Sprint? | Relevance to mapgen |
|---|---|---|---|---|---|
| karttapullautin (Rust; was rphlo/rusty-pullauta) | https://github.com/karttapullautin/karttapullautin | GPL-3.0 | PNG, DXF, shp, PMTiles | No (ISOM) | Already in use; algorithm details below matter for tuning |
| cassini (mapant.fr engine) | https://github.com/NicoRio42/cassini | GPL-3.0 | PNG tiles, OCAD .ocd | No | Best vegetation generalisation found; voxel thinning; normalised blur |
| lidar-o (IGN LiDAR HD to .omap) | https://github.com/guiguoz/lidar-o | AGPL-3.0 | .omap | No (ISOM 10k/15k) | Density metric with min-pulse guard; polygon coverage cleanup; calibration vs a real map |
| Blaze | https://github.com/Trailblaze-Software/Blaze | GPL-3.0 | .omap (`map_spec: "issprom"` option) | Partly | Density-independent blocked-proportion metric; per-symbol min area/hole |
| PDAL-Basemaps | https://github.com/xc-racer3/PDAL-Basemaps | MIT | GeoTIFF templates, contours | No | PDAL recipes; intensity and canopy-height templates |
| mapant-germany / mapant-nf | https://github.com/grst/mapant-germany, https://github.com/grst/mapant-nf | GPL-3.0 | tiles | No | Optuna tuning against 16 real maps; pulse-based thinning; OSM rule tables |
| MapantES | https://github.com/manudona92/MapantES | none | tiles | No | Regional inis for 0.5–4 pts/m² (closest to NZ density) |
| mapant-scripts (FR) | https://github.com/NicoRio42/mapant-scripts | MIT | tiles | No | LAStools thin, then pullauta (thinning by `-keep_every_nth 4`) |
| laz2omap 5.63 | https://github.com/laz2omap/laz2omap | not OSS (binary) | .omap | Partly | Already studied; 5.63 drops auto-520 for private, military and golf land |
| OpenOrienteering Mapper CRT | https://github.com/OpenOrienteering/mapper/blob/master/symbol%20sets/OSM-ISSprOM%202019.crt | GPL-3.0 | symbol replacement | Yes | mapgen's rules already started from it |
| osm2xmap | https://github.com/sembruk/osm2xmap | GPL-3.0 | .xmap (ISOM) | No | Origin of the Mapper CRT; dormant since 2017 |
| osm-omap | https://github.com/kolesar-andras/osm-omap | GPL-3.0 | .omap | No | PHP, GeoJSON to .omap; dormant since 2016 |
| OpenOrienteeringMap "StreetO" | https://github.com/oobrien/oomap | GPL-2.0 | raster tiles | Pseudo-sprint | Useful OSM filters: sidewalks, crossings, driveways, private access |
| panmap (NZ) | https://github.com/kiwirm/panmap | AGPL-3.0 | OCAD/omap/GeoJSON converter | n/a | Reads NZ club OCAD maps, so they can serve as ground truth for calibration |
| OCAD LiDAR module (Schaad 2017) | https://unigis.at/files/Mastertheses/Full/103226.pdf | thesis | in OCAD | n/a | Published NDVD thresholds and cell decision rules |
| Trier 2015 NDVD | https://journals.vilniustech.lt/index.php/GAC/article/view/2834 | open access | method | n/a | NDVD thresholds by point density; open-land and generalisation chain |
| Petrovič 2017 | https://ica-proc.copernicus.org/articles/1/92/2018/ica-proc-1-92-2018.pdf | CC BY 4.0 | pullauta tuning | n/a | Calibrated pullauta vegetation values; shows tuning is terrain-specific |
| MapAnt FI/NO/ES | https://www.mapant.fi/about.php, https://mapant.no, https://github.com/manudona92/MapantESP | CC BY / CC BY-NC | tiles | No | Methods: LAStools, then pullauta, plus national vectors; no ini values published |
| ONZ / omap.nz | https://www.orienteering.org.nz/mapping/, http://wiki.orienteering.org.nz/doku.php?id=mapping:automatedmapping | – | – | – | NZ pullauta experience: "green shows vegetation height, not strictly runnability"; knolls over-sensitive |

No pipeline found does automated ISSprOM sprint mapping with lidar wall/fence detection. mapgen's sprint-specific parts (council assets, barrier detection, ISSprOM compliance, field-check flags) have no open-source counterpart. Blaze's ISSprOM mode is the nearest and only covers vegetation.

---

## 2. karttapullautin: what the source code actually does

Read from `src/vegetation.rs`, `src/cliffs.rs`, `src/knolls.rs`, `src/config.rs` and `pullauta.default.ini` in https://github.com/karttapullautin/karttapullautin (GPL-3.0, pushed 2026-12-11).

### 2.1 Vegetation

The ini comments describe the keys; the code defines what they do.

**Yellow (open land)**
- Counted on 3 m cells.
- A point counts as "yellow hit" if `class == 2` or `h < yellowheight + ground`. Otherwise it counts as a no-yellow hit, weighted by `firstandlastreturnfactor` when the return is the only return.
- A cell is yellow when the yellow share is at least `yellowthresold` (default 0.9).
- **Consequence for sprint:** 3 m cells are coarse at 1:4000. One 3 m cell is 0.75 mm on the map.

**Green**
- Counted on `greendetectsize` blocks (default 3 m).
- Ground-ish hits (`ghit`): `class == 2` or `hh <= greenground` (0.9 m). Only-returns add `firstandlastreturnasground` (default 3) instead of 1.
- Vegetation hits (`greenhit`): points in `zoneN=low|high|roof|factor` bands, weighted by `factor` × (`lastreturnfactor` / `firstandlastreturnfactor` for last or only returns).
- High hits: `hh > greenhigh` (2 m).
- Value: `greenhit/(ghit+greenhit+1) * (1 - topweight + topweight*highit/(ghit+greenhit+highit+1)) * (1 - pointvolumefactor*density/avgdensity)^pointvolumeexponent`.
- That value is compared with `thresoldN` (selected by canopy roof height) × `greenshades[i]`.
- Median filter `medianboxsize` (9) on the result.

**Undergrowth**
- Counted on cells of `greendetectsize × 6` (18 m by default).
- Ratio of points 0.25–1.2 m above ground to all others. Ground points (class 2, or under 0.25 m) count 1; points above 1.2 m count only 0.05.
- Stripes are drawn where the ratio exceeds `undergrowth` (0.35); denser stripes where it exceeds `undergrowth2` (0.56).
- The 0.25 and 1.2 m bounds are hard-coded.
- **Consequence:** the undergrowth signal that mapgen's `vegetation_bit.png` and undergrowth use is resolved at 18 m. That is useless for 1:4000 shapes (4.5 mm on the map). For sprint, use it only as a hint, or compute a fine-grained equivalent ourselves (section 9, item 1).

**Ini comment contradiction**
- The comment says "use 3 if greendetectsize is smaller than 5", yet the shipped default is `groundboxsize=1` with `greendetectsize=3`.
- Petrovič and mapant-germany tuned sets use `groundboxsize 3`.

### 2.2 Cliffs (`src/cliffs.rs`)

- Ground points are binned into 3 m cells. Each point is compared with points in the 3×3 neighbourhood of cells, with at most 31 or 301 points kept by decimation.
- `steepness` is the height range over a 7×7 window of the DEM, minus `cliffflatplace` (3.5), clamped to 0–17.
- A **cliff2** tick ("small") is drawn when the drop `temp > limit` and `temp > limit + (dist - limit)*0.85`. Here `limit = cliff1 + (cliff2-cliff1)*(1 - (nosmall - steep)/nosmall)`, with `nosmall = cliffnosmallciffs - cliffflatplace`. Small cliffs are suppressed when `steep >= nosmall`.
- On flat ground (`steep = 0`) the limit is exactly `cliff1`.
- The `0.85` term means that beyond `dist = limit` the drop must exceed about 0.85 × distance: a slope of roughly 40° or more.
- A **cliff3** tick ("large") uses `limit2 = cliff2 + cliff2*cliffsteepfactor*(steep - nosmall)`, floored at `cliff2`.
- A second pass at full density writes **cliff4** ("large_steep") with a **hard-coded `c2_limit = 2.6 * 2.75 = 7.15 m`** drop. It ignores the ini.
- Tick length is ±1.47 m.

**Implications for mapgen** (current sprint ini: `cliff1=1.5`, `cliff2=2.5`, `cliffthin=0.5`):
- On flat urban ground, only drops over 1.5 m within about 2 m of horizontal distance become ticks. NZ hill-suburb retaining walls of 0.8–1.5 m are missed by pullauta. mapgen's `terrain/barriers.py` (0.5–2.5 m) correctly takes over that band, so keep it as the primary source for walls.
- `cliff4`/"large_steep" means a drop of 7 m or more. In a sprint area it is almost always a real cliff, a quarry face or a large retaining structure, so it is a sound "impassable" signal.
- For comparison, tuned values elsewhere:
  - mapant-germany (Bavaria) `cliff1=0.69`, `cliff2=1.50`, `cliffthin=0.55`, `cliffsteepfactor=0.32`, `cliffnosmallciffs=11.8`
  - MapantES Galicia `cliff1=0.8`, `cliff2=1.6`; other Spanish regions 1.3–1.5 / 2.3–2.5
  - cassini uses slope over 60° on a 0.5 m DEM

### 2.3 Knolls and contours

- Knoll detection runs on a 0.3 m (`0.3*scalefactor`) contour stack (`xyz_knolls.hmap`).
- `knolls` (0.0–1.0; default 0.6, mapgen uses 0.8) controls distinctness.
- `depression_length=181` caps the length of depression contours.
- Contour smoothing is `smoothing` (default 0.7; mapgen 1.0) and `curviness`.
- mapant-germany adds `contour_chaikin=2` and `contour_mask=lake` in its own fork. These keys are not in upstream (see notes-B).

### 2.4 Vector rendering (`vectorconf`)

- Format: `description|ISOMcode|key=val&key!=val`. Rules are first-match. A `T` suffix (e.g. `503T`) marks the bridge variant.
- Shapefiles come from `ogr2ogr ... -t_srs EPSG:3067`; for NZ use `EPSG:2193`.
- Gotcha from mapant-nf: ogr2ogr's default `osmconf.ini` pushes `power`, `water` and `waterway` into `other_tags`, so `power=line` silently matches nothing. mapgen avoids this by reading Overpass directly.
- `zoffset` (experimental) shifts all z values. `vegezoffset` shifts only the vegetation heights.
- Buildings and water come from `buildingsclass=6` and `waterclass=9`; mapgen already sets both.

The pullauta vector renderer only paints PNGs. For mapgen's .omap path the YAML rules supersede it, so the useful content is its tag table (section 6).

---

## 3. Other lidar pipelines

### 3.1 cassini (https://github.com/NicoRio42/cassini, GPL-3.0, Rust)

The mapant.fr engine; it supersedes the mapant-scripts pullauta flow.

**Grids and bands**
- DEM on 0.5 m cells, vegetation on 1 m cells (`constants.rs`: `DEM_BLOCK_SIZE 0.5`, `VEGETATION_BLOCK_SIZE 1.0`, `BUFFER 200`, `VOXEL_SIZE 0.5`).
- **Voxel thinning to 0.5 m before counting**, which removes the bias from flight-line overlap.
- Height bands above a filled DEM: `[0, 1, 4, 30]` m (low / medium / high), or `--vegetation-layers lidar-class` to use ASPRS classes.

**Thresholds** (source `src/config.rs`; the docs page is stale)
- `yellow_threshold=1`, `green_threshold_1/2/3 = 2/4/6` (406/408/410), `low_vegetation_density_threshold=1`, `cliff_threshold_1/2 = 60` (degrees).
- Green is the medium count, plus the low count in "merge" mode, after a Gaussian blur of sigma 1 m.
- Forest needs 2 or more high points in every cell of a 3×3 neighbourhood.
- 403 is any cell more than 2 m from canopy.

**Lidar holes**
- Uses normalised convolution, `blur(v*mask)/blur(mask)`, so voids, water and roofs don't dilute or inflate nearby density.

**Generalisation** (`src/vegetation_areas.rs`)
- Each class is the zero level of a continuous field.
- Minimum width is enforced by a morphological opening with an exact distance transform. Islands are removed densest class first, keeping nested ones; holes are filled lightest class first.
- Classes are then cut from each other so neighbours share one boundary, and slivers under 0.5 × min area are dropped.
- 1:15k ground sizes: 406/403 225 m², 6 m wide, 110 m² holes; 408 110 / 4.5 / 225; 410 64 / 3.75 / 110.

**Cliffs** (`src/cliff_features.rs`)
- Steep cells are 0.5 m cells over 60°.
- A cluster under 9 m that stands 1 m or more above 75% of the ring around it becomes boulder 205.
- Parts wider than 3.75 m become area 206.
- The rest become 202 centrelines: holes under 10 m² are filled, spurs under 2 m pruned, and lines under 3 m dropped.

**Tiling**
- Tile seams are handled by buffering each tile's *rasters* from its 8 neighbours, without re-reading the lidar.

**OSM mapping** (`src/vectors.rs`, ISOM)
- Roads: motorway → 502 double; trunk/primary → 502 XXL; secondary/tertiary → 502 XL; residential/service/pedestrian → 502; track/cycleway → 503; footway/path/steps/bridleway → 505.
- Water: stream/drain/ditch → 304 (306 if seasonal); wetland → 308; water → 301.
- Other: building → 521; landuse residential/industrial/railway → 520 (can be turned off with `--skip-520`).

**Compared with mapgen**
- mapgen's `pullauta_vege.py` uses pullauta bit levels (2/4/7 → 406/408/410), a 2 m majority filter and 0.3 m simplify.
- cassini's field-based generalisation with nested cut-outs is more principled. It gives topologically clean, minimum-size-compliant output before vectorising, where mapgen fixes compliance after the fact.

### 3.2 lidar-o (https://github.com/guiguoz/lidar-o, AGPL-3.0, Python)

**Density metric** (`config_default.yaml`, `src/metrics.py`)
- Default: share of returns 0.3–3 m above ground among all returns.
- Alternative "NRD": `band/(band+below)` with a **minimum of 8 penetrating pulses per cell**; cells with fewer are no-data, not "open".
- Values are normalised by the scene's 95th percentile. Thresholds `[0.20, 0.45, 0.85]` give 406/408/410.
- Gaussian sigma was cut from 3 m to 1 m because 3 m merged patches into one 75 ha sheet.
- Optional hysteresis: enter 408 above 0.45, leave below 0.35.

**Generalisation**
- Calibrated against a real club map: min areas 406 100 m², 408 100 m², 410 75 m²; holes 30 m² before merging, 100 m² after.
- Merge distances: 406 2 m, 408/410 5 m. Corridor closing 5 m wide, Douglas-Peucker 2 m, 2 Chaikin passes.
- Order matters: dissolve, holes, small polygons, merge, corridors, Douglas-Peucker, Chaikin.

**Polygon handling and QA**
- Each class is checked with `shapely.coverage_is_valid` and simplified with `shapely.coverage_simplify` (2 m), so shared boundaries stay shared.
- QA metrics against the reference map: coverage %, polygon count, median mm², compactness 4πA/P² (target 0.663), % with holes.

**Other**
- The pullauta mappings drop pullauta cliff2/3/4 as "lidar-grid artefacts".
- 520 is only residential + `access=private`, with roads cut out.
- Writer gotcha: its coordinate maths ignores grivation, and its sample georef puts meridian convergence in `declination`. mapgen should check its own NZTM grivation handling against OOM.

### 3.3 Blaze (https://github.com/Trailblaze-Software/Blaze, GPL-3.0)

**Vegetation metric** (`assets/default_config.json`)
- Per cell: `blocked_proportion = in_band/(in_band + below_band)`, counting only points with −1 m < height above ground < max.
- Because it is a ratio of pulses blocked in the band, it is roughly independent of point density. That suits mixed 1–4+ pts/m² NZ surveys.
- Bands: green 0.5–2.5 m (`smooth_radius 3`), canopy 2.5–100 m (`smooth_radius 2`).
- Thresholds 0.1/0.4/0.7 give 406/408/410. Sparse configs (`ib_config.json`, `low_res_config.json`) use 0.2/0.6/0.8.
- Per-symbol `min_area_m2` 100/50/30 and `min_hole_area_m2` 100/100/50.

**Ground and terrain**
- Ground filter by intensity (`min_ground_intensity 100`, `max_ground_intensity 1000`); DEM spike removal.
- Streams from catchment thresholds 0.03/0.2, filling sinks of 500 m² or more and 3 m deep.

**Output**
- `.omap` with `map_spec: "issprom"`, with a fine slope raster as the default template.

### 3.4 PDAL-Basemaps (https://github.com/xc-racer3/PDAL-Basemaps, MIT)

**Rasters**
- DEM: `filters.range "Classification[2:2]"`, then `writers.gdal` IDW at 0.2 m (radius 2, power 2).
- Canopy height: `filters.hag_nn`, then `filters.ferry HeightAboveGround=>Z`, IDW 0.2 m.
- Intensity: `"dimension": "Intensity"`, IDW 0.2 m.
- Colour ramps:
  - canopy: 0 m yellow-white, 1 m red, 2 m green, 20 m blue, 50 m black
  - slope: `gdaldem slope -p` with `0 white / 90 black`

**Contours**
- One 0.5 m contour run, split into 1/5/25 m (or 2/10, 2.5/12.5) by ogr2ogr `-where` modulo filters.

**For mapgen**
- mapgen already writes hillshade, steepness, local relief and nDSM templates.
- **Intensity is missing.** In urban areas it separates asphalt, concrete, grass and painted lines under tree cover, where aerial imagery fails.

### 3.5 mapant-germany / mapant-nf (https://github.com/grst/mapant-germany, GPL-3.0)

**Production ini** (`processing_pipeline/bayern/conf/pullauta.bayern.ini`)
- Vegetation: `zone1=0.96|2.54|99|1`, `zone2=2.54|3.28|99|0.14`, `zone3=3.28|5.66|8|0.26`, `greenshades=0.27|0.81|1.89` (three shades only).
- Smoothing and yellow: `medianboxsize=11`, `smoothing=1.2`, `yellowheight=0.83`.
- Cliffs: `cliff1=0.69`, `cliff2=1.50`, `cliffthin=0.55`, `cliffsteepfactor=0.32`, `cliffnosmallciffs=11.8`.
- Keys from their fork, not upstream: `greenshadeisom=406|408|410`, `vegesimplify=3`, `contour_mask=lake`, `contour_chaikin=2`.

**Tuning harness** (`agent_skill/reference/method.md`, `scripts/score.py`)
- Optuna was run against 16 real orienteering maps.
- Reference maps are rasterised into white/401/403/406/408/410 by nearest ink colour in CIELAB.
- Scoring on 10 m majority cells: green balanced accuracy, weighted kappa, open-land F1, and a penalty on green/white edge length (readability). Registration searches ±40 m shifts.

**Findings**
- The lidar generation (LAS 1.2 vs 1.4, i.e. multi-return share) mattered more than point density. 25–50% thinning did not change the optimum.
- Tuned sets give "fewer, larger, smoother green patches" (`medianboxsize` 15–23, `greendetectsize 2`).

**Pulse-based thinning** (`bayern/scripts/thin_laz.py`)
- Whole pulses are dropped, keyed on a GPS-time hash, so the ratio of first to later returns survives.
- Random point thinning (`las2las -keep_every_nth 4`, as in mapant-scripts) distorts every return-ratio metric.

**OSM rules** (`conf/osm.txt`, ISOM 2000 codes converted with Mapper's `ISOM2000-ISOM 2017-2.crt`)
- Roads: motorway to tertiary and residential → 503; service, unclassified and footway → 504; track, cycleway and pedestrian → 505; path, bridleway and steps → 507.
- Every road rule has a `bridge=yes` "T" twin.
- Other features: building → 526, barrier → 524, power → 516, residential/industrial landuse → 527, parking/pitch → 529.

**Operations**
- mapant-nf `run_pullauta.py`: a single karttapullautin panic aborts a batch, so it re-runs with `processes=1` to find the bad tile and blacklist it.

### 3.6 MapantES (https://github.com/manudona92/MapantES, no licence; values only)

- PNOA lidar at 0.5–4 pts/m², the density range closest to NZ. One ini per region.
- Common values: `undergrowth=9999` (undergrowth off), `yellowthresold=0.79–0.8`, `yellowheight=1.0–1.2`, `knolls=0.9–1`, `smoothing=0.9–1.5`, `formlinesteepness=0.42`, `thresold1=0.20|3|0.5`, `greenshades≈0.15|0.8|99|1.8`.
- Noisy-data (`ruido`) inis raise greenshades to `0.40|1.3|99|3.5` instead of filtering points.
- Includes a Swedish `fastighetskartan.txt` example (`DETALJTYP=HUS` → 526, `SANK` → 310). It shows that national cadastral layers can go straight through the same rule format, as mapgen does with LINZ.

### 3.7 laz2omap 5.63 (delta only; see `docs/research/laz2omap_oom.md`)

- Military, private and golf land is no longer auto-520. It goes to a hatched "verify access" template.
- It queries OSM areas that *enclose* the map centre, not only those that cross the bbox.
- This matches mapgen's "private land is not guessed" rule and its property template.

---

## 4. Published methods with calibrated numbers

### 4.1 Trier 2015, NDVD (Norway, 2 and 10 pulses/m²)

**Index**
- `NDVD = (V − G)/(V + G)` in a 2 m radius neighbourhood: full weight inside 1 m, tapering to zero at 2 m, on 0.5 m pixels.
- Height band **0.2–2.0 m**, not 0–2 m, which gave flight-strip stripe artefacts.

**Green thresholds rise with point density**

| Class | At 2 pts/m² | At 10 pts/m² |
|---|---|---|
| Slow run | −0.2 | 0.00 |
| Walk | 0.20 | 0.35 |
| Fight | 0.60 | 0.70 |

**Open land**
- Canopy height under **0.75 m** on 1 m cells.
- Then open 3×3, despeckle under 6 px, dilate and close, open again.
- Open patches under 22.5 m² are dropped from the mask, and under 225 m² from the map (1:15k).

**Generalisation**
- Growing kernels, alternating close and open: close 7, open 3, close 9, open 5, close 11, open 7.
- Then subtract the open mask, open 3×3, and apply minimum areas of 225 m² (112.5 m² for fight).
- Quote: "If a too large kernel is used in morphological closing, then areas with quite low vegetation density area also included."

**Accuracy**
- 71–75% overall, but fight (dark green) 0–4%. Density alone does not find impassable vegetation; field-check flags remain essential.

### 4.2 Schaad 2017 (origin of the OCAD LiDAR Point Cloud Manager vegetation module)

**Classes and indices**
- Height colour classes: 0–0.1 m none, 0.1–2 m low, 2–12 m small to medium trees, over 12 m very tall.
- NDVD "undergrowth" (ground to 1.0 m) and NDVD "vegetation" (ground to 3.0 m), on 1 m cells. Overlap points excluded.

**Cell rules, in order**
1. No points → NoData.
2. **Building class wins over vegetation.**
3. **Open if ground > 20 × vegetation points.**
4. Vegetation very difficult / difficult / slow.
5. Undergrowth difficult / slow.
6. Otherwise forest.

**Calibrated thresholds, 5×5 window** (7×7 was best overall)
- Undergrowth: slow −0.88, difficult −0.82.
- Vegetation: slow −0.65, difficult −0.37, very difficult 0.08.

**Filtering and results**
- **Open areas get closing only**, so small clearings survive.
- Undergrowth agreement was only 2–19%; forest 55–74%.
- The OCAD wiki parameter names could not be fetched (HTTP 403); unverified.

### 4.3 Petrovič 2017 (pullauta, Slovenian karst, 5 pts/m², CC BY 4.0)

- Tuned values: `thresold1 0.20|2.5|0.28`, `thresold2 2.5|5|0.37`, `thresold3 5|8|0.43`, `thresold4 8|12|0.39`, `thresold5 12|99|0.37`, `pointvolumefactor 0.15`, `greenshades 0.64|0.98|1.37`, `lightgreentone 205`, `yellowheight 0.88`, `groundboxsize 3`.
- The gain over defaults was small, and results were "significantly worse" in different vegetation. **Tuning is terrain-specific.** NZ needs its own calibration rather than borrowed numbers.

---

## 5. OCAD, MapAnt, LAStools, NZ/AU practice (brief)

**OCAD**
- Workflow: DEM Import Wizard, then LiDAR Point Cloud Manager (vegetation height and density classification, cliff extraction from the DEM).
- The parameters come from Schaad (section 4.2). The Svensk Orientering 2025 guide confirms the display bands: orange/red is vegetation up to 2 m, green 2–12 m.

**MapAnt sites**
- **mapant.fi**: pullauta; 2.5 m contours; depressions in purple; omits boulders, fences, pits, small depressions and small marshes.
- **mapant.no**: LAStools, then pullauta, with Kartverket FKB vectors.
- **mapant.es**: LAStools, then pullauta, with BTN25, SIGPAC and OSM vectors.
- **mapant.ch** and **mapant.ee**: no published method.
- None publish ini values; the repos above are the only source.

**rapidlasso**
- No orienteering tutorial exists.
- LASmoons, Jurado (Renmark SA, 2018 Australian Championships): lastile 500 m with 20 m buffer, then lasnoise, lasground, las2dem, lasheight and lascanopy. No values given. Set lascanopy `-step` (default 20) to about 1 m.

**NZ**
- **ONZ** (https://www.orienteering.org.nz/mapping/) points to omap.nz (autogenerated NZ map from pullauta by Cameron de L'Isle), LDS, OpenTopography, WAMS and Auckland GeoMaps. No NZ symbol conventions.
- **Old ONZ wiki:** pullauta green "shows vegetation height, not strictly runnability"; the knoll detector is "a tad over-sensitive".
- **Mike Morffew** (ONZ notes): sprint maps should keep access routes and uncrossable features clear; OOB is ambiguous between gardens and private land.

**AU**
- **BSAR NSW:** pre-2014 ELVIS clouds are poor, 2018–21 excellent. Run each pullauta job in its own directory and ini, because temp files clobber each other.

---

## 6. OSM-to-orienteering CRTs and converters, and mapgen's rule gaps

mapgen's `rules/issprom2019.yaml` already started from Mapper's `OSM-ISSprOM 2019.crt` and is better for sprint use. The CRT maps `landuse=residential/commercial/industrial` → 520 and `amenity=parking` → 501, and draws benches, picnic tables and so on. The table below lists only the tags that other converters handle and mapgen does not. The checks were against mapgen's rules and `fetch/osm.py`; the full OSM tags JSON is available to rules.

| OSM tag | Seen in | Current mapgen behaviour | Suggested |
|---|---|---|---|
| `footway=sidewalk`, `footway=crossing`, `cycleway=sidewalk` | StreetO (`layers_streeto_*.xml.inc`) hides them unless `&sidewalks;` is set | Drawn as 501.6 footpath lines beside roads | `null`: in ISSprOM the sidewalk is part of the paved area (501.x). Crossings → null, or flag "crossing point?" |
| `service=driveway` | StreetO draws it separately | 501.8 service road | `null`, or 501.5 only when the surface is paved and `access` is not private; flag "private driveway" |
| `access=private/no`, `foot=no` on ways | StreetO excludes them | Path drawn normally | Keep the path, add flag "access=private: forbidden route (709) or OOB?" |
| `tunnel=building_passage`, `covered=yes` | not in CRT | Footway drawn through building as a plain line | Keep the line, add flag "passage through building (ISSprOM 522 canopy or passage)" |
| `man_made=embankment`, `natural=earth_bank` | Mapper CRT: `104 man_made = embankment` | Fetched in `osm.py` `_LINE_VALUES` but no rule, so dropped | 104 earth bank, flag "height and passability" |
| `natural=shrubbery` (common in NZ urban OSM) | – | Dropped by the `natural` catch-all | 520 or 410 with flag "garden bed or impassable shrubs?", consistent with the flowerbed decision |
| `leisure=swimming_pool` | – | Dropped (leisure catch-all) | 301 (uncrossable water) if outdoor and `indoor!=yes` |
| `natural=tree_row` | – | Fetched, no rule | null, flag only (hedge vs open trees) |
| `barrier=hedge` + `area=yes` | CRT 410 | Handled | – |
| `man_made=bridge` polygons | StreetO | Not handled | Use as a mask so water and passable lines draw correctly under bridges |
| `waterway=drain/ditch` + `tunnel=culvert` | – | Drawn as 306 even when culverted | `null` when `tunnel=culvert` (stormwater pipes are very common in NZ OSM) |
| `area:highway` | – | Handled (good; few converters do this) | – |

---

## 7. How mapgen compares

| Aspect | mapgen today | Best practice found | Gap |
|---|---|---|---|
| Vegetation density | pullauta green bits (levels 2/4/7) + nDSM/NDVI landcover (`TREE_MIN_M 2.5`, `SHRUB_MIN_M 0.5`, `GROUND_MAX_M 0.3`, `NDVI_GREEN 0.2`) | NDVD (Trier/Schaad), blocked proportion (Blaze), voxel-thinned counts (cassini) at 1 m | Shrub class is mapped to 406 by height alone. No density metric on a 1 m grid; pullauta undergrowth is resolved at 18 m |
| Point-density robustness | none beyond `pointvolumefactor=0.1` | voxel thin 0.5 m (cassini); min 8 pulses/cell (lidar-o); ratio metrics (Blaze); density-dependent thresholds (Trier) | NZ surveys vary from 1 to 20+ pts/m², with overlap stripes |
| Generalisation | majority filter 2 m, simplify 0.3 m; compliance pass afterwards | growing-kernel morphology (Trier); field-based min width/area with nested cut-outs (cassini); `coverage_simplify` (lidar-o) | Raster cleanup is weaker; compliance fixed post hoc |
| Open land | landcover grass class + OSM/council | CHM < 0.75 m (Trier); ground > 20 × veg (Schaad); closing-only for clearings | Adequate for sprint; cheap to add the ratio rule |
| Buildings vs veg | `BUILDING_BUFFER_M 1.0`, LINZ buildings | Building class wins over vegetation (Schaad) | Probably fine; check for overhanging trees |
| Cliffs / walls | pullauta cliffs + lidar barrier detection 0.5–2.5 m + cleanup against OSM walls | cassini slope > 60° on 0.5 m DEM with boulder/area/line split | mapgen is ahead for walls; cassini's boulder/area split is worth copying for natural rock (Port Hills, Otago schist tors) |
| Contours | 2.5 m, `smoothing=1.0`, no form lines, cut at buildings | Chaikin ×2, mask inside water (mapant-germany fork) | Small |
| Templates | aerial, hillshade, steepness, local relief, nDSM, property | + intensity (PDAL-Basemaps), canopy-height colour ramp | Intensity missing |
| Calibration | Cromwell test (manual) | Optuna vs 16 reference maps, CIELAB class raster, kappa/F1 (mapant-germany); shape metrics (lidar-o) | No quantitative regression test against a real NZ map |
| OSM rules | strong, sprint-specific | StreetO filters, CRT embankment | Gaps in section 6 |

---

## 8. NZ-specific adaptations

**Point density and data generation**
- OpenTopography NZ surveys run from about 1–2 pts/m² (older regional) to 10–20+ (recent urban).
- Use a density-independent metric (NDVD or blocked proportion) on pulse-level counts. For dense data, voxel-thin at 0.5 m first.
- Record survey pts/m² in the report, and choose thresholds by density band (Trier's 2 vs 10 pts/m² columns).
- Use the LAS 1.4 overlap flag and drop classes 7 and 18 (already noted in `karttapullautin.md`).

**Gorse, broom, blackberry, flax**
- These are dense 0.5–2.5 m shrubs with almost no ground returns underneath. The signature is high NDVD in the 0.2–2 m band with CHM under 3 m and high NDVI.
- Map it as 410 (or 408) with a field-check flag, not as 406 by height. Today mapgen's shrub class goes to 406.
- Flax and cabbage-tree clumps are small: run the minimum-size step after the class decision.

**Pine shelterbelts and macrocarpa hedges**
- Shelterbelts are long, narrow, tall canopy: CHM over 4 m, width under about 8 m, length over 30 m.
- Pine belts often have runnable ground underneath, with high canopy and good ground-return share: map them as 405 with a canopy flag.
- Macrocarpa hedges are dense to the ground (few ground returns, high 0.2–2 m NDVD): 410 or 410.1 impassable.
- Extend `barriers.py` hedge detection above its 2.5 m height cap using the ground-return share under the canopy.

**Fenced sections**
- Most NZ residential sections are fenced and private. Keep mapgen's "private land is not guessed" policy (laz2omap 5.63 moved the same way).
- Use LINZ property boundaries plus lidar fence ridges to flag "fenced section boundary: OOB?".

**Retaining walls**
- Common in hill suburbs (Wellington, Dunedin, Port Hills) at 0.8–3 m.
- pullauta's flat-ground limit is `cliff1`; keep `barriers.py` primary for 0.5–2.5 m.
- Use cliff4 (a drop of 7 m or more, hard-coded) as "certainly impassable".
- Cross-check against council retaining-wall assets where councils publish them (e.g. Wellington, Auckland).

**Stormwater**
- Concrete channels and swales show as narrow linear depressions.
- Suppress OSM drains with `tunnel=culvert`.
- Use a local-relief template (already present) and pullauta depressions to flag "stormwater channel: crossable?" (ISSprOM 306/305 or 307 uncrossable).

**NZTM2000**
- EPSG:2193 grid convergence is not zero. OOM georeferencing needs grivation = declination − convergence.
- lidar-o's writer gets this wrong, so verify mapgen's .omap georef with a known control point.

---

## 9. Adopt for NZ: ranked list

Effort: S < 1 day, M 1–3 days, L about a week. Impact on draft-map quality for NZ sprint areas: H / M / L.

1. **NDVD/blocked-proportion vegetation density on a 1 m grid, replacing shrub-height → 406** (Impact H, Effort M).
   - Compute `NDVD = (V−G)/(V+G)` for the 0.2–2.0 m band, with a 2 m tapered neighbourhood, from ground (class 2) and vegetation returns.
   - Start thresholds at Trier's 2 pts/m² column (−0.2 / 0.20 / 0.60 → 406/408/410), or Blaze's blocked proportion 0.1/0.4/0.7 (sparse: 0.2/0.6/0.8).
   - Why: pullauta's undergrowth is 18 m resolution, and height-only shrub classification calls gorse "light green".
   - NZ: combine with CHM < 3 m and NDVI > 0.2 to flag gorse/broom/flax as 410 "impassable shrubs?".
   - Sources: Trier 2015; Blaze `assets/default_config.json`.
2. **Calibration harness against a real NZ sprint map** (Impact H, Effort M–L).
   - Read a field-checked club OCAD map with panmap (NZ-made, reads `.ocd`) to GeoJSON.
   - Rasterise to 401/403/405/406/408/410/520/521 classes, and score mapgen output with kappa / balanced accuracy / F1 per class on 2–5 m cells, with a ±10 m registration search.
   - Then tune thresholds with Optuna, as mapant-germany did.
   - Why: every source says tuning is terrain-specific (Petrovič; mapant-germany).
   - NZ: Cromwell first, then one hill-suburb area.
   - Sources: grst/mapant-germany `scripts/score.py`; kiwirm/panmap.
3. **Close the OSM rule gaps in section 6** (Impact M–H, Effort S).
   - Changes: sidewalks/crossings → null; driveways → flagged; `access=private` flag; `tunnel=building_passage` flag; `man_made=embankment` → 104; `natural=shrubbery` → 520/410 with flag; swimming pools → 301; culverted drains → null.
   - Why: duplicate footpath lines next to every NZ street are the most visible artefact.
   - Sources: oobrien/oomap StreetO layers; Mapper CRT.
4. **Raster-space generalisation with nested class cut-outs and `coverage_simplify`** (Impact H, Effort M).
   - Before vectorising, apply growing-kernel close/open (7/3, 9/5, 11/7 px at 0.5 m; scale to the ISSprOM 1:4000 minimums).
   - Then remove islands densest first and fill holes lightest first, cut classes from each other, and run `shapely.coverage_simplify` (about 0.5 m at 1:4000).
   - Open areas: closing only (Schaad).
   - Why: fewer compliance fix-ups, shared boundaries, no slivers.
   - Sources: cassini `src/vegetation_areas.rs`; Trier 2015; lidar-o.
5. **Density normalisation: 0.5 m voxel thinning, pulse-based test thinning, min-pulse guard** (Impact M–H, Effort S–M).
   - Voxel-thin before counting (cassini `VOXEL_SIZE 0.5`).
   - Mark cells with fewer than about 8 pulses as no-data (lidar-o).
   - Thin by whole pulses (GPS-time hash) when simulating sparse surveys in tests (mapant-germany `thin_laz.py`).
   - NZ: survey density varies 1–20+ pts/m², with overlap stripes.
6. **Normalised convolution for no-data** (Impact M, Effort S).
   - `blur(v*mask)/blur(mask)`, with the mask excluding cells under building roofs and water.
   - Why: in sprint areas roofs cover 30–50% of cells. Plain blurs drag density toward zero next to every building, giving white halos inside hedges and gardens.
   - Source: cassini.
7. **Shelterbelt and tall-hedge detector** (Impact M, Effort M).
   - Extend `barriers.py` beyond `MAX_HEIGHT_M=2.5`: linear CHM objects (height over 2.5–4 m, width under 8 m, length over 20–30 m).
   - Ground-return share under the canopy decides 405-with-canopy-flag (pines) or 410/410.1 impassable (macrocarpa, privet).
   - NZ-specific; there is no counterpart elsewhere.
   - Inputs: Trier/Schaad bands plus the mapgen nDSM.
8. **Intensity template** (Impact M, Effort S).
   - PDAL `writers.gdal` on `Intensity`, IDW at 0.2–0.5 m, ground and low points only, added to the .omap templates.
   - Why: it separates asphalt, concrete, grass and paint lines under tree canopy and in shade, where aerial imagery fails.
   - Source: xc-racer3/PDAL-Basemaps `PDAL-LAS-to-Intensity.json`.
9. **pullauta ini adjustments for the sprint run** (Impact M, Effort S, needs testing).
   - `groundboxsize=3` (matches the ini's own guidance and Petrovič); `greendetectsize=2` (mapant-germany tuned sets).
   - Fewer shades, e.g. `greenshades=0.27|0.81|1.89` (mapant-germany) or `0.64|0.98|1.37` (Petrovič), so bit levels map one-to-one to 406/408/410.
   - `yellowheight=0.8–0.9`, `yellowthresold=0.8` (MapantES, for 0.5–4 pts/m²); `knolls=0.9` (fewer, more distinct, given the ONZ "over-sensitive" note).
   - Optionally a cliffs-only run with `cliff1=0.8 cliff2=1.6` as a second wall/bank signal to cross-check `barriers.py`.
   - Treat `cliff4` (a drop of 7.15 m or more, hard-coded) as "impassable" with high confidence.
10. **Cliff/rock feature split** (Impact L–M, Effort M).
    - Steep cells (slope over 60° on a 0.5 m DEM) are grouped.
    - Compact blobs 1 m or more above their surroundings and under 9 m (scale down for sprint) → 205 boulder / 206 boulder cluster.
    - Wide steep areas → 206/area; the rest → 202 centreline with spur pruning.
    - NZ: Otago schist tors, Port Hills volcanic outcrops and campus rock gardens.
    - Source: cassini `src/cliff_features.rs`.
11. **Contour polish** (Impact L, Effort S).
    - Two Chaikin passes on contours; mask contours inside water polygons; depressions in a distinct QA colour (mapant.fi purple) to spot stormwater basins.
    - Source: mapant-germany fork keys `contour_chaikin=2`, `contour_mask=lake`.
12. **Startup check: every symbol code in the rules exists in the ISSprOM template; verify grivation** (Impact L–M, Effort S).
    - Sources: lidar-o's grivation/declination bug; laz2omap notes.

---

## Sources

- karttapullautin (Rust): https://github.com/karttapullautin/karttapullautin (`pullauta.default.ini`, `osm.txt`, `src/vegetation.rs`, `src/cliffs.rs`, `src/knolls.rs`, `src/config.rs`)
- cassini: https://github.com/NicoRio42/cassini; docs at https://cassini-9vk.pages.dev/reference/configuration-reference
- lidar-o: https://github.com/guiguoz/lidar-o
- Blaze: https://github.com/Trailblaze-Software/Blaze
- PDAL-Basemaps: https://github.com/xc-racer3/PDAL-Basemaps
- mapant-germany: https://github.com/grst/mapant-germany; mapant-nf: https://github.com/grst/mapant-nf
- MapantES: https://github.com/manudona92/MapantES; mapant-scripts: https://github.com/NicoRio42/mapant-scripts; mapant.bb: https://github.com/bidwbb/mapant.bb
- laz2omap: https://github.com/laz2omap/laz2omap
- Mapper CRT: https://github.com/OpenOrienteering/mapper/tree/master/symbol%20sets (`OSM-ISSprOM 2019.crt`)
- osm2xmap: https://github.com/sembruk/osm2xmap; osm-omap: https://github.com/kolesar-andras/osm-omap
- OpenOrienteeringMap: https://github.com/oobrien/oomap (`maptiler/styles/inc/layers_streeto_*.xml.inc`)
- panmap: https://github.com/kiwirm/panmap
- Trier 2015: https://journals.vilniustech.lt/index.php/GAC/article/view/2834
- Schaad 2017: https://unigis.at/files/Mastertheses/Full/103226.pdf
- Petrovič 2017: https://ica-proc.copernicus.org/articles/1/92/2018/ica-proc-1-92-2018.pdf
- MapAnt: https://www.mapant.fi/about.php, https://mapant.no, https://github.com/manudona92/MapantESP
- LASmoons Jurado: https://rapidlasso.de/lasmoons-manuel-jurado/
- ONZ: https://www.orienteering.org.nz/mapping/, http://wiki.orienteering.org.nz/doku.php?id=mapping:automatedmapping, https://www.orienteering.org.nz/?p=63259
- BSAR NSW: https://www.bsar.org.au/?p=2525
- Svensk Orientering OCAD guide 2025 (part 2, lidar in OCAD): orientering.se (URL in notes-C)

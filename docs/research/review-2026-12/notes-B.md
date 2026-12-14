# Notes B: lidar-to-orienteering-basemap repos (PDAL, Blaze, MapAnt family)

Researched 2026-12-14 with `gh api`. Downloads are in `<scratch>/dl/b/`.
Baseline for the ini diffs is upstream `karttapullautin/karttapullautin` `pullauta.default.ini`, saved at
`dl/b/kp/pullauta.default.ini`. The diff script is `<scratch>/inidiff.py`.

Licence note: GPL-3 repos (Blaze, mapant-germany, mapant-nf, cassini) are fine to learn ideas and numbers from.
Do not copy their code into mapant unless mapgen is GPL-compatible. MapantES and mapant.bb have no licence,
so their files can't be reused, but their parameter values are facts we can cite.

---

## 1. xc-racer3/PDAL-Basemaps (MIT)
https://github.com/xc-racer3/PDAL-Basemaps

A bash script (`basemap-batch.sh`) and three PDAL JSON pipelines that build reference rasters for tracing a basemap.
It can also run rusty-pullauta.
- `PDAL-LAS-to-DEM.json`: `filters.range` `"limits": "Classification[2:2]"` then `writers.gdal`, with
  `"output_type": "idw", "resolution": 0.2, "radius": 2, "power": 2, "window_size": 1`, `nodata -9999`.
- `PDAL-LAS-to-Veg-Height.json`: `filters.hag_nn` then `filters.ferry` `"HeightAboveGround=>Z"` then a gdal IDW at 0.2 m with
  `"window_size": 5`. The window fills holes.
- `PDAL-LAS-to-Intensity.json`: `"dimension": "Intensity"`, IDW at 0.2 m. The output is coloured with `color_intensity.txt`.
- Canopy colour ramp `color_veg-height.txt`: `0 yellow-white`, `1 255 0 0` (red), `2 0 255 0` (green), `20 0 0 255`, `50 0 0 0`.
  The script prints "0m = Yellow - 1m = Red 2m = Green - 20m = Blue - 50m = Black".
- Slopeshade `color_slope.txt`: `0 255 255 255` / `90 0 0 0`, from `gdaldem slope -p` (percent).
- Contours: `gdal_contour -i 0.5` on the 0.2 m DEM, split with `ogr2ogr -where` modulo filters into 1/5/25 m,
  2/10 m or 2.5/12.5 m sets (`elev %5 = 0 AND elev %25 != 0` and similar).

**For mapgen:** we already do more than this. Worth adopting:
- an **intensity raster** template, because paved, grass and gravel separate well on intensity;
- a **slope-percent template** (white to black) in the .omap for checking cliffs and walls by hand;
- the **0.5 m master contour + modulo split** pattern. It makes index and form-line selection a pure attribute filter.

---

## 2. Trailblaze-Software/Blaze (GPL-3.0)
https://github.com/Trailblaze-Software/Blaze

A C++ tool with a GUI and a QGIS plugin. It turns LAS into a vege/contour/stream map and **writes `map.omap` with an `"issprom"` option**
(`render.map_spec`: `"isom"` or `"issprom"`). GPKG layers are named `<ISOM code>_Name`, e.g. `405_Forest`.
`symbol_code_for_layer()` parses the code prefix, and `streams` maps to 305 in sprint maps and 304 otherwise.
It also writes `.crt` files so Mapper's File > Import of the gpkg assigns symbols. Templates go into the omap:
`final_img_vector`, `final_img`, `vege_color`, `ground_intensity`, `slope`, `fine_slope`. Only fine_slope is
visible by default, "the one to draw cliffs, knolls and form lines from".

Settings in `assets/default_config.json`, quoted:
- grid: `"bin_resolution": 0.5`, `"downsample_factor": 3` (smooth DEM 1.5 m), `"vegetation_grid_resolution": 3.0`,
  `"contour_dem_resolution": 9.0`. Sparse data (NSW) uses `bin_resolution 2.5` and `contour_dem_resolution 7.5`.
- ground: `"min_ground_intensity": 100, "max_ground_intensity": 1000`. Other options: `use_only_ground_class` (default true) and
  `outlier_threshold_m`. With 0 it picks automatically: spikes above `bin_resolution` are removed from the fine grid, scaled by downsample on the smooth grid.
- contours: formline 2.5 (width 0.1), normal 5.0 (0.14), index 25.0 (0.25), `"min_points": 5`.
- water: `"sink_min_area_m2": 500, "sink_depth_m": 3`, minor stream `catchment 0.03` (0.18 mm), major `0.2` (0.3 mm).
- **vege** (`"background_color": "50% yellow"`):
  - band `canopy` `min_height 2.5`, `max_height 100`, `smooth_radius 2`. `blocking_threshold 0.1` gives `405_Forest`, `min_area_m2 30`, `min_hole_area_m2 100`.
  - band `green` `min_height 0.5`, `max_height 2.5`, `smooth_radius 3`:
    - `0.1` gives `406_Slow_Running` (min_area 100, hole 100)
    - `0.4` gives `408_Walk` (min_area 50, hole 100)
    - `0.7` gives `410_Fight` (min_area 30, hole 50)
  - Sparse configs (`ib_config.json`, `low_res_config.json`) raise the green thresholds to **0.2 / 0.6 / 0.8**.
- **Algorithm** (`src/lib/vegetation/vegetation.hpp`): for each vege cell,
  `blocked_proportion = in_band / (in_band + below_band)`. It counts only points with `-1 < hag < max_height`, where "below" means `hag < min_height`.
  So the value is the fraction of laser shots that reached the band, of those that got as low as the band (light-blocking ratio).
  The result is low-passed over `smooth_radius` cells, thresholded per colour, and polygonised.
  `filter_by_min_area` and `filter_small_holes` then drop polygons and holes per layer. Exteriors are CCW and holes CW.
- Cliffs (`src/lib/cliff/cliff.hpp`): slope comes from the nearest up and down contour points,
  `(h_up - h_down) / dist`.

**For mapgen:**
- (a) Use the **"blocked proportion" density metric**, i.e. points in band over points in or below band. Compared with raw counts it is robust to point density (1 to 4 pts/m²).
  Default thresholds are 0.1/0.4/0.7, or 0.2/0.6/0.8 for sparse data.
- (b) Set **per-symbol min_area and min_hole_area** in m². Blaze uses 30–100 m² at 1:15000. ISSprOM minimums are smaller, so scale them down.
- (c) Filter ground points by **intensity band** and remove **DEM spikes**.
- (d) Add a **fine slope raster as an omap template**.
- (e) Add **`.crt`-driven import**.

---

## 3. NicoRio42/mapant-scripts (MIT) and NicoRio42/cassini (GPL-3.0)
https://github.com/NicoRio42/mapant-scripts and https://github.com/NicoRio42/cassini

mapant-scripts is the original mapant.fr orchestration in Python and LAStools. It has no pullauta.ini.
- Thinning: `las2las64 -i in\<f> -keep_every_nth 4` then `lasindex64` (`lidar_thin_index.py`).
  This is naive point thinning; see the grst note below on why pulse thinning is better.
- `lidar_delete_overlap`: removes PNG tiles that fall in a precomputed overlap GeoJSON per part. The rest is PNG to web-tile pyramid (Pillow).

**Cassini** is Nico Rio's Rust successor, the current mapant.fr engine. It is a more useful reference.
- `constants.rs`: `DEM_BLOCK_SIZE 0.5`, `VEGETATION_BLOCK_SIZE 1.0`, `BUFFER 200` (m), and `VOXEL_SIZE 0.5`. Points are
  **voxel-thinned at 0.5 m before counting**, which normalises for density and overlapping strips.
- Vegetation layers by HAG: `VEGETATION_LAYER_HEIGHTS = [0.0, 1.0, 4.0, 30.0]` (low/medium/high). The alternative mode uses ASPRS classes 3/4/5.
- Config defaults (configuration-reference.mdx):
  - `yellow_threshold 1.0`: a cell is yellow 403 if its **3x3 minimum** of high-veg count is at or below the threshold, otherwise white.
  - `green_threshold_1/2/3 = 1.0/2.0/3.0`: points per 1 m cell of **gaussian-blurred** medium density (blur radius **2 m**) give 406/408/410.
  - `low_vegetation_density_threshold 1.0` (low layer blurred with radius **4 m**) gives undergrowth 407/409 or merges into green.
  - `cliff_threshold_1 60.0` gives 202 and `cliff_threshold_2 60.0` gives 201 (arbitrary incline on the 0.5 m DEM).
- No-data handling: blur uses a **normalised convolution**, blur(values)/blur(mask), so cells without lidar (water, edges) don't bias density.

**For mapgen:**
- Voxel-thin to 0.5 m before density, or use a pulse-based ratio.
- Use a 3x3 minimum filter for yellow/open.
- Use a gaussian blur radius of about 2 m for green, which is right for 1:4000.
- Use a normalised convolution over no-data.
- Keep 3 HAG bands: 0–1, 1–4 and 4–30 m.

---

## 4. grst/mapant-germany (GPL-3.0)
https://github.com/grst/mapant-germany

This is the production MapAnt Germany with per-state Nextflow pipelines. It also contains an **Optuna parameter-tuning
harness that scores KP output against real orienteering maps** (`karttapullautin_param_tuning/`).

### Production ini, quoted
`processing_pipeline/bayern/conf/pullauta.bayern.ini`. Saarland is identical except `experimental_use_in_memory_fs=1`.

| key | value | default |
|---|---|---|
| greenground | 0.86 | 0.9 |
| greenhigh | 2.29 | 2 |
| topweight | 0.69 | 0.80 |
| zone1 / zone2 / zone3 | 0.96\|2.54\|99\|1 / 2.54\|3.28\|99\|0.14 / 3.28\|5.66\|8\|0.26 | 1.0\|2.65\|99\|1 / 2.65\|3.4\|99\|0.1 / 3.4\|5.5\|8\|0.2 |
| thresold1..3 | …\|0.068 | …\|0.1 |
| thresold4..5 | …\|0.083 | …\|0.1 |
| pointvolumefactor | 0.15 | 0.1 |
| firstandlastreturnfactor | 1.01 | 1 |
| lastreturnfactor | 0.84 | 1 |
| greenshades | 0.27\|0.81\|1.89 (3 shades) | 0.2\|0.35\|0.5\|0.7\|1.3\|2.6\|4\|99… |
| greenshadeisom (new key) | 406\|408\|410 | 406\|406\|408\|408\|410 |
| vegesimplify (new) | 3 (Douglas-Peucker m) | 2.0 |
| medianboxsize / medianboxsize2 | 11 / 2 | 9 / 1 |
| yellowheight / yellowthresold | 0.83 / 0.899 | 0.9 / 0.9 |
| yellowmedianboxsize | 1 | 0 |
| yellowfirstlast (new) | 1 | – |
| smoothing | 1.2 | 0.7 |
| batchbuffer | 127 | – |
| contour_mask | lake (no contours/formlines/knolls inside `lake` rule areas) | – |
| contour_chaikin | 2 (two Chaikin corner-cutting passes so small hills stay round) | – |
| decorate_depressions / depressions_color | 0 / 200,0,200 | 1 / 166,85,43 |

Cliff, knoll and formline settings stay at the KP defaults in production.

### Tuned sets
`karttapullautin_param_tuning/bayern/params/`, fitted to 16 omaps.me maps.
- las12: greenground 0.71, greenhigh 3.69, topweight 0.28, greendetectsize 2, zone1 0.61|4.69|99|1,
  zone2 4.69|6.42|99|0.55, zone3 6.42|9.13|8|0.59, thresold1–3 …|0.008, thresold4–5 …|0.132, pointvolumefactor 0.19,
  lastreturnfactor 0.01, firstandlastreturnasground 1, greenshades 0.570|1.872|5.095, vegesimplify 5.56,
  medianboxsize 13, medianboxsize2 9, yellowheight 0.5, yellowthresold 0.891, yellowmedianboxsize 6, yellowfirstlast 3, curviness 1.0.
- las14: zone1 0.79|1.96|99|1, zone2 1.96|2.70|99|0.34, zone3 2.70|6.48|8|0.57, greenshades 0.644|2.356|4.828,
  groundboxsize 3, medianboxsize 23, medianboxsize2 7, vegesimplify 1.31, pointvolumefactor 0.42.
- las12-detail / -clean, cliff keys: `cliff1=0.69`, `cliff2=1.50`, `cliffthin=0.55`, `cliffsteepfactor=0.32`,
  `cliffflatplace=3.26`, `cliffnosmallciffs=11.80`. Yellow: `yellowheight=0.24`, `yellowmedianboxsize=13`.
  Detail adds `greendetectsize=8`, `medianboxsize=25`.
- Takeaways (`agent_skill/reference/bavaria.md`):
  - The tuned sets give "fewer, larger, smoother green patches (medianboxsize 15–23, greendetectsize 2, vegesimplify 0.9–1.3 for LAS 1.4)".
  - **Data generation (LAS 1.2 vs 1.4, i.e. multi-return share) mattered more than density.** "Point density (25 %, 50 % thinning) did not change the optimum."
  - With defaults the LAS 1.4 side was about 13 points greener.

### Scoring method
`agent_skill/reference/method.md`, `scripts/score.py`.
- The reference map is classified by **CIELAB nearest ink** into white/401/403/406/408/410.
- The scorer masks purple, water, buildings and OSM farmland.
- It compares **10 m majority cells**: green balanced accuracy, quadratic-weighted kappa, and open-land F1.
- Readability is −|log(edge length ratio)|.
- Registration searches a shift of up to ±40 m by cross-correlation.
- This is directly reusable as a design for a mapgen regression test against a hand-made sprint map.

### Pulse-based thinning
`bayern/scripts/thin_laz.py`. "A lower pulse density is not the same as dropping random points: every return of a dropped pulse has to go,
or the ratio of first to later returns ... would stay unchanged." The script keeps a pulse if `splitmix64(gps_time) < fraction`,
which is deterministic across tiles.

### OSM vectorconf
`processing_pipeline/bayern/conf/osm.txt`, format `desc|ISOM2000code|key=val&key!=val`. The codes are **ISOM 2000** and are
translated to ISOM 2017-2 with Mapper's `isom2000-isom2017-2.crt`. Main rules:
- barrier!= gives 524
- power=line|minor_line gives 516, tower|pole gives 516P
- building!= gives 526
- landuse residential|farmyard|industrial|commercial|retail|garages gives 527 (settlement)
- amenity=parking, leisure=pitch|playground give 529
- landuse=farm gives 401, orchard gives 527
- railway=* (rail, light_rail, tram…) gives 515
- waterway!=&waterway!=riverbank gives 306
- water=river|stream|canal|ditch|drain and natural=water give 301
- highways:
  - motorway…tertiary(_link), residential, lane give 503
  - living_street, unclassified, service, road, footway(paved and unpaved), bus_guideway, shared* give 504
  - pedestrian, track, cycleway give 505
  - path, bridleway, steps give 507
  - every highway rule is duplicated with `bridge=yes` to `<code>T` (tunnel/bridge variant), else `bridge!=yes`.

---

## 5. grst/mapant-nf (GPL-3.0)
https://github.com/grst/mapant-nf

The generic Nextflow version of the German pipeline. `assets/pullauta.ini` is **stock KP defaults**, plus `batch=1`, `processes=4`, `vectorconf=osm.txt`.
Its osm.txt is the older mapant.fi style: `power line|524|barrier!=` (sic, the label is wrong), `power!=` gives 516, `settlement|527|landusedisabled=residential`
(intentionally disabled), `railway!=` gives 515, and the highway table is the same as above.

Operational lessons from `CLAUDE.md` and `bin/`:
- **ogr2ogr's default osmconf.ini drops keys.** `lines` has no `power`, `multipolygons` no `water` or `waterway`. The rest folds into `other_tags`, so
  "`power=line` matches nothing and `power!=` everything". `bin/osmconf.py` builds osmconf.ini from the keys the rules use.
  It also warns about the 10-char DBF names (`admin_level` truncates to `admin_leve`).
  Relevant if mapgen ever goes through ogr/shapefiles. With Overpass JSON we're safe.
- **127 m halo:** KP batch reads every input within 127 m of a tile. Halo tiles lend points but are not rendered.
- A KP panic aborts the whole run. `run_pullauta.py` drops to `processes=1` to find the bad tile and blacklists it.
  It checks PNG IEND to tell finished tiles from half-written ones.
- The ISOM 2000 to 2017-2 crosswalk is in `assets/isom2000-isom2017-2.crt`, e.g. `104 → 106`, `113.1 → 117.1`, `202.2 → 203`, `304 → 305`, `305 → 306`, `308 → 310`.

---

## 6. manudona92/MapantES (no licence file)
https://github.com/manudona92/MapantES

MapAnt Spain. PNOA lidar at **0.5–4 pts/m²**, which is close to NZ densities. Ten regional inis are in `PULLAUTA_INI/`, plus
`KP_Mapant/pullauta.ini` and `osm.txt`. They use the old Perl-era keys (`vegemode=0`).
Common pattern in **every** ini: `undergrowth=9999`, `undergrowth2=9999` (undergrowth disabled), `lightgreentone=180` (default 200),
`formlinesteepness=0.42` (default 0.37), `knolls=0.9–1` (default 0.6), `smoothing=0.9–1.5` (default 0.7), `yellowheight=1.0–1.2` (default 0.9),
`yellowthresold=0.79–0.8` (default 0.9). Most also set `thresold1=0.20|3|0.5`, `thresold5=7|99|0.1`, `cliff1=1.3–1.5`, `cliff2=2.3–2.5`.

| file | zone1 | zone2 | zone3 | greenshades | cliff1/2 | smoothing / knolls |
|---|---|---|---|---|---|---|
| KP_Mapant/pullauta.ini | 1.2\|3.2\|99\|1 | 4.1\|6\|12\|0.5 | default | 0.1\|0.2\|…\|3.0 (30 steps) | 1.3/2.3 | 0.9/0.9 |
| Asturias_1 | 0.5\|4\|25\|0.5 | 4\|7\|10.0\|0.4 | default | 0.15\|0.8\|99\|1.4 | 1.3/2.3 | 1.5/0.9 |
| Canarias_1 | 1.2\|3.2\|99\|1 | 3.2\|4.1\|99\|0.5 | 4.1\|6\|12\|0.5 | 0.15\|0.8\|99\|1.8 | def/2 | 0.9/0.9 |
| Euskadi_1 | 1.0\|3\|99\|1 | 3\|4\|99\|0.1 | 4\|5.5\|8\|0.2 | 0.08\|0.5\|99\|1.8 | 1.5/2.3 | 1/1 |
| Extremadura_N_1 | 1.0\|3\|99\|1 | 3\|5\|99\|0.1 | 5\|5.5\|20\|0.1 | 0.33\|0.9\|99\|3 | 1.5/2.5 | 1.5/0.9 |
| Galicia_1 | as Extremadura | | | 0.15\|0.8\|99\|1.8 | **0.8/1.6** | 1.5/0.9 |
| Madrid_2 | as Extremadura | | | 0.33\|0.9\|99\|3 | def/2 | 1.5/0.9 |
| Madrid_2/3_ruido ("noise") | as Extremadura | | | **0.40\|1.3\|99\|3.5** | (3: 1.4/2.3) | 1.5/0.9 |
| Navarra_5 | 1.0\|3\|99\|1 | 3\|4\|99\|0.1 | default | 0.35\|1.8\|99\|4.5 | 1.5/2.5 | 1/1, `thinfactor=0.5` |
| Rioja_1 | 0.2\|4\|99\|1 | 6\|8\|99\|0.4 | default | 0.32\|0.8\|99\|1.4 | 1.5/2.2 | 1/1, odd thresold1..6 |

Notes:
- "ruido" (noise) variants are the noisy-data answer. They **raise the greenshades** thresholds rather than filtering points.
- Asturias uses thresold1–5 weights of 0.41–0.47 (default 0.1), so canopy counts more there.
- Their osm.txt differs from mapant-nf only in `railway|504|railway!=`.
- `fastighetskartan.txt` is a sample rules file for Swedish cadastral (`DETALJTYP=HUS` gives 526, `VATTEN` gives 301, `SANK` gives 310, etc.), showing
  the same `desc|code|FIELD=VAL` format works on any national shapefile, not just OSM.
- **Settings to consider for 1–4 pts/m² NZ data:** start greenshades at about `0.15|0.8|99|1.8` and raise it if noisy.
  Use `yellowthresold=0.8`, `yellowheight=1.1`, `cliff1=1.3–1.5`/`cliff2=2.3–2.5`, `knolls=0.9`, `smoothing=1.0–1.5`, and `formlinesteepness=0.42`.

---

## 7. bidwbb/mapant.bb (no licence file)
https://github.com/bidwbb/mapant.bb

An early-stage plan and docs repo for US school maps. No ini or code yet (8 files: README, ABOUT-KP/LIDAR/MAPANT, PLAN, CLAUDE.md).
Useful bits:
- feet-based data can skip reprojection with `coordxfactor=0.3048`, `coordyfactor=0.3048`, `coordzfactor=0.3048` in pullauta.ini;
- "Vegetation classes (3/4/5) improve green mapping quality";
- a planned "town adapter" config that maps municipal GIS feature classes to ISOM symbols, the same idea as mapgen's YAML tag→symbol rules;
- it points to Cassini's two-step design: PDAL once per tile to intermediate DEM and veg rasters, then render with neighbour rasters as buffer. This avoids re-reading points 10+ times.

---

## Ideas for mapgen, ranked
1. **Density-invariant vegetation metric.** Use Blaze's `in_band/(in_band+below)` blocking ratio, or Cassini-style 0.5 m voxel thinning and then per-m² counts.
   Thresholds: Blaze 0.1/0.4/0.7 for 406/408/410, or 0.2/0.6/0.8 for sparse data. Cassini 1/2/3 points/m² after a 2 m gaussian blur.
2. **HAG bands.** Cassini uses 0–1 / 1–4 / 4–30 m. Blaze uses green 0.5–2.5 and canopy 2.5–100. KP's tuned zone1 starts at 0.5–1.0 m and goes to 2.5–4.7.
3. **Open land (403/401).** Use a 3x3 *minimum* of the high-veg count at or below 1 (Cassini). KP equivalents: yellowheight 0.83–1.2 and yellowthresold 0.79–0.9.
   grst found F1-optimal open land when they tuned against real maps; BA-optimal drew 1.4× too much.
4. **Per-symbol min area and min hole area** after polygonising, plus a Douglas-Peucker `vegesimplify` of about 1–3 m. Blaze uses 30–100 m² at 1:15000.
5. **Normalised convolution** so no-data cells (water, voids) don't bias green near lakes. Also mask contours inside lakes (`contour_mask=lake`),
   and use **Chaikin ×2** on contours.
6. **Pulse-based thinning** keyed on GPS time to simulate sparser NZ campaigns in tests. Random-point thinning distorts the return ratios.
7. **Ground cleanup.** Use the intensity band filter and DEM spike removal (`outlier_threshold_m ≈ bin_res`) from Blaze.
8. **Regression scoring against a hand-drawn sprint map.** Use grst's method: CIELAB ink classification, 10 m majority cells, kappa over white/406/408/410,
   open-land F1, edge-length readability, and ±40 m registration.
9. **Templates in the .omap.** Add fine slope (from the 0.5 m DEM), intensity, and canopy height (ramp 0 yellow, 1 red, 2 green, 20 blue).
10. **OSM table sanity.** Check four things against the MapAnt tables:
    - bridges get a separate variant (`bridge=yes` gives `<code>T`);
    - paved and unpaved footways are told apart;
    - the residential/farmyard/industrial/retail/garages landuse set becomes "settlement" at forest scale. At sprint scale mapgen should keep mapping individual features (paved area, building, OOB) and not blanket landuse;
    - power lines (`power=line|minor_line` and `tower|pole` points) get a rule.

    Remember that the MapAnt tables use ISOM 2000 codes and the `.crt` crosswalk.

# Terje Mathisen's LAStools workflow for orienteering base maps

Researched 2026-12-09 for mapgen. Compares Terje Mathisen's lidar-to-base-map workflow with mapgen's pipeline (PLAN.md sections 4 to 5a, `src/mapgen/pipeline.py`, `src/mapgen/terrain/lastools.py`, `config/pullauta-sprint.ini`).

## 1. Where it is documented

The workflow is **not on lastools.github.io**. That site is the rapidlasso download and README index for LAStools. Its README files (`download/*_README.md`), the `LAStools/LAStools.github.io` repo and the `LAStools/LAStools` repo do not mention Terje or orienteering. Searches of rapidlasso.de found no blog post by or about him. The workflow lives on his own site:

| Source | URL | Date | Author |
|---|---|---|---|
| Main write-up: "Lidar point clouds to orienteering base map" | http://tmsw.no/mapping/basemap_generation.html | 30 May 2013. Scripts added 31 May 2013, bug fix 16 Aug 2013. | Terje Mathisen (TMSW, Oslo) |
| Scripts: `lidar-batch.bat` plus Perl scripts | http://tmsw.no/mapping/mapping.zip | Files dated 2013-11 to 2016-11. These are newer than the article text. | Terje Mathisen |
| LAStools Google Group, "Contour generation for orienteering maps" | https://groups.google.com/g/lastools/c/0U84YljDvJo | 2 Jun 2016 | Terje's replies. He advises smoothing the ground *points* (Gaussian-weighted, within 5 m) instead of smoothing contour lines, which avoids crossing contours. |
| LAStools Google Group, "Workflow to process LiDAR" | https://groups.google.com/g/lastools/c/u27XzHhmNRE | 2012 | Early vegetation-class experiments |
| AttackPoint thread | https://www.attackpoint.org/discussionthread.jsp/message_1284826 | 2018 | Terje uses 0.625 m or 1.25 m basemap contour intervals |

He wrote it for the JWOC 2015 base maps (Rauland/Telemark, with Norefjell as the worked example). It targets **forest** maps (ISOM) and **OCAD**. It says nothing about sprint maps or OOM. Where the 2013 article and the 2016 scripts differ, this note follows the scripts.

## 2. The workflow, step by step

Driver: `lidar-batch.bat <dir\*.laz>`. Runs on Windows with ActivePerl and the Perl GD module (GD writes the GIFs).

**Inputs:** Norwegian lidar LAZ, already ground-classified (class 2). For vector features he uses public SOSI data (roads, buildings, power lines, water, paths). An optional `vegetasjon_facit.txt` holds field-checked vegetation sample points (`E,N,CODE`).

| # | Step | Command (verbatim from the scripts) | Output |
|---|---|---|---|
| 1 | Buffered tiling | `lastile -i %1 -tile_size 250 -buffer 35 -o tiles_raw\tile -olaz -extra_pass` | 250 m tiles with 35 m buffers, which avoids edge effects |
| 2a | Ground (only when the data has no class 2) | `lasground_new -i X -fine -town -ignore_class 6 -ignore_class 9` for towns. `lasground_new -i X -ultra_fine -wilderness -bulge 2` otherwise. | Ground-classified tiles |
| 2b | "addground" void fill (`addground.pl`, own Perl) | `las2txt -parse xyzcir`. It then scans rows and columns for gaps in the ground with no class-2 cells and adds synthetic class-2 points, interpolated between the ground on either side. Converts back with `txt2las`. | Ground with no holes under dense canopy or buildings |
| 2c | Vegetation height bands | `lasheight -drop_below -5 -drop_above 100 -classify_between 0.3 1.3 3 -classify_between 1.3 4 4 -classify_between 4 100 5`. Bands are low 0.3 to 1.3 m (class 3), medium 1.3 to 4 m (class 4), high above 4 m (class 5). `-medium 4` sets the medium/high split; he used 3 m at Rauland. | Height-classified tiles |
| 2d | Buildings | `lasclassify -olaz -step 3` | Class 6 buildings |
| 3 | Contours, dot knolls, depressions (`gen-dxf-iso-dep.pl -contour_intervals 25,5,1`) | Runs `las2iso -keep_class 2 -smooth 2 -simplify 1 -concavity 0 -iso_every <int> -otxt -stdout` once per interval (25 m index, 5 m contour, 1 m auxiliary). The 2013 article used 0.25 m steps, regrouped into 25, 5, 2.5 and 1.25 m classes. Contours are clipped to the tile core and spliced across tile edges. | `<dir>_contours.dxf` plus `.crt` (OCAD DXF symbol map: 101, 102, 103, 104 slope line, 112 dot knoll, 115 depression) |
| 3a | Knoll and depression detection | Looks for closed loops nested at least 3 deep (`$INNER_LOOPS = 3`). The direction of height change decides knoll or depression. Small loops become a dot knoll (112) or a small depression (115). Loops above a size threshold (`$a > 30` in the script) stay as contours, with slope ticks (104) on depressions. | Inside the DXF |
| 4 | DEM and slope (`gen-slope-asc-x.pl -cliff 35`) | `las2las -keep_class 2 [-keep_random_fraction f]` thins the input to at most 1.25 M points per tile. Then `las2dem -keep_class 2 -extra_pass -slope -set_min_max 0 90 -use_tile_bb` writes slope in degrees, and `las2dem -keep_class 2 -extra_pass -elevation -use_tile_bb` writes elevation. The per-tile ASC files are merged into one grid. | `<dir>_elevation.asc` (DEM imported into OCAD). `<dir>_slope.gif` plus `.gfw` (grey slope with a power-0.7 stretch). |
| 5 | Cliffs | Raster threshold on slope: every cell steeper than `-cliff` degrees (default 45, run with 35) gets a black dot. The 2013 article split this into three bands (1 to 2 m, 2 to 3 m and more than 3 m drop per 1 m horizontal). The current script keeps those bands commented out. | `<dir>_cliff.gif` plus `.gfw`, a transparent background image. Not vectors. |
| 6 | Vegetation (`gen-veg-multi-12bit.pl`) | `las2txt -parse xyzc` puts points into 2 × 2 m cells. A 5 × 5-cell window with quadratic falloff (out to about 5 m) builds a histogram of ground / low / medium / high returns. Rules: more than 98 % ground returns is open land (yellow). High above 10 % is forest. Low above 10 % adds undergrowth (stripes). Medium above 10 % adds green. With no high vegetation, both thresholds rise to 25 %. A centre-weighted majority vote over 7 × 7 cells (14 × 14 m) removes speckle. With a facit file, the script instead picks the nearest benchmark class (training by example). | `<dir>_vegetation.gif` in a palette of white, yellow, 403 / 406 / 408 / 410 greens and 407 / 409 stripes |
| 7 | Vegetation to vectors (`veg2dxf.pl` plus `veg2dxf.crt`) | Traces raster regions into areas | DXF areas mapped to 211 / 403 / 406 / 407 / 408 / 409 / 410 |
| 8 | Map data | `sosi_2_dxf.pl` | DXF with elevations, including areas with holes |

**Into OCAD:** contours and vegetation go in through DXF import with the `.crt` symbol mapping. The DEM goes in as `.asc` through OCAD's DEM import. Slope, cliff and vegetation GIFs with world files become background maps. **Into OOM:** the article does not cover it. OOM can open the DXF as a template or import it, and can load the GIF + GFW (or a GeoTIFF) as a georeferenced template.

**Parameters, summarised:** contours 25 / 5 / 1 m in the scripts. He has also used 0.625 m and 1.25 m basemap contours. Smoothing uses las2iso `-smooth 2 -simplify 1`; in 2016 he recommended smoothing the points instead of the lines. Vegetation bands: 0.3 / 1.3 / 4 m (3 m in some areas). Cliffs: slope at least 35° to 45° on a 1 m ground grid. Vegetation cells are 2 m, sampled over about 5 m, with a 14 m majority filter.

Steps 4 and 5 thin each tile to 1.25 M points with `-keep_random_fraction`. The scripts do not say why. It may keep the tiles under the point limit of unlicensed LAStools, or it may simply save memory.

## 3. Licensing

From `LICENSE.txt` and `README.md` in LAStools.github.io (Dec 2026):

- **Open source (LGPL):** laszip, lasindex, lasvalidate, lasinfo, las2las, lasdiff, lasmerge, las2txt, txt2las, lasprecision, lascopcindex, and LASlib/LASzip. The lastools.github.io landing page lists lasindex under "closed source". README.md and LICENSE.txt both list it as open source. We treat it as open, but `mapgen doctor` should not depend on it.
- **Free but closed:** lasview, demzip, demdiff, e572las, laspublish, lasoptimize.
- **Licensed (closed):** lastile, lasground(_new), lasheight, lasclassify, las2dem, las2iso, lasgrid, lascanopy, lasthin, lasoverlap, lasnoise, las2shp, blast2dem/blast2iso and others. They run free up to about 3 to 5 M points. Beyond that, unlicensed output "can be slightly distorted" (noise is added). LICENSE.txt allows free use for non-profit personal, educational or humanitarian purposes, but commercial, government and production use needs a licence. Even a hobby club map would still carry the noise, so the open-only rule stands.

| Terje step | LAStools tool | Licence | Open or Python replacement for mapgen |
|---|---|---|---|
| 1 Tiling | lastile | Licensed | Not needed: we clip and merge with `las2las -keep_xy`. For large areas, use `las2las -keep_xy` per tile with a buffer. |
| 2a Ground | lasground_new | Licensed | Not needed: LINZ data is already classified |
| 2b Ground void fill | own Perl on las2txt/txt2las | **Open** | numpy: grid the class-2 points, fill holes with `rasterio.fill.fillnodata` or GDAL `gdal_fillnodata` |
| 2c Height bands | lasheight | Licensed | Python: compute height above ground from a ground DEM (`laspy` + DEM sampling), or rasterise each return's height minus the DEM. Pullauta already does this internally (`zone*`, `thresold*`). |
| 2d Buildings | lasclassify | Licensed | Not needed: LINZ class 6 plus LINZ building outlines |
| 3 Contours | las2iso | Licensed | **pullauta (already used)** or `gdal_contour` on a smoothed DEM |
| 3a Knolls / depressions | own Perl on contour loops | Open logic | shapely: nested closed-ring detection. Pullauta already writes knolls. |
| 4 DEM / slope | las2dem | Licensed | numpy/rasterio: grid class 2 (mean or TIN via `gdal_grid`), or use the LINZ 1 m DEM. `terrain/rasters.slope()` already exists. |
| 5 Cliff raster | own Perl on slope | Open logic | numpy threshold on slope → GeoTIFF |
| 6 Vegetation density | own Perl on las2txt | **Open** (las2txt is LGPL) | numpy histogram of return heights per 1 to 2 m cell, plus scipy/numpy weighted window and majority filter |
| 7 Vegetation vectors | own Perl | Open logic | `rasterio.features.shapes` + shapely simplify |

All of Terje's *ideas* can be reproduced with open tools. Only his *binaries* (lastile, lasheight, las2iso, las2dem, lasclassify, lasground) need a licence, and LINZ classification plus pullauta and numpy replace each of them.

## 4. Comparison with mapgen and recommendations for sprint maps

### What mapgen already covers

- Contours, form lines, knolls and depressions: pullauta at 2.5 m with `smoothing=1.0`, which smooths the grid, close to Terje's 2016 advice. `on_interval()` drops the half-interval lines.
- Cliffs: pullauta vector cliffs, clustered into lines (`dxf.cluster_cliffs`). This goes further than Terje's raster-only cliff template.
- Vegetation: the pullauta vegetation PNG is a template at 0.6 opacity. Its algorithm is similar to Terje's (return ratios per height band).
- Buildings: LINZ outlines, which beat lidar classification for sprint maps.
- Hillshade template from the LINZ 1 m DEM.

### What Terje does that mapgen doesn't

1. A **slope template** and a **cliff (steep-cell) raster template**. `terrain/rasters.slope()` exists, but `pipeline.py` imports only `hillshade`.
2. **Several contour intervals in one output**: index, contour, form line and extra form line, which the mapper can show or hide. mapgen drops every line not on the 2.5 m interval.
3. **Field-calibrated vegetation**: a benchmark file trains the classifier.
4. **Vegetation as vector areas** (veg2dxf), not only as a picture.
5. **Ground void filling** before contouring.
6. A **DEM in the output** for the mapper (OCAD `.asc`).

Terje does **not** use intensity images, lascanopy, lasgrid, lasoverlap or lasthin. Intensity, canopy and point-density rasters are not part of his workflow.

### Recommendations, prioritised for sprint maps

| Priority | Recommendation | Why for sprint | Effort |
|---|---|---|---|
| **P1** | Wire `rasters.slope()` into the pipeline. Also write a **steep-cell template**: slope ≥ 45° on the 1 m DEM as a black-on-transparent GeoTIFF, in about 3 bands like Terje's 2013 cliff1/2/3. | Retaining walls, steep banks and steps are where pullauta cliffs are weakest in urban terrain. This shows the mapper every candidate wall. | 0.5 day (numpy, already half there) |
| **P1** | Write a **ground-return intensity template**: mean class-2 intensity on a 0.5 to 1 m grid as a GeoTIFF. Read the LAZ with laspy, grid with numpy, apply a percentile stretch. Not from Terje: this is our own addition. | Paved versus unpaved ground (501 / 529 / 401), path edges, sports-court markings and kerbs show clearly in intensity. OSM `area:highway` coverage is patchy in NZ. | 0.5 to 1 day |
| **P2** | Write a **vegetation height-band raster** using Terje's histogram rules on LINZ classes 3 to 5, from heights above the DEM rather than LINZ's own classes, which are inconsistent between surveys. Use 1 m cells and a 2 to 3 m majority filter, not his 2 m cells and 14 m filter, which is too coarse for sprint. Output a template, plus optional candidate polygons (402 / 404 / 406 / 408 / 410) through `rasterio.features.shapes`, flagged for field check. | Sprint greens and rough open in parks. Pullauta's vegetation PNG is tuned for forest. Keep the 0.3 / 1.3 / 4 m bands: 1.3 m roughly separates "runnable under" from "not". | 1.5 to 2 days |
| **P2** | Add an optional **form-line layer**: keep pullauta's 1.25 m half-interval lines as an OOM *template* or as 103 candidates on a hidden part, not as map symbols. | Many sprint areas are flat. The mapper picks the form lines by hand, as in Terje's show/hide classes. | 0.5 day (`on_interval()` already separates them) |
| **P3** | Add **ground void filling** (`rasterio.fill.fillnodata`) for the xyz/DEM fallback, and check pullauta's gaps under large buildings. | Removes contour artefacts at the edges of building footprints. Pullauta mostly copes, so the benefit is small. | 0.5 day |
| **P3** | Add **calibration points** in the area YAML to tune vegetation thresholds per area, as Terje's facit file does. | Only pays off once P2 exists and areas are field-checked | 1 day |
| Skip | lastile, lasheight, lasclassify, las2iso, las2dem | Licensed, and redundant given LINZ classification, pullauta and numpy | – |
| Skip | His 25 / 5 / 1 m intervals and 14 m vegetation majority filter | Forest scale (1:10 000 to 1:15 000), wrong for 1:4000 sprint | – |

### Contour generalisation (section 5a)

Terje has nothing on street-specific contour treatment. His 2016 advice to smooth points rather than lines supports keeping pullauta's grid smoothing and doing the section 5a clean-up as vector post-processing. That clean-up covers removing contours on flat paved areas, cutting them at stairs and making them cross streets square.

## Sources

- https://lastools.github.io/ (tool index and licence groups)
- https://github.com/LAStools/LAStools.github.io (`README.md`, `download/LICENSE.txt`)
- http://tmsw.no/mapping/basemap_generation.html
- http://tmsw.no/mapping/mapping.zip (`lidar-batch.bat`, `addground.pl`, `gen-dxf-iso-dep.pl`, `gen-slope-asc-x.pl`, `gen-veg-multi-12bit.pl`, `veg2dxf.pl`, `veg2dxf.crt`), read as text only
- https://groups.google.com/g/lastools/c/0U84YljDvJo
- https://groups.google.com/g/lastools/c/u27XzHhmNRE
- https://www.attackpoint.org/discussionthread.jsp/message_1284826

## 6. Re-read 2026-12-09: tmsw.no article and the Attackpoint thread

Sources: https://www.tmsw.no/mapping/basemap_generation.html (2013 article) and
https://www.attackpoint.org/discussionthread.jsp/message_1295992 ("Understanding
Terje Mathisen's scripts", June 2018; Terje answers).

- **Full coverage.** Every 2 x 2 m cell gets a class (white, yellow, stripe
  green, light, medium or dark green). The classes come from a weighted
  histogram of ground, low, medium and high returns within about 5 m, then a
  centre-weighted majority vote. Nothing is left unclassified. mapgen copies
  this with the gap-fill step (`features/gaps.py`): slivers join their
  neighbour, and larger gaps take their landcover class.
- **Height bands.** The article's command uses `-classify_between 0.3 1.2 3`;
  its prose and the 2016 scripts say 1.3 m. Terje on Attackpoint: green stripes
  "are supposed to occur when you have significant density of returns in the
  knee to chest range (30 to 130 cm)."
- **Calibration beats parameters.** In `vegetasjon_facit.txt` each line is
  `E,N,CODE`, with codes G, Y, W, DG, WS, LG, YS. Terje: "Locate a number of
  typical vegetation samples, at least 2 or 3 for each type." Each cell takes
  the class of the nearest benchmark histogram.
- **Caveats from the thread:**
  - Bad ground classification makes fake knolls, and "trees and brush
    classified as ground".
  - Height offsets between flight lines (40-50 cm) make spurious stripes in
    overlaps.
  - Winter lidar puts undergrowth on fields.
  - An urban map (Warsaw) "worked like charm".
- **Not lidar.** Buildings, roads, paths, water and power lines come from
  national vector data (SOSI); in NZ the equivalents are LINZ and OSM.
- **Unfetched leads:**
  - https://www.tmsw.no/asmaloy/ has `asmaloy_2025-07-15_issprom.zip`, a
    Terje ISSprOM sprint map to compare detail against.
  - https://tmsw.no/mapping/lidar_adaptive.7z has his newer adaptive scripts.

## 7. Detail comparison: Terje's Åsmaløy sprint map vs mapgen's bayfield (2026-12-09)

Terje's map is `asmaloy_2025-07-15_issprom.ocd` from https://www.tmsw.no/asmaloy/.
It is OCAD 2018, 1:4000, with 171 826 symbolised objects and 8.94 km² of land.
It is a rural granite island at Hvaler, not a town, so compare detail per km²,
not the mix of symbols. The figures come from a read-only OCD parser (object
index entries 40 bytes; element header 56 bytes, nItem at +44). Bayfield has
1.67 km² of land.

| per km² of land | Terje | bayfield |
|---|---:|---:|
| Knolls/depressions (109/111) | 349 | 0 |
| Rock points (2xx) | 643 | 54 |
| Rock areas (214 etc.) | 946 | 0 |
| Vegetation areas (40x/41x) | 7229 | 565 |
| Tree points (417-419) | 107 | 216 |
| Buildings (521) | 381 | 1031 |
| Path/road lines | 674 | 172 |
| Walls/fences/barriers (51x) | 125 | 24 |
| Contours (km/km²) | 66.8 | 54.3 |
| Paths 505-507 (km/km²) | 6.1 | 0.4 |
| Walls/fences 513-519 (km/km²) | 3.8 | ~0 |

Median vegetation polygon sizes in m² (Terje / bayfield): 406 27/50, 408 47/86,
410 144/62, 401 744/63.

Findings:
- **Vegetation is 13x finer.** Terje maps many small 406/408/409 patches,
  27-47 m² median. Our majority filter and sieve generalise more.
- **Knolls are missing.** On bayfield pullauta found 174 knolls and
  depressions. 158 are "ugly", and the rules drop those; cleanup removes most
  of the rest on paved areas and structures.
- **Walls and fences are the biggest urban gap.** OSM has almost none in
  Bayfield. Terje has 3.8 km/km², and an urban area should have more.
- Contours are similar. Our counts of buildings and trees are higher because the area is urban.

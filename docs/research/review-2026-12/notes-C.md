# notes-C: Published lidar-to-orienteering methods (web research, 2026-12-14)

Scope: MapAnt variants, OCAD lidar, LAStools/rapidlasso, Nordic/Swiss automation, NZ/AU, research papers.
Notation: **[VERIFIED]** means I read it in the primary source (text extracted from the PDF or page). **[UNVERIFIED]** means it comes from a search snippet or secondary summary only.
Already known to mapgen and skipped: tmsw.no (Terje Mathisen), OA "Making a map".

Blocked sources: the ocad.com wiki returns 403 to automated fetch. I did not bypass this, so OCAD-wiki parameter names are NOT captured; the OCAD material below comes from the OCAD developer's thesis instead. omapwiki.orienteering.sport, the LINZ lidar spec PDF, core.ac.uk, medium.com (somegreg) and dspace.ut.ee also returned 403 or timed out.

---

## 1. Trier (2015) — NDVD, the most concrete published runnability algorithm
- Ø. D. Trier, "Automatic mapping of forest density from airborne LiDAR data", *Geodesy and Cartography* 41(2):49–65, 2015. https://journals.vilniustech.lt/index.php/GAC/article/view/2834 (PDF: .../download/2834/2333). Open-access journal; no other licence terms stated.
- Data: Oslo area, about 2 emitted pulses/m² (and 10/m²), classified by TerraTec.
- **NDVD = (V − G) / (V + G)** [VERIFIED]. V is the number of vegetation hits in a height interval and G the number of ground hits, both counted in a neighbourhood.
  - Neighbourhood: "circular neighbourhood with radius = 2.0 m, giving equal weight to all hits within a 1,0 m radius from the centre, and linearly decreasing weight from 1.0 m to 2.0 m". Pixel 0.5 m.
  - Height band: 0.0–2.0 m was ideal, but it produced flight-strip-overlap stripe artefacts, "reduced by using the returns from 0.2–2.0 m above ground".
- **Open land (yellow)** [VERIFIED]:
  1. Aggregate vegetation height (DSM − DTM) to 1.0 m.
  2. Threshold at **0.75 m**: above is "tree vegetation", below is "open land".
  3. Opening with a 3×3 disk.
  4. Remove single white pixels and white objects under 6 px, then dilate the small trees with a 3×3 square and close with a 3×3 square, so no tree holes in open land are smaller than 5 px.
  5. Opening with a 3×3 disk again.
  6. Drop open areas under **22.5 m²**; the result is the "open areas mask" used to mask the greens.
  7. Drop open areas under **225 m²** for the final map. These areas are the ISOM-2000 1:15000 minimums; scale them to 1:4000 for mapgen.
- **Base-map vegetation height colour bands** (Table 3) [VERIFIED]:
  - 0–0.1 m: no vegetation
  - 0.1–1.0 m: low vegetation
  - 1.0–2.0 m: small trees
  - 2–12 m: medium to tall trees
  - over 12 m: very tall
- **Green classes** (Table 5, NDVD of 0.2–2.0 m aggregated to 1 m) [VERIFIED]:

  | class | speed reduction | NDVD threshold at 2 pts/m² | NDVD threshold at 10 pts/m² |
  |---|---|---|---|
  | light green "slow run" | 20–50% | −0.2 | 0.00 |
  | middle green "walk" | 50–80% | 0.20 | 0.35 |
  | dark green "fight" | 80–100% | 0.60 | 0.70 |

  Note that **the thresholds rise with point density**. That matters for mixed-density NZ lidar: 1–4 pts/m² sits nearer the 2-pt column.
- **Generalisation chain per class** [VERIFIED], using kernels that grow step by step:
  1. Close 7×7 disk, open 3×3, close 9×9, open 5×5, close 11×11, open 7×7.
  2. Subtract the open-areas mask.
  3. Open with a 3×3 square.
  4. Drop objects under 225 m² (slow run, walk) or 112.5 m² (fight).

  Rationale quoted: "If a too large kernel is used in morphological closing, then areas with quite low vegetation density area also included. The solution is to use gradually increasing kernels iteratively."
- Accuracy: 71–75% overall, against a 54.5–66% baseline. Per class: open 81–88%, normal 76–80%, slow 22–52%, walk 9–40%, fight 0–4%. **Dark green is essentially undetectable from density alone.**
- Caveat from the paper: deciduous canopy in leaf blocks pulses, while Norwegian spruce lets them through.

## 2. OCAD (Schaad 2017 thesis — the OCAD AG developer of OCAD's lidar module)
- G. Schaad, "Halbautomatische Extraktion bodennaher Vegetation aus Airborne Laserscanning-Daten als Grundlage für OL-Karten", UNIGIS MSc Salzburg, 2017. https://unigis.at/files/Mastertheses/Full/103226.pdf. Written while he was employed at OCAD AG; "Basierend auf dieser Arbeit entstand in der Kartographie-Software OCAD ein neues Modul". This is the origin of the OCAD LiDAR Point Cloud Manager vegetation classification.
- **OCAD 12 vegetation-height colour classes** (Tabelle 5) [VERIFIED]:
  - 0–0.1 m: "Keine Vegetation", yellow
  - 0.1–2 m: "Niedrige Vegetation", yellow to red
  - 2–12 m: "Kleine und mittlere Bäume", green to white
  - over 12 m: "Sehr hohe Bäume", white

  The Svensk Orientering 2025 OCAD guide confirms the display: orange/red is growth up to 2 m and green is 2–12 m ("klassificera objekthöjd" background) [VERIFIED].
- Two indices, both NDVD-style (V−G)/(V+G) [VERIFIED]:
  - **NDVD Undergrowth**: vegetation points from ground to **1.0 m** (the ISOM-2000 limit; field mappers often use 1.2–1.5 m)
  - **NDVD Vegetation**: vegetation points from ground to **3.0 m**
  - Cell 1×1 m; neighbourhoods 1×1, 3×3, 5×5 and 7×7 tested. Only ground and vegetation classes are used; overlap points are excluded.
- **Cell decision rules** (Abb. 56), in order [VERIFIED]:
  1. no points: NoData (optionally red)
  2. building class: building, which beats vegetation so tree branches over a roof do not hide it
  3. **open if there are no vegetation points or ground > 20 × vegetation points**
  4. NdvdVegetation > VeryDifficult, then > Difficult, then > Slow
  5. otherwise NdvdUndergrowth > Difficult, then > Slow
  6. otherwise forest

  Vegetation takes priority over undergrowth.
- **Calibrated thresholds** (Tabelle 23, 166 field samples, Zug CH, March/April leaf-off flight) [VERIFIED]:

  | threshold | 1×1 | 3×3 | 5×5 | 7×7 |
  |---|---|---|---|---|
  | Undergrowth Slow | −0.91 | −0.87 | −0.88 | −0.88 |
  | Undergrowth Difficult | −0.85 | −0.82 | −0.82 | −0.83 |
  | Vegetation Slow | −0.76 | −0.69 | −0.65 | −0.62 |
  | Vegetation Difficult | −0.57 | −0.45 | −0.37 | −0.35 |
  | Vegetation Very Difficult | −0.03 | 0.05 | 0.08 | −0.04 |
- Morphological filters: building cells are never filtered. **Open areas get closing only**, because even tiny clearings matter to the mapper. Undergrowth and vegetation get several open and close passes.
- Results: forest 54.8–73.7% agreement and open about 63%, but undergrowth only 2.2–18.9%. Conclusion: "Die Vegetation konnte deutlich besser detektiert werden als der Bodenbewuchs." The 7×7 neighbourhood was best.
- OCAD wiki pages exist (seen in the archive index) but I could not fetch them:
  - "DEM_Import_Wizard"
  - "LiDAR_Point_Cloud_Manager", with images "LidarPointCloudManager_VegetationDensity.png" and "DEMResulatExtractCliffs.png"
  - "Using_Airborne_Laserscanning_Data_for_Orienteering_Base_Map_Generation"
  - "XML_Script_Lidar_and_DTM_Import"

  Their parameter names are **UNVERIFIED**.

## 3. Karttapullautin calibrated settings (Petrovič 2017, Slovenia karst, 5 pts/m²)
- D. Petrovič, "Generating vegetation density maps for orienteering...", Proc. ICA 1, 2017/2018, CC BY 4.0. https://ica-proc.copernicus.org/articles/1/92/2018/ica-proc-1-92-2018.pdf. Uses Karttapullautin 20150426.
- Default values (Table 1) [VERIFIED]:
  - `greenground 0.8`, `zone1 0.5|4|99|1`, `zone2 4|7|10.0|0.4`
  - `threshold1 0.20|2.0|0.45`, `threshold2 2.0|6|0.41`, `threshold3 6|16|0.42`, `threshold4 16|20|0.46`, `threshold5 20|99|0.47`
  - `pointvolumefactor 0.35`, `firstandlastreturnfactor 0.1`, `lastreturnfactor 0.2`
  - `greenshades 0.4|0.8|1.3|2.6|99`, `lightgreentone 230`, `greendetectsize 3`
  - `groundboxsize 3`, `medianboxsize 12`, `medianboxsize2 1`
  - `yellowheight 0.8`, `yellowthresold 0.89`
- Final tuned values (Table 4) [VERIFIED]:
  - `threshold1 0.20|2.5|0.28`, `threshold2 2.5|5|0.37`, `threshold3 5|8|0.43`, `threshold4 8|12|0.39`, `threshold5 12|99|0.37`
  - `pointvolumefactor 0.15`
  - `greenshades 0.64|0.98|1.37`, i.e. 3 shades only, light/mid/dark
  - `lightgreentone 205`
  - `yellowheight 0.88`
  - all others unchanged
- Semantics given in the paper: threshold1–5 "used for balancing tall and low forest. Very low vegetation mostly influence the run speed, middle one visibility, while tall vegetation only define type of the forest". zone1/2 "separating different types of forest trees, according to density of lower branches".
- Conclusion: the gain over defaults was small. Settings transferred to a nearby karst area, but results were "significantly worse" in different vegetation, so **tuning is terrain-specific**.
- Rusty-pullauta (Rust port, GPL-3.0, https://github.com/rphlo/rusty-pullauta) [VERIFIED README]:
  - adds `makevege` and `makecliffs <xyz> <a> <b>` (re-run cliffs only)
  - `vectorconf` (shapefile → ISOM config; `osm.txt` and `fastighetskartan.txt` examples)
  - `vector_output`, `output_dxf`, plus PMTiles/MVT output
  - the ini comments document the remaining keys

## 4. Cassini (Mapant.fr renderer; Rust)
- https://cassini-9vk.pages.dev/what-and-why and /reference/configuration-reference [VERIFIED]. Inspired by Karttapullautin and Terje Mathisen's pipeline.
- DEM on **0.5 m** cells; vegetation density rasters on **1 m** cells.
- Vegetation bands by height above a filled DEM:
  - **low ≤1 m**
  - **medium 1–4 m**
  - **high 4–30 m**
  - `--vegetation-layers lidar-class` uses the ASPRS classes instead
- Edge handling: each tile's rasters are buffered from the 8 neighbouring tiles' rasters, not by re-reading the lidar. This avoids the usual 200 m lidar buffer.
- Config defaults (points per 1 m cell):
  - `yellow_threshold 1.0` (below → 403 yellow, else 405 white)
  - `green_threshold_1 1.0` (406), `green_threshold_2 2.0` (408), `green_threshold_3 3.0` (410), tuned for "merged" undergrowth mode
  - `low_vegetation_density_threshold 1.0` (undergrowth)
  - `cliff_threshold_1 60.0` (incline on a 0.5 m DEM → 202 cliff), `cliff_threshold_2 60.0` (201)
  - `dpi_resolution 600`
- Vectors: OSM only, auto-downloaded. Mapped ISOM symbols: 301, 304, 306, 308, 502, 503, 505, 509, 510, 511, **520 (out of bounds, `--skip-520`)**, 521. Licence not stated on the pages read.
- MapAnt France scripts (https://github.com/NicoRio42/mapant-scripts, MIT): LAStools thin+index, then karttapullautin, then a tile pyramid; BD TOPO (IGN) vectors plus OSM for residential areas. No ini overrides are published.

## 5. MapAnt sites (primary "about" pages)
- **mapant.fi** (https://www.mapant.fi/about.php) [VERIFIED]:
  - Data: NLS laser scanning 2008–2016 gives contours, cliffs, open land and vegetation. NLS 1:10 000 topographic DB gives private land, buildings, roads and water.
  - Software: Karttapullautin, run on about 100 PCs for 3 weeks.
  - Rendering: **2.5 m contours**; "Negative contours, i.e. depressions, are shown in purple"; omits "boulders, fences, pits, small depressions, small marshes"; 0.7 px per m.
  - Licence: CC BY 4.0.
- **mapant.no** (about text on https://mapant.no) [VERIFIED]:
  - Data: las-data and FKB-data from municipalities, Geovekst and Kartverket.
  - Software: LAStools for blocks, then Karttapullautin; Norsk Orientering × Kartverket collaboration.
  - Licence "not finalized... probably close to CC BY-NC 4.0".
  - No parameters published.
- **mapant.es** (https://github.com/manudona92/MapantESP README_ENG) [VERIFIED]:
  - Data: PNOA lidar 0.5–4 pts/m², the same density range as NZ; vectors from BTN25, SIGPAC and OSM.
  - Software: LAStools las2las/las2txt, then Karttapullautin; volunteers process 1×1 km tiles.
  - Rendering: ISOM 2017-2 "with a few symbols modified for legibility" (not listed).
  - Licence: CC BY 4.0. Paper: Alonso et al. 2021, ICA Abstracts 3, doi 10.5194/ica-abs-3-136-2021.
- **mapant.ch**: no published method found. An AttackPoint user [UNVERIFIED] says it is "a lot more generalized" than other MapAnts, with less contour detail, and guesses the OCAD algorithm. https://attackpoint.org/discussionthread.jsp/message_1458564
- **mapant.ee**: no method page found. Barvíř & Kubeček (EuroCarto 2026, https://ica-abs.copernicus.org/articles/12/8/2026/) review the EE/CH/FI MapAnt methods, but the abstract has no parameters [VERIFIED].

## 6. LAStools / rapidlasso
- No rapidlasso-authored orienteering tutorial found.
- Closest: the LASmoons award to Manuel Jurado (UPM Madrid), Renmark SA map for the 2018 Australian Championships. https://rapidlasso.de/lasmoons-manuel-jurado/ [VERIFIED]
  - Steps: lastile "500 by 500 meter tiles with 20 meter buffer", lasnoise, lasground, las2dem, lasheight, lascanopy (vegetation density following "J. Ryyppo, 2013" — the Karttapullautin vegetation guide), then blast2dem/GDAL hillshade.
  - No parameter values published.
- lascanopy README: `-step` default 20 (m). Set it to about 1 m for orienteering.

## 7. Nordic / Swiss / AU / NZ practice
- **Svensk Orientering 2025** guides (https://www.orientering.se/media/xzzbiehb/...del-2-arbete-med-laserdata-i-ocad-2025-1.pdf) [VERIFIED]: OCAD backgrounds "terrängskuggning" (hillshade) for tracks and streams, "klassificera objekthöjd" (height class) for open/dense and buildings, plus "vegetation base". No numeric parameters.
- **Swiss Orienteering** "Anleitung zur Herstellung von OL-Karten" (https://www.solv.ch/files/SO_Herstellung_OL-Karten_Web_opt.pdf) [UNVERIFIED]: combine several bases in OCAD; has a sprint chapter. Not read in full.
- **Schaad** (above): Swiss practice uses 1 m contours from the swisstopo 2 m DTM plus hillshade as the field base.
- **ONZ** (https://www.orienteering.org.nz/mapping/) [VERIFIED]:
  - points to omap.nz ("autogenerated orienteering map of much of NZ from LIDAR data using karttapullautin", led by Cameron de L'Isle), LINZ Data Service, OpenTopography (raw point clouds), WAMS for public-land boundaries, Auckland Council GeoMaps
  - no NZ-specific symbol conventions
- **ONZ wiki "automatedmapping"** (http://wiki.orienteering.org.nz/doku.php?id=mapping:automatedmapping) [VERIFIED, old]:
  - older Auckland lidar densities: rural "1 point per 25 square meters", urban "1 point per 2 square meters", development "up to 6 points per meter square"
  - "green shows vegetation height, not strictly runnability"
  - knoll detector "a tad over-sensitive"
  - dense canopy can render white forest as green
- **Mike Morffew** (ONZ "Mapping matters | Australian notes", https://www.orienteering.org.nz/?p=63259) [VERIFIED]: lidar contours "often need adjusting"; sprint: keep access routes and uncrossable features clear, minimise point features; OOB is ambiguous between gardens and private/uncrossable land.
- **BSAR NSW** (https://www.bsar.org.au/?p=2525) [VERIFIED]: Karttapullautin plus NSWtopo; ELVIS point clouds ("pre-2014 very poor, 2015–2018 much better, 2018–2021 excellent"); run each Karta task in its own dir and ini (temp-file clobbering); karttapullautin's built-in multiprocessing was unhelpful.
- **LINZ National Aerial LiDAR Base Spec v1.2** (Oct 2022) exists, but I could not fetch it, so the minimum density is UNVERIFIED. Project metadata examples: Whanganui 8 pulses/m², one North dataset 2 pts/m² (UNVERIFIED snippets). Classes reported in a Landcare/Wellington survey: 1, 2, 4, 9.

## 8. Estonian theses (thresholds NOT obtained)
- Randmäe 2016 (UT): a runnability index from undergrowth density and height gives 3 classes, validated by walking-speed loss on 6 plots. Härm 2017 (UT): passability vs ALS, ρ=0.71–0.76. Full texts timed out; **thresholds UNVERIFIED/unknown**.

---

## Ideas for mapgen / NZ (my synthesis, not from a source unless cited)
1. **Implement NDVD** (Trier/Schaad) as a second vegetation signal alongside pullauta greens. Compute (V−G)/(V+G) on 1 m cells over a 5×5 or 7×7 window, with two bands:
   - undergrowth 0.2–1.0 m (use 0.2 m, not 0, to kill strip-overlap artefacts)
   - vegetation 0.2–3.0 m

   Start from Trier's 2-pt column (−0.2 / 0.20 / 0.60) or Schaad's 5×5 values, then calibrate per area. Remember the thresholds rise with density, so normalise by local pulse density or pick a column by density.
2. **Open-land rule**: CHM < 0.75 m (Trier), or ground > 20 × vegetation points (Schaad/OCAD). Apply closing only to open areas so small clearings survive (Schaad).
3. **Iterative growing-kernel close/open** (7/3, 9/5, 11/7) before the minimum-area filter. This beats a single big kernel.
4. **Sprint minimum areas** need the 1:4000 equivalents of the ISSprOM minimums; Trier's figures are 1:15000. Do not reuse them verbatim.
5. **Building beats vegetation** in the cell rule (Schaad), so trees overhanging roofs do not erase buildings.
6. **Leaf-on vs leaf-off**: dense evergreen canopy (NZ pine shelterbelts, macrocarpa) blocks pulses, so low points are missing and undergrowth reads as open. Gorse, broom and flax are dense 0.5–2.5 m shrubs with few ground returns, so they score high on NDVD undergrowth.
   - Idea: high NDVD(0.2–2 m) plus CHM < 3 m means gorse/broom/flax. Map it as ISSprOM 410/408 (impassable/fight) rather than tree green.
   - Narrow tall linear CHM objects (height > 4 m, width < 6 m, length > 30 m) are shelterbelts or hedges. A tight one (no ground returns underneath) is an ISSprOM impassable vegetation line or area.
7. **Mixed-density NZ data**: use Cassini-style points-per-m²-cell thresholds only after normalising by local total returns. Raw counts break across 1 vs 4+ pts/m² surveys.
8. **Edge buffering via neighbour rasters** (Cassini) instead of re-reading lidar. This is cheap for tile seams.
9. **Cliff seed**: Cassini uses slope > 60° on a 0.5 m DEM as a simple, documented cliff default. In NZ urban areas, retaining walls show up as the same signal; cross-check against council retaining-wall layers and building footprints to label them 'wall' rather than 'cliff'.
10. **Depression contours** coloured differently (MapAnt.fi purple) are useful in QA output for checking stormwater basins and swales.

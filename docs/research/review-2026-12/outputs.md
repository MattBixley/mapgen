# mapgen output audit (2026-12-14)

Scope: `areas/*.yaml` (7 areas), `output/<area>/{<area>.omap, report.md, build.log, templates}`, plus `output/mac.zip` and `output/omap-selftest`. No repo files were changed.
Scratch scripts are in this folder: `omap_audit.py` (XML checks), `aggregate.py` (yaml/log/report join), `tables.py` (symbol shares), `coverage.py` (white area from the omap geometry), `corners.py`, `catchall.py`, `water.py`, `bigpaved.py`, `shape.py`. Raw results are in `omap.json`, `agg.json`, `coverage.json`, `tables.out` and `catchall.out`.

## 1. Per-area summary

### Settings (area yaml)

| area | scale | paper | CI (m) | decl (°E) | lidar dataset | council | private_land | bbox (m) |
|---|---|---|---|---|---|---|---|---|
| bayfield | 4000 | A3 | 2.5 | 26.44 | NZ21_OtagoCC | dcc | true | 1890 x 1616 |
| bethunes | **10000** | A4 | **5.0** | 26.39 | NZ21_OtagoCC | dcc | true | 997 x 1350 |
| cromwell-test | 4000 | A3 | 2.5 | 25.40 | none (`source: none`) | **none** (CODC area) | default (true) | 649 x 966 |
| hwb | 4000 | A4 | 2.5 | 26.39 | NZ21_OtagoCC | **none** (Dunedin City) | true | 400 x 329 |
| mac | 4000 | A3 | 2.5 | 25.07 | NZ22_Wanaka | qldc | true | 686 x 1225 |
| obhs | 4000 | A3 | 2.5 | 26.41 | NZ21_OtagoCC | dcc | true | 1889 x 1616 |
| otago-campus | 4000 | A3 | default (2.5) | 26.41 | **NZ21_Dunedin** | dcc | default (true) | 1323 x 1154 |

### Build state

The `build.log` time and the `.omap` time differ for 6 of the 7 maps. The 2026-12-11 rebuilds rewrote the `.omap` and `report.md` but not `build.log`. For those maps, the log's counts, flags, passages and gaps describe an older build.

| area | build.log written | .omap written | log success | objects (omap = report) | objects in log | flags (report sum) | flags (log) | narrow passages (report) | white now (measured from the omap) | gaps "left" in log |
|---|---|---|---|---|---|---|---|---|---|---|
| bayfield | 12-09 10:59 | 12-11 12:33 | yes | 7220 | 5483 (stale) | 3180 | 1451 | 488 | 1.74 ha (1.0 %) | 2.72 ha (stale) |
| bethunes | 12-11 11:20 | 12-11 12:14 (**saved by OOM**; report 11:57) | yes | 2198 | 1765 (stale) | 1668 | 1357 | 42 | 21.9 ha (9.1 %) | 32.14 ha (stale) |
| cromwell-test | 12-09 10:55 | 12-11 12:18 | yes | 1152 | 1152 | 12 | 12 | 81 | 46.2 ha (**41.7 %**) | 46.23 ha |
| hwb | 12-09 11:25 | 12-11 12:11 | yes | 1064 | 773 (stale) | 490 | 200 | 48 | 0.13 ha (0.6 %) | 0.12 ha |
| mac | 12-14 20:16 | 12-14 20:16 | yes | 4532 | 4532 | 1814 | 1814 | 189 | 12.6 ha (8.2 %) | 12.62 ha |
| obhs | 12-09 10:59 | 12-11 11:59 | yes | 8966 | 7324 (stale) | 3731 | 2169 | 495 | 2.75 ha (1.6 %) | 5.26 ha (stale) |
| otago-campus | 12-09 10:58 | 12-11 12:17 | yes | 9611 | 8615 (stale) | 3599 | 2622 | 1419 | 5.17 ha (3.1 %) | 12.20 ha (stale) |

- In every map, the `.omap` per-symbol counts equal the `report.md` "Objects written" counts.
- "White now" is the part of the frame not covered by any area or combined-area object, computed from the `.omap` itself. It matches the log for cromwell, hwb and mac, which validates the method.
- The log-vs-report differences in the stale maps are almost all greens: 406 rose 134 -> 1091 (bayfield) and 308 -> 1187 (obhs), and 405 fell. These match commit 7070e7a (pullauta-level greens).

### Object counts per symbol (from the .omap; share of all objects)

| code | name | bayfield | bethunes | cromwell | hwb | mac | obhs | otago-campus |
|---|---|---|---|---|---|---|---|---|
| 101 | Contour | 1137 (15.7%) | 104 (4.7%) | **0** | 114 (10.7%) | 455 (10.0%) | 1445 (16.1%) | 784 (8.2%) |
| 102 | Index contour | 232 | 28 | **0** | 25 | 105 | 324 | 147 |
| 109/111 | Knoll/depression | 0/0 | 1/4 | 0 | 0 | 0 | 0/3 | 10/2 |
| 201/201.1 | Impassable cliff | 137/66 | 4/20 | 0 | 2/1 | 10/3 | 117/64 | 36/15 |
| 202 | Rock face | 20 | 1 | 0 | 1 | 3 | 28 | 3 |
| 301 | Water | **0** | 1 | 0 | 0 | 1 | 1 | 9 |
| 305/306/308 | Streams/marsh | 2/0/0 | 6/0/0 | 0 | 1/0/0 | 0 | 0 | 4/2/47 |
| 401 | Open land | 399 (5.5%) | 126 (5.7%) | 17 (1.5%) | 48 | 450 (9.9%) | 446 | 748 |
| 405 | Forest | 110 (1.5%) | **478 (21.7%)** | 1 | 19 | 50 | 294 | 277 |
| 406 | Slow running | 1091 (15.1%) | 227 | 0 | 182 | 636 | 1187 | 786 |
| 408 | Walk | 685 | 346 (15.7%) | 0 | 141 | 503 | 668 | 577 |
| 410 | Impassable vegetation | 409 (5.7%) | **463 (21.1%)** | 0 | 27 | 135 | 448 | 177 |
| 410.1 | Hedge | 68 | 23 | 0 | 29 | 75 | 41 | 98 |
| 417 | Prominent large tree | 371 | 98 | 0 | 42 | **459 (10.1%)** | 388 | 455 |
| 501.5 | Paved area | 139 | 79 | 18 | 22 | 111 | 298 | 470 |
| 501.6/.8/.9/.19 | Paved footprints | 190/21/46/26 | 7/3/4/2 | 168/43/48/0 | 32/0/11/2 | 220/20/56/0 | 629/128/214/58 | 1275/350/154/74 |
| 505.1/505.2 | Footpath | 5/0 | 18/0 | 18/3 | 2/0 | 10/0 | 14/0 | 39/0 |
| 510/511 | Power line | 40/0 | 2/0 | 1/0 | 9/1 | 12/0 | 1/0 | 99/0 |
| 513.1/513.2 | Passable/retained wall | 75/24 | 5/5 | 0 | 19/0 | 31/7 | 70/95 | 96/210 |
| 515 | Impassable wall | 22 | 4 | 0 | 7 | 17 | 25 | 183 |
| 518 | Impassable fence | 2 | 16 | 0 | 0 | 2 | 16 | **343 (3.6%)** |
| 520 | Out of bounds | 161 | 23 | 40 | 19 | 94 | 345 | 599 |
| 521/521.1 | Building | 1722 (23.9%) / 0 | **68 (3.1%)** / 25 | 781 (**67.8%**) / 0 | 301 / 0 | 1053 / 0 | 1535 / 0 | 1347 / 5 |
| 522/524/526/531/532.6 | Canopy, tower, monument, x, stairs | 0/3/1/0/0 | 0 | 2/0/0/0/0 | 0 | 0 | 5/1/4/19/37 | 26/4/1/3/129 |
| 601 | Magnetic north line | 13 | 4 | 8 | 4 | 9 | 13 | 13 |
| 714 | Construction | 0 | 0 | 1 | 0 | 2 | 0 | 1 |
| 900-902 | Frame/title/credits | 1 each | 1 each | 1 each | 1 each | 1 each | 1 each | 1 each |

The full table with percentages is in `tables.out`.

## 2. Staleness against the pipeline

Commits that change pipeline output, and the maps built before them:

| commit (time) | change | maps built before it |
|---|---|---|
| 7070e7a (12-11 12:15) | greens from pullauta level shapefiles | obhs (11:59), bethunes (11:57), hwb (12:11). Each has a `vegetation/*.shp` folder written in its own build, so they ran this change uncommitted. Probably equivalent, but the exact code is unverified. |
| f19be8b (12-11 12:35) | gaps: clip_by_rect fallback | all except mac. It only matters where GEOS failed (bayfield crashed there; its 12:33 build must have used the uncommitted fix). The others are probably unaffected. |
| dd514c3 (12-14 20:11) | council classes (`cls`), rules/issprom2019.yaml council section rewritten, QLDC and CODC configs | **all except mac**. DCC "classifies exactly as before" per the commit. However, hwb (Dunedin City) and cromwell-test (Central Otago) have no council set, so they lack data that is now available. |

- **Stale:** bayfield, bethunes, cromwell-test, hwb, obhs and otago-campus all predate dd514c3. hwb and cromwell-test are materially stale because they have no council data.
- **Current:** mac is the only map built on the current HEAD pipeline (f7d0d7a is yaml-only).
- **Stale `build.log`:** 6 of 7 (all except mac). Treat their logs as history, not as a description of the current `.omap`.
- The `data/cache/{obhs,otago-campus,bethunes}/council/council.gpkg` caches have no `cls` column. This is harmless: `fetch_council` rebuilds the gpkg from the raw geojson on every run.
- `data/cache/bayfield/council/council.gpkg` was rewritten at 12-14 20:06, after the last bayfield `.omap` (12-11). A bayfield run was started after the council change but did not produce a new map.

## 3. Anomalies

### A. Errors on the map (high)

1. **bayfield: the Otago Harbour / Andersons Bay inlet is mapped as paved area (501.5).**
   - OSM `natural=bay` covers 33.5 ha (20 %) of the frame, and 2.6 km of `natural=coastline` lies inside the frame.
   - 32.7 ha of the bay is covered by landcover `class=paved` polygons (`source=landcover`, flag "paved? (from aerial + lidar)"). The map has **0 water (301)** objects.
   - Cause: the landcover classifier has no water class, so dark, flat, low-NDVI water becomes "paved". The rules also drop `natural=coastline` and `natural=bay` through catch-alls, so nothing puts the water back.
   - Fix: add a water class or sea mask, from coastline/bay or a DEM ≤ 0 m mask.
2. **The frame extends beyond the fetched data on maps made with the newer "drawn area" picker** (and on otago-campus).
   - The frame is the box around the bbox turned to magnetic north (grivation about 22-25°), but data is fetched only for bbox + `buffer_m` (100 m). The frame corners outside the fetched area have **no contours** (0 m of 101 in every corner), no lidar greens and no barriers. They are filled by gap-fill guesses or left white.

     | area | frame outside fetch extent | white there | white in rest of frame | main fill in corners |
     |---|---|---|---|---|
     | bethunes | 65.1 ha (**27 %**) | 16.3 ha | 5.6 ha | 405 gapfill 32 ha |
     | mac | 36.8 ha (**24 %**) | 11.8 ha | 0.9 ha | 401 gapfill 11.6 ha |
     | cromwell-test | 21.5 ha (19 %) | 15.3 ha | 31.0 ha | (no lidar anyway) |
     | otago-campus | 13.4 ha (8 %) | 2.5 ha | 2.6 ha | 405 gapfill 5.9 ha |
     | hwb | 0.9 ha (4 %) | 0.1 ha | 0.0 ha | n/a |

   - bayfield and obhs are unaffected: their old picker stored the bbox around the already-turned frame.
   - Most of the white in mac (11.8 of 12.6 ha) and in bethunes is this effect, not real unclassified ground.
   - Fix: fetch the bbox around the frame, not the drawn bbox.
3. **otago-campus is genuinely cut by the paper.** Its bbox on paper is 421 x 400 mm against a usable 400 x 261 mm, so only 86 % of the bbox is kept. In bayfield and obhs, the "larger than A3" warning is a false alarm: those bboxes are the box around the turned 400 x 261 mm frame (kept 54.7 %, but the frame equals the intended pick). They also fetch about 305 ha of data for a 167 ha frame.

### B. Symbol share outliers

- **bethunes:**
  - 405 forest is 21.7 % of objects and 410 impassable vegetation is 21.1 % (median of the other maps: 1.7 % and 2.8 %). 463 impassable vegetation areas is implausible for a sprint map.
  - Compliance cut 2747 -> 1881 features (32 % dropped: 523 x 406, 184 x 405, 97 x 408), because the minimum sizes at 1:10000 are 6.25 times larger in ground area. 27 x 410 were flagged.
  - The scale is 1:10000 with a 5 m contour interval while the map type is `sprint`. ISSprOM allows only 1:4000/1:3000 with 2-2.5 m contours. OOM has no ISSprOM 1:10000 symbol set, so `find_symbol_set` fell back to another ISSprOM set (sprint line widths, such as a 0.21 mm contour, at 1:10000).
  - Low 521 (3.1 %) and 501.x shares are expected for this rural or park area.
  - A gap-fill 405 object covers 18.7 ha.
- **cromwell-test:**
  - 0 contours, cliffs and greens, which is expected without lidar. 521 makes up 67.8 % of objects.
  - 41.7 % of the frame is white, and 0 gaps were filled because there is no landcover raster.
  - There are no hillshade, landcover or relief templates.
- **mac:**
  - 417 is 10.1 % of objects (459: 230 QLDC council trees and 229 lidar trees), about twice the other maps.
  - 71 pairs of council trees are less than 5 m apart. The QLDC "large trees" filter lets clustered trees through, and they are not individually prominent.
  - There are no cross-source duplicates.
- **otago-campus:** 518 impassable fence is 3.6 % (343 objects; at most 16 in the other maps), all from OSM `barrier=fence` with the flag "fence: impassable (518) or crossable (516)?" (393 flags). 515 (183) and 513.2 (210) are also high. 518 dominates the narrow-passage list (518/521, 518/520, 518/518). This is plausible on the campus, but these need field checks.
- **Narrow passages:**
  - otago-campus has 1419. "0.0 m" entries, which are overlaps rather than gaps, are 48 of the 200 listed in bayfield, 27 in obhs and 13 in mac.
  - Most 0.0 m cases are 410 against 521 (green polygons touching buildings) and 520 against 520. These are artefacts that inflate the count.
- **Flags:** the report flag totals are 2 to 2.5 times the log totals on the rebuilt maps. The pullauta-level greens added "green from lidar undergrowth density" flags (bayfield 2177, obhs 2291), so the field-check list is now dominated by greens.

### C. Log warnings (in every lidar build: bayfield, obhs, otago-campus, hwb, bethunes, mac)

- `pyogrio UserWarning: More than one layer found in 'lds.gpkg' ... 'buildings' (default)`. It comes from `src/mapgen/terrain/landcover.py:218` (`gpd.read_file(buildings)` with no `layer=`). It works only because `buildings` is the first layer written. If the fetch order changes, the building mask becomes property parcels. Pass `layer="buildings"`.
- `rasterio NotGeoreferencedWarning`. It comes from `src/mapgen/terrain/pullauta_vege.py:56` (`_read_bitmap` opens the pullauta PNG; the transform comes from the `.pgw` via `read_world_file`). It is harmless but noisy.
- `WARNING surround: area is larger than A3`: bayfield and obhs (false alarm, see A.3) and otago-campus (real cut).
- `WARNING no 1 m elevation for cromwell-test`: expected.
- No ERRORs or tracebacks appear in any log.

### D. Settings

- **Declination:** all values are plausible for their locations. Dunedin areas are 26.39-26.44, Cromwell 25.40 and Wanaka 25.07, a consistent westward decrease. In every `.omap`, grivation equals the rounded declination minus the NZTM convergence, to within 0.01°.
- **Lidar:** no area has lidar without a dataset. otago-campus uses `NZ21_Dunedin` while its neighbours (obhs, bayfield, hwb) use `NZ21_OtagoCC`, and the obhs and otago-campus bboxes overlap. This is inconsistent but not wrong.
- **Council missing:**
  - hwb (Halfway Bush, in Dunedin City) should be `dcc`. It has no street trees or park data.
  - cromwell-test (Central Otago District) has no `codc`. The CODC config has only District Plan notable trees.
  - The yaml note that no lidar covers Cromwell dates from 12-08 and may be worth rechecking.
- **otago-campus** has no explicit `contour_interval_m` or `private_land` (it uses the defaults 2.5 and true). It is the only hand-written yaml without them.
- **bethunes** (1:10000, A4, 5 m interval, "sprint"): see B.

## 4. .omap XML checks

- **Georeferencing:** in all 7 maps, the scale equals the yaml, the declination equals the yaml rounded to 2 decimals, the grivation equals declination minus convergence (±0.01°), and the ref point is exactly the bbox centre. ref_point_deg converts back to the ref point within 1 mm. No problems.
- **Symbol resolution:** every object in every part resolves to a defined symbol id, with no duplicate symbol codes. Each map has one part. Object types are points (0), paths (1) and two texts (4). Every symbol code in `rules/issprom2019.yaml` exists in the symbol set.
- **Templates:**
  - All maps written by mapgen use relative paths (`path` = `relpath` = `<file>`), and all template files exist, except in these cases:
    - **mac:** the `aerial.tif` template is **missing** from `output/mac/`. Only `aerial.tfw` is there, and the original is still in `data/cache/mac/basemaps/aerial.tif`. `output/mac.zip` (20:38) also lacks `aerial.tif`, so the shared zip opens with a broken aerial template.
    - **bethunes:** `path` is an absolute Windows path (`C:/Users/<you>/.../map_app/output/bethunes/...`) with `relpath` relative. mapgen writes relative paths only, so this file was **opened and saved in OOM** at 12:14:58, 17 minutes after its build (report at 11:57). Object counts still equal the report, but any manual edits would be lost on a rebuild. The OOM save time also makes it look newer than it is.
    - `omap-selftest/selftest.omap` references `aerial.tif` and `hillshade.tif`, which do not exist. This is a test artefact.
  - cromwell-test has only the aerial and property templates (no lidar).

## 5. Unmapped source features and rule candidates

**Every report's "Unmapped source features (no rule)" section is empty.** `rules/issprom2019.yaml` ends each layer with a catch-all `symbol: null` (lines 38, 63, 84, 144 and 188), and `amenity/leisure/landuse: "*"` drops as well. So nothing can ever be "unmapped": unknown tags are counted under "Dropped on purpose", and that section is cut to the top 50. In addition, `REPORT_KEYS` does not include `cls`, `shop`, `tourism`, `power`, `indoor` or `golf`, so many rows show as "(no main tag)". For example, all 1679 dropped DCC street trees are labelled "council/street_trees (no main tag)".

To find real candidates, I reran the current rules over the cached OSM layers of all 7 areas (`catchall.py`) and over the council caches, and kept rows that reach a generic catch-all.

**OSM rows reaching catch-alls that are map-relevant (count, maps):**

| tag | rows | maps | suggested rule |
|---|---|---|---|
| `man_made=bridge` (polygons) | 37 | 3 | bridge deck: 501.x paved, or a passage over 301/305 |
| `waterway=weir` (lines) | 32 | 1 (Leith, otago-campus) | 515 or 201 (impassable), or crossable |
| `natural=shrub` (points) | 77 | 1 | 418 prominent bush, or drop |
| `leisure=picnic_table` (points) | 52 | 4 | 531 x (prominent man-made feature) |
| `playground=swing` (points) | 17 | 1 | 529/530/531 playground equipment |
| `man_made=pier` (lines) | 16 | 2 | 501 paved, or line footprint |
| `man_made=pipeline` (lines) | 15 | 2 | pipeline (533/534) |
| `natural=shingle` (polygons) | 12 | 1 | 213/214 |
| `surface=grass` (polygons, no other tag) | 11 | 1 | 401 |
| `man_made=planter` (polygons) | 10 | 1 | 520 (consistent with the gardens decision) |
| `golf=green` (polygons) | 9 | 1 | 401 |
| `natural=tree_row` (lines) | 9 | 1 | 410.1, or point trees |
| `natural=coastline` / `natural=bay` | 3 / 3 | 2 | water 301 (see A.1) |
| `power=pole` (points) | 1341 | 7 | dropped (fine), but they are the most common catch-all tag; consider an explicit drop |
| `leisure=track` (lines) | 2 | 1 | running track 501 / 401 |

**Council values with no class mapping (DCC park_lines / park_areas, 4 maps; QLDC structures):**

| value | rows | suggested class or symbol |
|---|---|---|
| Barriers & Bollards | 64 | 516/518, or drop |
| Vehicle Gate / Pedestrian Gate | 33 / 7 | drop, or a passage marker |
| Boardwalk | 21 | footpath 505 / 501.x |
| Retaining Wall | 16 | `wall`, or 513.2 |
| Softfall Surface | 12 | playground 501.5 / 401 |
| Steps | 10 | 532.x stairway |
| Culverts / Drainage System | 11 / 10 | drop |
| Pedestrian Bridge | 7 | path over water |
| Seawall | 2 | 515 or 201 (bayfield shoreline) |
| Native Bush | 1 | 405/408 |
| QLDC structures SUBTYPE 1 and 4 | 2 | check what SUBTYPE 1/4 are (fence or wall?) |

**Top intentional drops:**
- `osm/points natural=tree`: 1380 (lidar trees are used instead).
- `highway=crossing`: 1008.
- `barrier=kerb`: 593.
- `polygons amenity=parking_space`: 312, of which 176 are `layer=3` parking-building decks, so this drop is correct.
- `indoor=*`: about 130.
- `building:part`: 138.

These look correct and need no rule.

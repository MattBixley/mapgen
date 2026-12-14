# mapgen feature-stage review

Scope: `rules/issprom2019.yaml`, `src/mapgen/features/*`, the feature-stage calls in `src/mapgen/pipeline.py:364-403`, and `terrain/barriers.py` where the pipeline calls it.
Each finding below was checked against the code. The five marked "(reproduced)" were also run as small Python snippets against the real functions; nothing in the repo was changed.
The user's decisions (gardens are 520, no form lines, heavy olive generalisation, greens kept under 520, big gaps left white) are not flagged.

## Bugs

### 1. Lidar cliffs near buildings are turned into 513.2 before the duplicate-cliff check (reproduced)
- **Where:** `pipeline.py:396` runs `cliffs_to_retaining_walls` (`terrain/barriers.py:221-237`) before `clean`. `clean` then calls `drop_duplicate_cliffs` (`features/clean.py:174-197`).
- **Severity:** bug (order of operations).
- **What is wrong:** `cliffs_to_retaining_walls` turns every terrain 202 within 15 m of any 521 into 513.2. `drop_duplicate_cliffs` only looks at `LIDAR_CLIFFS = {"201","202"}`. So those converted cliffs are never compared with mapped walls, fences or building outlines. The YAML comment at `issprom2019.yaml:46-47` says "those matching OSM walls or building edges are removed in cleanup", but on a campus or in a suburb almost every 202 is within 15 m of a building, so that promise rarely holds.
- **Failure scenario:** a 515 wall from OSM, with a lidar 202 running 0.5 m beside it. The output is 515 plus a parallel 513.2. Reproduced: `drop_duplicate_cliffs(cliffs_to_retaining_walls([521, 515, 202]))` returns `['521','515','513.2']`, while `drop_duplicate_cliffs` on the original list returns `['521','515']`. Steps along building walls and eaves also become 513.2 lines drawn along the building outline. On top of that, 513.2 is in `EDGE_SYMBOLS` (`clean.py:176`), so these false retaining walls then act as reference edges that suppress real 201 cliffs within 2 m.
- **Fix:** do one of these:
  - run `drop_duplicate_cliffs` before `cliffs_to_retaining_walls`, for example by moving the conversion into `clean` after the duplicate drop;
  - or extend the duplicate check to `513.2` features whose `source == "terrain"`.
- **Test to add:** OSM 515 plus a parallel terrain 202 near a building, run through the pipeline order, should leave only the 515.

### 2. OSM park and recreation-ground polygons (401) block all lidar landcover inside them (reproduced)
- **Where:** `issprom2019.yaml:169`, together with `features/merge.py:152-153,175-179`.
- **Severity:** bug.
- **What is wrong:** `leisure: [park, common, recreation_ground]` (and `landuse: recreation_ground`, line 170) map to 401. These are site-boundary polygons that cover the whole park. `merge_landcover` treats every mapped polygon as "covered", so lidar canopy (405), grass and paved candidates inside a park are all discarded. This contradicts the YAML's own rule at line 184: "Land-use and site boundaries cover whole blocks: not map features".
- **Failure scenario:** a wooded park in Dunedin comes out solid yellow 401 with no white forest. Only the pullauta greens are added on top. Reproduced: `merge_landcover([401 park 100x100], [405 canopy 50x50 inside])` returns `['401']`.
- **Fix:** drop the area-boundary values (`park`, `common`, `recreation_ground`) to `symbol: null`, or keep them at 401 but tag them (for example with `keep_tags` or a `role: base` tag) so `merge_landcover` leaves them out of `covered`. Keep `pitch` and `landuse: grass` as 401.

### 3. `merge_touching` replaces the tags of every building and gives every building the union of all buildings' flags (reproduced)
- **Where:** `features/clean.py:91,97`.
- **Severity:** bug (data loss, and latent wrong flags).
- **What is wrong:** each output part gets `{"source": "merged"}` and `flags = sorted(union of the flags of every 521 in the map)`, even single buildings that touched nothing.
- **Failure scenario:**
  - `building_id`, `osm_id` and `source` are lost for every building in the `.omap`, so the field checker cannot trace an outline back to LINZ or OSM.
  - If any 521 ever carries a flag (for example a future rule that adds "building: still there?"), every building in the map gets that flag. Reproduced: two far-apart buildings, one with flag `x`, both come out with `['x']` and `{'source':'merged'}`.
- **Fix:** for each merged part, collect only the inputs that intersect it (use an STRtree). Copy tags and flags from those inputs only. If a part has exactly one input, pass the original feature through unchanged.

### 4. Shrub gaps are filled with 406, but the landcover stage maps shrub to 408
- **Where:** `features/gaps.py:45` (`3: "406"`) and the docstring at line 12, versus `terrain/landcover.py:514` (shrub becomes `408`).
- **Severity:** inconsistency, verging on a bug.
- **What is wrong:**
  - The same raster class is drawn as two different green levels, depending on whether it arrived through `merge_landcover` or `fill_gaps`.
  - With pullauta vegetation, `pipeline.py:393` deliberately removes landcover 408 ("Lidar undergrowth density replaces the landcover shrub patches"), yet `fill_gaps` re-adds shrub from the same raster as 406, after compliance has run.
- **Failure scenario:** a 60 m² shrub patch that `merge_landcover` would draw as 408 is drawn as 406 when it falls in a gap. In pullauta builds, aerial-derived shrub reappears as 406 next to the pullauta greens it was meant to be replaced by.
- **Fix:** take the class-to-symbol mapping from `landcover.py` (one shared constant). In pullauta builds, pass a flag so that `fill_gaps` treats SHRUB like "other" and lets the neighbour absorb it.

### 5. The `track` path-surface rule is shadowed: tracks with a surface tag get 1.4 m instead of 2 m (reproduced)
- **Where:** `issprom2019.yaml:93-96` against line 100.
- **Severity:** bug (wrong symbol).
- **What is wrong:** the first-match unpaved rule includes `track` and sends it to 505.1. The `track → 505.2` rule at line 100 only catches tracks that have no recognised surface tag. Most NZ tracks carry `surface=gravel/compacted`.
- **Failure scenario:** reproduced: `{highway: track, surface: gravel}` gives `505.1`, and `{highway: track}` gives `505.2`.
- **Fix:** take `track` out of the list at line 95 (and `bridleway` if wanted), or add a `{highway: track} → 505.2` rule before line 93.

### 6. Indoor, tunnel and bridge ways are drawn as ground-level features
- **Where:** `issprom2019.yaml:87-108` (and line 97 in particular).
- **Severity:** bug (risk on campuses).
- **What is wrong:**
  - `highway: corridor` is indoor-only in OSM, yet it is mapped to 501.6.
  - No highway or steps rule checks `indoor`, `tunnel`, `level` or `layer<0`. Only railways check `tunnel` (line 111).
- **Failure scenario:** on a university campus, indoor corridors and `indoor=yes` footways are drawn as brown 501.6 lines across black 521 buildings. Steps in an underpass are drawn as 532.6 at street level. Reproduced: `corridor` gives `501.6`, `footway + indoor=yes` gives `501.6`, and `steps + tunnel=yes` gives `532.6`.
- **Fix:**
  - Drop `corridor`.
  - Add early null rules, before the highway rules, for `{highway: "*", indoor: "*"}` and for `{highway: "*", tunnel: [yes, building_passage]}`, or add a flag such as "underpass: 512.2?".
  - Add flags for `bridge: yes`.

## Inconsistencies

### 7. The lidar edge tolerance in `simplify_no_entry` never applies to terrain-derived lines
- **Where:** `features/clean.py:165`.
- **Severity:** inconsistency.
- **What is wrong:** the 2 m `LIDAR_EDGE_TOLERANCE_M` applies only when `source == "lidar"`, which only `detect_barriers` sets (`barriers.py:207`). Pullauta cliffs, and the 513.2 lines converted from them, carry `source == "terrain"` (from `rules.py:199`), so they get the 0.5 m interior. Elsewhere in the same file, `drop_duplicate_cliffs` identifies lidar features by `source == "terrain"`. The code therefore uses two names for "from lidar".
- **Failure scenario:** a lidar 202 or 513.2 boundary retaining wall that sits 1 m inside a lot edge is dropped as "inside 520". A lidar wall (515 or 513.1) at the same spot is kept.
- **Fix:** test `source in {"lidar", "terrain"}`, or give these features a dedicated `origin: lidar` tag.

### 8. Distances in the clean, private and merge stages are fixed metres, while compliance scales with `area.scale`
- **Where:**
  - `clean.py:200` (`min_width_m=1.6`) and `clean.py:242` (`building_merge_m=0.6`);
  - `private.py:29` (0.6);
  - `merge.py:129` (50 m²);
  - `pipeline.py:400`, which calls `clean(features, frame)` without passing the scale.
- **Severity:** inconsistency.
- **What is wrong:** compliance takes `area.scale` and converts paper mm to metres. Narrow passages and building merging assume 1:4000. The report text (`compliance.py:129`) says "0.4 mm".
- **Failure scenario:** at 1:3000 or 1:5000, passages are tested at 0.53 mm or 0.32 mm, and buildings merge at the wrong gap.
- **Fix:** derive these values from `scale/1000 * {0.4, 0.15}` and pass `area.scale` into `clean`.

### 9. `narrow_passages` misses gaps between features that touch anywhere, and reports at most one gap per pair
- **Where:** `clean.py:213-217`.
- **Severity:** risk.
- **What is wrong:** the check is `0 < d < min_width` on the minimum distance between whole geometries.
- **Failure scenario:**
  - A fence that touches a building at one end and runs 1 m from it further along makes a 1 m alley that is never reported, because the distance is 0.
  - Two long 520 blocks with several pinch points produce only one passage report.
- **Fix:** compute the pinch zones (for example `buffer(w/2)` of each feature, intersected pairwise, minus the features themselves), or at least test the segment-to-segment distance excluding the touching vertices.

### 10. Playground is mapped differently in OSM and in council data
- **Where:** `issprom2019.yaml:174` (OSM gives 401) against line 33 (council gives 501.5).
- **Severity:** inconsistency.
- **What is wrong:** the same feature class gets two symbols, and the two polygons usually overlap.
- **Failure scenario:** a park where both sources are present draws yellow and brown on top of each other.
- **Fix:** pick one symbol, ideally 401 with the "equipment / out of bounds?" flag on both.

### 11. Council water is flagged but OSM water is not; swimming pools are dropped (reproduced)
- **Where:** `issprom2019.yaml:154-156` against line 34; `leisure` catch-all at line 187.
- **Severity:** inconsistency.
- **What is wrong:**
  - OSM ponds and ornamental pools become 301 (uncrossable) with no "crossable?" flag, while council water gets one.
  - `leisure: swimming_pool` falls through to the null catch-all (reproduced: it returns `None`), so outdoor pools vanish.
- **Fix:** add `flags: ["water: crossable?"]` to the OSM water rules, and add a `{leisure: swimming_pool} → 301` rule before line 187.

### 12. The `ROAD_LINES` set in `detect_barriers` contains codes the rules never produce
- **Where:** `terrain/barriers.py:56`.
- **Severity:** inconsistency.
- **What is wrong:** `"501.10"` is a combined area symbol, and `"501.20"` does not exist in the ISSprOM 2019 symbol set (see `docs/issprom2019_symbols.md`). The rules emit `501.8`, `501.9` and `501.19`, so the set works only by luck. `501.16`, `501.17` and `501.18` are missing if they are ever used.
- **Fix:** use `{"501.8","501.9","501.16","501.17","501.18","501.19","509.1","509.2"}`, and share it as a constant with the rules or the compliance module.

### 13. Three separate symbol sets disagree on how impassable vegetation (410) is treated
- **Where:** `gaps.py:44` (`ABSORBERS`), `clean.py:27-29` (`UNCROSSABLE`), `merge.py:188` (`GREEN_BLOCKERS`).
- **Severity:** inconsistency.
- **What is wrong:**
  - `410` (impassable vegetation) is uncrossable in `clean`, but `fill_gaps` will still grow it by merging slivers into it, so impassable areas grow by up to 50 m² of unknown ground.
  - `GREEN_BLOCKERS` leaves out 213, 214 and 308, so greens can overlap sand, rock and marsh.
- **Fix:** remove `410` from `ABSORBERS`, add `213`, `214` and `308` to `GREEN_BLOCKERS`, and keep the three sets in one module with comments explaining each choice.

### 14. Closed ways that combine a barrier with an area tag lose the barrier (reproduced)
- **Where:** `fetch/osm.py:116` together with `issprom2019.yaml:169,185-188`.
- **Severity:** risk.
- **What is wrong:** a closed way with `barrier=fence` plus `leisure=pitch` or `landuse=*` goes to the `polygons` layer. The first matching area rule wins, and no polygon rule handles `barrier: fence|wall`. A bare `barrier=fence, area=yes` also gives `None` (reproduced).
- **Failure scenario:** a fenced sports pitch tagged on one way loses its 518 fence.
- **Fix:** in `classify_sources` or the OSM fetcher, also emit the boundary of polygons that carry `barrier=*` as a separate `lines` row, so the barrier rules run on it.

## Nits

### 15. The `building_merge` comment repeats a magic number
- **Where:** `clean.py:242`.
- **Severity:** nit.
- **What is wrong:** the docstring says 0.15 mm equals 0.6 m, which is true only at 1:4000. See finding 8.

### 16. The `KEEP_IN_NO_ENTRY` comment does not match the code
- **Where:** `clean.py:130-140`.
- **Severity:** nit.
- **What is wrong:** the comment says "big buildings" and "terrain", but every 521 is kept, and terrain point symbols (109, 111) and 202 are dropped.

### 17. Council trees with unknown height recorded as 0 are dropped silently
- **Where:** `issprom2019.yaml:25`.
- **Severity:** nit.
- **What is wrong:** `tree_height: null` matches only when the column is missing. A council layer that stores 0 for unknown heights fails both rules and is dropped, even when the tree is mature. Reproduced: `{cls: tree, tree_height: "0.0"}` returns `None`.

### 18. `min_length_m` is tested before multi-part lines are split
- **Where:** `pipeline.py:291,295`.
- **Severity:** nit.
- **What is wrong:** `min_length_m` is applied to the whole multi-line before `_explode`, so individual parts shorter than 5 m (contours) or 2 m (cliffs) survive.

## Test gaps for risky logic
- No test runs the real feature-stage order end to end (private → merge → greens → cliffs → clean → compliance → gaps) on a small fixture. Findings 1, 4 and 13 would all show up in one such test.
- `test_rules.py` has no table-driven test of the repo rules file for shadowing (track with surface, corridor, indoor, tunnel, pool). A parametrised list of (props, expected symbol) pairs would lock these down.
- `test_private.py` does not cover the public-land exclusion (reserves and facilities layers, `MAX_PUBLIC_SHARE`, the OSM `PUBLIC_OSM` mask), `MAX_LOT_M2`, or `PUBLIC_SOURCES` road and hydro parcels.
- `test_clean.py::test_merge_touching_buildings_keeps_wide_gaps` does not assert anything about tags or flags (finding 3).
- `test_gaps.py` does not check that the fill symbols match `landcover.py` (finding 4), or that slivers are never absorbed into 410.
- There is no test that `narrow_passages` finds a pinch between touching features (finding 9).

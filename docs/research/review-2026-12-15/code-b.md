# Code review B: pipeline, features, terrain, omap, rules (2026-12-15)

Scope: `src/mapgen/pipeline.py`, `src/mapgen/features/*`, `src/mapgen/terrain/*`,
`src/mapgen/omap/*`, `rules/isom2017.yaml`, `rules/issprom2019.yaml`. Correctness only
(no security or performance findings). Findings from review-2026-12 are not repeated.

What I checked and found sound: every symbol code in both rules files exists in its OOM set,
with a geometry type the writer accepts. Every compliance "convert" target (521.1, 201.1,
202.1, 104.1, 303, 308.1, 310.1, 512.1, 205) exists in its set. The LAS header and
point-record offsets are right, the 1 m, 0.5 m and voxel grids line up, and the world-file
half-pixel shift is right. The georef rotation signs are right too. The feature, rules and
terrain tests pass (191 passed, 1 skipped).

## Findings

| id | severity | file:line | problem | suggested fix |
|---|---|---|---|---|
| B1 | medium | pipeline.py:244-247, 415-425; rules/isom2017.yaml:114; config/pullauta-sprint.ini:73; docs/WORKFLOW.md:33 | Forest maps never get form lines (103). The ini keeps `formline=0`, so pullauta writes no `formlines.dxf`. `on_interval` then drops the half-interval lines that pullauta does write. The `kind: formline` rule can never match, but WORKFLOW says forest maps draw form lines. | For `map: forest`, either set `formline=1` (or higher) in `pullauta_ini`, or, in `on_interval`, tag half-interval lines as `kind: formline` instead of dropping them. Then let ISOM compliance (103, 1.1 mm) trim them. |
| B2 | medium | terrain/generalise.py:318-322 | An isolated dense green patch is deleted at every level when it is bigger than its own minimum but smaller than the lightest level's minimum. A 12 m² 410 patch on its own disappears entirely, although the 410 minimum is 5 m² and the ISSprOM minimum is 0.3 mm² (4.8 m²). | Keep the surviving denser cells when dropping lighter islands: `masks[k] = _drop_islands(masks[k], ...) \| masks[k+1]` (the OR after the drop, not before). |
| B3 | medium | pipeline.py:391-394 (with 328, 373-374) | The lidar water mask uses `landcover/nir.tif` only if an earlier build left one. The first build, and any `--refresh` (which clears `landcover/`), has no NDVI. A plain rebuild does. Water, the landcover classes, the lidar-green exclusion and gap fill therefore change between two builds of the same area. | Fetch the NIR (split `fetch_nir` out of `derive_landcover`) before `_lidar_grid`, so the water mask always sees the same inputs. Or recompute the water mask after landcover in the same build. |
| B4 | medium | terrain/barriers.py:68-69, 202-205; features/clean.py:236-240, 279; terrain/rock.py:195; features/symbols.py:343-358; features/compliance.py:189-192 | The shared stages use ISSprOM-only code sets on forest maps (examples below this table). | Recode stage outputs to the map's standard once, right after each stage (or keep per-standard code groups in `features/symbols.py`). Then add 502-504/509, 513, 410.4 and 709 to the forest versions. |
| B5 | low | rules/isom2017.yaml:122, 128; features/compliance.py:161-162 | ISOM cliff rules drop cliffs under 9 m, which is exactly the compliance threshold. The compliance conversion of short 201/202 to the minimum-size points 201.1/202.1 can never happen. Short impassable cliffs are dropped instead of drawn. | Lower `min_length_m` (e.g. 3 m, as noise control) and let compliance convert them. |
| B6 | low | features/private.py:85-108 | Lots are judged as whole LINZ titles. Multi-part titles reach far outside the map (waikaia's `property` layer spans E 1224658-1876263, N 4853956-5906976 for a 1.3 km area). The 5000 m² limit and residential/public shares are measured on the whole title, not the part in the map. `private_land` also defaults to on for forest maps, where there is no OSM residential mask, so title type and size alone decide. | Explode titles and clip them to the extent before testing. Default `private_land` to off for `map: forest`. |
| B7 | low | features/symbols.py:343-345 | `UNCROSSABLE` holds 410. In ISOM 2017-2, 410 is "vegetation: fight" (passable), while 411 is impassable. Forest maps therefore report narrow passages between fight patches. | Use a per-standard uncrossable set (ISOM: 411, not 410). |
| B8 | low | features/clean.py, gaps.py, merge.py, private.py (`ground_m(..., scale)`); features/compliance.py:204-206 | Paper-to-ground sizes use scale/1000 (10 m per mm at 1:10000). ISOM compliance uses 15 m per mm, because 1:10000 symbols are enlarged to 150 %. On 1:10000 forest maps, narrow passages (4 m instead of 6 m), building merge, slivers and minimum fills are 2/3 of the ISOM-consistent values. | Take m-per-mm from one place: `ComplianceTables.m_per_mm`, or a `MapStandard` method. |
| B9 | low | pipeline.py:540; features/compliance.py:229 | report.md says "Compliance (ISSprOM 2019-2 minimum sizes)" and "0.4 mm" on forest maps. | Use `area.standard.standard` and the standard's gap value. |
| B10 | low | features/water.py:248-258 | `add_sea` removes every coastline line even when `sea_polygon` returns empty (dangling or tied coastlines). The coastline then disappears from the map without a report line. | Keep the coastline lines (or report them) when no sea face is found. |
| B11 | low | features/symbols.py:38; terrain/rock.py:191 | Steep-rock 202 lines are tagged `source: lidar-rock`, which is not in `LIDAR_SOURCES`. `drop_duplicate_cliffs` and the 2 m lidar edge tolerance in `simplify_no_entry` skip them. | Add `lidar-rock` to `LIDAR_SOURCES`, or tag them `lidar`. |
| B12 | low | pipeline.py:602-606; terrain/barriers.py:305, 331-334 | Shelterbelts (405, white) are added after `add_greens`, which is the step that cuts 405 out where green lies. They are skipped only over existing 405/410/410.1/521, not 406/408. A belt over a density green therefore hides it. Open-ground belts score about NDVD 0, which is 406 or 408 with the forest thresholds. | Run `detect_shelterbelts` before `add_greens`, or cut the belts by the greens. |
| B13 | low | terrain/rock.py:350-367 | The roughness template treats "3 m" as a radius (a 6.5 m detrend window) but "5 m" as a diameter (a 5.5 m RMS window). Cells outside lidar coverage were hole-filled with the mean DEM, so they show as white (smooth), not as no data. | Make both sizes diameters (or both radii). Set nodata (0) where `dem_support` dilated is false. |
| B14 | low | terrain/landcover.py:22 vs 137 | The docstring says paved needs slope < 8°; the code uses 15°. | Fix the docstring. |

B4 covers these code sets and their effect on forest maps:

| Code set | ISOM codes it lacks | Effect on forest maps |
|---|---|---|
| `ROAD_LINES` | 502/503/504/509 | No road clearance for lidar walls |
| `MAPPED_BARRIERS`, `EDGE_SYMBOLS`, `EXISTING_EDGES` | 513, 410.4 | Lidar walls, cliffs and rock faces duplicate OSM or council walls |
| `KEEP_IN_NO_ENTRY` | 509, 103 | These features are deleted inside 520 |
| `GREEN_BLOCKERS` | 709 | Green is drawn over 709 |
| `ISOM_CONNECTORS` | 410.1 (it lists 410.4, which only appears after compliance) | Hedges don't count as connectors |
| ISOM compliance tables | 501.5, 513.1, 513.2, 410.1 (stage output) | Those features are never size-checked |

Counts: 0 high, 4 medium, 10 low.

## Medium findings

**B1: no form lines on forest maps.** `pullauta_ini` sets `contour_interval` and
`indexcontours` but leaves `formline=0` from `config/pullauta-sprint.ini`. With that setting,
pullauta writes no `formlines.dxf`, so `read_terrain` never produces `kind: formline`.
pullauta does write half-interval lines into `out2.dxf`. The waikaia cache has `kind:
contour` lines at every 2.5 m (360.0, 362.5, 365.0 ...) for a 5 m map. `on_interval` then
removes them as off-interval. The rule `{kind: formline} -> 103` in isom2017.yaml is
unreachable. ISOM 2017-2 forest maps rely on form lines on gentle ground, and
WORKFLOW.md:33 promises them.

**B2: generalisation deletes isolated dense greens.** `clean_levels` removes islands on the
cumulative masks: level k is "at least this dense". For k = 0 (406), the mask includes every
410 cell. An isolated 410 patch therefore counts as a 406 island and has to reach the 406
minimum (16 m² at 1:4000, scaled ×16 at 1:10000) to survive. When it is removed at level 0,
`masks[k] &= masks[k-1]` in the hole pass removes it from 410 as well. Check (default
`CleanupParams` without kernels): an isolated 3×4 m patch of level 3 goes to 0, while the
same patch inside a 406 area is kept. On sprint maps this silently loses small impassable
vegetation (an uncrossable feature). On forest maps the scaled minimums make it worse.

**B3: build results depend on cache history.** `_lidar_grid` runs before `_landcover` and
reads `ws.cache("landcover") / "nir.tif"` "from an earlier build's landcover, if any".
`water_mask` adds the dark, sparse, NDVI < 0 test only when NDVI is present. The first build
of an area, and every `mapgen build --refresh` (`cache_for("landcover", ..., refresh=True)`
wipes nir.tif before the grid step), therefore gets a smaller water mask than the next plain
rebuild. That mask feeds `derive_landcover(water=...)`, the lidar-green `exclude`, and
`fill_gaps` (through landcover.tif). Two builds of the same area with the same settings can
give different maps.

**B4: ISSprOM code sets used on forest maps.** The rules emit ISOM codes (502-507, 509, 513,
410.4, 709, 501.1), but the shared stages test ISSprOM codes. Concretely:

- `detect_barriers` builds its 5 m road clearance from `ROAD_LINES` (501.8/501.9/.../509.1),
  so no forest road suppresses lidar "walls" along it.
- `MAPPED_BARRIERS`, `EDGE_SYMBOLS` (clean) and `EXISTING_EDGES` (rock) lack ISOM 513 and
  410.4. Lidar walls, retaining walls, pullauta cliffs and rock faces along an OSM or council
  wall are kept as duplicates.
- `KEEP_IN_NO_ENTRY` lacks 509 (railway) and 103, so they are deleted inside 520.
- `ISOM_CONNECTORS` lists 410.4, which only exists after `isom_lines` runs, which is after
  compliance.
- The ISOM compliance tables have no entries for the stage codes 501.5, 513.1, 513.2 and
  410.1, so those features skip the minimum-size checks.

The writer aliases make the codes print, so nothing errors; the map just carries the
duplicates and unchecked features.

## Low-risk simplifications

1. `terrain/barriers.py:68` redefines `ROAD_LINES`; import the one in `features/symbols.py`, as its comment already asks.
2. `_parts` / `_is_area` exist in clean.py, compliance.py, merge.py, gaps.py, barriers.py and writer.py: one helper in `features/model.py`.
3. `rules/issprom2019.yaml:328` (`building:part` drop) is dead: line 270 already catches it.
4. `_scale_kw` introspection in pipeline.py: pass `scale=` explicitly. `cliffs_to_retaining_walls` and `detect_barriers` take no scale, so the wrapper hides that they are unscaled.
5. `ISOM_ALIASES` plus `isom_lines` plus the per-module code sets: one per-standard "stage code -> map code" table, applied once after the feature stages (this also fixes B4).
6. Four summed-area-table box filters (`lidar_grid.box_sum`, `barriers._box_count`, `pullauta_vege._majority`, `rasters._box_mean`): use `box_sum` everywhere.
7. `fill_gaps(pullauta_greens=...)` also means "lidar greens replaced landcover shrub": rename it to `greens_replace_shrub`.
8. `TOPO50_LINES["304"]` (clean.py:98): no rule emits 304; drop it or note why it is there.
9. The `lidar_vege` docstring says "nested" greens, but `generalise` produces a non-overlapping coverage: make the two agree.

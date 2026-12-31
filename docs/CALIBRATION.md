# Calibration: scoring a built map against a field-checked map

`mapgen calibrate` compares a map that mapgen built with a real club map of the same ground.
The club map has been field-checked, so it serves as the reference. The comparison gives
numbers for "how close is the draft?" and lets threshold constants be tuned against them. The
approach follows mapant-germany's parameter tuning (kappa and F1 on rasterised symbol classes)
and reads OCAD files the way panmap does. Neither project is a dependency.

## Usage

```
mapgen calibrate <area> --reference <club map .ocd/.omap/.xmap> \
    [--built output/<area>/<area>.omap ...] [--cell 0.5] [--tolerance 2.0] \
    [--classes my_classes.yaml] [--out output/<area>/calibration.md]
```

- The built map defaults to `output/<area>/<area>.omap`. Repeat `--built` to score several
  variants in one run. The report then starts with a table of the variants, best area kappa
  first.
- The compared region is the area's bbox, cut to where both maps have objects.
- The report is written as markdown to `--out`, and the same scores as JSON beside it
  (`calibration.json`).

From Python:

```python
from mapgen.calibrate import score

s = score("output/bayfield/bayfield.omap", "club/bayfield.ocd", region=(minx, miny, maxx, maxy))
print(s.kappa, s.area_kappa, s.per_class["green2"].f1, s.lines["path"].f1)
```

`score(built_omap, reference, region=None, *, cell=0.5, tolerance_m=2.0, classes=None,
line_scale=None) -> Scores`. Each map can be a path or an already-read `MapData` from
`read_map(path)`. When you score many variants against one reference, read the reference
once.

## Readers

- **.omap / .xmap**: OOM's XML format. Map coordinates are in 1/1000 mm with y pointing
  down. Coordinate flag 1 marks the start of a bezier, and flag 16 ends a sub-path; later
  sub-paths of an area are holes. Ground coordinates come from `<georeferencing>`, using
  `mapgen.omap.georef.Georef` (scale, combined scale factor, grivation, projected reference
  point, and map reference point). Any EPSG, PROJ or WKT CRS is transformed to NZTM. A
  "Local" (ungeoreferenced) map is rejected. Binary (old) .omap
  files are rejected: re-save them from OOM.
- **.ocd**: OCAD file versions 10, 11, 12 and 2018+ (the 2018+ layout is the same as 12).
  OCAD 8/9 files are not supported; open them in OCAD or OOM and save them as a newer
  version. The reader keeps only normal objects: it skips hidden, deleted and encrypted
  objects, course-setting objects, text and rectangles. Coordinates are in 1/100 mm with y
  pointing up, and each value carries flag bits in its low 8 bits. An x flag of 1 or 2 marks
  a bezier control point, and a y flag of 2 marks the first point of a hole. Georeferencing
  comes from parameter string 1039: scale `m`, offset `x`/`y`, angle `a` and grid id `i`.
  Grid 19000 is NZTM, 24000 is NZGD49, and ±20zz is UTM. Any other grid needs
  `read_map(path, crs=...)`. OCAD's combined scale factor is ignored. NZTM's scale factor
  is within 0.04% of 1, about 0.4 m across 1 km.
- Bezier curves are flattened into 8 segments each. Areas fill even-odd, as in both
  programs.

## Symbol classes

`src/mapgen/calibrate/classes.yaml` maps ISOM 2017-2 and ISSprOM 2019 codes to classes:
building, paved, open (open and rough open), forest (white, also the background), green1/2/3
(slow/walk/fight), oob (520 olive), water, impassable_line (cliffs, walls, fences),
passable_line, path, contour and other. A code such as `"406"` matches 406 and every 406.x
variant. Wildcards such as `"2??"` also work. Pass `--classes` to use a changed copy.

Every class has a `kind` (area, line, both, point), a drawing `priority`, and lines also
have `width_mm`.

## Rasterising

Both maps are drawn on the same NZTM grid (default 0.5 m cells) over the region with
`rasterio.features.rasterize`.

1. Cells start as the background class (forest/white).
2. Area objects fill in class priority order: other < forest < open < green1 < green2 <
    green3 < water < paved < oob < building. This approximates OOM's drawing by colour
    priority.
3. Lines are drawn over the areas in priority order: water < contour < passable_line <
    path < impassable_line. Each line is buffered by its `width_mm` on paper at **the
    reference map's scale** (`line_scale`). Using one scale gives both maps the same line
    widths even when their scales differ. A line narrower than one cell still marks every
    cell it touches.

Point symbols are not drawn. They count toward the density figures only.

## Scores

- **Overall accuracy** and **Cohen's kappa**, computed on all cells (areas with lines over
  them) and on area classes only. Area kappa is the main number for vegetation tuning.
- **Per class**: precision, recall, F1, and the share of cells in each map.
- **Confusion matrix**: rows are the reference classes, columns the built classes.
- **Line F1 with a tolerance**: for each line class, the share of built line cells within
  `--tolerance` metres of a reference line (precision), and the reverse (recall). The
  report also gives each map's line km.
- **Density per km² of the region**, from the `density` section of the YAML. These are the
  figures in the Terje comparison (`docs/research/terje_lastools_workflow.md` §7):
  vegetation areas, knolls/depressions (111-114), rock points (203-207), buildings, tree
  points, and walls/fences, paths and contours in km/km².

## Tuning thresholds

`score()` is the hook. To grid-search the vegetation constants:

1. Build one variant per parameter set into its own file, e.g.
    `output/bayfield/variants/veg_t1.2_s50.omap`.
2. Score every variant against the one reference:

```python
from itertools import product
from mapgen.calibrate import read_map, score

ref = read_map("club/bayfield.ocd")
results = []
for t, s in product([0.8, 1.0, 1.2], [25, 50, 100]):
    built = rebuild_with(t, s)  # your build call with the constants changed
    results.append(((t, s), score(built, ref, region)))
best = max(results, key=lambda r: r[1].area_kappa)
```

You can also score files that are already built from the CLI:
`mapgen calibrate bayfield --reference club.ocd --built a.omap --built b.omap`.

Choose the objective to suit the stage: `area_kappa` or `per_class["green2"].f1` for
vegetation, `lines["path"].f1` for paths, and the built/reference density ratio for detail
level. Read the confusion matrix before you trust a single number. A kappa gain can come
from drawing more of a class the reference uses a lot.

## Forest settings (2026-12-16)

`FOREST_PULLAUTA` in `src/mapgen/pipeline.py` was tuned on two field-checked club maps,
Kuriheka (1.39 km²) and Waikaia (0.77 km²). Scores of the built maps:

| | Kuriheka before | after | Waikaia before | after |
|---|---:|---:|---:|---:|
| Area kappa | 0.356 | 0.433 | 0.334 | 0.374 |
| 406 F1 | 0.05 | 0.37 | 0.23 | 0.22 |
| 408 F1 | 0.02 | 0.05 | 0.08 | 0.05 |
| 410 F1 | 0.23 | 0.20 | 0.72 | 0.53 |
| Club cliffs (201/202) with a built one within 10 m | 6% | 22% | 11% | 42% |
| Built cliffs within 10 m of a club cliff | 100% | 61% | 86% | 49% |
| Club form lines within 5 m of a built one | 14% | 14% | 0% | 84% |

- **Greens** come from karttapullautin instead of lidar density. Set `vegetation: lidar` in an
  area file to go back. The shade limits were chosen on both maps together. Limits fitted on
  one map alone scored clearly lower on the other, so expect to adjust them for other forest.
- **Cliffs:** `large_steep` is drawn as 201 and `large` as 202, as on the club maps.
- **Knolls and depressions:** no setting helped. karttapullautin reports features from about
  1.2 m high; the club knolls on Waikaia are 0.8 m high and the pits 0.5 m deep (medians). Of 37
  knolls it finds 5, and none of the pits. `knolls=0.9` stays. The hidden template
  `landform-candidates.tif` marks smaller ones to check (see below).
- **Form lines:** the default selection already matches Waikaia. Wider settings add more lines
  than they find.
- **omap.nz is not a reference.** Its tiles are karttapullautin with stock settings: a stock
  run on the same lidar puts contours within 1 m of 99% of its contours. Across vegetation
  settings, agreement with omap.nz did not predict agreement with the club maps (r = -0.29).

### Small landform candidates

`landform-candidates.tif` marks at most 120 knolls and 120 pits per km², the stronger half in a
darker colour. Club features with a candidate within 8 m:

| | Club map | karttapullautin | Candidates | Same number moved 20 m |
|---|---|---|---|---|
| Waikaia knolls | 44 | 5 | 16 | 5.0 |
| Waikaia pits | 25 | 0 | 6 | 1.9 |
| Kuriheka knolls | 10 | 0 | 1 | 0.6 |
| Kuriheka pits | 27 | 0 | 9 | 1.2 |

Between 0 and 8 in 100 candidates match a club feature, so they stay on a hidden template and
are never drawn as symbols. The counts cover the mapped part of each area, and a few more club
features than the tuning notes above. The ranking and limits were chosen on these same two maps.

## Caveats

- Club maps generalise and displace features. Cell agreement of 1.0 is not the goal.
  Compare variants with each other, not with an absolute target.
- Areas outside the reference's mapped land but inside the region count as forest/white.
  Pass a smaller `region` from Python to score only the mapped part.
- The reader uses the reference's own georeferencing. If its control is poor, every class
  loses agreement. Line F1 at 2 m tolerance shows such an offset.

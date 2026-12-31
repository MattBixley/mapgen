# Making a sprint map with mapgen

The whole process, from choosing an area to printing. It follows the IOF
sprint best-practice guide (May 2025) and Orienteering Australia's
"Making a map" guide ([notes](https://github.com/MattBixley/mapgen/blob/main/docs/research/oa_making_a_map.md)). mapgen does the
base map; a mapper still checks every feature in the field.

!!! prerequisite "Before you start"

    - [Install mapgen](INSTALL.md). To run it from a git checkout, see [For testers and developers](INSTALL.md#for-testers-and-developers).
    - New to mapgen? Make [your first map](FIRST-MAP.md) first.

## 1. Plan

- Get the landowner's permission (council, school, university) before the
  fieldwork, and ask about race-day access. The map report lists LINZ
  facilities (schools, hospitals) and protected areas, under "Check race-day access".
- Pick the specification with the map type (see "Map types" below): a sprint
  map is ISSprOM 2019-2 at 1:4000 (or 1:3000) with 2.5 m contours.

### Map types

The area file's `map:` picks the IOF standard, its rules file and its OOM symbol set.
The picker's "Map type" menu sets it, along with the scales and contour intervals it allows.

| `map:` | Standard | Scales | Contours | Rules | OOM symbol set |
|---|---|---|---|---|---|
| `sprint` (default) | ISSprOM 2019-2 | 1:4000, 1:3000 | 2.5 m (or 2 m) | `issprom2019.yaml` | `4000/ISSprOM 2019_4000.omap`, also for 1:3000 |
| `forest` | ISOM 2017-2 | 1:15000, 1:10000 | 5 m (or 2.5 m on flat ground) | `isom2017.yaml` | `15000/ISOM 2017-2_15000.omap`; 1:10000 uses `10000/ISOM 2017-2_10000.omap` (symbols enlarged to 150 %) |
| `mtbo` | ISMTBOM 2022 **draft** | 1:15000, 1:10000, 1:7500, 1:5000 | 5 m (2.5 m flat, 10 m very hilly) | `ismtbom2022.yaml` | The ISOM 2017-2 files above, adapted by mapgen: Mapper has no ISMTBOM 2022 set |

- Any other scale is an error that names the right map type. For example, a sprint map
  at 1:10000 says to use `map: forest`.
- The symbol set must exist for the exact scale under `MAPGEN_OOM_SYMBOLS`. mapgen never
  falls back to another scale's set; the error lists the sets it found.
- Minimum-size checks follow the standard: ISSprOM sizes on sprint maps, ISOM 2017-2
  sizes on forest maps (1 mm at 1:15000 = 15 m on the ground, the same footprint at
  1:10000 because the symbols are enlarged).
- Forest rules draw roads and paths as lines (502-507), form lines (103), fences as
  crossable (516), and walls as impassable (515). Fences and walls are flagged for field check.
- MTBO maps are drafts that do not fully comply with ISMTBOM 2022. Track width and riding
  speed (815-822) are estimated from tags and flagged; `report.md` lists what differs
  ([details](https://github.com/MattBixley/mapgen/blob/main/docs/research/ismtbom2022-review.md)). Ride every track before the event.
- Pullauta makes 2.5 m contours. A 2 m sprint interval keeps only the contours that
  are whole multiples of 2 m (see review finding 10). Prefer 2.5 m or 5 m.

## 2. Choose the area: `mapgen pick`

A local web page (http://127.0.0.1:8765/) with OSM and LINZ aerial imagery.

1. **Draw area** (default): press "Draw rectangle" and drag over the area to
    map. The box is turned to magnetic north, like the map, and the build maps
    exactly what is inside it. Drag the corner squares to resize it, the dot to
    move it. Paper size plays no part: choose the section to print when you set
    courses. The area file keeps the size as `frame_m` (ground metres), so
    changing the scale does not change the area.
    **Draw outline**: click the corners of any other shape. Only the ground inside
    it is mapped; the area file keeps the corners as `outline`.
    **Paper frame at a point**: click to place a full paper frame instead;
    shrink it with the frame width/height boxes.
    Older area files have only a `bbox`: they still build as before (a larger
    box around the bbox, cut to the paper). Redraw the area to change that.
2. Magnetic declination is looked up (WMM2025, British Geological Survey) for
    the frame centre; type a value to override it.
3. Lidar: the OpenTopography datasets that overlap are listed, newest first.
    "None" uses the LINZ 1 m DEM if there is one (Cromwell has neither: the map
    then has no contours).
4. Council data (e.g. `dcc`: garden beds, street trees, park fences) and
    private-land generalisation (olive green 520) are switches.
5. Name it and save: this writes `areas/<name>.yaml`
    ([every setting](area-settings.md)). "Build map" runs step 3
    from the page, or use the command line.

Existing areas show as dashed blue boxes.

## 3. Build the base map: `mapgen build <name>`

Downloads are cached in `data/cache/<name>/`, so rebuilds take minutes.
Everything is fetched for the whole map frame (turned to magnetic north) plus
`buffer_m`, so its corners and edges get real data. LAStools crops the lidar to
the same box (`las2las -keep_xy`), and the finished map is cut to the frame. Each cache folder records
the extent and settings it was made for (`manifest.json`) and is refetched when
they change, for example after the area is redrawn. `mapgen build --refresh`
refetches everything, lidar tiles included. Lidar tiles are cached per dataset
(`lidar/tiles/<dataset>/`), so they survive a redrawn area. Once the map is
written, karttapullautin's temporary files are deleted; the few that a rebuild
reads are kept. Sources that
could not be used (no DSM, a council server down) are listed at the top of
`report.md`.

```bash
mapgen -v build <name>            # -v shows progress
mapgen build <name> --no-lidar    # no point cloud: terrain from the LINZ 1 m DEM
mapgen build <name> --refresh     # download everything again
```

The first build can take 10-30 minutes. On macOS, use `--no-lidar`: [maps from lidar do not work there](INSTALL.md#macs).

| Stage | Sources |
|---|---|
| Fetch | OSM (Overpass), LINZ buildings/property/facilities/reserves, LINZ aerial 0.3 m, LINZ 1 m DEM + DSM, LINZ near-infrared imagery, OpenTopography lidar, council open data (DCC, QLDC, CODC; `mapgen pick` picks the council from the district) |
| Terrain | LAStools (las2las) + karttapullautin: contours at the area's `contour_interval_m` (default 2.5 m, index every 5th), cliffs, knolls; form lines (103) on forest maps only |
| Landcover | DSM − DEM heights + NDVI: canopy, shrub, grass, paved candidates |
| Classify | `src/mapgen/resources/rules/issprom2019.yaml`: first matching rule wins |
| Vegetation | pullauta vegetation_bit.png (lidar runs): green shades -> 406/408/410, kept only on canopy/shrub, majority-smoothed, nested |
| Clean | LINZ buildings preferred, buildings < 0.6 m apart merged, terrain removed on structures, duplicate cliffs dropped, detail inside 520 removed, landcover fills gaps only, trees thinned, private lots → 520 |
| Compliance | ISSprOM 2019-2 minimum sizes and line lengths; narrow passages (< 1.6 m) reported |
| Barriers | lidar nDSM ridges 0.5-2.5 m high and thin (walls, fences, hedges; not along roads, paved areas or mapped barriers); small lidar cliffs near buildings become retaining walls (513.2); all flagged |
| Gap fill | every part of the frame gets an area symbol (Terje-style full coverage): slivers < 50 m² join the neighbour with the longest shared edge; larger gaps take their landcover class (flagged) |
| Write | `output/<name>/<name>.omap` (1:4000, georeferenced, magnetic north), frame around the drawn rectangle, title and credits |

Output, in `output/<name>/`:

| File | What it is |
|---|---|
| `<name>.omap` | The map. Open it in OpenOrienteering Mapper. |
| `report.md` | Field-check list, plus counts of objects, flags, narrow passages, minimum-size drops and skipped sources. |
| `build.log` | Full build log. |
| `*.tif`, `*.png` | Background templates; turn them on in Mapper's template list. |

If you have edited `<name>.omap` in Mapper, rebuilding keeps it and writes the new map to `<name>-new.omap`. To replace your map, use `mapgen build <name> --force`: it first copies your map to `<name>-backup.omap`. The report and the background templates are always replaced.

Templates in the .omap (hidden ones are switched on in OOM's Templates menu):
aerial (shown), hillshade, steepness (walls and banks), local relief
(mounds and pits), property boundaries, landcover classes, vegetation height,
on forest maps knoll and pit candidates (`landform-candidates.tif`), and on lidar
builds pullauta's vegetation image and its rendered base map (`pullautus.png`).
`raw-contours.tif` has unsmoothed contours at a fifth of the map interval.

## 4. Field check

- Open the .omap in OOM on a tablet (OOM Android opens .omap files) or
  print it with the aerial template.
- Work through `report.md`: every flag is a question for the field (is the
  fence crossable, is this paved, is the tree prominent?).
- Check every feature and walk the blank areas: aerial photos and lidar miss
  things (OA guide).
- Expect sprint drafting to take longer than the fieldwork (the OA guide's
  ratio for forest maps, reversed).

## 5. Draft and check

- Fix the map in OOM. Things to watch: passages under 1.6 m, walls versus
  fences (impassable 515/518 or crossable 513.1/516), 520 edges, steps.
- Re-run `mapgen build` only for a fresh base. It keeps the .omap you edited and
  writes the new one to `<name>-new.omap`; `--force` replaces yours, with a backup.

## 6. Print

- Export a PDF from OOM; printing straight from OOM is rarely done.
- Sprint: 150 lpi. Check the printer with the IOF PrintTech sheet and
  calibrate colour before each run.
- Paper: 100-120 gsm colour-laser paper, or waterproof (Pretex, Teslin,
  Permapaper).
- Australian practice: yellow at 75 % on sprint maps; purple below black,
  brown and blue in the colour order.

## Other commands

- `mapgen topo50 <name>`: LINZ Topo50 (1:50k) layers as shapefiles in
  `output/<name>/topo50/`, for reference only (±22 m).
- `mapgen fetch <name>`: downloads and runs the terrain stage only.
- `mapgen calibrate <name> --reference club-map.ocd`: scores a build against a
  field-checked map. See [Calibration](CALIBRATION.md).
- `mapgen doctor`: checks that the external tools are found.
- `mapgen --help`: every command and option.

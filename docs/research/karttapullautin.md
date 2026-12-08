# Karttapullautin (pullauta): research report for an NZ orienteering-map generator

Researched 2026-12-08 against a clone of https://github.com/karttapullautin/karttapullautin at commit `e1240a5` (2026-11-25, tag v2.16.1).
Every claim below comes from the repo source, README, docs or GitHub issues unless it is marked **[external knowledge, verify]**.

Key source files (paths are relative to the repo root):
- `README.md`, `pullauta.default.ini` (the ini written on first run), `osm.txt` and `fastighetskartan.txt` (example vectorconf files)
- `doc/vectortiles.md`, `doc/optimizations.md`
- `src/config.rs` (every ini key and its fallback default), `src/process.rs` (pipeline and batch), `src/plan.rs` (batch tiling)
- `src/geometry.rs` (DXF writer and layer names), `src/cliffs.rs`, `src/vegetation.rs`, `src/contours.rs`, `src/merge.rs`
- `src/shapefile/{mod,mapping,render}.rs` (shapefile overlay), `src/constants.rs`

---

## 1. What it is

- **Karttapullautin** ("map-pooper") produces ISOM-style orienteering base maps from classified LiDAR. The binary is called `pullauta`.
- **Lineage.** Jarkko Ryyppö (@jagge) wrote the original in Perl (https://www.routegadget.net/karttapullautin/). Raphaël Stefanini (@rphlo) ported it to Rust as `rusty-pullauta` (https://github.com/rphlo/rusty-pullauta), and that port became the `karttapullautin` GitHub org repo. Anton Berneving (@antbern) did most of the performance work. Until v1.0.0 the goal was output identical to the Perl version, and the defaults still aim for that ("default values are meant to be faithful to original Perl Karttapullautin", `pullauta.default.ini`).
- **Perl commands the Rust port does not support:** `cliffgeneralize`, `ground`, `ground2`, `groundfix`, `makecliffsold`, `makeheight`, `vege`, `profile`, `xyzfixer`. For these, use Perl KP or https://github.com/linville/kartta-pack.
- **Current version:** v2.16.1, released 2026-11-25. Releases are frequent: v2.13.0 came out 2026-07-23, and there were 10 releases between Jul and Nov 2026. The repo has about 94 stars and 9 open issues.
- **Licence:** GPL-3.0 (`LICENSE`; `Cargo.toml` uses `license-file`).
  - Linking it as a library into a non-GPL app is a licensing problem.
  - Calling the binary as a separate process is the usual pattern.
  - Issue #287 discusses a reusable core crate. It is open and not done.
- **Install:**
  - Prebuilt binaries are on GitHub Releases (https://github.com/karttapullautin/karttapullautin/releases/latest): `karttapullautin-{x86_64,arm64}-{linux,macos,win}.tar.gz`.
  - From source: `cargo build --release` with the Rust 2024 edition (pinned in `rust-toolchain.toml`). The README recommends `RUSTFLAGS="-C target-cpu=native"` because the release binaries have no AVX/AVX2/AVX-512 or FMA.
  - The release profile is `lto="fat"`, `codegen-units=1`.
  - Cargo feature `shapefile` is on by default; it enables shapefile overlay rendering. There is also a wasm target (`tests/wasm_unknown.rs`).
- **Logging:** `RUST_LOG=debug ./pullauta x.laz` prints per-section timings.

## 2. Pipeline

### Inputs
- **Formats:** `.las`, `.laz` (las crate 0.11 with `laz` and `laz-parallel`), or `.xyz` text with columns `x y z classification number_of_returns return_number`.
  - Since v2.10.2 (issue #214), missing columns default to class=2 (ground) and returns=0, so a bare XYZ DEM also works.
- **Classification:** only ASPRS **class 2 (ground)** matters.
  - The DEM for contours uses only `classification == 2 || classification == waterclass` (`src/contours.rs:88`).
  - Vegetation does **not** need vegetation classes 3/4/5. It counts every non-ground return by its height above the class-2 DEM (`src/vegetation.rs` ~L138-260). Points with `r3 == 2`, or points below `greenground`/`yellowheight` above the DEM, count as ground hits.
  - Optional classes:
    - `waterclass` (DEM default 9): points of this class join the DEM and are drawn blue in the vegetation raster.
    - `buildingsclass` (e.g. 6): drawn black.
  - **No noise filtering.** Classes 7 (low noise) and 18 (high noise) and the withheld flag are not removed on ingest (`src/process.rs` ~L160-230). Noise points count as vegetation or canopy hits. Filter them out beforehand (see section 6).
- **Return info:** `number_of_returns` and `return_number` are used. Single returns (first==last) get special weights: `firstandlastreturnasground`, `firstandlastreturnfactor`, `yellowfirstlast`.
- **CRS:** there is no CRS handling in the main pipeline.
  - Coordinates are taken from the LAS as-is and must be a **projected CRS in metres**. The internals assume metres: the 1 m grid (`GRID_PIXEL_SIZE_M=1.0`), the 3 m vegetation cells and the 600 dpi at 1:10 000 constant.
  - For feet, use `coordxfactor`/`coordyfactor`/`coordzfactor`.
  - Only the `vectortiles` subcommand takes a `--crs`. See section 4.
- **Single-file mode:** `./pullauta file.laz` writes to `./temp/` and `./pullautus*.png`. There is no neighbour buffer, so tile edges show artefacts.
- **Batch mode:** set `batch=1`, `lazfolder=./in`, `batchoutfolder=./out`, `processes=N`.
  - `src/plan.rs` reads every LAS header in `lazfolder` and builds a neighbour map with **127 m padding** (`TILE_EXTRACTION_PADDING_M = 127.0`, `src/constants.rs`).
  - Points from neighbouring tiles that fall inside the padded bounds are copied into each tile's staging file. Each worker processes one tile in `temp<thread>/`, and the result is **cropped back to the header bounds** (`src/process.rs` `batch_process`).
  - A tile is skipped when `out/<name>.png` already exists. Delete the PNGs to re-run.
  - **The 127 m buffer is a compile-time constant, not an ini key.**

### Processing steps (`src/process.rs::process_tile`)
1. **Prepare input:** convert LAZ/XYZ to the internal binary `xyztemp.xyz.bin`, applying `thinfactor` (random Bernoulli thinning) and `zoffset`.
2. **Knoll detection part 1/2** (`src/knolls.rs`): xyz to a 1 m heightmap, then candidate knolls (`knolls` threshold).
3. **Basemap contours** (only if `basemapinterval>0`): raw contours at that interval, written to `basemap.dxf(.bin)` with layer `cont`.
4. **Contour generation 1-4:** generate curves, smooth (`smoothing`, `curviness`), identify dotknolls, produce `out2.dxf`, then the dotknolls.
5. **Vegetation** (`src/vegetation.rs`): green (canopy density) and yellow (open) rasters plus undergrowth, and `vegetation.png` + `vegetation.pgw`.
6. **Cliffs** (`src/cliffs.rs`): `c2g.dxf` and `c3g.dxf`.
7. **Building detection** (only if `detectbuildings=1`, experimental): `detected.dxf`.
8. **Formlines:** `formlines.dxf`.
9. **Render PNGs** (`src/render.rs`): `pullautus.png` (no depressions) and `pullautus_depr.png`, plus `.pgw` world files.
   - Resolution is 600 dpi at 1:10 000, so `PX_PER_M = 600/254` (about 2.36 px/m, 0.4233 m/px), divided by `scalefactor`.

Shapefile overlays are a separate second step; see section 3.5.

### CLI subcommands (`src/main.rs`)
| Command | What it does |
|---|---|
| `pullauta <file>.laz` | Full run |
| `pullauta` (no args) | Re-render the PNGs from `temp/`, or run batch if `batch=1` |
| `pullauta <a.zip> [b.zip...]` | Render shapefile zips over the existing run |
| `makevege` | Re-run vegetation only, then `pullauta` to re-render |
| `makecliffs xyztemp.xyz 1.0 1.15` | Re-run cliffs with the given limits |
| `pngmerge <scale>`, `pngmergedepr <scale>`, `pngmergevege`, `pngmergevegeundergrowth` | Mosaic the batch PNGs (also writes jpg) |
| `dxfmerge` | Merge batch DXFs into `merged_<suffix>.dxf(.bin)` and `merged.dxf` |
| `bin2dxf in.dxf.bin out.dxf`, `internal2xyz in.xyz.bin out.xyz` | Convert the internal binary formats |
| `vectortiles <runs> <out> [--crs] [--threads] [--no-tile-files] [--overview-zoom N\|none]` | Build PMTiles/MVT |
| Others | `render`, `polylinedxfcrop`, `pointdxfcrop`, `smoothjoin`, `xyzknolls`, `xyz2contours`, `knolldetector`, `dotknolls`, `blocks`, `unzipmtk`, `mtkshaperender` |

### Outputs (in `temp/`, or `out/` in batch)
| File | Content | DXF layers (`src/geometry.rs::to_layer`) |
|---|---|---|
| `pullautus.png`, `pullautus_depr.png` + `.pgw` | Final raster map, 600 dpi at 1:10k (ISOM-ish colours) | - |
| `out2.dxf` | Final contours | `contour`, `contour_index`, `contour_intermed`, `contour_index_intermed`, `depression`, `depression_index`, `depression_intermed`, `depression_index_intermed`; height in DXF group 38 |
| `formlines.dxf` | Form lines (formline=2 mode) | `formline`, `formline_depression` (the latter if `label_formlines_depressions=1`) |
| `dotknolls.dxf` | Points | `dotknoll`, `udepression`, `uglydotknoll`, `uglyudepression` ("ugly" ones are not rendered to PNG) |
| `c2g.dxf` | Small/passable cliffs (`cliff1` limit) | `cliff2` |
| `c3g.dxf` | Large/impassable cliffs (`cliff2` limit) | `cliff3`, `cliff4` |
| `basemap.dxf` | Raw contours at `basemapinterval` | `cont` (with height) |
| `detected.dxf` | LiDAR-detected buildings (experimental) | - |
| `contours03.dxf` | Intermediate contours (copied in batch) | `cont` |
| `vegetation.png` + `.pgw` | Green/yellow raster, 3 m-ish generalisation, georeferenced | - |
| `undergrowth.png`, `*_bit.png` | Undergrowth; classified bitmaps if `vege_bitmode=1` | - |

- In batch with `savetempfiles=1`, each output is cropped to its tile and saved as `<tile>_contours`, `_c2g`, `_c3g`, `_contours03`, `_detected`, `_formlines`, `_dotknolls`, `_basemap` (`.dxf.bin`, plus `.dxf` if `output_dxf=1`), and as `_vege.png/.pgw`, `_undergrowth.png/.pgw`.
- `savetempfolders=1` copies the whole `temp<n>` folder to `temp_<tile>_dir`, which is what `vectortiles` consumes.

**Since v2.10 (PR #202, issue #215), DXFs are written in an internal, unstable `.dxf.bin` format by default.** Set `output_dxf=1` to also write real `.dxf` files, or convert afterwards with `pullauta bin2dxf`. To convert in parallel: `parallel ./pullauta bin2dxf {} {.}.dxf ::: *.dxf.bin`.

The README's Vectors section is stale. It says "`c1g.dxf` small cliffs, `c2g.dxf` big cliffs", but the current code writes `c2g` (small) and `c3g` (big).

## 3. pullauta.ini tuning parameters

The ini is created from `pullauta.default.ini` when missing. **Fallback defaults in `src/config.rs` sometimes differ from the shipped ini.** In the table, "ini" is the value in the shipped file and "code" is the fallback when the key is absent. Required keys that panic if missing: `processes`, `savetempfiles`, `savetempfolders`, `batch`.

### 3.1 Contours, form lines, knolls
| Key | ini / code | Meaning |
|---|---|---|
| `contour_interval` | 5 / 5.0 | Contour interval (m). Rust-only key |
| `formline` | 2 / 2.0 | 0 = 2.5 m interval with no form lines (uses `indexcontours`); 1 = 2.5 m with alternating thin/thick; 2 = 5 m with dashed form lines where needed |
| `formlinesteepness` | 0.37 | Higher gives more form lines |
| `formlineaddition` | 17 / 13 | Extra form-line length (vertices) |
| `minimumgap` | 30 | Minimum gap between form-line ends (vertices) |
| `dashlength`, `gaplength` | 60, 12 | Form-line dash pattern |
| `indexcontours` | 12.5 | Index interval (formline=0 only) |
| `smoothing` | 0.7 / 1.0 | Contour smoothing (0.5-3) |
| `curviness` | 1.1 / 1.0 | Exaggeration of re-entrants and spurs |
| `knolls` | 0.6 / 0.8 | Knoll qualification 0-1; higher gives fewer, more distinct knolls |
| `depression_length` | 181 | Maximum vertex count of a depression marked with tags. The Perl value was hard-coded; set it large to mark all (issue #83) |
| `decorate_depressions` | 1 / 0 | ISOM2017 slope ticks and small-depression symbol |
| `depressions_color` | 166,85,43 / 200,0,200 | RGB |
| `render_nodepressions` | 1 | Also write `pullautus.png` |
| `label_formlines_depressions` | 0 | Separate layer for formline depressions |
| `remove_touching_contours` | 0 | Drop contours that touch on steep slopes |
| `basemapinterval` | 0 | Extra raw contour DXF (e.g. 1.25 or 0.625) for mapping |
| `skipknolldetection` | commented / 0 | - |

### 3.2 Vegetation (green, yellow, undergrowth)
| Key | ini / code | Meaning |
|---|---|---|
| `greenground` | 0.9 | Hits below this height above ground count as ground (passed through vegetation) |
| `greenhigh` | 2 | - |
| `topweight` | 0.80 | - |
| `vegezoffset` | 0 | - |
| `greendetectsize` | 3 | Green detection block (m) |
| `groundboxsize` | 1 | Block for the hits-below-green ratio (3 if greendetectsize<5) |
| `zone1..N` | `low\|high\|roof\|factor`, e.g. `zone1=1.0\|2.65\|99\|1`, `zone2=2.65\|3.4\|99\|0.1`, `zone3=3.4\|5.5\|8\|0.2` | Height bands that count as green hits, weighted by `factor`, only if the tallest trees are below `roof`. Any number of zones |
| `thresold1..N` (sic, misspelt) | `roof_low\|roof_high\|ratio`, e.g. `thresold1=0.20\|3\|0.1` ... `thresold5=20\|99\|0.1` | Per canopy-height class: green-hit/ground ratio that triggers green factor 1. Tunes tall versus low forest |
| `pointvolumefactor`, `pointvolumeexponent` | 0.1, 1 | Compensate density in flight-line overlap: `*(1-f*density/avg)^exp`; f=0 disables |
| `firstandlastreturnfactor` | 1 / 0.0 | Weight of single returns (boulders) |
| `lastreturnfactor` | 1 / 0.0 | - |
| `firstandlastreturnasground` | 3 / 1 | - |
| `yellowfirstlast` | (absent) / 1 | - |
| `greenshades` | `0.2\|0.35\|0.5\|0.7\|1.3\|2.6\|4\|99\|99\|99\|99` | Green values that trigger each shade; 99 disables a shade. Max 16 shades was a bug in v2.13-ish (#256); now up to 64 |
| `lightgreentone` | 200 | Lightest green (255 = white) |
| `greendotsize` | 0 | - |
| `medianboxsize`, `medianboxsize2` | 9, 1 / 0, 0 | Median filter on green (two passes) |
| `undergrowth`, `undergrowth2` | 0.35, 0.56 | Undergrowth stripes (slow run) and undergrowth walk; smaller gives more |
| `yellowheight` | 0.9 | Hits below this height above ground count toward yellow |
| `yellowthresold` (sic) | 0.9 | Fraction below `yellowheight` that triggers yellow |
| `yellow_smoothing` | 0 | Rust-only |
| `yellowmedianboxsize` | 0 | Rust-only |
| `vegethin` | (absent) / 0 | Use every Nth point for vegetation |
| `vege_bitmode` | 0 | Classified vegetation and undergrowth bitmaps |
| `vegeonly`, `contoursonly`, `cliffsonly` | 0 | Run one part only (mutually exclusive) |

### 3.3 Cliffs
| Key | ini / code | Meaning |
|---|---|---|
| `cliff1` | 1.15 / 1.0 | Minimum vertical drop per 1 m horizontal for small cliffs (`c2g`, layer `cliff2`); erased if steeper than `cliffsteepfactor` allows |
| `cliff2` | 2.0 / 1.0 | Impassable cliffs (`c3g`) |
| `cliffthin` | 1 / 1.0 | **A probability 0-1.** Old ini files had 1.15, which panicked (issue #133) |
| `cliffsteepfactor` | 0.38 / 0.33 | - |
| `cliffflatplace` | 3.5 / 6.6 | - |
| `cliffnosmallciffs` (sic) | 5.5 / 0.0 | - |
| `cliffdebug` | 0 | Colour cliffs by class |

### 3.4 Geometry, water, buildings, run control
| Key | Meaning |
|---|---|
| `coordxfactor`, `coordyfactor`, `coordzfactor` | Unit conversion (feet to metres) |
| `thinfactor` | Random point thinning on ingest (e.g. 0.25 keeps 25%) |
| `scalefactor` | Raster scale: 1 = 600 dpi at 1:10k |
| `zoffset` | - |
| `waterclass` | Blue from LAS class. Commented out in the ini. Fallback is 9 in the contour DEM path but 0 (off) in vegetation rendering |
| `waterelevation` | Points below this elevation are drawn blue (sea level, lakes) |
| `buildingsclass` | e.g. 6; drawn black |
| `detectbuildings` | Experimental geometric detection, drawn purple/black |
| `buildingcolor` | Applies **only to shapefile buildings**, not LiDAR buildings (issue #231) |
| `northlinesangle`, `northlineswidth` | Magnetic north lines on the PNG. NZ declination is large (about +20° to +25° east), so `northlinesangle` matters |
| `batch`, `processes`, `lazfolder`, `batchoutfolder`, `savetempfiles`, `savetempfolders` | Batch control. `processes` = number of tiles in parallel; it applies only in batch mode |
| `parallel_laz_decompression` | 1 = multi-threaded LAZ decode |
| `output_dxf` | 1 = also write plain `.dxf` |
| `vector_output` | 1 = skip PNGs and write only what `vectortiles` needs (out2, formlines, c2g, c3g, dotknolls DXF, `water.txt`, vegetation raster). Use with `output_dxf=0` |
| `experimental_use_in_memory_fs` | Keep temp files in RAM. Past bugs with shapefiles and batch (#221, #223, #225, now closed) |

### 3.5 Vector shapefile overlays (`vectorconf`)
Built-in support exists: shapefile polygons and polylines are rasterised **into the PNG** in ISOM-like colours.

- **Workflow** (README; issue #96):
  1. Process the LAZ.
  2. Zip the shapefiles (`.shp`, `.dbf`, optional `.shx`) in **the same CRS as the LAZ**.
  3. Set `vectorconf=osm.txt` (path relative to the cwd; a wrong path panics).
  4. Run `./pullauta my.shp.zip [more.zip]`.
- **In batch mode,** zips in `lazfolder` are extracted to `temp_shapefiles/` and rendered per tile.
- **Finland special case:** with `vectorconf=` empty, a hard-coded Finnish NLS Maastotietokanta renderer runs, keyed on the `LUOKKA` class codes; `mtkskiplayers` skips classes. Sweden's Fastighetskartan is handled by `fastighetskartan.txt`.
- **OSM preparation** (README): `ogr2ogr --config OSM_USE_CUSTOM_INDEXING NO -skipfailures -f "ESRI Shapefile" out map.osm -overwrite -t_srs EPSG:<laz crs>`, then `zip -r -j map.shp.zip out/*`. For NZ use `-t_srs EPSG:2193`.

**vectorconf format** (`src/shapefile/mapping.rs`). One rule per line:
```
description|ISOM_CODE|cond1&cond2&...
cond := FIELD=VALUE | FIELD!=VALUE
```
Examples from `osm.txt`:
- `road-path|503|highway=tertiary&bridge!=yes`
- `water|301|natural=water`
- `building|526|building!=` (meaning "building is not empty")

Matching semantics:
- Exactly 3 `|`-separated sections and at least one condition are required. No comments or blank lines are allowed: a blank line fails to parse.
- Rules are tried in file order and the **first match wins**.
- `=` compares the trimmed string value. `!=` is its negation.
- **Only character (string) DBF fields are read.** A numeric, float or date field reads as `""` (`render.rs`: `FieldValue::Character`). Conditions on numeric attributes therefore never match with `=`, and always match with `!=`.
- A missing field also reads as `""`.
- The same rule list applies to **every** `.shp` in the zip(s). Rules cannot test the file or layer name.
- Only `Polygon` and `Polyline` shape types are drawn. Points, multipoints and Z/M variants (`PolygonZ`, `PolylineZ`) are skipped (`_ => continue`). Force 2D with `ogr2ogr -dim XY`.
- Shapes outside the tile's `vegetation.pgw` extent are skipped.

Supported ISOM codes are a hard-coded set in `src/shapefile/render.rs`. Any other code matches but draws nothing.
| Code | Rendering |
|---|---|
| `301` | Lake area, blue with 5 px black border |
| `301.1` | Thin black border |
| `306` | Watercourse line, blue (the constant is misleadingly named `ISOM_MARSH`) |
| `310` | Marsh area |
| `401` | Open land / field, yellow with border |
| `414` | Thin black line |
| `503`, `503T` | Road, brown with black edges; T = bridge/top layer |
| `504`, `504T` | Vehicle track, black 12 px |
| `505`, `505T` | Dashed black 12 px |
| `507`, `507T` | Path, dashed black 6 px |
| `515`, `515T` | Railway |
| `516` | Power line, black-top 5 px |
| `524` | Black line 7 px (used for barrier/fence) |
| `526` | Building, `buildingcolor` |
| `527` | Settlement, olive |
| `529`, `529T` | Paved area, brown |
| `529.1` | Paved-area border |

Rendering is raster only: overlay features are **not** exported as vector or DXF.

## 4. Vector output for OpenOrienteering Mapper / OCAD

### DXF details (`src/geometry.rs` ~L240-300)
- Minimal ASCII DXF with CRLF line endings: `HEADER` (only `$EXTMIN`/`$EXTMAX`), then `ENTITIES`. There is **no TABLES section**, so layers are implicit and carry no colours or linetypes.
- Entities are old-style `POLYLINE`/`VERTEX` (not `LWPOLYLINE`) and `POINT`.
- **Contours carry their height** in group 38 (elevation) on the POLYLINE, so 3D-aware importers can read it.
- Coordinates are the raw LAZ coordinates in metres, with no scaling or offset. For NZ these are full NZTM2000 values (E ~1.0-2.1 M, N ~4.7-6.2 M).
- No CRS or projection is embedded anywhere. DXF has no CRS, and no `.prj` is written.
- PNG georeferencing is a `.pgw` world file at 600 dpi/1:10k: pixel size 0.4233 m × `scalefactor`. No `.prj` is written; assign the CRS yourself.

### Importing (community practice; issue #87: "I'm mostly importing DXF files to OOM for PDF rendering"; issues #215, #232 mention OCAD)
- **OOM** [external knowledge, verify]:
  1. Create the map, then set Georeferencing: NZGD2000 / NZTM2000 (EPSG:2193) and the declination.
  2. Use File > Import on the `.dxf` and choose real-world (georeferenced) coordinates, so the DXF metres map to the map's projected CRS.
  3. Imported objects land as unassigned line/point symbols tagged by layer. Assign them to ISOM symbols with "Replace symbol set" / a CRT cross-reference file keyed on layer names (`contour` to 101, `contour_index` to 102, `formline` to 103, `dotknoll` to 109, `udepression` to 112, `cliff3`/`cliff4` to 201, `cliff2` to 202, and so on).
  4. Load the PNG or `vegetation.png` (with `.pgw`) as a georeferenced template.
- **OCAD:** DXF import with a layer-to-symbol cross-reference table; georeferenced import by setting the map CRS first. [external knowledge, verify]

### Known gotchas
1. `.dxf.bin` is the default. Set `output_dxf=1` or run `bin2dxf` (#215).
2. `dxfmerge` drops the `contour_intermed`/`depression_intermed` layers from the combined `merged.dxf`. The per-suffix `merged_contours.dxf` keeps them (issue #232, open).
3. **Cliffs are thousands of tiny 2-point segments** perpendicular to the slope, not continuous lines. Expect many objects, for example 350 385 pieces per 3×3 km sheet on dense data (`doc/optimizations.md`). They need clustering or joining. `vectortiles` clusters them into one straight line per cluster (3 m vertex clustering, cut at 40 m; `doc/vectortiles.md`).
4. Layer names are fixed lowercase strings (table in section 2), not ISOM codes.
5. There is no CRS in the outputs. The DXF and PGW must be interpreted in the LAZ CRS.
6. Batch DXFs are cropped exactly at tile bounds. Merging can leave contour breaks at seams; `dxfmerge` attempts joining for contours.
7. README docs lag the code (`c1g` versus `c3g`).

### Vector tiles alternative
`vector_output=1` plus `savetempfolders=1` in batch, then `./pullauta vectortiles <runs> <out> --crs 2193`, produces `map.pmtiles` and `metadata.json` (and `tiles/z/x/y.pbf` unless `--no-tile-files`).
- Zoom levels: z14, plus a z13 overview.
- MVT layers: `contour` (`kind`, `ele`), `formline`, `cliff` (`kind`, `size`), `knoll` (`kind`), and `vegetation` polygons (`kind`=open/green, `level` 1-7).
- Projection uses proj4rs with about 6 000 EPSG codes and 3/7-parameter datum shifts (no grids). NZGD2000 is GRS80 with zero `towgs84`, so it should be exact. [inference]
- This is probably the easiest path for a web-app preview.

## 5. Hardware and time

All figures are from `doc/optimizations.md`, measured on an 8-core workstation with Finnish MML sheets (3×3 km, 0.7-0.9 pts/m²):
- 8.1 M points: 9.9 s per sheet (8.0 s with `vector_output`). Peak memory about 315-466 MB.
- 4.3 M points: 11.1 s, 0.45 GB.
- Sweden: 467 sheets with 4 parallel runs took 2462 s, about 5.3 s/sheet or **0.85 s/km²**. The tiles for 40 blocks took 186 s.
- `vectortiles`: 9 sheets (81 km²) in 5.3 s and 313 MB. It holds a whole run folder in memory, so build large areas in blocks of about 12 km.

Practical notes:
- Time and RAM scale with point count. NZ LiDAR is denser (see section 6), so expect about 3-15× more points per km². Use `thinfactor` or tile smaller.
- Batch RAM is roughly `processes` × the per-tile peak. Issue #133's "Killed" was a corrupt LAZ, not OOM.
- `pngmerge` of a large area at scale 1 runs out of memory. Use a scale factor of 2, 4 or more.
- Batch edge buffer: a fixed 127 m from neighbouring tiles. Neighbours must be in the same `lazfolder`, and tile bounds come from the LAS header.
- `processes=N` parallelises tiles. Within a tile, only some steps use rayon (about 6 call sites), plus parallel LAZ decode.

## 6. NZ-specific and non-Finnish data issues

Nothing in the repo mentions NZ. Search for "new zealand", "2193" and "NZTM" found nothing. Defaults are tuned for Finnish MML data: sparse (0.7-0.9 pts/m²), boreal forest. `doc/optimizations.md` says: "the default thresholds are tuned for sparse data (not tested on dense data)" and "The undergrowth and cliff thresholds are not tuned for dense (5p) or Swedish data."

Checklist for NZ (LINZ / OpenTopography LAZ, NZTM2000 EPSG:2193, NZVD2016 heights). Items marked [ext] are external knowledge to verify:
1. **CRS:** LINZ LAZ is NZTM2000 metres, which works as-is. Shapefile overlays must be reprojected to EPSG:2193 (`ogr2ogr -t_srs EPSG:2193 -dim XY`). Some older regional surveys use local circuits or NZGD49. [ext]
2. **Classification:** LINZ uses ASPRS LAS 1.4 classes: 1 unclassified, 2 ground, 3/4/5 vegetation, 6 building, 7 low noise, 9 water, 18 high noise; some surveys add bridge/overlap classes. [ext]
   - KP needs only good class 2. Vegetation classes are ignored, so surveys without them still work.
   - **Pre-filter noise (7, 18) and withheld points.** Example: `pdal translate in.laz out.laz -f filters.range --filters.range.limits="Classification![7:7],Classification![18:18]"`. Otherwise high-noise returns inflate green/canopy.
   - Set `waterclass=9` and `buildingsclass=6` explicitly. The ini has both commented out, and the vegetation path defaults to off.
   - Use `waterelevation` for coastal sea areas.
3. **Density:** NZ national LiDAR is typically ≥2-4 pts/m² up to 10-20+ in places [ext]. Dense data gives many more cliff pieces (about 35× at 10-14 pts/m², per `doc/optimizations.md`), and the thresholds behave differently. Options:
   - `thinfactor` (e.g. 0.1-0.3) for contours and cliffs. 0.8 pts/m² was enough for contours (0.6% difference).
   - Or run twice: a thinned run for contours and cliffs, and a full-density run for vegetation (`vegeonly=1`).
   - Tune `cliff1`/`cliff2`/`cliffthin`/`cliffnosmallciffs`.
4. **Vegetation:** NZ cover (pine plantation, native bush with dense subcanopy, gorse/blackberry scrub, tussock, manuka) differs from boreal forest. Expect to iterate `zone*`, `thresold*`, `greenshades`, `yellowheight`/`yellowthresold` and `undergrowth*` on small test tiles, using `makevege` plus a re-render. Farmland is common in NZ orienteering areas, so `yellow*` tuning matters.
5. **Overlap density:** LINZ flight-line overlap increases local density. `pointvolumefactor` compensates. LAS 1.4 overlap flags are not read. [code: only class and return fields are read]
6. **Tiles:** LINZ distributes LAZ in tile grids (e.g. 1:1000-style sheets of 480×720 m) [ext]. Batch mode's 127 m buffer works with any tiling, as long as neighbours are present and LAS headers have correct bounds.
7. **Topo vectors:** LINZ Topo50 shapefiles (roads, tracks, buildings, rivers, lakes, fences) come one layer per file. Because vectorconf rules cannot see the file name and read only string fields:
   - Pre-process with `ogr2ogr` to add a string field such as `lyr='road'`, or merge into one layer with a discriminator.
   - Write rules like `road|503|lyr=road&...`.
   - Check that the attributes used in rules are string-typed. Topo50 attributes such as `hway_num`, `lane_count`, `track_type`, `use`, `bldg_use` would need verifying. [ext]
   - Alternatively, use OSM with the bundled `osm.txt` (reproject to 2193).
8. **Magnetic north:** set `northlinesangle` to local declination (about 20-25° E in NZ) if you want north lines in the PNG; otherwise add them in OOM. [ext for values]

## Sources
- Repo: https://github.com/karttapullautin/karttapullautin (README, `pullauta.default.ini`, `osm.txt`, `fastighetskartan.txt`, `doc/vectortiles.md`, `doc/optimizations.md`, `src/`)
- Releases: https://github.com/karttapullautin/karttapullautin/releases (v2.16.1, 2026-11-25)
- Issues:
  - #215 (dxf.bin): https://github.com/karttapullautin/karttapullautin/issues/215
  - #232 (dxfmerge intermed): https://github.com/karttapullautin/karttapullautin/issues/232
  - #96 (OSM usage): https://github.com/karttapullautin/karttapullautin/issues/96
  - #87 (shapefile rendering, OOM): https://github.com/karttapullautin/karttapullautin/issues/87
  - #256 (greenshades limit): https://github.com/karttapullautin/karttapullautin/issues/256
  - #83 (depressions): https://github.com/karttapullautin/karttapullautin/issues/83
  - #214 (XYZ DEM): https://github.com/karttapullautin/karttapullautin/issues/214
  - #133 (cliffthin, crashes): https://github.com/karttapullautin/karttapullautin/issues/133
  - #231 (buildingcolor): https://github.com/karttapullautin/karttapullautin/issues/231
  - #246 (batch planner): https://github.com/karttapullautin/karttapullautin/issues/246
  - #287 (core crate): https://github.com/karttapullautin/karttapullautin/issues/287
- Original Perl: https://www.routegadget.net/karttapullautin/ ; Mac/Linux pack: https://github.com/linville/kartta-pack

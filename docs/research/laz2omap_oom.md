# laz2omap + OpenOrienteering Mapper (.omap): research notes for an NZ orienteering-map generator

Date: 2026-12-08. Sources: the laz2omap GitHub repo (cloned to
`/tmp/claude-1000/s/109298277666/scratchpad/src/laz2omap`), its v5.62.0 release zip, unpacked (no code run) to
`/tmp/claude-1000/s/109298277666/scratchpad/dl/zip/laz2omap/app`, the GitHub API, and the OOM source and manual
(Part B).

---

## Part A: laz2omap (https://github.com/laz2omap/laz2omap)

### A1. What the repo is, and where the source lives

- **The GitHub repo holds no source code.** It has a README, a Leaflet coverage page (`docs/index.html` +
  `docs/coverage.geojson`), PNGs, issue templates and one Action that labels issues. The repo is 18 commits old,
  created 2026-11-19, last pushed 2026-12-04, with 8 stars, 0 forks and 3 open issues. GitHub's API reports no
  licence.
- **The source ships in the release assets.** The Windows zip `Laz2omap_X.Y.Z.zip` (243 MB) and the Linux tarball
  (309 MB) contain the plain Python source plus an embedded Python runtime (about 5,000 files under `app/python`).
  Releases: https://github.com/laz2omap/laz2omap/releases (v5.62.0, 2026-12-03, Windows; v5.62.0-linux-test1,
  2026-12-04). There are 18 GitHub releases, and download counts are small, roughly 1 to 30 each.
- Source files in `app/` (v5.62.0):

  | File | Lines | Role |
  |---|---|---|
  | `laz2omap.py` | 10,545 (590 KB, very long lines) | The whole lidar → layers → .omap pipeline and the CLI (173 argparse options) |
  | `find_lidar.py` | 6,683 (468 KB) | The local web UI (tabs 1 to 4) and the lidar finders/downloaders per country, NZ included |
  | `omap_merge.py` | 443 | Three-way merge of .omap files, so user edits made in OOM survive a regeneration |
  | `omap_render.py` | 702 | A pure-Python .omap renderer for previews |
  | `geo_export.py` | 501 | GeoPDF / GeoTIFF export from OOM's PDF/PNG export plus the .omap georeferencing |
  | `gpx_trails.py` | 521 | Cleans and merges GPX tracks and snaps OSM trails onto them |
  | `pdf_lite.py`, `project_diagram.py`, `start.py`, `tidy_python.py` | small | Helpers and the launcher |
  | `CHANGELOG.md` (2,363 lines), `ROADMAP.md`, `HANDOFF.md`, `CREDITS.md`, `LICENSE.md` | | Documentation |
- **Maturity.** One author (Jerome Grenier Desbiens, Québec). `CREDITS.md` lists "Claude (Anthropic): coding and
  research assistant", and `HANDOFF.md` is written as a "handoff note for a new chat". Version 1.0.0 shipped on
  2026-10-19, and about 113 versions have followed in 7 weeks (5.62.0 on 2026-12-03), several on some days. It is
  developed fast and field-checked by the author and about a dozen testers. There is no visible test suite in the
  release (`tests/` lives in a private development folder). The architecture is monolithic, and changes are layered
  "5.xx:" comment by comment.
- **Licence.** `laz2omap.py` is **PolyForm Noncommercial 1.0.0**
  (https://polyformproject.org/licenses/noncommercial/1.0.0). The guides and CHANGELOG are **CC BY-NC 4.0**.
  Commercial use (selling maps or services, paid work) needs a separate licence from the author. The author notes
  that it imports **pysheds (GPL-3.0-or-later)**, which raises an unresolved licence-compatibility question.
  - **Consequence for us:** copying its code into our app is allowed only if our app is noncommercial, and only with
    the Required Notice. Ideas and algorithms are not copyrightable, so a clean-room reimplementation of its
    methods is the safe route.

### A2. Inputs

- Classified **.laz/.las** tiles. The ASPRS classes it uses: ground = 2 and 8, building = 6, water = 9,
  noise = 7 and 18. It stops with "No ground points (class 2) found" when the tiles are unclassified.
- An area of interest: drawn in the browser UI, or a CalTopo `.geojson`. Plus a map scale (1:15,000, 10,000,
  7,500, 5,000, 20,000 or 50,000 for ISOM; 1:4,000 or 3,000 for ISSprOM) and a contour interval.
- **OpenStreetMap through the Overpass API**, for roads, paths, buildings, water, walls, fences, power lines,
  bridges and settlement. The queries are also saved as `overpass_<type>.txt`.
- Optional extras:
  - GPX tracks.
  - An orthophoto (Québec, Ontario, France and the USA only).
  - Cadastre and public-land layers (Canada, the USA, parts of Europe, and NSW in Australia; **not NZ**).
  - Magnetic declination from WMM2025 via pygeomag.
- **The NZ lidar finder**, added in 5.53.0 on 2026-11-25 (`find_lidar.py` around line 1324):
  - It reads OpenTopography's catalogue API (`portal.opentopography.org/API/otCatalog`) for datasets named
    `NZ\d\d_*`, about 80 surveys from 2010 to 2025.
  - It downloads each dataset's `<name>_TileIndex.zip` (a shapefile) and then the **whole LAZ tiles** from the
    `https://opentopography.s3.sdsc.edu/pc-bulk/<dataset>/` bucket. Tiles are LINZ 1:1000 sheets, 480 × 720 m,
    20 to 190 MB each, in NZTM2000 (EPSG:2193) with NZVD2016 heights.
  - The credit line names the council or agency licensors (CC BY 4.0). For the newest captures it links to the LINZ
    Data Service (free account) and **Add my own tiles…**.

### A3. Processing pipeline (`laz2omap.py`)

**Memory model.** Tiles are streamed in chunks and binned into one shared raster grid covering the whole area, so
there are no seams between tiles. The base resolution is 0.5 m (`--res`). Large maps are split into blocks that
run in parallel processes (`--block-workers`) and are merged afterwards; hydrology is redone on the whole map.

**Pass 1: ground.**
- Ground points (classes 2 and 8) are averaged per cell, and gaps are filled with nearest-neighbour values via
  `ndi.distance_transform_edt` (`build_dtm`, line 1222).
- **It trusts the provider's ground classification.** It does not run its own ground filter, although a "rebuilt
  ground" from the lowest points is used for boulder finding.

**Pass 2: vegetation and objects relative to the DTM.**
- Return counts are taken in height bands, giving:
  - an undergrowth ratio: points 0.5 to 3 m above ground ÷ all low points (`--under-bottom/top`);
  - a canopy height model at 1 m;
  - canopy cover;
  - first and last returns, plus intensity.
- A DSM is built as well.

**Derived features and the ISOM codes they map to.** Each layer is written as a GeoPackage named
`<code>_<name>.gpkg`.

| Feature | ISOM code | Method |
|---|---|---|
| Contours and index contours | 101 / 102 (every 5th) | Smoothed DTM (`contour_surface`) → skimage `find_contours`; Chaikin smoothing; optional TPI-adaptive smoothing (5.61); 101.1 slope tick on closed depressions |
| Form lines | 103 (optional) | Rings, flat ground and bends at a configurable position between contours |
| Small gullies | 108 (one line per gully) | — |
| Small knolls, elongated knolls, small depressions | 109 / 110 / 111 | DTM prominence and shape tests against ISOM minimums; a 1–10 sensitivity |
| Pits | 112 | Closed hollows that cannot drain (5.60) |
| Cliffs | 201 → OOM 201.3 (≥ 4 m); 202 (2 to 4 m) | Slope > 60°, an actual ground return within 2 m, height measured across the steep section; then joining, splitting by height, orienting downhill and fusing near-parallel pieces (5.61) |
| Boulders | 204 / 205 / 206 | Two detectors fused: bumps on a "hybrid ground" rebuilt from the lowest points, and planarity/eigenvalue shape tests on above-ground objects (CANUPO-like), with tree-rejection tests. Since 5.59 they are written as red **draft** symbols (codes such as 204.9) for field checking |
| Lakes | 301 → 301.1 | Class 9 and water layers |
| Streams | 304 / 305 / 306 | pysheds D8 flow accumulation after a numba-compiled **depression breaching** (5.60, culverts through road embankments up to 1 m deep). The start area is set by a sensitivity, 1 ha by default |
| Marsh | 308 | Flat, wet areas from the topographic wetness index (TWI) and the lidar wetness stats in `WetGrids` |
| Open land and vegetation | 401 / 402 / 403 / 404 / 405 / 406 / 408 | Canopy cover vs `--forest-cover 0.5`; undergrowth ratio limits `--dens-low 0.15` and `--dens-high 0.30`; ISOM minimum areas per scale via the `SCALES` profiles |
| Isolated trees | 417 / 418 | Off by default |
| Buildings | 521 | Class 6, roofs found in the points, or OSM |
| Man-made features from OSM | 501 to 532 | 502 to 507 roads and paths by highway tag, 509 railway, 510/511 power lines, 512 bridges, 513/515 walls, 516/518 fences, 520 settlement and no-entry areas, 524/525 towers, 526/530/531 landmarks, 519/522/523/532 |

**Rasters written as templates:**
- DTM hillshade (visible);
- ground-detail VAT (Kokalj and Somrak's Relief Visualization Toolbox method);
- undergrowth;
- DSM hillshade;
- slope;
- intensity;
- orthophoto;
- cadastre.

**Other output steps:**
- **Point thinning for legibility**: priority ranking, a minimum gap of 0.15 mm on paper, and keep-clear rules
  around brown and black lines (`thin_points`).
- **Generalisation profiles per scale** (`SCALES` dict, line 142). Minimum areas and widths come from ISOM at
  1:15,000 and are scaled by k. 1:20,000 and 1:50,000 are "outside ISOM", drop small features and scale the
  symbols. 1:4,000 and 1:3,000 use ISSprOM 2019-2 minimums.

**Libraries** (`CREDITS.md`, `LICENSE.md`): numpy, scipy (ndimage), scikit-image, shapely, geopandas, pyogrio,
rasterio, laspy + lazrs, pyproj, Pillow, pygeomag, pysheds (+ numba). GDAL is used only through rasterio and pyogrio
wheels.
- **It does not use PDAL, the GDAL CLI, karttapullautin, LAStools or WhiteboxTools.** The roadmap says Whitebox was
  evaluated and not adopted (`research/whitebox_2026-11.md`, "none of its products beat Laz2omap's"), and
  karttapullautin and MapAnt are named only as a community to reach out to.

### A4. How it produces the .omap (`write_omap`, `laz2omap.py` lines 6236 to 6739)

It writes the XML **directly as strings**, using OOM's own symbol set as the template file. Step by step:

1. **Find the symbol set.** `find_symbol_set()` looks for the locally installed OOM's
   `ISOM*2017-2*.omap|.xmap` (preferring the 15000 or 10000 file to match the chosen scale) or `ISSprOM*.omap`
   (4000). Search roots: Program Files, LOCALAPPDATA, `/usr/share/openorienteering-mapper`, `Mapper.app`, and
   Flatpak paths on Linux. `--omap-symbols PATH` overrides it.
   - **OOM must be installed.** The GPL symbol sets are not bundled.
2. **Read and patch the set.** `read_symbol_set()` reads the file and zlib-decompresses it if needed (old qCompress
   files have a 4-byte header). Then:
   - `isom_rev6()` patches line widths to **ISOM 2017-2 Revision 6** (104, 301.4, 307.2, 601.4), because OOM
     0.9.6's set predates it;
   - `scale_symbols()` rescales symbol XML attributes for 1:50,000;
   - draft red and purple copies of the boulder and knoll symbols are added (`omap_merge.draft_symbols`).
3. **Map symbol codes to ids.** Every `<symbol ... code= id=>` is read into a code → id map.
   `OMAP_CODES` / `OMAP_CODES_SPRINT` (line 5520) translate layer codes to OOM codes. For example:
   - 201 → 201.3 (cliff without tags);
   - 301 → 301.1;
   - north lines → 601.2 / 601.4 (ISOM) or 601.1 / 601.6 (ISSprOM);
   - sprint: 505 → 505.2, 509 → 509.1, 513 → 513.1, 532 → 532.6, 304 → 305.
4. **Georeference.**
   - The reference point is the centre of the footprint (E0, N0) in the output CRS.
   - The CRS is written as a **PROJ.4 string** (`<projected_crs id="PROJ.4">`) with `+towgs84=0,0,0,0,0,0,0`
     appended, "the way OOM writes it after importing a GeoPackage", so that OOM's own reference-point check
     agrees.
   - `grid_scale_factor` and meridian convergence come from `pyproj.Proj.get_factors`. Declination comes from
     WMM, and `grivation = declination − convergence`, so the map is oriented to magnetic north as ISOM requires.
   - The transform from ground to map coordinates (map units are 0.001 mm on paper, y points down):
     ```
     kk = 1e6 / (scale * grid_scale_factor)
     dx, dy = E - E0, N - N0
     rx = cos(g)*dx - sin(g)*dy ; ry = sin(g)*dx + cos(g)*dy     (g = grivation)
     x_map = round(rx*kk) ; y_map = round(-ry*kk)
     ```
5. **Write the objects** into one `<part name="Laz2omap">`:
   - Points are `type="0"` with a rotation in radians.
   - Lines and areas are `type="1"` with `<coords count=N><coord x= y= flags=/>…`. The flags used:
     1 = curve start (cubic Bézier), 2 = close point, 16 = hole point / start of the next ring, 18 = close + hole.
   - Lines in `CURVE_CODES` (contours, streams, paths and so on) are converted to Bézier curves, with handles at a
     third of each segment and 0.12 mm simplification.
   - Each GeoPackage attribute becomes `<tags><t k=..>v</t></tags>`.
6. **Add the surround.** New symbols are appended with codes 900 to 907 and 910: text for credits, title and scale
   line; a scale bar; a north arrow; and a "draft confidence" note placed outside the print area. The surround
   itself: a magnetic north-line pattern area grown 5 mm past the map edge, the title, the scale and contour line,
   the credits (OSM ODbL, lidar licensors) and the scale bar.
7. **Add templates.** `<templates>` is rewritten:
   - Raster templates are `TemplateImage` entries (GeoTIFF, `georef="true"`, absolute `path` plus `relpath`, a
     `<crs_spec language="PROJ.4">`). Only the hillshade is visible.
   - The extra contours (910) and the paper sheet (911) become `OgrTemplate` vector templates (`.gpkg`).
   - `first_front_template` splits the templates behind the map from those in front, and `<map_view>` carries
     their visibility.
8. **Add print settings.** A `<print>` element sets the print area and a custom page, plus the true print scale for
   enlargements (5.62).
9. **Merge with the user's edits.** If the user has edited the .omap in OOM, `omap_merge.merge(base, user, new)`
   does an object-level three-way merge. Objects have no ids, so it matches them by symbol code, type, rotation,
   coordinates and text. User edits and deletions are kept, and new vegetation areas are cut around areas the user
   drew. The previous output is kept in `_cache/omap_written.omap`, with a SHA-256 fingerprint.

**How it handles XML.** All XML editing uses regex and string surgery on the uncompressed `.omap` text, which OOM
accepts. There is no XML library.

**Symbol sets.** ISOM 2017-2 at 1:15,000 and 1:10,000 (also used for 1:7,500 and 1:5,000 enlargements, which are
written at 1:10,000 with a true print scale); ISSprOM 2019 at 1:4,000 (also for 1:3,000); a scaled ISOM for
1:20,000 and 1:50,000. ISMTBOM and ISSkiOM are not used.

### A5. Strengths

- An end-to-end pipeline that is actually field-tested: it finds lidar (NZ included), downloads it, and produces a
  draft .omap plus templates, with ISOM-aware generalisation, legibility thinning and a confidence note.
- A good reference for **.omap writing details**: PROJ.4 georeferencing with `towgs84`, grivation from WMM, Bézier
  conversion, the hole and close flags, `TemplateImage` / `OgrTemplate` XML, the print setup, and patching OOM's
  symbol set to ISOM Revision 6.
- Memory-bounded streaming with tiled blocks merged on the grid.
- Thoughtful hydrology (breaching instead of filling), VAT relief templates, and boulder detection drawn from the
  research literature.
- A three-way merge that preserves user edits across regenerations. This is a key UX idea worth copying
  conceptually.
- Its NZ data source already works: the OpenTopography `pc-bulk` bucket and `TileIndex.zip`.

### A6. Gaps, risks and likely bugs (especially for NZ)

1. **The default output CRS for NZ is UTM, not NZTM2000.** `auto_utm()` picks the UTM zone on the source datum,
   which for NZ gives NZGD2000 / UTM 59S or 60S (or WGS84 UTM), unless `--dst-epsg 2193` is passed. The roadmap
   lists "Map projection by country" only as an idea. NZ clubs and the LINZ data are NZTM, so this needs fixing.
2. **No NZ orthophoto, cadastre or public land.** The LINZ aerial basemaps (WMTS) and the LINZ parcels and DOC
   public conservation land are open, but not wired in.
3. **Whole-tile downloads** (20 to 190 MB per 480 × 720 m tile) instead of range reads. OpenTopography's NZ data is
   also available as COPC/EPT in some places, which would allow area-only reads.
4. **It depends on the classification quality and on the presence of class 9 and class 6.** It never re-classifies
   ground. Some older NZ surveys (2010 to 2014, around 1 to 4 pts/m²) will produce weak vegetation and boulder
   output. The draft-confidence note exists to flag this.
5. **The .omap writing is fragile string and regex manipulation**: `text.index("<parts")`, regex on `<symbols`, and
   ids appended after `symbols count`. A change in OOM's file layout, such as the compressed `.omap` OOM writes by
   default in some versions, or a namespace change, could break it. It also assumes the symbol set's
   `<symbols count>` equals the next free id.
6. **The 10,545-line monolith** has a global `PROFILE` and `SCALE_K` mutated at runtime, and decisions documented
   as "5.xx (user)" comments. Hard to reuse as a library.
7. **The licence** (PolyForm NC) plus the GPL pysheds dependency limit reuse. A commercial or club-sold product
   cannot embed it.
8. **Platform and UX**: Windows-first, Linux is in test, no macOS. The UI is a local web page served by Python. It
   needs an installed OOM to locate the symbol sets, and OOM AppImages hide them.
9. **OSM coverage in NZ** is uneven for tracks. Overpass outages leave a map without roads, though there is a
   "download OSM again" button since 5.62.
10. **ISOM gaps.** Rough open land 403/404 is off by default. There is no 407/409 (undergrowth vs visibility), no
    rocky or stony ground 210 to 212, no 113/114 or 207 to 209 clusters, and no vegetation boundaries
    (416 / 401.1). All are on the roadmap.

### A7. Reusable parts (conceptually, or verbatim under PolyForm NC with notice)

- The **`write_omap` recipe**: georeferencing block, transform formula, coordinate flags, Bézier conversion,
  template XML, print XML, and adding custom symbols after the set's last id.
- **`find_symbol_set` / `read_symbol_set`**: locating and decompressing OOM's bundled sets.
- **`isom_rev6`** width patches: 104 0.18→0.25, 301.4 and 307.2 0.18→0.12, 601.4 0.18→0.12 mm at 1:15,000
  (×1.5 for the 1:10,000 set).
- The `OMAP_CODES` / `OMAP_CODES_SPRINT` code maps, and the `SCALES` ISOM minimum-area and width tables.
- **The `omap_merge` approach**: base / user / new, three-way, matched by geometry and symbol.
- **The NZ OpenTopography finder logic**: catalogue → `TileIndex.zip` → `pc-bulk` URLs, with the licensor credits.
- **Default thresholds to start tuning from**:
  - undergrowth band 0.5 to 3 m, ratios 0.15 / 0.30;
  - forest cover 0.5 at an 8 m radius;
  - cliff slope 60° with a ground return within 2 m;
  - stream start at 1 ha;
  - marsh slope ≤ 2°, minimum area 315 m².
- `geo_export.py` for GeoPDF and GeoTIFF from an OOM export (OOM 0.9.6's PDF export is not georeferenced).


---

## Parts B & C: OpenOrienteering Mapper format/features and OCAD compatibility

(Compiled by a sub-research pass from OOM source at /tmp/claude-1000/s/109298277666/scratchpad/src/mapper, master 57b0a53, plus manual/web; included verbatim below.)

Cross-check notes vs Part A: laz2omap writes `<coord x= y= flags=/>` elements inside an .omap and uses `<projected_crs id="PROJ.4">` + towgs84 rather than `id="EPSG"` `+init=epsg:2193`; OOM accepts both forms. For NZ, prefer the EPSG form with 2193. Note laz2omap writes the *combined* factor into `grid_scale_factor` with auxiliary=1, consistent with OOM semantics.

### OpenOrienteering Mapper (OOM) .omap/.xmap + OCAD notes — for a NZ lidar → draft .omap generator

Source checkout: https://github.com/OpenOrienteering/mapper, shallow clone of master @ 57b0a53 (2026-12-03),
at `/tmp/claude-1000/s/109298277666/scratchpad/src/mapper`. All paths below are relative to that repo.
Items marked **[unverified]** were not confirmed from source or an authoritative page.

---

## 1. File format (.omap / .xmap)

### Compressed or not?
- **Neither format is compressed.** Both are the same XML format (`XMLFileFormat`), registered with the extensions `omap` and `xmap`
  (`src/fileformats/xml_file_format.cpp:89-100`).
- Difference: `.xmap` turns on `QXmlStreamWriter::setAutoFormatting(true)`, which pretty-prints the file and writes verbose
  `<coord x= y= flags=/>` elements (`xml_file_format.cpp:219-236`, `src/util/xml_stream_util.cpp:175-203`).
  `.omap` writes compact XML with a dense text encoding for coordinates. Running `file` on a bundled `.omap` reports
  "XML 1.0 document, UTF-8 text".
- The reader accepts both coordinate encodings, and even a mix of them (`xml_stream_util.cpp:220-260`).
- `symbol sets/README.md`: "src … in the verbose .xmap format … distributed … in the more compact .omap format".

### Root element, namespace, version
- Namespace (default): `http://openorienteering.org/apps/mapper/xml/v2` (`xml_file_format.cpp:78-82`).
- `<map version="9">`. `current_version = 9`, `minimum_version = 2` (`xml_file_format.cpp:71-72`).
  - A newer version only triggers a warning. An older one than the minimum is an error (`:558-564`).
  - Compatibility mode writes version 5 (`:238-247`). Bundled 0.9.x symbol sets use version 9. `test/data/tags.omap` uses 8.

### Element order written by the exporter (`xml_file_format.cpp:250-311`)
```
<?xml version="1.0" encoding="UTF-8"?>
<map xmlns="http://openorienteering.org/apps/mapper/xml/v2" version="9">
<notes>…</notes>
<georeferencing …>…</georeferencing>
<colors count="N">…<color …/>…</colors>
<barrier version="6" required="0.6.0">      <!-- wraps everything below; stops Mapper <0.6 from crashing -->
  <symbols count="N" id="ISOM 2017-2">…</symbols>
  <parts count="1" current="0"><part name="…"><objects count="K">…</objects></part></parts>
  <templates count="T" first_front_template="F">…<defaults …/></templates>
  <view>…<grid …/><map_view …>…</map_view></view>
  <print …/>   (optional, only when the map has a printer config)
</barrier>
[<barrier version="6" required="0.6.0"><undo>…</undo><redo>…</redo></barrier>]  (optional)
</map>
```
- The `<barrier>` element is read at `xml_file_format.cpp:620-675`. If its version is ≤ the reader's version, its contents are read
  normally. Otherwise the reader warns with "Minimum required version: …".
- **[inference]** A writer should emit the barrier to match what OOM itself writes. Whether a file without it loads was not tested.

### <georeferencing> (`src/core/georeferencing.cpp:570-765`)
Attributes:
- `scale` (required, integer scale denominator).
- `grid_scale_factor`: despite its name, this stores the **combined** scale factor (`:585-590`, `:718-722`).
- `auxiliary_scale_factor`.
- `declination` and `grivation`, in degrees, rounded to 2 decimals.

Children:
- `<ref_point x= y=/>`: the map reference point, in **mm on paper** (MapCoord x()/y(); e.g. `x="10" y="35"`). Omitted when it is 0,0.
- `<projected_crs id="EPSG|UTM|Gauss-Krueger, datum: Potsdam|PROJ.4|Local">`
  - `<spec language="PROJ.4">+init=epsg:2193</spec>`. **This string is what PROJ actually uses.** The language must be "PROJ.4", otherwise loading throws.
  - `<parameter>2193</parameter>`: the template parameter, used by the UI.
  - `<ref_point x="E" y="N"/>`: projected easting and northing in metres.
- `<geographic_crs id="Geographic coordinates">` containing `<spec language="PROJ.4">+proj=latlong +datum=WGS84</spec>` and
  `<ref_point_deg lat= lon=/>`. On load, the geographic spec must equal exactly `+proj=latlong +datum=WGS84` (`:657-664`).
- CRS templates: `src/core/crs_template_implementation.cpp:48-100`. The EPSG template expands to `"+init=epsg:%1"` and accepts codes 1000–99999.

Real example (`test/data/templates/ogr-template.xmap:4-14`):
```xml
<georeferencing scale="4000" auxiliary_scale_factor="1.000425" declination="5.62" grivation="3.94">
  <projected_crs id="EPSG"><spec language="PROJ.4">+init=epsg:2180</spec><parameter>2180</parameter>
    <ref_point x="649800" y="392500"/></projected_crs>
  <geographic_crs id="Geographic coordinates"><spec language="PROJ.4">+proj=latlong +datum=WGS84</spec>
    <ref_point_deg lat="51.3793253" lon="21.15318339"/></geographic_crs>
</georeferencing>
```
On load, if `auxiliary_scale_factor` is absent, OOM recomputes the grid scale factor and the auxiliary scale factor
(`georeferencing.cpp:694-706`).

### <colors>
Each colour is written as:
```xml
<color priority= name= c= m= y= k= opacity=>
  [<spotcolors knockout=><namedcolor>…</namedcolor> | <component factor= spotcolor=/></spotcolors>]
  <cmyk method="custom|spotcolor|rgb"/>
  <rgb method="custom|spotcolor|cmyk" r= g= b=/>
</color>
```
Source: `xml_file_format.cpp:322-405`. `priority` is the colour index; colours are referenced by index from symbols.

### <symbols>
- `<symbols count= id="ISOM 2017-2">`. The `id` is the symbol set ID, which drives automatic CRT lookup.
- Each symbol is `<symbol type= id= code= name= is_helper_symbol= is_hidden= is_protected=>`, followed by an optional
  `<description>`, then the type-specific element, then an optional `<icon src="data:image/png;base64,…">`
  (`src/core/symbols/symbol.cpp:253-289`).
- `type`: Point=1, Line=2, Area=4, Text=8, Combined=16 (`src/core/symbols/symbol.h:81-85`).
- `id`: the 0-based index, which objects reference.
- `code`: a string such as "101", "201.1" or "104.9". It is "not always unique" (`symbol.cpp:260`).
- Type-specific child elements: `<point_symbol>`, `<line_symbol>`, `<area_symbol>`, `<text_symbol>`, `<combined_symbol>`. See `saveImpl` in
  `src/core/symbols/*_symbol.cpp`.
- **Practical approach:** copy `<colors>` and `<symbols>` verbatim from a bundled set, e.g. `symbol sets/10000/ISOM 2017-2_10000.omap`
  (191 symbols, `id="ISOM 2017-2"`), and reference symbols by their index. Key ISOM 2017-2 codes present: 101 Contour, 102 Index contour,
  103 Form line, 104 Earth bank, 107 Erosion gully, 109 Small knoll, 111 Small depression, 201 Impassable cliff, 202 Cliff,
  206 Gigantic boulder, 210 Stony ground, 304 Crossable watercourse, 305 Small crossable watercourse, 306 Minor/seasonal water channel,
  308 Marsh, 401 Open land, 403 Rough open land, 405 Forest, 406/408/410 vegetation, 501+ man-made.
  Look up indices by `code` at runtime, never hard-code them.

### <parts>/<objects>
- Each part is `<part name=><objects count=>…</objects></part>` (`src/core/map_part.cpp:80-95`).
- Each object is `<object type= symbol= [rotation=] [h_align= v_align=]>` (`src/core/objects/object.cpp:243-300`).
  - Object `type`: **Point=0, Path=1, Text=4** (`object.h:72-90`). These numbers differ from the symbol type numbers.
  - `symbol`: the symbol index. `rotation`: in **radians**, written only for rotatable symbols.
  - Children, in order:
    1. `<tags><t k="key">value</t>…</tags>` (optional key/value attributes, e.g. imported OGR fields).
    2. `<coords count=N>`.
    3. For paths: `<pattern rotation="0"><coord x="0" y="0"/></pattern>`.
    4. For text: `<size width= height=/>` (box text only) and `<text>…</text>`.

### Coordinates
- Native map units are integers in **1/1000 mm on paper** (µm), with y pointing **down** (`src/core/map_coord.h:43-48`).
- Dense encoding used in `.omap`: `"x y[ flags];"` repeated with no separators between tuples, e.g.
  `<coords count="5">3000 -13000 32;13000 -13000 32;13000 -7000 32;3000 -7000 32;3000 -13000 50;</coords>`
  (`test/data/rotated-pattern.omap`). The flags field is omitted when it is 0.
- Verbose encoding (xmap): `<coord x="-208573" y="-400944" flags="16"/>`.
- Flags (`map_coord.h:82-95`):

  | Flag | Value | Meaning |
  |---|---|---|
  | CurveStart | 1 | This point and the next 3 form a cubic Bézier |
  | ClosePoint | 2 | Last point of a closed path. Its coordinates must equal the first point. Set together with HolePoint. |
  | GapPoint | 4 | Internal use |
  | (unused) | 8 | — |
  | HolePoint | 16 | Marks the **end** of a sub-path. For areas, subsequent sub-paths are holes. |
  | DashPoint | 32 | Special points in the path |

- So a closed ring is written `x0 y0;…;x0 y0 18;` (16+2). An area with a hole is
  `outer…;x0 y0 18;hole…;h0 h0 18;`. **[inference]** The final ring also carries 18, consistent with the bundled files, which use 50 = 32+16+2.
- Bounds: ±50,000,000 native units (±50 m on paper) (`map_coord.cpp:140-141`). At 1:10000 that is ±500 km of ground.
  OOM applies an offset on import if data falls out of bounds. **Choose `ref_point` near the map centre.**

### <templates>
- Each template is written as `<template type= open= name= path= relpath= [group=] [georef="true"]>` (`src/templates/template.cpp:281-330`).
  - If it is **not** georeferenced, it contains `<transformations …>` with passpoints and matrices.
  - Type-specific children: TemplateImage writes `<crs_spec>+init=epsg:2193</crs_spec>` (`template_image.cpp:178-186`).
    OgrTemplate writes `<crs_spec>` / `<projected_crs_spec>` (`ogr_template.cpp:630-636`).
- Types (`template.cpp:1043-1056`): `TemplateImage`, `GdalTemplate` (GDAL raster), `TemplateMap` (another .omap/.ocd), `OgrTemplate`
  (vector via GDAL/OGR), and `TemplateTrack` (legacy GPX).
- The list ends with `<defaults use_meters_per_pixel= meters_per_pixel= dpi= scale=/>`.
- Per-view visibility is stored in `<view><map_view><templates count=><ref template="0" visible="true" opacity="1"/>`.

Example (`test/data/templates/geotiff.xmap:72-77`):
```xml
<templates count="1" first_front_template="1">
  <template open="true" name="гео.tiff" path="гео.tiff" relpath="гео.tiff" georef="true"><crs_spec>+init=epsg:2180</crs_spec></template>
  <defaults meters_per_pixel="0" dpi="0" scale="0"/>
</templates>
```
`first_front_template` is the index of the first template drawn above the map; templates before it are drawn below.

### <view> and <print>
- `<view area_hatching_enabled= baseline_view_enabled=>` contains `<grid …/>` and `<map_view zoom= position_x= position_y=>`, which in turn
  contains `<map opacity= visible=/>` and `<templates count=>…</templates>` (`xml_file_format.cpp:475-492`).
- `<print>` is optional.

### Minimal skeleton (NZTM2000, 1:10000) — **[inference]** assembled from the code above, not load-tested
```xml
<?xml version="1.0" encoding="UTF-8"?>
<map xmlns="http://openorienteering.org/apps/mapper/xml/v2" version="9">
<notes>Draft generated from LINZ lidar</notes>
<georeferencing scale="10000" grid_scale_factor="0.999712" auxiliary_scale_factor="1" declination="22.50" grivation="21.80">
<projected_crs id="EPSG"><spec language="PROJ.4">+init=epsg:2193</spec><parameter>2193</parameter><ref_point x="1756000" y="5427000"/></projected_crs>
<geographic_crs id="Geographic coordinates"><spec language="PROJ.4">+proj=latlong +datum=WGS84</spec><ref_point_deg lat="-41.29" lon="174.78"/></geographic_crs>
</georeferencing>
<colors count="…">…copied from ISOM 2017-2_10000.omap…</colors>
<barrier version="6" required="0.6.0">
<symbols count="191" id="ISOM 2017-2">…copied…</symbols>
<parts count="1" current="0"><part name="default part"><objects count="2">
<object type="1" symbol="0"><tags><t k="elev">120</t></tags><coords count="3">0 0;10000 5000;20000 0;</coords><pattern rotation="0"><coord x="0" y="0"/></pattern></object>
<object type="0" symbol="12"><coords count="1">5000 5000;</coords></object>
</objects></part></parts>
<templates count="1" first_front_template="0">
<template type="GdalTemplate" open="true" name="hillshade.tif" path="hillshade.tif" relpath="hillshade.tif" georef="true"><crs_spec>+init=epsg:2193</crs_spec></template>
<defaults use_meters_per_pixel="true" meters_per_pixel="0" dpi="0" scale="0"/>
</templates>
<view><grid color="#646464" display="0" alignment="0" additional_rotation="0" unit="1" h_spacing="500" v_spacing="500" h_offset="0" v_offset="0" snapping_enabled="true"/>
<map_view zoom="1" position_x="0" position_y="0"><map opacity="1" visible="true"/><templates count="1"><ref template="0" visible="true" opacity="1"/></templates></map_view></view>
</barrier>
</map>
```
Notes on the skeleton:
- The numbers for scale factors, declination and coordinates are illustrative only.
- Omitting `<ref_point>` means the map ref point is (0,0) mm.
- A safer approach is to also emit `<georeferencing>` without `auxiliary_scale_factor` and let OOM recompute it, or to compute it yourself
  with pyproj (see section 2).
- **[unverified]** `type="GdalTemplate"` for a GeoTIFF: in `geotiff.xmap` the template has no `type` attribute and OOM picks the type by extension.

---

## 2. Map ↔ projected transform (`georeferencing.cpp:1037-1050`)
The code builds the transform as follows:
```
transform.translate(P_ref.x, P_ref.y);
transform.rotate(-grivation);                     // degrees
s = combined_scale_factor * scale_denominator / 1000.0;   // map mm -> projected metres
transform.scale(s, -s);
transform.translate(-M_ref.x, -M_ref.y);          // M_ref in mm
```
Here `combined_scale_factor = grid_scale_factor × auxiliary_scale_factor` (`:604`).

Forward, from map to projected. Map coordinates in mm are `mx = native_x/1000`, `my = native_y/1000`, and g is the grivation in radians:
```
dx =  (mx - M_ref.x) * s
dy = -(my - M_ref.y) * s          # map y is down, northing is up
E  = P_ref.E + dx*cos(g) + dy*sin(g)
N  = P_ref.N - dx*sin(g) + dy*cos(g)
```
Inverse, from projected to map (what a generator needs):
```
e = E - P_ref.E ; n = N - P_ref.N
dx = e*cos(g) - n*sin(g)
dy = e*sin(g) + n*cos(g)
native_x = round(1000 * (M_ref.x + dx/s))
native_y = round(1000 * (M_ref.y - dy/s))
```
- Sanity check: map "up" (dx=0, dy>0) points g degrees clockwise (east) of grid north. That is correct, because grivation = angle from grid north to magnetic north.
- Grivation = declination − convergence (`:613`, `:851`).
- Grid scale factor: OOM computes it from the projection at the reference point using a determinant of projected offsets (`:944-1005`).
  For NZTM, k = 0.9996 at the central meridian 173°E and rises east/west of it.
- Auxiliary scale factor: an elevation correction, ≈ R/(R+h). OOM computes it in `initAuxiliaryScaleFactor()`.

---

## 3. EPSG:2193 / NZ
- OOM uses PROJ through `proj_create_crs_to_crs[_from_pj]`, with options `AUTHORITY=any` and `proj_normalize_for_visualization`
  (`georeferencing.cpp:375-398`). Any EPSG code in the bundled `proj.db` works through the "by EPSG code" template, so EPSG:2193 is supported.
  The spec string is `+init=epsg:2193`.
- The OCD georef import table maps OCAD's "New Zealand" grid to EPSG:2193 (NZTM2000) and "New Zealand 49" to EPSG:4272
  (`src/fileformats/ocd_georef_fields.cpp:332-333`). OCD import and export therefore preserve NZTM georeferencing.
- Datum: geographic transformations go through `+proj=latlong +datum=WGS84`. NZGD2000 ↔ WGS84 is effectively a null or ballpark transform
  at map scale; the sub-metre difference is irrelevant here. **[inference]**
- NZ magnetic declination is roughly +19° to +25° E depending on location **[unverified approximate; compute via WMM/IGRF, e.g. pyIGRF or the NOAA/BGS API]**.
  OOM 0.9.6 switched its online declination lookup from NOAA to BGS (release notes).
- LINZ lidar vertical datum is NZVD2016. That matters only for contour labelling, not for OOM.

---

## 4. Bundled symbol sets (`symbol sets/CMakeLists.txt:26-55`)

| Set | Scales (directory = scale) | Symbol set ID |
|---|---|---|
| ISOM 2017-2 | 10000, 15000 | "ISOM 2017-2", 191 symbols |
| ISSprOM 2019 | 4000 | "ISSprOM 2019", 185 symbols |
| ISMTBOM | 5000, 7500, 10000, 15000, 20000 | "ISMTBOM", 170 symbols |
| ISSkiOM 2019 | 5000, 7500, 10000, 12500, 15000 | "ISSkiOM 2019", 131 symbols |
| Course_Design | 4000, 5000, 10000, 15000 | "Course_Design", 209 symbols |

Legacy sources exist only in `symbol sets/src/*.xmap`: ISOM2000, ISOM2017, ISSOM_5000, ISSkiOM_15000.

- Bundled CRT files: `ISOM 2017-2-ISSkiOM 2019.crt`, `ISOM 2017-2-ISSprOM 2019.crt`, `ISOM2000-ISOM 2017-2.crt`, `ISOM2017-ISOM 2017-2.crt`
  (present in the repo but not in the install list), `ISSOM-ISSprOM 2019.crt`, `OSM-ISOM 2017-2.crt`, `OSM-ISSkiOM 2019.crt`, `OSM-ISSprOM 2019.crt`.
- Scaled versions are enlargements of the base scale: ISOM base 1:15000 (×1.5 at 1:10000), ISSprOM base 1:4000 (`symbol sets/README.md`).
- Install location: `${MAPPER_DATA_DESTINATION}/symbol sets/<scale>/` (`CMakeLists.txt:120-150`).
  - Linux: `/usr/share/openorienteering-mapper/symbol sets/10000/…`.
  - Windows: `<install dir>\symbol sets\…`, e.g. `C:\Program Files\OpenOrienteering Mapper\symbol sets\` **[path prefix unverified]**.
  - macOS: `Mapper.app/Contents/Resources/symbol sets`.
  - **Not installed on Android.**
- Licence: no separate licence file was found for symbol sets. They ship in the GPLv3 repository; the .crt files carry GPLv3 headers.
  The ISOM specifications themselves are IOF documents. **[unverified whether the .omap symbol data is intended as GPL]**
- 0.9.6 release notes say it "doesn't include the current IOF symbol sets" (e.g. ISOM 2017-2 is shipped; newer ISSprOM 2019-2 / ISMTBOM 2022 updates may be missing).

---

## 5. Vector import via GDAL/OGR + symbol replacement (CRT)

### OGR import and templates
- `OgrFileImportFormat` / `OgrFileExportFormat` (`src/gdal/ogr_file_format.cpp:613-640`) are read and write lossy.
  Supported extensions come dynamically from GDAL driver metadata (`src/gdal/gdal_manager.cpp:279-325`): SHP, DXF, GeoJSON, GPX, KML, GPKG, OSM, etc.
  GPX handling can be configured (legacy TemplateTrack or GDAL).
- **Templates:** `OgrTemplate` holds vector data as a non-editable template map. Its type is chosen by extension (`template.cpp:1010-1027`).
- **Import** (File > Import): `MapEditorController::importOgrFile` loads through `OgrTemplate`, then calls `importMapWithReplacement`
  (`src/gui/map/map_editor.cpp:4250-4300`).
- Per-feature mapping (`ogr_file_format.cpp`):
  - Every OGR attribute field becomes an object **tag** `<t k="field">value</t>` (`importFields`, `:1105-1119`).
  - For DXF this includes the field `Layer`.
  - With the "Separate layers" option, each OGR layer becomes its own map part named after the layer (`:862-877`).
  - GPX `track_points` is skipped.
- Symbols are created from OGR style strings when present (DXF and KML carry them): PEN (colour and width in mm), BRUSH, SYMBOL and LABEL
  produce generated symbols, cached by style string (`:1363-1600`). Otherwise the default symbols Point (code 1), Line (2, 0.1 mm), Area (3) and Text (4)
  are used (`:727-753`). Shapefiles have no style strings, so everything gets the default symbols.
- `map->setSymbolSetId(<GDAL driver name>)` (`:819-826`). The source ID for CRT lookup is therefore e.g. "DXF", "ESRI Shapefile", "GeoJSON",
  "GPX", "LIBKML", "OSM" or "GPKG".

### CRT files
Parsed by `SymbolRuleSet::loadCrt` / `writeCrt` (`src/core/objects/symbol_rule_set.cpp:275-360`); manual:
https://www.openorienteering.org/mapper-manual/pages/crt_files.html

Line format and lookup:
- Each line is `TARGET_SYMBOL_CODE  <whitespace>  CONDITION`. The first token is matched against the target symbol set's `code` strings.
- Lines starting with `#` and blank lines are ignored.
- CONDITION is either:
  - A source **symbol code** (e.g. `101.1 104`). The plain string is converted to a symbol match by `recognizeSymbolPatterns`, if a source symbol has that code.
  - An **object query** parsed by `ObjectQueryParser`.
  - If parsing fails, it becomes a free-text "Search" (a case-insensitive substring match on symbol name, tag key or tag value).
- Auto-detection (`src/gui/symbols/symbol_replacement.cpp:62-150`) tries, in order:
  1. A CRT **side-by-side** with the imported file: same basename with `.crt` or `.CRT`, e.g. `contours.shp` → `contours.crt`.
  2. `data:/symbol sets/<SOURCE_ID>-<TARGET_ID>.crt`, e.g. `OSM-ISOM 2017-2.crt`.
  3. Otherwise, matching by symbol name.
  You can also use Symbols > "Load CRT file…" or "Replace symbol set…".

Query language (`src/core/objects/object_query.cpp`, `object_query.h:55-70`):

| Syntax | Meaning |
|---|---|
| `key = "value"` | Case-sensitive equality |
| `key != "value"` | Case-sensitive inequality |
| `key ~= "value"` | Contains (case-sensitive) |
| `AND`, `OR`, `NOT`, `( )` | Combine conditions |
| `SYMBOL "code"` | Match by source symbol code |
| bare `"text"` | Search |

Quotes are optional for simple tokens (e.g. `natural = wood`). Keys are tag keys, i.e. OGR field names (`Layer` for DXF).

Example lines:
```
101    Layer = "CONTOUR"
102    type = index AND kind = contour
201    natural = cliff
408    natural = wood AND (wood:age = young OR wood:age = very_young)
```
- The manual says "more specific rules need to follow more general rules". The bundled `OSM-ISOM 2017-2.crt` has 155 lines.
- Exporting a rule with a `Layer = X` condition writes just `X` as the second field (`:333-339`).
- Limits:
  - Duplicate symbol-pattern rules are an error ("multiple replacements for symbol").
  - The target code must exist in the target set, otherwise the rule stays unassigned.
  - Replacement is driven through a GUI dialog; there is no headless application.
- Version introduced: the CRT and symbol replacement features date from v0.8.x/0.9.0 (the manual page was last modified 2018-01-21; object-query
  CRTs with OSM import arrived in 0.9.0, 2019) **[approximate, unverified exact version]**.

---

## 6. Templates supported
- `TemplateImage`: Qt image formats, with georeferencing via a world file (`src/templates/world_file.cpp`, e.g. .pgw/.tfw) and a `<crs_spec>`
  (`test/data/templates/world-file.xmap`).
- `GdalTemplate`: any GDAL raster (GeoTIFF etc.), using the embedded georeferencing (`src/gdal/gdal_template.cpp`).
- `OgrTemplate`: any OGR vector (SHP/DXF/GeoJSON/GPKG/KML/GPX/OSM). It can be georeferenced, or placed via transformations for non-georeferenced DXF.
- `TemplateMap`: another .omap/.xmap/.ocd used as a template.
- `TemplateTrack`: legacy GPX.
- A useful pattern for the app is to write a georeferenced hillshade, slope or vegetation GeoTIFF next to the .omap and reference it with `georef="true"`.

---

## 7. CLI / headless?
- `src/main.cpp:126-220`: a Qt GUI application. **"Treat all program parameters as files to be opened"** (`:211-214`).
  There is no QCommandLineParser anywhere in `src/` and no `--export` or batch conversion option. On Windows it is single-instance (QtSingleApplication).
- The Android app (APK from GitHub releases and the IzzyOnDroid F-Droid repo) is a field-mapping app. It ships no symbol sets and cannot create new maps (`symbol sets/CMakeLists.txt:20-24`).
- **Conclusion:** the generator must write `.omap` (or `.xmap`) XML directly. OOM is only the downstream editor.
  Alternatively, write SHP/GPKG/DXF plus a side-by-side `.crt` for an import workflow in the GUI.
- `test/symbol_set_t` is a unit-test binary that regenerates the symbol sets; it is not a user tool.

---

## 8. Libraries that read or write .omap/.xmap

| Project | Lang | R/W | Licence | Notes |
|---|---|---|---|---|
| **omap-rs** (crate `omap`) https://github.com/yvind/omap-rs, https://docs.rs/crate/omap/latest | Rust | Read and write .omap | MIT | Actively developed: v0.13.0 dated 2026-12-01 on docs.rs. Templates `Omap::default_15_000/10_000/4_000`, Bézier fitting, optional `geo_ref` feature (proj, WMM magnetic model, scale factors). The most mature dedicated writer. |
| **omapmaker** https://github.com/yvind/omapmaker | Rust GUI | LAS/LAZ → .omap | "Other" (custom LICENSE.md) | **A direct lidar → .omap generator.** Outputs contours (smoothed), basemap contours, vegetation, D8 streams; WIP for cliffs, 409/211/416, marsh. Georeferenced, WMM declination, aux scale factor from elevation. GUI only, no releases. Closest prior art to this project. |
| **panmap** https://github.com/kiwirm/panmap | TypeScript (Node ≥18) | R/W OCD 10/11/12/2018, OMAP/XMAP v9; export SVG/GeoJSON | AGPL-3.0 | Early stage: 1 star, no releases. Author appears to be NZ-based **[unverified]**. |
| Python | — | — | — | **No maintained Python .omap library found.** Writing the XML with lxml/ElementTree is straightforward. |
| karttapullautin / rusty-pullauta https://github.com/rphlo/rusty-pullauta | Perl / Rust | Outputs PNG + DXF (contours, cliffs, etc.) and shapefiles; **no .omap** | GPL-3.0 **[unverified licence]** | DXF can be imported into OOM with a side-by-side CRT. |
| cassini https://lib.rs/crates/cassini (github nicorio42/cassini) | Rust | LiDAR + shapefile → map (PDAL/GDAL); output formats unclear, likely raster **[unverified]** | custom licence | v0.12.6, Feb 2025 |
| ocad2geojson https://github.com/perliedman/ocad2geojson | JS | Reads OCAD .ocd → GeoJSON/SVG | MIT **[from memory, unverified]** | |

---

## 9. OCAD (brief)
- OCAD imports DXF, Shape, GeoPackage, GPX, OSM and others.
  - With no CRT, objects arrive as **unsymbolized objects**: https://www.ocad.com/wiki/ocad/en/index.php?title=Import_Files
  - Via "Assign unsymbolized objects": https://web.ocad.com/blog/2024/09/assign-unsymbolized-objects-to-ocad-symbols/
- OCAD CRT (Cross Reference Table): https://www.ocad.com/wiki/ocad/en/index.php?title=Cross_Reference_Table (the wiki returns 403 to automated fetches;
  details come from search snippets and the OCAD blog).
  - A text table pairing an **OCAD symbol number with a DXF/Shape layer name**, e.g. layer `CONTOUR` → symbol `101.000`.
  - Symbol `-1` means "don't import / delete this layer".
  - Older versions (OCAD 12) use the `.crt` extension; newer versions (2018+) use `.ocdCrt`. Predefined tables live in `C:\Program Files\OCAD\OCAD 2018 <Edition>\Crt`.
  - OCAD CRTs are layer-name based. Shape attribute-based assignment exists in OCAD's import dialog (choose the attribute field used as "layer") **[unverified detail]**.
  - On DXF export without a CRT, symbol 101.0 becomes layer "1010".
- OOM ↔ OCD:
  - OOM **reads** OCD v6–v12. v2018 is read experimentally and saved back as v12 (`src/fileformats/ocd_file_import.cpp:2390-2420`).
  - OOM **writes** OCD v8, 9, 10, 11 and 12 (`ocd_file_format.cpp:101-112`, `ocd_file_export.cpp:636-660`). The default version is 9 (`ocd_file_export.cpp:577`)
    unless the map was loaded from an OCD (in which case it keeps the original version).
  - OCAD 2018/2020/2023 open OCD 12 files. Export is "WritingLossy": some OOM symbol features don't map to OCD and vice versa.
  - OCD georeferencing (including NZTM 2193) is translated.
- OCAD lidar tools:
  - **DEM Import Wizard**: DTM/DSM from LAS/LAZ or raster → contours, hillshade, slope, vegetation height classification (DSM−DTM), "Extract features"; 1 m cell recommended.
    https://www.ocad.com/wiki/ocad/en/index.php?title=DEM_Import_Wizard
  - **LiDAR Point Cloud Manager**: near-ground vegetation, 0–3 m. https://www.ocad.com/wiki/ocad/en/index.php?title=LiDAR_Point_Cloud_Manager
  - **XML Script Lidar and DTM Import**: batch processing. https://www.ocad.com/wiki/ocad/en/index.php?title=XML_Script_Lidar_and_DTM_Import
  - Guide: https://www.ocad.ch/wiki/ocad/en/index.php?title=Using_Airborne_Laserscanning_Data_for_Orienteering_Base_Map_Generation
  - Availability: OCAD Orienteering edition. **[OCAD 2023 specifics unverified]**

---

## 10. OOM licence / versions
- GPLv3 (`COPYING`; README: "licensed under the GNU GENERAL PUBLIC LICENSE Version 3").
- Releases (GitHub API, https://github.com/OpenOrienteering/mapper/releases):

  | Version | Date | Notes |
  |---|---|---|
  | v0.9.4 | 2020-10-05 | |
  | v0.9.5 | 2021-03-12 | |
  | **v0.9.6** | **2025-11-14** | The latest release. Bug fixes in OCD/templates; box zoom, map info tool, symbol set report tool; PDF vector export restored; declination lookup NOAA→BGS; Android 4.1+, arm64-v8a / armeabi-v7a, IzzyOnDroid. Same old software stack as 0.9.5; future releases will modernise and drop old platforms. |

  - Master is at 0.9.7 in development (`CMakeLists.txt:41`, last commit 2026-12-03).
  - Cadence: irregular and slow, with a 4.5-year gap between 0.9.5 and 0.9.6.
- Fork: LibreMapper https://github.com/LibreMapper/mapper (GPLv3).
- Pages: https://www.openorienteering.org/apps/mapper/ and the manual at https://www.openorienteering.org/mapper-manual/
  (georeferencing page: https://www.openorienteering.org/mapper-manual/pages/georeferencing.html).

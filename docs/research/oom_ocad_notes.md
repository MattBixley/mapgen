# OpenOrienteering Mapper (OOM) .omap/.xmap + OCAD notes — for a NZ lidar → draft .omap generator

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

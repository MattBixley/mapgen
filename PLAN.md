# map_app: plan

Goal: a Python command-line tool that builds a draft orienteering map, ready to open in OpenOrienteering Mapper (OOM), from NZ lidar, LINZ data and OpenStreetMap. The first target is a sprint map; forest maps come later.

Status: draft for review, 2026-12-08. Research reports are in `docs/research/`.

Reference for how NZ orienteering maps look: https://omap.nz/ (notes in `docs/research/omap_nz.md`).

## 1. Decisions so far

| Topic | Decision |
|---|---|
| First map type | Sprint: ISSprOM 2019-2 symbols, 1:4 000, 2.5 m contours |
| Test area | **University of Otago campus, Dunedin** (Dunedin 2021 point cloud). Cromwell (Mall, Anderson Park, Cromwell College) is the second test, for the DEM-only path |
| Output | `.omap` for OOM only. You convert to OCAD yourself in OOM, so no separate OCAD export |
| Quality bar | A draft good enough to take out for field checking |
| App form | Python CLI now, Docker later |
| Repo | Git, **public** GitHub repo, **GPL-3.0** |
| Name | `mapgen` |
| Print size | A3 |
| Lidar tools | LAStools (open-source part) + karttapullautin |
| Coordinates | NZTM2000 (EPSG:2193); heights in NZVD2016 |

## 2. What the research found

Full details, URLs and parameter names are in `docs/research/`.

1. **Point clouds.** The University of Otago campus is covered by OpenTopography `NZ21_Dunedin` (LAS 1.4, classified, about 13 pts/m²). Its 8 tiles hold about 38 M points and download free with no key. **No point cloud covers Cromwell yet.** For Cromwell, LINZ's free public bucket (`s3://nz-elevation`) holds the **Central Otago 2022–23** survey as a 1 m DEM (bare ground) and a 1 m DSM (ground plus trees and buildings), with no key needed. That is the fallback path (milestone M6).
2. **karttapullautin** (Rust, GPL-3.0, v2.16.1) turns ground points into contours, knolls, cliffs, form lines and a vegetation raster. It writes DXF files with no coordinate system and fixed layer names, and cliffs come out as thousands of 2-point segments. We run it as a separate program, never as linked code, so its GPL licence doesn't apply to our code. Its defaults are tuned for Finnish forest.
3. **laz2omap** is very close to what you want, but its licence is PolyForm *Noncommercial*. We reuse its ideas, not its code: write `.omap` XML directly, start from OOM's own symbol sets, set georeferencing and declination, and add a map frame.
4. **OOM has no command-line mode.** It can't apply a symbol mapping without its GUI, so we must write the finished `.omap` ourselves, already on the right symbols. The format is plain XML, with coordinates in 1/1000 mm on paper.
5. **OpenStreetMap** is the richest source for sprint detail: paths, steps, fences, walls, hedges, private land. Its ODbL licence needs only attribution on a printed map.
6. **LINZ Topo50** is drawn for 1:50 000 maps, too coarse to draw a sprint map from, but fine for cross-checking. The **LINZ building outlines** layer (layer 101290) is detailed and is the best building source.

## 3. Data sources and keys

| Data | Source | Key needed? |
|---|---|---|
| Lidar point cloud (main path) | OpenTopography bulk bucket + tile index, found via `otCatalog` | No |
| Bare-ground and surface heights (1 m DEM/DSM, fallback where there is no LAZ) | LINZ `nz-elevation` bucket (STAC catalogue) | No |
| Paths, fences, walls, steps, land use | OpenStreetMap via Overpass API | No |
| Building outlines, Topo50 layers | LINZ Data Service (WFS) | **Yes, free** |
| Aerial photo template | LINZ Basemaps tiles | **Yes, free** |
| Global DEMs (not needed now) | OpenTopography API | Yes, free |

### How to get the keys

Keys go in a `.env` file in the project folder. That file is ignored by git, and `.env.example` shows the variable names.

**LINZ Data Service key (`LINZ_LDS_KEY`)**
1. Go to https://data.linz.govt.nz and create a free account.
2. Open your account menu (top right), then **API keys** (sometimes under "Developer").
3. Create a key. Give it permission to query layer data, and to run exports if that is offered.
4. Paste it into `.env`.

**LINZ Basemaps key (`LINZ_BASEMAPS_KEY`)**
1. Go to https://basemaps.linz.govt.nz.
2. The site issues a standard key, which shows in its developer or "share" links as `api=c01...`. A standard key expires after 90 days.
3. For a key that doesn't expire, email LINZ Basemaps and ask for a developer key. Optional.

**OpenTopography key (`OPENTOPO_KEY`, not needed: point-cloud bulk download and catalogue search are keyless)**
1. Register at https://portal.opentopography.org.
2. Go to **MyOpenTopo → Request API Key**.
3. The free tier allows about 50 calls a day.

I'll check these steps against the live sites when we reach milestone M1.

## 4. How the app works

```
mapgen build --area otago-campus --map sprint
```

```
area (place names or bbox) ──► NZTM bbox + 100 m buffer
        │
        ├─ fetch/lidar       otCatalog → tile index → download LAZ tiles (fallback: DEM+DSM from nz-elevation)
        ├─ fetch/osm         Overpass query → GeoPackage
        ├─ fetch/lds         LINZ building outlines (+ Topo50 cross-check)
        └─ fetch/basemaps    aerial tiles → GeoTIFF template
        │   (everything cached in data/cache/<area>/)
        ▼
terrain/
   LAStools: lasinfo (class counts, density), lasindex, las2las
     (clip to bbox + 127 m buffer, drop noise classes 7/18, merge)
   → pullauta (sprint ini, batch mode) → contours 2.5 m, form lines,
     knolls, cliffs/retaining walls, vegetation raster
   canopy height model from points (classes 3–5, 6) for vegetation and building checks
   hillshade and slope GeoTIFFs as templates
        ▼
features/
   rules file (YAML): source + tags → ISSprOM symbol
   cleanup: merge cliff segments, simplify, drop features below minimum size,
   snap/dedupe OSM vs LINZ (LINZ wins for buildings, OSM for paths and barriers)
        ▼
output/
   map.omap        ISSprOM 2019-2 symbols, georeferenced EPSG:2193, declination,
                   frame, title, north lines, CC BY / ODbL credits, templates attached
   templates/      aerial.tif, hillshade.tif, pullauta.png, vegetation.png
   layers.gpkg     every feature with its symbol code (debugging, re-use)
```

### Proposed package layout

```
map_app/
  pyproject.toml          uv-managed; ruff, mypy, pytest
  .env.example
  areas/otago-campus.yaml
  areas/cromwell-test.yaml
  rules/issprom2019.yaml  source/tag → symbol mapping, minimum sizes
  config/pullauta-sprint.ini
  src/mapgen/
    cli.py  area.py  cache.py
    fetch/{lidar,elevation,osm,lds,basemaps}.py
    terrain/{lastools,points,pullauta,dxf,rasters}.py
    features/{rules,clean,merge}.py
    omap/{symbols,georef,writer,surround}.py
  tests/
  docs/research/
```

### Main libraries
rasterio, pystac, geopandas/shapely, pyproj, requests, lxml, ezdxf (reading pullauta DXF), typer (CLI), laspy[lazrs] (quick checks in tests). External binaries: karttapullautin (prebuilt Linux release) and LAStools (Linux build). Their versions are pinned and checked at startup by `mapgen doctor`.

**LAStools licensing:** only its open-source tools are used: `lasinfo`, `lasindex`, `las2las`, `lasmerge` and `laszip` (LGPL). Tools like `lasground`, `lasclassify` and `lasheight` need a paid licence and, run unlicensed, add noise to the output. We don't need them, because LINZ point clouds come already classified.

## 5. Sprint features: source and method

| Feature | Main source | Method |
|---|---|---|
| Contours, index contours | Lidar ground (class 2) | pullauta at 2.5 m interval, smoothed |
| Form lines, knolls, depressions | Lidar ground | pullauta |
| Cliffs, retaining walls, steep banks | Lidar ground (+ OSM `barrier=retaining_wall`) | pullauta cliffs, merged into lines |
| Buildings | LINZ building outlines | Polygons, cross-checked against lidar class 6 |
| Canopy / overhangs | OSM `building=roof`, lidar | Polygons |
| Paved areas | OSM `area:highway`, `amenity=parking`, `highway=pedestrian` | Polygons; fill road space from road widths |
| Paths, footpaths, steps | OSM `highway=*`, `highway=steps` | Lines |
| Impassable walls, fences, hedges | OSM `barrier=*` | Lines; passable vs impassable left for field check |
| Open land, rough open, trees | OSM `leisure=park/pitch`, `landuse`; pullauta vegetation | Polygons; canopy height decides tree cover |
| Water, uncrossable water (Water of Leith) | OSM `natural=water`, `waterway`, LINZ | Polygons/lines |
| Out of bounds / no entry | OSM `access=private`, school grounds (flagged only) | Marked as candidates for the course setter |
| Power lines, railways | OSM, LINZ | Lines |

Exact ISSprOM symbol codes are read from OOM's bundled ISSprOM 2019 symbol file when the map is built, never hard-coded from memory.

## 5a. Sprint mapping guidelines

Source: IOF Map Commission, *Best practices for sprint mapping* (May 2025, CC BY-ND 4.0), hosted by Swiss Orienteering. Extract: `docs/research/sprint_best_practices.md`. These rules sit alongside ISSprOM 2019-2.

**Applied automatically (features/clean.py + a legibility checker):**
- Gaps of the same colour at least 0.15 mm (0.6 m on the ground); passages between uncrossable symbols at least 0.4 mm (1.6 m). OOM has no legibility checker, so mapgen runs its own and reports every breach.
- Widen passages, streets and stairways by shrinking neighbouring buildings or out-of-bounds areas.
- Merge touching buildings; fill inaccessible courtyards; drop small outcrops and backyard detail.
- Inside 520 (area that shall not be entered) keep only large buildings, railways, large water and prominent trees.
- Every 520 fully outlined; areas fully enclosed by uncrossable features become 520.
- Stairs: at least 3 steps, at least 0.4 mm apart; drop minor entrance stairs.
- Contours: smooth broadly, cross streets at right angles, no knolls or hollows on streets, cut at stairs, remove on flat paved surfaces.
- Omit small street furniture (bins, poles, benches); keep unique objects (fountains, statues) and every barrier.
- Dense single trees become area symbols (402/404); keep only the largest single trees.
- Never auto-generate 512.3 (underpass); map at most 2 levels.

**Flagged for field check (never guessed):** access to private areas, crossability of walls and fences, gates, canopies, multi-level structures, stairs, tree and vegetation classes, busy-street sidewalks.

The document gives no contour interval, paper size or frame rules; those come from ISSprOM 2019-2.

## 6. Milestones

| # | Deliverable | Done when |
|---|---|---|
| M0 | Repo scaffold: uv, ruff, mypy, pytest, pre-commit, `.env.example`, README, GPL-3.0, public GitHub repo, CI | CI runs lint + tests on push |
| M1 | Area + fetchers with cache; `mapgen doctor` checks binaries | `mapgen fetch --area otago-campus` downloads the 8 LAZ tiles, OSM, buildings, aerial; prints a data report (class counts, density, OSM feature counts) |
| M2 | Terrain | LAStools clip/clean → pullauta → contours, cliffs, knolls and vegetation read back in NZTM, lined up with the aerial photo; hillshade template |
| M3 | Feature rules | Every fetched feature gets an ISSprOM symbol or a logged "unmapped" reason |
| M4 | `.omap` writer | `map.omap` opens in OOM 0.9.6 on Windows with correct symbols, georeferencing, A3 frame, and templates aligned |
| M5 | Campus end-to-end + tuning | You review/field-check; we tune rules and pullauta settings from your notes |
| M6 | Cromwell via the DEM/DSM path | Same command works where there is no LAZ |
| Later | Forest maps (ISOM 2017-2, 1:10k/15k), Docker image, PDF export, web preview (pullauta vector tiles) | |

M1 to M4 is the shortest path to a map you can open.

## 7. Risks

- **Map size.** The whole campus box (1.3 × 1.15 km) is about 33 × 29 cm at 1:4 000. That fits A3 landscape (42 × 29.7 cm) with almost no margin left. The area config can trim the box, or switch to 1:5 000.
- **Lidar age.** The survey is from 2021, so campus buildings and works since then won't be in the lidar. LINZ building outlines and OSM are newer; field checking catches the rest.
- **Tile download.** 8 tiles, probably a few hundred MB. Cached after the first run.
- **pullauta defaults** are tuned for Finnish forest; urban sprint terrain needs its own `pullauta-sprint.ini` (2.5 m interval, cliff thresholds for retaining walls, building class 6 excluded from vegetation).
- **OSM completeness** varies. M1 reports counts of fences, walls and paths so gaps are visible before fieldwork.
- **Passability** (crossable fence or not, hedge gaps) is not in any dataset. The tool marks these "check in field" rather than guessing.
- **Writing `.omap` by hand.** OOM will reject or misdraw malformed XML. Every writer change is tested by opening the file in OOM; unit tests check against a known-good small file.
- **Licences.**
  - Repo is GPL-3.0, compatible with karttapullautin (GPL-3.0) and OOM symbol sets (GPL).
  - LAStools: only LGPL tools are used.
  - We copy no laz2omap code (PolyForm Noncommercial).
  - The map credits LINZ (CC BY 4.0), Dunedin City Council / Otago Regional Council (lidar licensors), OpenTopography (DOI) and OSM (ODbL).

## 8. Resolved (2026-12-08)

Name `mapgen`; GPL-3.0; OOM on Windows; A3; no OCAD (OOM output only); public GitHub repo; test on Otago campus with LAZ first, Cromwell second.

Found on this machine (defaults in `mapgen` config, overridable):

| Tool | Path (WSL) |
|---|---|
| OOM 0.9.6 | `/mnt/c/Program Files (x86)/OpenOrienteering Mapper 0.9.6/` |
| ISSprOM 2019 symbol set | `.../symbol sets/4000/ISSprOM 2019_4000.omap` |
| OSM → ISSprOM mapping | `.../symbol sets/OSM-ISSprOM 2019.crt`, used as the starting point for `rules/issprom2019.yaml` |
| karttapullautin | `/mnt/c/Users/<you>/Mapping/pullauta/pullauta` (Linux build) |
| LAStools (Linux) | `/mnt/c/Users/<you>/Mapping/LAStools/bin/{las2las64,lasinfo64,lasindex64,lasmerge64,laszip64}` |

Your existing maps in `C:\Users\<you>\Mapping\` (such as the sprint `.omap` files) can serve as known-good references for the `.omap` writer tests, with your OK.

## Reference exports

- `mapgen topo50 AREA`: LINZ Topo50 (1:50k) layers as shapefiles (and one GeoPackage) in `output/<area>/topo50/`, clipped to the buffered area. Layer list: `config/topo50_layers.yaml`. Reference only (about ±22 m); credit "Topo50 map data: LINZ (CC BY 4.0)".

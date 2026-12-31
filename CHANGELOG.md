# Changelog

All notable changes to mapgen are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/). mapgen stays on 0.x for now. [What will stay stable from 1.0.0](https://github.com/MattBixley/mapgen/blob/main/CONTRIBUTING.md#versions).

Add a line under `## [Unreleased]` in every pull request that changes what users see.

## [Unreleased]

### Added

- Map areas of any shape. In `mapgen pick`, press **Draw outline** and click the corners. Drag a corner to move it, drag the dot on a side to add one, right-click a corner to remove it. In an area file the corners are `outline:`. The sheet is a rectangle round the outline, and only the ground inside it is mapped.
- Red rings on the map (symbol 950) round the objects to check in the field, such as walls, cliffs, gates and guessed paving. Select a ring in Mapper to read why. Hide the symbol while you draw, and delete the rings before you print for an event.
- Red hatched areas (symbol 951) where building outlines and lidar heights disagree: an outline with nothing standing in it, or something flat and 3 m or higher with no outline. Private land is left out.

## [0.9.0] - 2026-12-31

### Changed

- Maps from lidar do not work on macOS or Linux arm64, because LAStools has no version for them. The guides, `mapgen setup`, `mapgen doctor` and the build now say so, and the build stops before it downloads any lidar. Use `--no-lidar` there.
- The website has a new look: a menu on the left, cards on the home page, and the Kākāpō colours from the Manu R package.
- Ordinary errors, such as a missing key, a wrong area file or a server that is down, are now one line instead of a page of code. `mapgen -v` still shows everything.
- A misspelt setting in an area file now gives a warning with the closest name. It was ignored without a word.

## [0.7.0] - 2026-12-31

### Added

- New hidden template `vegetation-height.tif`: height above ground in colour bands (yellow 0.3-1 m, orange 1-2.5 m, light green 2.5-8 m, dark green above 8 m, buildings grey). Needs the LINZ 1 m DEM and DSM.
- Forest maps: new hidden template `landform-candidates.tif` rings small knolls (orange) and pits (purple) found in the 1 m elevation, for you to check in the field. Paler rings are weaker. Most rings are not features a mapper would draw, so none are added to the map itself.
- The guides are now a website with a menu and search: <https://mattbixley.github.io/mapgen/>.
- New troubleshooting and area settings pages, and a shorter README.
- `declination_deg` can be left out of an area file. The build looks it up once and keeps it with the area's downloads.

### Changed

- Sprint maps: paved (501) and grass (401) ground is now told apart by examples from the area itself: OpenStreetMap streets and car parks against pitches, parks and golf courses, compared in the aerial photo, near-infrared imagery and lidar intensity. Dry grass is no longer drawn as paving. Edges are smooth, and the ground runs on under cars, small trees and up to building walls, where white gaps were left before. Streets stay paved under tree crowns. Where OpenStreetMap has too few examples, the earlier fixed limits are used and the build log says so.
- Sprint maps: tennis, netball and basketball courts and skate parks with no `surface` tag are paved (501.5), and other untagged pitches follow what the imagery shows. All are flagged to check.
- Rebuilding no longer overwrites a map you have edited in Mapper. Your map is kept and the new one is written to `<name>-new.omap`. `mapgen build <name> --force` replaces your map, after copying it to `<name>-backup.omap`. Maps from earlier versions count as edited, because mapgen has no record of them.
- Builds delete karttapullautin's temporary files once the map is written, often 100-300 MB per area. The files a rebuild reads are kept, so rebuilds are as fast as before.

### Fixed

- Errors for a missing program or an area with no lidar now say what to do, instead of pointing to `PLAN.md` or `.env`.
- Large maps with dense cliffs no longer run the computer out of memory. A 1.8 x 4.2 km coastal map needed over 15 GB and now peaks at about 4 GB.

## [0.6.0] - 2026-12-28

### Added

- `mapgen setup` downloads LAStools (`las2las` and `lasinfo`) as well as karttapullautin, on Windows and Linux. Your own copy, on PATH or set with `MAPGEN_LAS2LAS` and `MAPGEN_LASINFO`, is used if you have one. If you installed an earlier version, run `mapgen setup` once.
- Mountain bike maps: `map: mtbo`, also in `mapgen pick`. Makes an ISMTBOM 2022 draft with tracks and paths by width and estimated riding speed (815-822), forbidden routes (716, 718) and one-way chevrons (841). DOC mountain bike grades set the speed where OpenStreetMap has none. It does not fully comply with ISMTBOM 2022: report.md lists the differences and what to ride and check.
- Forest maps: 20 more LINZ Topo50 layers, including caves, sinkholes, stopbanks, scree, shingle, reservoirs, canals, ski lifts, trigs, tanks and masts. Each feature is flagged for checking, because Topo50 is only good to about 22 m. Quarries and rifle ranges are listed under race-day access in report.md.
- Forest maps: more OpenStreetMap features are drawn, including ruins, cut lines, stopbanks, ditches, chairlifts, cairns, mine entrances and stiles.
- Sprint maps draw hedges as 411 uncrossable vegetation, and OpenStreetMap gates as crossing points to field check. report.md lists openings in fences, walls and hedges narrower than 1.0 mm.
- Council data for Upper Hutt: sports fields and trees.
- The map text gives the specification, scale and contour interval. report.md warns when a forest map uses 2.5 m contours, which ISOM allows only on flat maps.

### Changed

- Forest maps follow ISOM 2017-2 Revision 6 (January 2024) for minimum sizes and passages. Form lines shorter than two dashes (63 m) and contour rings too small to read are left out and counted in report.md.
- Forest maps: caves and mines are 203.1 and retaining walls 513.2. All-weather tracks are roads (503), and hard-to-see paths are less distinct paths (507).
- Forest maps: ground that only the aerial photo and lidar suggest is paved is now rough open land (403), flagged to check, because out of town it is usually bare earth or gravel. Paved areas mapped by OpenStreetMap or a council stay paved. Mountain bike maps do the same.
- Sprint maps follow ISSprOM 2019-2 Revision 6 for minimum sizes. Contours run through buildings, and courtyards with no mapped way in are filled and flagged. Mapped widths, heights and step counts choose the path, stairs and wall symbols. 5 m contours are accepted for steep areas.
- Sprint maps at 1:3000 enlarge every symbol to 133 %, as ISSprOM requires.

### Fixed

- Forest maps: vegetation and open land are kept under marsh, stony ground and boulder fields. They were cut away before.
- mapgen finds the symbol sets of an installed OpenOrienteering Mapper by itself. Before, `mapgen pick` stopped on every fresh install until `MAPGEN_OOM_SYMBOLS` was set by hand.

## [0.5.0] - 2026-12-23

### Added

- Fix a badly georeferenced old map: the "Fix an old map" tab in `mapgen pick`, or `mapgen georef <old map>`. It fits an OCAD or Mapper map to LINZ, OpenStreetMap and council data, or to a map you built of the same area (`--area`), then saves a corrected copy and a report (web page and markdown). Symbols, curves and text are kept, and the old file is not changed.
- Department of Conservation tracks as a source. Great Walks, walking and tramping tracks become paths, and routes become less distinct paths (forest maps) or are left off (sprint maps). Closed and removed tracks are dropped. Where OpenStreetMap has the same track, its line is kept. DOC lines replace Topo50 tracks.
- Council layers now carry the portal's own layer name (`title`). A layer the council renumbered is found by name, and report.md says which URL to update. A layer that has gone skips the config with a reason, instead of quietly fetching the wrong layer or nothing.
- `contours: dem` in an area file draws contours, form lines, cliffs and knolls from the LINZ 1 m DEM and keeps the lidar for greens, walls, rock and water. Use it when the lidar covers only part of the map; report.md suggests it.

### Fixed

- Rocks in open ground are drawn as boulders, not as short walls (513, 515). A lidar "wall" becomes a boulder when it and the pieces it touches fit within 21 m and no house is within 30 m. Boulders are now 204, 204.5 (forest maps only) or 205 by height; before, every lidar boulder was a 205. Lidar can't tell a rock from a dense bush, so each one is flagged for checking.
- "Fix an old map": previewing a map while another one is being fitted no longer changes the file the fit is working on, which could build the corrected map from the wrong file when both had the same name.
- Forest maps: short pieces of path, track, stream, railway and power line that join others are kept. They were dropped as "isolated", which left gaps wherever OpenStreetMap splits a line. Isolated lines under the minimum length are still dropped.
- report.md says when the lidar or the LINZ DEM covers only part of the map. Before, the uncovered ground was left blank without a word.
- `mapgen build --refresh` and a change of lidar dataset now rebuild the terrain. The old point cloud was reused. The first build of each lidar area after this update runs the terrain stage again.
- The Windows installer no longer stops before it adds mapgen to PATH and runs `mapgen setup`.

### Security

- An area file can no longer read, write or delete files outside `data/cache/` and `output/`. Its `name`, `council` and lidar `dataset` must be plain names; before, building a shared area file with a crafted `name` could delete files in other folders.
- A `.env` file in a maps folder can only supply LINZ keys. Tool paths and other variables in it are ignored with a warning, because they could make mapgen run a program from a shared folder. If you kept `MAPGEN_*` paths there, set them as environment variables. A source checkout's own `.env` still works.
- Programs and Python files lying in the maps folder are no longer picked up in place of the installed ones.
- `mapgen pick`: an area's title is shown as text, so a shared area file can't run a script in the page.

## [0.4.0] - 2026-12-17

### Added

- Council data for Mackenzie District (Tekapo, Twizel, Fairlie): trees, gardens, mown grass, playgrounds, fences, paths, car parks and open drains. `mapgen pick` selects it when you draw a map there.

## [0.3.0] - 2026-12-17

### Changed

- `mapgen pick`: the rectangle you draw is the rectangle that gets mapped. It is turned to magnetic north as you draw it, and the build no longer adds corners around it or cuts it to a paper size. Area files store it as `frame_m`. Areas saved earlier build as before; redraw them to get the new behaviour.
- `mapgen pick` checks for the symbol sets before it starts. If they are missing it stops and says so, instead of failing when you press Build map. Missing lidar tools give a warning.
- A `rules/` or `config/` folder in your own maps folder is no longer read; `mapgen build --rules FILE` still takes your own rules file.
- macOS is still supported, but no longer tested for each release.
- Forest maps: greens now come from karttapullautin, tuned on two field-checked club maps, instead of lidar density (`vegetation: lidar` in the area file restores the old greens). More rock faces are found, and only drops over about 7 m are drawn as impassable (201). Rebuild forest maps made before 0.2.0 to get form lines (103). Sprint maps are unchanged.

### Fixed

- Installed copies of mapgen can build maps from any folder. The symbol rules and council configs were missing from the 0.2.x releases, so every build outside a source checkout failed. They now ship inside the package (`src/mapgen/resources/` in the repository).
- `mapgen pick` opens on the LINZ aerial photos, with the switch to OpenStreetMap always visible. If the photos can't load, the page says why and shows OpenStreetMap. The browser no longer keeps an old copy of the page after an update, a failed build shows its error, and a port still held by another picker gives a clear message.
- Builds wait longer (about 7 minutes) for the OpenStreetMap servers before giving up.
- Roads, driveways, car parks and tree shade are no longer drawn as water (301). Near-infrared imagery now counts as water only where it is strongly negative, sunlit and the lidar returns are sparse, and only lidar-classified water spreads into gaps in the survey. Rebuild maps that have false water.
- Cliff tags point downhill. Their direction was random before, so about half the impassable cliffs (201) were upside down, on sprint maps too.

## [0.2.2] - 2026-12-16

### Changed

- The install line installs the release marked Latest and no longer picks up pre-releases. To try one, set `MAPGEN_VERSION`, e.g. `0.3.0-rc1`.
- `vX.Y.Z` releases are now marked Latest on GitHub, 0.x included. Only `-rc`, `-beta` and `-alpha` tags are pre-releases.

## [0.2.1] - 2026-12-16

### Added

- Forest map areas `piggies` and `waikaia`.
- Usage notes for running `mapgen` from a git checkout with `uv tool install --editable . --python 3.14`. The release checklist and the release workflow now check that this install reports the released version.

### Fixed

- Re-running `uv tool install --editable .` after a new commit or tag now updates `mapgen --version`; before, uv reused the cached build and its old version.

## [0.2.0] - 2026-12-15

First public pre-release, installable from GitHub with one line on Windows, macOS and Linux.

### Added

- **Install and setup.** One-line install scripts (`install.ps1`, `install.sh`) that install uv and the release wheel. `mapgen setup` downloads karttapullautin v2.16.1 from its official GitHub release, checks its SHA-256 and asks for the LINZ keys. `mapgen keys set|show|path` stores keys in `config.toml` in your user config folder. `mapgen --version` and `python -m mapgen`.
- **Credits.** `CREDITS.md` names the programs mapgen runs (karttapullautin, LAStools, LASzip, OpenOrienteering Mapper) with their repositories and licences, the Python libraries, the data sources and the published methods mapgen follows. `mapgen setup` and `mapgen doctor` print each tool's source repository and licence.
- **Sprint maps** (ISSprOM 2019-2, 1:4000/1:3000) and **forest maps** (ISOM 2017-2, 1:10000/1:15000) written as OpenOrienteering Mapper `.omap` files, with a map frame cut to paper size, title and credits, and hidden background templates (aerial, hillshade, slope, landcover, lidar intensity, pullauta's render).
- **Area picker** (`mapgen pick`): a local web page to draw the map area on aerial or OSM imagery, choose map type, scale and paper, and start a build.
- **Data sources:** OpenStreetMap, LINZ building outlines, LINZ Basemaps aerial imagery, LINZ 1 m DEM (terrain for areas without lidar), lidar point clouds from OpenTopography, LINZ Topo50 layers (water, tracks, fences, power lines, mining) and `mapgen topo50` to export them as shapefiles.
- **Council open data** for 16 councils and the University of Otago, chosen automatically from the map area: bollards, gates, steps, walls, bridges, street trees and more.
- **Lidar terrain:** contours, cliffs and knolls via karttapullautin; vegetation density greens (Trier NDVD) calibrated on a field-checked forest map; water; steep rock and ground roughness hints; walls, fences, hedges, retaining walls and shelterbelts above 2.5 m; trees and paved areas.
- **Cleanup for sprint and forest rules:** minimum sizes, white gaps filled, duplicate Topo50/OSM/council lines dropped, narrow passages and field-check flags listed in `report.md`.
- **Calibration** (`mapgen calibrate`): score a built map against a field-checked club map (accuracy, kappa) and write a markdown and JSON report.
- **Mapping aids:** LINZ mapping aids, steepness template, Crown land access notes.
- **Cache** with per-folder manifests and atomic writes; `--refresh` to refetch.
- CI on Windows, macOS and Linux; release workflow building the wheel and sdist with SHA256SUMS.

### Changed

- The version now comes from the git tag (hatch-vcs).
- LINZ keys are looked up in the environment, then `config.toml`, then `.env` in the current folder (development checkouts only).

[Unreleased]: https://github.com/MattBixley/mapgen/compare/v0.9.0...HEAD
[0.9.0]: https://github.com/MattBixley/mapgen/compare/v0.7.0...v0.9.0
[0.7.0]: https://github.com/MattBixley/mapgen/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/MattBixley/mapgen/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/MattBixley/mapgen/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/MattBixley/mapgen/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/MattBixley/mapgen/compare/v0.2.2...v0.3.0
[0.2.2]: https://github.com/MattBixley/mapgen/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/MattBixley/mapgen/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/MattBixley/mapgen/releases/tag/v0.2.0

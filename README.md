# mapgen

Generate draft orienteering maps for [OpenOrienteering Mapper](https://www.openorienteering.org/apps/mapper/) from New Zealand lidar, LINZ data and OpenStreetMap.

The output is a draft for field checking, not a finished map. Three map types are supported:

| `map:` | Standard | Scales | Contours | Greens from |
|---|---|---|---|---|
| `sprint` | ISSprOM 2019-2 | 1:4000, 1:3000 | 2.5 m (or 2 m; 5 m if steep) | lidar density on a 1 m grid |
| `forest` | ISOM 2017-2 | 1:15000, 1:10000 | 5 m (or 2.5 m) | karttapullautin, white + 3 greens |
| `mtbo` | ISMTBOM 2022 **draft** | 1:15000, 1:10000, 1:7500, 1:5000 | 5 m (or 2.5 m, 10 m) | karttapullautin, one green |

Mountain bike maps estimate track width and riding speed from OpenStreetMap, DOC and Topo50 data, and flag them for a field check. Mapper has no ISMTBOM 2022 symbol set, so mapgen adapts its ISOM 2017-2 set; `report.md` lists what does not comply.

See [docs/WORKFLOW.md](docs/WORKFLOW.md) for the full process and [PLAN.md](PLAN.md) for the design.

## Built on

mapgen runs two open-source lidar programs and writes maps for a third:

- [karttapullautin](https://github.com/karttapullautin/karttapullautin) (`pullauta`, GPL-3.0) by Jarkko Ryyppö and the karttapullautin contributors draws contours, cliffs, knolls and vegetation. `mapgen setup` downloads its official release.
- [LAStools](https://github.com/LAStools/LAStools) by rapidlasso GmbH: only the open-source `las2las` and `lasinfo` (LGPL-2.1) clean the lidar.
- [OpenOrienteering Mapper](https://github.com/OpenOrienteering/mapper) (GPL-3.0) opens the maps and supplies the ISSprOM and ISOM symbol sets.

[CREDITS.md](CREDITS.md) lists every tool, library, data source and published method mapgen uses.

## Install

Windows (PowerShell, no WSL needed):

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://github.com/MattBixley/mapgen/releases/latest/download/install.ps1 | iex"
```

macOS and Linux:

```sh
curl -LsSf https://github.com/MattBixley/mapgen/releases/latest/download/install.sh | sh
```

The script installs [uv](https://docs.astral.sh/uv/) and mapgen, then runs `mapgen setup` to download karttapullautin and LAStools and ask for your two free LINZ keys. Re-run the same line to update. [docs/INSTALL.md](docs/INSTALL.md) has the details (LINZ keys, LAStools, Mapper, where files go, uninstalling), and [docs/FIRST-MAP.md](docs/FIRST-MAP.md) walks through a first map.

You also need [OpenOrienteering Mapper](https://www.openorienteering.org/apps/mapper/) 0.9.6 to open the maps. mapgen finds its symbol sets in the usual install folder; set `MAPGEN_OOM_SYMBOLS` if yours is elsewhere. On macOS, lidar builds also need your own copy of the open-source LAStools (`las2las` and `lasinfo`).

`mapgen doctor` checks everything.

## How it works

1. **Fetch** for the rectangle you drew plus a buffer (the extra is used for clean edges, then cut off the map):
   - lidar tiles from OpenTopography;
   - OpenStreetMap;
   - LINZ buildings, property, facilities and reserves;
   - LINZ aerial and near-infrared imagery;
   - district council open data (parks, trees, walls, fences, steps);
   - Department of Conservation (DOC) tracks, routes and Great Walks.
2. **Terrain:**
   - clean the lidar with LAStools;
   - run [karttapullautin](https://github.com/karttapullautin/karttapullautin) for contours, cliffs and knolls;
   - grid the points for water, vegetation density, shelterbelts, steep rock and an intensity image.
3. **Classify:** every source feature gets a symbol from a rules file (`issprom2019.yaml`, `isom2017.yaml` or `ismtbom2022.yaml` in [`src/mapgen/resources/rules/`](src/mapgen/resources/rules)). Walls and fences are also detected from lidar.
4. **Clean:**
   - merge overlaps;
   - apply the standard's minimum sizes;
   - fill small gaps; larger unknown gaps are left white.
5. **Write** a georeferenced `.omap`:
   - frame, title and credits;
   - hidden background templates: aerial, hillshade, slope, landcover, lidar intensity and pullauta's own render;
   - a `report.md` listing everything to field check.

## How to use

With mapgen installed (see [Install](#install)), run commands as `mapgen ...`:

```bash
mapgen -v build <name>
mapgen calibrate <name> --reference club-map.ocd
```

**Working from a git checkout?** Install the command from it once (change the path to where you cloned it):

```bash
cd ~/Code/map_app && uv tool install --editable . --python 3.14 && mapgen --version
```

`mapgen` then picks up code changes at once. Run it from the checkout folder if your settings are in `.env`: that file is only read from the current folder. Re-run the line after pulling a new release or new dependencies; until you do, `mapgen --version` shows the version from the last install. It replaces a release install of mapgen, and re-running the install line from [Install](#install) switches back.

Builds read `areas/` and write `output/` and `data/cache/` in the folder you run them from, so run them from the checkout folder.

### 1. Choose the map area

```bash
mapgen pick
```

1. Open http://127.0.0.1:8765/ in your browser (use that address; others are refused).
2. Choose the map type (sprint, forest or mountain bike), then the scale.
3. Press **Draw rectangle** and drag over the area to map:
   - drag the corner squares to resize;
   - drag the dot to move.
   The blue box is turned to magnetic north, like the map. What is inside it is what gets mapped, whatever the paper size: choose the part to print when you set courses.
   Alternatively, **Paper frame at a point** places a full sheet where you click.
4. The page finds:
   - the magnetic declination;
   - the lidar datasets covering the area;
   - the district council data for the area.
   Check each choice.
5. Give the area a name (lowercase, digits, dashes) and press **Save area**. This writes `areas/<name>.yaml`.

You can also write or edit `areas/<name>.yaml` by hand; see `areas/` for examples. Useful settings:

```yaml
map: sprint                # or forest, mtbo
scale: 4000                # sprint 4000/3000, forest 15000/10000, mtbo 15000/10000/7500/5000
frame_m: [1600, 1000]      # the drawn rectangle: width, height in metres, magnetic north up, centred on the bbox
contour_interval_m: 2.5
council: [dcc, uoo]        # one or more configs in src/mapgen/resources/config/council/
private_land: true         # private residential sections as 520 (default: on for sprint, off for forest and mtbo)
vegetation: auto           # auto, pullauta or lidar
contours: dem              # contours and cliffs from the LINZ 1 m DEM, when lidar covers only part of the map (greens and walls still come from lidar)
lidar:
  source: opentopography
  dataset: NZ21_OtagoCC
```

### 2. Build the map

Press **Build map** in the picker, or run:

```bash
mapgen -v build <name>            # -v shows progress
mapgen build <name> --no-lidar    # no point cloud: terrain from the LINZ 1 m DEM
mapgen build <name> --refresh     # download everything again
```

The first build downloads everything, which can take 10–30 minutes. Later builds reuse the downloads unless the area or its settings change.

Output, in `output/<name>/`:

| File | What it is |
|---|---|
| `<name>.omap` | The map. Open it in OpenOrienteering Mapper. |
| `report.md` | Field-check list, plus counts of objects, flags, narrow passages, minimum-size drops and skipped sources. |
| `build.log` | Full build log. |
| `*.tif`, `*.png` | Background templates; turn them on in Mapper's template list. |

If you have edited `<name>.omap` in Mapper, rebuilding keeps it and writes the new map to `<name>-new.omap`. To replace your map, use `mapgen build <name> --force`: it first copies your map to `<name>-backup.omap`. The report and the background templates are always replaced.

### 3. Field check

Work through `report.md`. Objects with something to confirm carry a flag. Examples:

- "wall: impassable (515) or passable (513.1)?"
- "hedge: gaps?"
- "gap filled automatically; check what is here"

### Other commands

```bash
mapgen topo50 <name>                                  # LINZ Topo50 layers as shapefiles (reference only)
mapgen calibrate <name> --reference club-map.ocd      # score the build against a field-checked map
mapgen fetch <name>                                   # download and run terrain only
mapgen --help                                         # every command and option
```

`calibrate` reads OCAD 11–2018 `.ocd` and Mapper `.omap`/`.xmap` files. See [docs/CALIBRATION.md](docs/CALIBRATION.md).

### Fix an old map

`mapgen georef` corrects a badly georeferenced club map (OCAD 10 or later `.ocd`, Mapper `.omap`/`.xmap`). You don't need to build a new map first: it fetches LINZ, OpenStreetMap and council data for the ground the old map covers and fits the map to that.

```bash
mapgen georef old-map.ocd                              # corrected copy, .html and .md report in output/old-maps/old-map
mapgen georef old-map.ocd --at "-44.005,170.495"       # the map has no coordinates: say where its middle is
mapgen georef old-map.ocd --area <name>                # fit it to a map you have built instead
mapgen georef old-map.ocd --no-reshape                 # correct the georeferencing only, keep the drawing
```

The "Fix an old map" tab in `mapgen pick` does the same and shows old, corrected and reference lines over the aerial photo. If the automatic fit fails, mark matching points there.

- **Fit:** tracks, fences, power lines and buildings found on both. LINZ Topo50 lines (about 22 m accuracy) are used only where there is little else. Stretching and local shifts are used only if they also improve parts of the map left out of the fit.
- **Check:** the report gives distances before and after, and how level the old contours lie on the LINZ elevation model, which the fit does not use.
- **Result:** NZTM, magnetic north up at today's declination, or the new map's with `--area`. North lines and text keep their place on the paper. Legend boxes drawn with map symbols move with the map.
- **Limits:** parts of the old map beyond the lines it was fitted to are moved but not checked. Remote ground with few mapped tracks, fences or buildings may need points marked by hand.

### Council data

Council open data is configured in `src/mapgen/resources/config/council/<name>.yaml`:

- **Councils:** Dunedin, Queenstown Lakes, Central Otago, Christchurch, Wellington, Hutt, Upper Hutt, New Plymouth, Tauranga, Hamilton, Palmerston North, Nelson, Tasman, Waitaki, Mackenzie, Selwyn, Waimakariri and Auckland.
- **Also:** University of Otago campus trees.
- **Adding a council:** write a config with its `districts:` name, its layers, and a `classes:` mapping. See [docs/research/linz_vector_layers.md](docs/research/linz_vector_layers.md) §6. No rule changes are needed.
- **Layer `title`:** give each layer the name the portal publishes for it. Before downloading, mapgen checks the layer ID against the service's layer list. If the council has renumbered its layers, mapgen fetches the layer that carries the title, and report.md says which URL to update. If no layer carries the title, the config is skipped and report.md says why, rather than quietly fetching the wrong layer or nothing.

## Development

```bash
git clone https://github.com/MattBixley/mapgen && cd mapgen
uv sync
uv run pre-commit install
uv tool install --editable . --python 3.14 && mapgen --version   # or prefix every command with `uv run`
mapgen doctor
uv run pytest
uv run ruff check . && uv run mypy
```

In a development checkout, keys and tool paths can also go in a `.env` file in the repository folder (copy `.env.example`). Tool paths in any other folder's `.env` are ignored, because maps folders get shared; only the LINZ keys are read there. Environment variables win, then `config.toml` from `mapgen keys set`, then `.env`. See [CONTRIBUTING.md](CONTRIBUTING.md).

To install the latest unreleased work for testing (needs git): `uv tool install --python 3.14 git+https://github.com/MattBixley/mapgen@dev`. `main` holds the latest release.

## Data credits

Generated maps must credit their sources:
- LINZ data: CC BY 4.0
- Lidar: the regional or district council that licensed it, via OpenTopography (cite the dataset DOI)
- OpenStreetMap contributors: ODbL
- Council data: the council named in its config (credits are added to the map automatically)
- DOC tracks: Department of Conservation, © Crown copyright, CC BY 4.0 (added to the map automatically)

## Licence

GPL-3.0-or-later. See [LICENSE](LICENSE).

karttapullautin (GPL-3.0) and LAStools are run as separate programs and are not bundled; `mapgen setup` downloads karttapullautin's official release from upstream. See [CREDITS.md](CREDITS.md). OpenOrienteering Mapper symbol sets (GPL) are read from your Mapper installation and not redistributed.

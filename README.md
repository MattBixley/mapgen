# mapgen

Generate draft orienteering maps for [OpenOrienteering Mapper](https://www.openorienteering.org/apps/mapper/) from New Zealand lidar, LINZ data and OpenStreetMap.

The output is a draft for field checking, not a finished map. Two map types are supported:

| `map:` | Standard | Scales | Contours | Greens from |
|---|---|---|---|---|
| `sprint` | ISSprOM 2019-2 | 1:4000, 1:3000 | 2.5 m (or 2 m) | lidar density on a 1 m grid |
| `forest` | ISOM 2017-2 | 1:15000, 1:10000 | 5 m (or 2.5 m) | karttapullautin, white + 3 greens |

See [docs/WORKFLOW.md](docs/WORKFLOW.md) for the full process and [PLAN.md](PLAN.md) for the design.

## How it works

1. **Fetch** for the printed frame plus a buffer (the frame is turned to magnetic north, so this is larger than the area you drew):
   - lidar tiles from OpenTopography;
   - OpenStreetMap;
   - LINZ buildings, property, facilities and reserves;
   - LINZ aerial and near-infrared imagery;
   - district council open data (parks, trees, walls, fences, steps).
2. **Terrain:**
   - clean the lidar with LAStools;
   - run [karttapullautin](https://github.com/karttapullautin/karttapullautin) for contours, cliffs and knolls;
   - grid the points for water, vegetation density, shelterbelts, steep rock and an intensity image.
3. **Classify:** every source feature gets a symbol from a rules file (`rules/issprom2019.yaml` or `rules/isom2017.yaml`). Walls and fences are also detected from lidar.
4. **Clean:**
   - merge overlaps;
   - apply the standard's minimum sizes;
   - fill small gaps; larger unknown gaps are left white.
5. **Write** a georeferenced `.omap`:
   - frame, title and credits;
   - hidden background templates: aerial, hillshade, slope, landcover, lidar intensity and pullauta's own render;
   - a `report.md` listing everything to field check.

## Requirements

- Linux or WSL, Python 3.12+, [uv](https://docs.astral.sh/uv/)
- [karttapullautin](https://github.com/karttapullautin/karttapullautin/releases) (`pullauta` binary)
- [LAStools](https://github.com/LAStools/LAStools): only its open-source tools are used (`las2las`, `lasinfo`)
- OpenOrienteering Mapper 0.9.6 installed, for its ISSprOM 2019 and ISOM 2017-2 symbol sets
- Free API keys for the LINZ Data Service and LINZ Basemaps (see PLAN.md, section 3)

## Setup

```bash
uv sync
cp .env.example .env    # add the two LINZ keys and the tool paths
uv run mapgen doctor    # checks the external tools can be found
```

## How to use

### 1. Choose the map area

```bash
uv run mapgen pick
```

1. Open http://127.0.0.1:8765/ in your browser (use that address; others are refused).
2. Choose **Sprint** or **Forest**, then the scale and paper.
3. Press **Draw rectangle** and drag over the area to map:
   - drag the corner squares to resize;
   - drag the dot to move.
   The blue box is your area. The orange box is the printed frame, turned to magnetic north. If the area doesn't fit the paper, the sidebar gives the scale that would.
   Alternatively, **Paper frame at a point** places a full sheet where you click.
4. The page finds:
   - the magnetic declination;
   - the lidar datasets covering the area;
   - the district council data for the area.
   Check each choice.
5. Give the area a name (lowercase, digits, dashes) and press **Save area**. This writes `areas/<name>.yaml`.

You can also write or edit `areas/<name>.yaml` by hand; see `areas/` for examples. Useful settings:

```yaml
map: sprint                # or forest
scale: 4000                # sprint 4000/3000, forest 15000/10000
paper: A3                  # A4, A3, A2
contour_interval_m: 2.5
council: [dcc, uoo]        # one or more configs in config/council/
private_land: true         # private residential sections as 520 (default: on for sprint, off for forest)
vegetation: auto           # auto, pullauta or lidar
lidar:
  source: opentopography
  dataset: NZ21_OtagoCC
```

### 2. Build the map

Press **Build map** in the picker, or run:

```bash
uv run mapgen -v build <name>            # -v shows progress
uv run mapgen build <name> --no-lidar    # no point cloud: terrain from the LINZ 1 m DEM
uv run mapgen build <name> --refresh     # download everything again
```

The first build downloads everything, which can take 10–30 minutes. Later builds reuse the downloads unless the area or its settings change.

Output, in `output/<name>/`:

| File | What it is |
|---|---|
| `<name>.omap` | The map. Open it in OpenOrienteering Mapper. |
| `report.md` | Field-check list, plus counts of objects, flags, narrow passages, minimum-size drops and skipped sources. |
| `build.log` | Full build log. |
| `*.tif`, `*.png` | Background templates; turn them on in Mapper's template list. |

Rebuilding overwrites `<name>.omap`. Copy it first if you have edited it in Mapper.

### 3. Field check

Work through `report.md`. Objects with something to confirm carry a flag. Examples:

- "wall: impassable (515) or passable (513.1)?"
- "hedge: gaps?"
- "gap filled automatically; check what is here"

### Other commands

```bash
uv run mapgen topo50 <name>                                  # LINZ Topo50 layers as shapefiles (reference only)
uv run mapgen calibrate <name> --reference club-map.ocd      # score the build against a field-checked map
uv run mapgen fetch <name>                                   # download and run terrain only
uv run mapgen --help                                         # every command and option
```

`calibrate` reads OCAD 11–2018 `.ocd` and Mapper `.omap`/`.xmap` files. See [docs/CALIBRATION.md](docs/CALIBRATION.md).

### Council data

Council open data is configured in `config/council/<name>.yaml`:

- **Councils:** Dunedin, Queenstown Lakes, Central Otago, Christchurch, Wellington, Hutt, New Plymouth, Tauranga, Hamilton, Palmerston North, Nelson, Tasman, Waitaki, Selwyn, Waimakariri and Auckland.
- **Also:** University of Otago campus trees.
- **Adding a council:** write a config with its `districts:` name, its layers, and a `classes:` mapping. See [docs/research/linz_vector_layers.md](docs/research/linz_vector_layers.md) §6. No rule changes are needed.

## Development

```bash
uv run pre-commit install
uv run pytest
uv run ruff check . && uv run mypy
```

## Data credits

Generated maps must credit their sources:
- LINZ data: CC BY 4.0
- Lidar: the regional or district council that licensed it, via OpenTopography (cite the dataset DOI)
- OpenStreetMap contributors: ODbL
- Council data: the council named in its config (credits are added to the map automatically)

## Licence

GPL-3.0-or-later. See [LICENSE](LICENSE).

karttapullautin (GPL-3.0) and LAStools are run as separate programs and are not bundled. OpenOrienteering Mapper symbol sets (GPL) are read from your Mapper installation and not redistributed.

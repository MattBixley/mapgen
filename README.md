# mapgen

Generate draft orienteering maps for [OpenOrienteering Mapper](https://www.openorienteering.org/apps/mapper/) from New Zealand lidar, LINZ data and OpenStreetMap.

You draw a box on a map. mapgen downloads the data for it and writes a map file, with a list of what to check in the field. The output is a draft for field checking, not a finished map.

![Part of a draft sprint map of Bayfield, Dunedin](docs/images/bayfield-draft.svg)

*Part of a draft sprint map, with simplified symbols. Contains data sourced from the LINZ Data Service (CC BY 4.0), © OpenStreetMap contributors (ODbL) and Dunedin City Council.*

**Guides: <https://mattbixley.github.io/mapgen/>**, or read them in [docs/](docs/): [install](docs/INSTALL.md), [your first map](docs/FIRST-MAP.md), [the full process](docs/WORKFLOW.md), [area settings](docs/area-settings.md), [fix an old map](docs/old-maps.md), [council data](docs/council-data.md) and [troubleshooting](docs/troubleshooting.md).

## Install

Windows (PowerShell, no WSL needed):

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://github.com/MattBixley/mapgen/releases/latest/download/install.ps1 | iex"
```

macOS and Linux:

```sh
curl -LsSf https://github.com/MattBixley/mapgen/releases/latest/download/install.sh | sh
```

This installs mapgen, karttapullautin and LAStools, and asks for two free LINZ keys. Re-run the same line to update. You also need [OpenOrienteering Mapper](https://www.openorienteering.org/apps/mapper/) 0.9.6. **Maps from lidar do not work on macOS**: see [what a Mac can do](docs/INSTALL.md#macs). [docs/INSTALL.md](docs/INSTALL.md) has the details.

## Use

```bash
mapgen pick                       # draw the area in your browser and save it
mapgen -v build <name>            # make output/<name>/<name>.omap and report.md
mapgen georef old-map.ocd         # correct a badly georeferenced club map
mapgen doctor                     # check that everything is installed
```

## Map types

| `map:` | Standard | Scales | Contours | Greens from |
|---|---|---|---|---|
| `sprint` | ISSprOM 2019-2 | 1:4000, 1:3000 | 2.5 m (or 2 m; 5 m if steep) | lidar density on a 1 m grid |
| `forest` | ISOM 2017-2 | 1:15000, 1:10000 | 5 m (or 2.5 m) | karttapullautin, white + 3 greens |
| `mtbo` | ISMTBOM 2022 **draft** | 1:15000, 1:10000, 1:7500, 1:5000 | 5 m (or 2.5 m, 10 m) | karttapullautin, one green |

## Built on

mapgen runs two open-source lidar programs and writes maps for a third:

- [karttapullautin](https://github.com/karttapullautin/karttapullautin) (`pullauta`, GPL-3.0) by Jarkko Ryyppö and the karttapullautin contributors draws contours, cliffs, knolls and vegetation. `mapgen setup` downloads its official release.
- [LAStools](https://github.com/LAStools/LAStools) by rapidlasso GmbH: only the open-source `las2las` and `lasinfo` (LGPL-2.1) clean the lidar.
- [OpenOrienteering Mapper](https://github.com/OpenOrienteering/mapper) (GPL-3.0) opens the maps and supplies the ISSprOM and ISOM symbol sets.

[CREDITS.md](CREDITS.md) lists every tool, library, data source and published method mapgen uses.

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

See [CONTRIBUTING.md](CONTRIBUTING.md) for settings in a checkout, testing and releases, and [PLAN.md](PLAN.md) for the design.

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

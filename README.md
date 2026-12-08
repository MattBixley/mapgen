# mapgen

Generate draft orienteering maps for [OpenOrienteering Mapper](https://www.openorienteering.org/apps/mapper/) from New Zealand lidar, LINZ data and OpenStreetMap.

**Status:** early development. The first target is a sprint map (ISSprOM 2019-2, 1:4 000) of the University of Otago campus. See [PLAN.md](PLAN.md) for the design and milestones.

The output is a draft for field checking, not a finished map.

## How it works

1. Download lidar point-cloud tiles from OpenTopography, plus OpenStreetMap features and LINZ building outlines.
2. Clean and clip the lidar with LAStools, then run [karttapullautin](https://github.com/karttapullautin/karttapullautin) for contours, cliffs, knolls and vegetation.
3. Assign every feature an ISSprOM symbol, following ISSprOM 2019-2 and the Swiss Orienteering *Best practices for sprint mapping* (May 2025).
4. Write a georeferenced `.omap` with a map frame, credits and background templates (aerial photo, hillshade).

## Requirements

- Linux or WSL, Python 3.12+, [uv](https://docs.astral.sh/uv/)
- [karttapullautin](https://github.com/karttapullautin/karttapullautin/releases) (`pullauta` binary)
- [LAStools](https://github.com/LAStools/LAStools): only its open-source tools are used (`las2las`, `lasinfo`)
- OpenOrienteering Mapper 0.9.6 installed, for its ISSprOM 2019 symbol set
- Free API keys for the LINZ Data Service and LINZ Basemaps (see PLAN.md, section 3)

## Setup

```bash
uv sync
cp .env.example .env    # add API keys and tool paths
uv run mapgen doctor    # checks the external tools can be found
```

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

## Licence

GPL-3.0-or-later. See [LICENSE](LICENSE).

karttapullautin (GPL-3.0) and LAStools are run as separate programs and are not bundled. OpenOrienteering Mapper symbol sets (GPL) are read from your Mapper installation and not redistributed.

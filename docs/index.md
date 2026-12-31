# mapgen

Draft orienteering maps for [OpenOrienteering Mapper](https://www.openorienteering.org/apps/mapper/), made from New Zealand lidar, LINZ data and OpenStreetMap.

You draw a box on a map. mapgen downloads the data for it and writes a map file you open in Mapper, with a list of what to check in the field.

![Part of a draft sprint map of Bayfield, Dunedin](images/bayfield-draft.svg)

*Part of a draft sprint map of Bayfield, Dunedin, drawn from the map file with simplified symbols. Contains data sourced from the LINZ Data Service (CC BY 4.0), © OpenStreetMap contributors (ODbL) and Dunedin City Council.*

!!! note "A draft, not a finished map"

    A mapper still has to check every feature in the field. Lidar and aerial photos miss things, and mapgen gets some wrong.

## Start here

1. [Install mapgen](INSTALL.md) on Windows, macOS or Linux, and get two free LINZ keys.
2. [Make your first map](FIRST-MAP.md): a small sprint map of Cromwell.
3. [Follow the full process](WORKFLOW.md), from permission to printing.

Have a club map in the wrong place? See [Fix an old map](old-maps.md).

## Map types

| Type | Standard | Scales | Contours |
|---|---|---|---|
| Sprint | ISSprOM 2019-2 | 1:4000, 1:3000 | 2.5 m (or 2 m; 5 m if steep) |
| Forest | ISOM 2017-2 | 1:15000, 1:10000 | 5 m (or 2.5 m) |
| Mountain bike | ISMTBOM 2022 (**draft**, does not fully comply) | 1:15000, 1:10000, 1:7500, 1:5000 | 5 m (or 2.5 m, 10 m) |

## Help

Run `mapgen doctor` first: it checks your keys and programs. Then see [Troubleshooting](troubleshooting.md), or [open an issue](https://github.com/MattBixley/mapgen/issues/new/choose).

This site describes the latest release. The [changelog](changelog.md) lists what is new.

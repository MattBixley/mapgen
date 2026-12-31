---
hide:
  - toc
---

# mapgen

Draft orienteering maps for [OpenOrienteering Mapper](https://www.openorienteering.org/apps/mapper/), made from New Zealand lidar, LINZ data and OpenStreetMap.

You draw a box on a map. mapgen downloads the data for it and writes a map file you open in Mapper, with a list of what to check in the field.

![Part of a draft sprint map of Bayfield, Dunedin](images/bayfield-draft.svg)

*Part of a draft sprint map of Bayfield, Dunedin, drawn from the map file with simplified symbols. Contains data sourced from the LINZ Data Service (CC BY 4.0), © OpenStreetMap contributors (ODbL) and Dunedin City Council.*

!!! note "A draft, not a finished map"

    A mapper still has to check every feature in the field. Lidar and aerial photos miss things, and mapgen gets some wrong.

## Quickstart

<div class="grid cards" markdown>

-   :material-download:{ .card-icon }

    [Install](INSTALL.md)

    Windows or Linux, or macOS without lidar, and two free LINZ keys.

-   :material-map-plus:{ .card-icon }

    [Your first map](FIRST-MAP.md)

    A small sprint map of Cromwell, start to finish.

-   :material-map-marker-path:{ .card-icon }

    [Making a map](WORKFLOW.md)

    The full process, from permission to printing.

-   :material-map-check:{ .card-icon }

    [Fix an old map](old-maps.md)

    Move a club map that is in the wrong place.

-   :material-tune:{ .card-icon }

    [Area settings](area-settings.md)

    Scale, frame, contours and data for each map.

-   :material-layers-outline:{ .card-icon }

    [How it works](how-it-works.md)

    What mapgen downloads and how it draws it.

</div>

## Map types

| Type | Standard | Scales | Contours |
|---|---|---|---|
| Sprint | ISSprOM 2019-2 | 1:4000, 1:3000 | 2.5 m (or 2 m; 5 m if steep) |
| Forest | ISOM 2017-2 | 1:15000, 1:10000 | 5 m (or 2.5 m) |
| Mountain bike | ISMTBOM 2022 (**draft**, does not fully comply) | 1:15000, 1:10000, 1:7500, 1:5000 | 5 m (or 2.5 m, 10 m) |

## Getting help

Run `mapgen doctor` first: it checks your keys and programs.

<div class="grid cards" markdown>

-   :material-lifebuoy:{ .card-icon }

    [Troubleshooting](troubleshooting.md)

    Look up an error message or a problem with a map.

-   :fontawesome-brands-github:{ .card-icon }

    [Open an issue](https://github.com/MattBixley/mapgen/issues/new/choose)

    Report a bug or ask for a feature.

</div>

This site describes the latest release. The [changelog](changelog.md) lists what is new.

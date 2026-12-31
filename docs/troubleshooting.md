# Troubleshooting

Run `mapgen doctor` first. It checks your programs, keys and settings, and marks anything it can't find as `MISSING`.

Most errors are one line starting with `mapgen:`. Look that line up here. If you see a box of code instead, the last line under it is the one to look up.

To see more detail, run the command again with `-v` straight after `mapgen`, for example `mapgen -v build cromwell`.

## Installing

### `mapgen` is not recognised, or command not found

Close the terminal and open a new one, so it finds the new command. If that doesn't help, run the [install line](INSTALL.md#1-install) again.

### `MISSING karttapullautin`, `las2las` or `lasinfo`

Run `mapgen setup`.

### `maps from lidar do not work on macOS`

LAStools has no macOS or Linux arm64 version. Build with `--no-lidar`, or build the map on a Windows or Linux computer. [What a Mac can do](INSTALL.md#macs).

### `no symbol sets: install OpenOrienteering Mapper 0.9.6`

mapgen reads its symbols from Mapper. Install [Mapper](https://www.openorienteering.org/apps/mapper/). If it is already installed somewhere unusual, set `MAPGEN_OOM_SYMBOLS` to its `symbol sets` folder.

## LINZ keys

### `LINZ_LDS_KEY is not set`, or `LINZ_BASEMAPS_KEY is not set`

Run `mapgen keys set lds` or `mapgen keys set basemaps`. [Where to get the keys](INSTALL.md#2-get-the-two-linz-keys).

### `LDS WFS layer ... failed: HTTP 400`, `401` or `403`

LINZ did not accept your Data Service key. Check that it was copied whole and can query layer data, then run `mapgen keys set lds` again.

### The aerial photo has stopped working

The standard LINZ Basemaps key expires after 90 days. Copy a new one and run `mapgen keys set basemaps`.

## Building

### The OpenStreetMap (Overpass) servers are not answering

Nothing is wrong with your area. Build again in a few minutes. Downloads that finished are kept.

### `no OpenTopography point cloud covers this area`

There is no lidar there. Set the lidar `source` to `none` in the area file, or build with `--no-lidar`. Contours then come from the LINZ 1 m elevation, if it covers the area.

### Port 8765 is in use

Another `mapgen pick` is probably still running. Press Ctrl+C in its terminal, or run `mapgen pick --port 8766`.

### The build stops with no message, or the computer runs out of memory

Large areas need more memory: a map of 1.8 by 4.2 km used about 4 GB. Close other programs, or draw a smaller area.

### My downloads take up too much space

They are in `data/cache/`, one folder per area. You can delete the folder of an area you have finished with. Your maps are in `output/`. Building that area again downloads everything again.

### `unknown setting ... is ignored`

A setting in the area file is misspelt, so mapgen used the default instead. The message suggests the closest name. [Every setting](area-settings.md).

## The map

### Part of the map is blank

Look at the top of `report.md`, which lists every source that was missing or covered only part of the map. Where lidar stops part way, setting `contours: dem` in the [area file](area-settings.md) may fill in the contours.

### There are cliffs or contours that are not there on the ground

These are common along the edge of the lidar and over water. Delete them in Mapper.

### My edits are gone

They are not: mapgen keeps a map you have edited and writes the new one to `<name>-new.omap`. If you used `--force`, your map is in `<name>-backup.omap`.

### I can't see the aerial photo or hillshade in Mapper

Open the **Templates** menu and switch the one you want on.

## Still stuck?

[Open an issue](https://github.com/MattBixley/mapgen/issues/new/choose) with the `mapgen doctor` output, your area file and the last lines of `output/<name>/build.log`, or of the terminal. `mapgen doctor` hides your keys. Never paste `config.toml`: it holds them in full.

# Your first map

This walks through a small sprint map of central Cromwell (The Mall, Anderson Park and Cromwell College), about 650 m by 950 m on A3 at 1:4000. It assumes you have installed mapgen and set both LINZ keys ([Installing mapgen](INSTALL.md)), and that `mapgen doctor` shows karttapullautin and the Mapper symbol sets as `ok`.

Cromwell town has no lidar, so this map has buildings, paths, roads, land use and council trees, but no contours or cliffs. That makes it quick to build and needs no LAStools. For an area with lidar, the steps are the same; the build just takes longer.

## 1. Make a folder for your maps

mapgen writes `areas/`, `output/` and a download cache into the folder you run it from.

Windows (PowerShell):

```powershell
mkdir $HOME\Documents\mapgen; cd $HOME\Documents\mapgen
```

macOS / Linux:

```sh
mkdir -p ~/mapgen && cd ~/mapgen
```

## 2. Choose the area

```sh
mapgen pick
```

Your browser opens the area picker at <http://127.0.0.1:8765/>. Leave the terminal open; press Ctrl+C there when you are done.

1. Pan and zoom the map to Cromwell, Central Otago.
2. Choose **Sprint**, scale **1:4000**.
3. Press **Draw rectangle** and drag a box from the Cromwell Mall across Anderson Park to Cromwell College. Drag the corner squares to adjust it. The box is turned to magnetic north, like the map: what is inside it is what gets mapped, whatever the paper size.
4. The sidebar fills in the magnetic declination (about 25.4° east), the lidar datasets (none here) and the council data (`codc`, Central Otago District Council). Check each one.
5. Name the area `cromwell` and press **Save area**. This writes `areas/cromwell.yaml`:

    ```yaml
    name: cromwell
    title: Cromwell
    map: sprint
    scale: 4000
    crs: EPSG:2193
    bbox: [1299812, 5004931, 1300640, 5006001]
    frame_m: [500, 950]
    buffer_m: 100
    contour_interval_m: 2.5
    declination_deg: 25.40
    lidar:
     source: none
    council: codc
    ```

    You can also write this file by hand.

## 3. Build

Press **Build map** in the picker, or in a second terminal (in the same folder):

```sh
mapgen -v build cromwell
```

The first build downloads OpenStreetMap, LINZ buildings and Topo50 layers, aerial imagery and the council data. Expect a few minutes for Cromwell; areas with lidar can take 10-30 minutes. Later builds reuse the downloads.

When it finishes it prints a summary and two paths:

```text
report:            output/cromwell/report.md
map:               output/cromwell/cromwell.omap
```

## 4. Open it in Mapper

1. Start OpenOrienteering Mapper and open `output/cromwell/cromwell.omap`.
2. Open the **Templates** menu. The aerial photo and other background templates are listed there, hidden. Switch one on to show it under the map.
3. Compare the draft against the aerial photo. Buildings, roads, paved areas, gardens and fences should line up.

Rebuilding keeps a `cromwell.omap` you have edited and writes the new map to `cromwell-new.omap`.

## 5. Field check

Open `output/cromwell/report.md`. It lists every object mapgen was unsure about (for example "wall: impassable (515) or passable (513.1)?") and the narrow passages to measure. Take a print of the draft out, check each one, and fix the map in Mapper.

The draft is a starting point for a mapper, not a finished map. The [workflow guide](WORKFLOW.md) covers field checking, drafting and printing.

## Credits on the map

The map's credits line names LINZ (CC BY 4.0), OpenStreetMap contributors (ODbL) and the council. Keep it when you print. [The credits page](https://github.com/MattBixley/mapgen/blob/main/CREDITS.md) lists all the data, tools and methods behind the map.

## When something goes wrong

- `LINZ_LDS_KEY is not set`: run `mapgen keys set lds`.
- `MISSING karttapullautin`: run `mapgen setup`.
- Anything else: open an [issue](https://github.com/MattBixley/mapgen/issues/new/choose) with the `mapgen doctor` output, your area YAML and the last lines of the output (or `output/<area>/build.log`).

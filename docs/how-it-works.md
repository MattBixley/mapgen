# How it works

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
3. **Classify:** every source feature gets a symbol from a rules file (`issprom2019.yaml`, `isom2017.yaml` or `ismtbom2022.yaml` in [`src/mapgen/resources/rules/`](https://github.com/MattBixley/mapgen/tree/main/src/mapgen/resources/rules)). Walls and fences are also detected from lidar.
4. **Clean:**
    - merge overlaps;
    - apply the standard's minimum sizes;
    - fill small gaps; larger unknown gaps are left white.
5. **Write** a georeferenced `.omap`:
    - frame, title and credits;
    - hidden background templates: aerial, hillshade, slope, landcover, lidar intensity and pullauta's own render;
    - a `report.md` listing everything to field check.

The [workflow guide](WORKFLOW.md#3-build-the-base-map-mapgen-build-name) has the details of each stage, and [Calibration](CALIBRATION.md) shows how drafts score against club maps.

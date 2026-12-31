# Area settings

`mapgen pick` writes one file per map, `areas/<name>.yaml`. You can edit it, or write one by hand; the [areas folder](https://github.com/MattBixley/mapgen/tree/main/areas) has examples. Build again after a change.

```yaml
map: sprint                # or forest, mtbo
scale: 4000                # sprint 4000/3000, forest 15000/10000, mtbo 15000/10000/7500/5000
frame_m: [1600, 1000]      # the drawn rectangle: width, height in metres, magnetic north up, centred on the bbox
contour_interval_m: 2.5
# outline: [[1409400, 4921100], [1410400, 4921100], [1409900, 4922200]]  # instead of frame_m: NZTM corners of any shape
council: [dcc, uoo]        # one or more configs in src/mapgen/resources/config/council/
private_land: true         # private residential sections as 520 (default: on for sprint, off for forest and mtbo)
vegetation: auto           # auto, pullauta or lidar
contours: dem              # contours and cliffs from the LINZ 1 m DEM, when lidar covers only part of the map (greens and walls still come from lidar)
lidar:
  source: opentopography
  dataset: NZ21_OtagoCC
```

Each map type allows only the scales and contour intervals listed under [Map types](WORKFLOW.md#map-types).

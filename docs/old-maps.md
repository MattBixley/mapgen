# Fix an old map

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

# Orienteering Australia: "Making a map" guide

Source: https://orienteering.asn.au/making-a-map/ and same-site pages
`/mapping-whats-involved/`, `/printing-orienteering-maps/`, `/resources/mapping/`
(read 2026-12-09). Supporting Google Drive PDFs were not read.

## Process (as assembled from the pages)

1. Choose the specification: ISOM 2017-2 (forest), ISSprOM 2019-2 (sprint), ISMTBOM, ISSkiOM.
2. Reference system: maps must be in a projected grid (UTM in Australia; NZTM for us), congruent with the base.
3. Base map: lidar is "the preferred data set". A 10 m DEM is a coarse fallback: "very broad with no fine detail".
4. Data: national/state portals (ELVIS in Australia; LINZ/OpenTopography in NZ).
5. Lidar processing: OL Laser, Karttapullautin, RVT (Sky View Factor for "mounds, rocks, and pits"), OCAD, LAStools. "It's not uncommon to mix and match". Supplied ground classes can remove rock outcrops and mounds; reprocess with `lasground_new` in granite/mining terrain.
6. Fieldwork: "check every feature in the field" and explore blank areas. Tablet + GPS (OOM Android, OCAD Sketch); NTRIP gives about 1 m.
7. Drafting: usually redrawn at the desktop with the field copy as a template. Bush: drafting ~20-25 % of field time; sprint: reversed (drafting dominates).
8. Compliance testing: minimum gaps, line lengths and area sizes. OOM has no compliance checker (OCAD does).
9. Print: export to PDF (rarely print from OOM/OCAD directly).

## Numbers

- Scales: forest 1:15 000, sprint 1:4000.
- Contours: lidar 2.5 m vs old photogrammetric 5 m (illustration only).
- Print screen: foot long 230 lpi, foot middle 200 lpi, **sprint/MTBO/ski-O 150 lpi**; test with the IOF PrintTech sheet.
- Paper: 100-120 gsm white colour-laser paper; waterproof: Pretex, Teslin, Permapaper.
- Colour (Australian practice): CMYK; +35 % black in grey; yellow [0, 25, 95, 0] on bush maps; **yellow at 75 % of spec on sprint maps**; purple below black, brown and blue in the colour order.
- Fieldwork time: 49 h/km² on a poor base (granite) vs 11 h/km² on a good base: "A good base map reduces the distance walked."

## What this means for mapgen

- Lidar-first and contour/slope/vegetation/cliff products match what mapgen already does.
- Gaps the guide points to: compliance testing (OOM lacks it), a Sky View Factor / local relief template for pits and mounds, print guidance (150 lpi, PDF), and the field-check template.

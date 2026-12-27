# ISOM 2017-2 review: forest maps

Reviewed 2026-12-28. This compares mapgen's `forest` map type with the current ISOM 2017-2 text, lists what changed and why, and records which New Zealand data was added or left out. The spec is paraphrased throughout.

## Sources

| Source | Revision | How far it was read |
|---|---|---|
| IOF, [ISOM 2017-2](https://o-maps.spb.ru/rules/iof_isom_2017_2_rev_6_2024_01_omaps.pdf) (copy of the IOF PDF, CC BY-ND 4.0) | Revision 6, January 2024 | All 44 pages. The basis for this review |
| O-Map Wiki, ISOM 2017-2 index page, saved by the user | Not stated; its symbol list matches Revision 6 | Index page only. Compared below |
| OpenOrienteering Mapper 0.9.6, "ISOM 2017-2" symbol sets | Older than Revision 6 | Symbol codes, descriptions and colour order |
| British Orienteering, [symbol sets 2026](https://www.britishorienteering.org.uk/doc/mapping/symbolsets2026) | Notes on Revision 6 | Change notes |
| Czech Orienteering, [description of changes](https://orientacnisporty.archiv.ceskyorientak.cz/upload/dokumenty/csos/isom2017-2rev6cz-popis-zmen.pdf) | Revision 6 | Change list |
| Orienteering NZ, [mapping revisions](https://www.orienteering.org.nz/iof/iof-mapping-revisions-isom-issom/) | Web page | Major NZ events must meet Revision 6 from 1 January 2025 |

Not read: the IOF website and the live wiki (both returned 403), and the wiki's symbol pages. The Orienteering NZ page says the IOF Map Commission proposes Revision 6 as the last one, with a successor called ISOM 2030. A [Turkish mapping site](https://oryantiring.com.tr/en/map-standards/) expected its first draft in autumn 2026; that was not confirmed.

### The wiki's index page against the Revision 6 PDF

- The symbol list is the same, including 105.1/105.2, 203.1/203.2, 513.1/513.2 and 715.
- Every visible minimum size matches. Every rule cut off by "…" was found in full in the PDF.
- Only wording differs: 519 and 529 say "impassable" where the PDF says "uncrossable", 603 has a typing error in its title, and 710 is shown as a point symbol where the PDF has a line.

Only the index was read, so comments on the symbol pages may add to the PDF. These pages are the most useful to save, under `https://omapwiki.orienteering.sport/symbols/`:

`101-contour`, `103-form-line`, `105-2-retaining-earth-wall`, `109-small-knoll`, `203-2-dangerous-pit`, `302-shallow-body-of-water`, `308-marsh`, `405-forest`, `508-narrow-ride-or-linear-trace-through-the-terrain`, `512-bridge-tunnel`, `513-2-retained-wall`, `520-area-that-shall-not-be-entered`, `709-out-of-bounds-area-2`

## Rules changed

Sizes are paper millimetres at 1:15000. One millimetre is 15 m on the ground at both 1:15000 and 1:10000, because 1:10000 maps enlarge every symbol to 150 %.

| Symbol or section | Before | Now |
|---|---|---|
| 101, 102, 103 small rings | Any ring was kept (103 from 1.1 mm of line) | Rings under 0.9 x 0.6 mm (knoll) or 1.1 x 0.7 mm (depression), outside measure, are dropped and counted in report.md. See "Small rings" |
| 103 Form line | 1.1 mm, open or closed | Open lines need two dashes, 4.2 mm (63 m). Rings stay at 1.1 mm |
| 106 Ruined earth wall | No minimum | Under 3.65 mm it becomes 105 |
| 108 Small erosion gully | 1.15 mm | 0.7 mm (two dots) |
| 307 Uncrossable marsh | 0.5 mm², 0.3 mm wide | 0.8 mm wide; smaller ones are kept and flagged |
| 522 Canopy | 0.3 mm wide | 0.4 mm wide |
| 523 Ruin | Outlines were not drawn as ruins | OSM ruins are 523; under 0.8 x 0.8 mm they become 523.1 |
| 709 Out-of-bounds area | 2 x 2 mm | 3 x 3 mm; smaller ones are kept and flagged |
| 2.11.3, 201, 206 passages | 0.4 mm everywhere; 206 not checked | 0.25 mm beside 201, 0.15 mm beside 206, 0.4 mm elsewhere |
| 2.11.4, 308, 310 combined symbols | Marsh and stony ground cut away the green and yellow under them | 113, 114, 208, 210-212, 308 and 310 are drawn over green and yellow. 307 still blocks green |
| 203.1 Cave, mine | Mines and caves were 203.2, shafts 112 | All are 203.1, flagged as a possible dangerous pit. Revision 6 uses 203.2 for dangerous pits; Mapper 0.9.6 uses it for a cave with a distinct entrance |
| 513.2 Retaining wall | 513 | 513.2, drawn as 513 by Mapper 0.9.6 |
| 105, 513 numbering | Would be missing from a Revision 6 symbol set | Resolve to 105.1 and 513.1 when the set has those |
| 503 Road | Every unsealed track was 504 | OSM `tracktype=grade1` is 503, flagged |
| 507 Less distinct path | OSM `trail_visibility` was ignored | `bad`, `horrible` and `no` are 507, flagged |
| 2.10 Contour interval | Nothing said | report.md warns that 2.5 m contours are only for maps that are flat all over |
| 2.13 Map information | Credits only | The map text also gives the specification, scale and contour interval (sprint maps too) |

New OSM tags, most of them flagged for a field check: cutline (508), dyke (105), barrier ditch (108), aerialway (510), scree (210), sinkhole (111), mineshaft and adit (203.1), waterfall point (313), cairn and survey point (526), windmill (525), stile and kissing gate (519).

### Small rings

ISOM lets a small knoll that is prominent be drawn as 109 or 110. The lidar rings were compared with two club maps to see if that could be automatic. Of about 50 small rings inside the two maps, 2 were within 10 m of a mapped knoll symbol and none was within 10 m of a mapped pit. Turning them into knolls would mostly draw noise, so they are dropped and counted.

### Form lines

About half of karttapullautin's form line pieces are shorter than two dashes. Measured against club form lines with 5 m tolerance:

| Map | Minimum | Recall | Precision |
|---|---|---|---|
| Waikaia | 16.5 m | 0.393 | 0.319 |
| Waikaia | 63 m | 0.368 | 0.400 |
| Kuriheka | 16.5 m | 0.112 | 0.015 |
| Kuriheka | 63 m | 0.091 | 0.016 |

This is a cartographic minimum applied after karttapullautin. No tuned setting in `docs/CALIBRATION.md` was changed, and none was found to contradict the spec.

## Rules checked and left alone

These minimums already matched: 104, 105, 107, 201, 202, 213-215, 301, 304-306, 308-310, 401-410, 412-416, 501, 504-510, 512-518, 520, 521, 528 and 529. North lines are right too: 20 mm apart at 1:15000 and 30 mm at 1:10000.

| Rule | Why it was not changed |
|---|---|
| 105.2 Retaining earth wall, 715 | Not in Mapper 0.9.6's symbol set |
| 203.2 Dangerous pit | Only fieldwork can say if a pit is dangerous. Flagged |
| 302 Shallow water, 307 or 308 | Depth and crossability can't be read from the data. Flagged |
| 109, 111, 112, 115 | Height and prominence need a field check |
| 210, 211, 212 | Runnability needs a field check. 210 is the default and is flagged |
| 402, 404 | No stage draws them |
| 405 small openings | The gap-filling step already closes them |
| 508.1-508.4 | Runnability along a ride needs a field check. Flagged |
| 512 Bridges from Topo50 | A 22 m position error would put them beside the stream |
| 520 dash gaps where a path passes | Not drawn; needs a mapper's decision on access |
| 1:7500 enlargements | Not a map scale mapgen offers |

## New Zealand data

### Added

Each LINZ Topo50 layer was requested live and exists. All are CC BY 4.0. Topo50 positions are good to about 22 m, so every feature carries a "check" flag. A Topo50 point gives way to the same symbol from OSM or a council within 25 m.

| LINZ layer | Symbol |
|---|---|
| 50253 caves | 203.1 |
| 50345 sinkholes | 111 |
| 50266 embankments (includes stopbanks) | 105 |
| 50338 scree, 50342 shingle | 210 |
| 50324 reservoirs, 50292 lagoons, 50251 canal areas | 301 |
| 50250 canal lines | 304 |
| 50249 cableways, 50348 ski lifts, 50349 ski tows | 510 |
| 103476 trigs, 50302 monuments | 526 |
| 50360 tanks | 311 |
| 50378 windmills | 525 |
| 50299 masts, 50363 towers | 524 |
| 50314 quarries, 50326 rifle ranges | Not drawn; listed under race-day access in report.md |

### Recommended, not added

| Source | Reason |
|---|---|
| [LCDB v6.0](https://lris.scinfo.org.nz/layer/123148/) (Manaaki Whenua, CC BY 4.0) | Needs a separate LRIS key, and its smallest unit is about 1 ha. Useful as a hint for harvested forest, gorse and matagouri |
| [Public Access Areas](https://services2.arcgis.com/b5ADKIcWivL5vNaV/ArcGIS/rest/services/Public_Access_Areas/FeatureServer) (Herenga ā Nuku) | Best next source for the access list. The service page names no licence. The [old catalogue entry](https://catalogue.data.govt.nz/dataset/public-access-areas) says CC BY 3.0 NZ but points to a different server, so ask the Commission first |
| Topo50 bridges, walkwires, gates, cuttings, cliff edges | Too far out of position to draw next to lidar features |
| Topo50 sand, rock, forest and scrub areas | Would override better lidar land cover |
| Pā and other historic sites | Culturally sensitive. Ask iwi and Heritage New Zealand before mapping |
| National canopy height or wilding conifer map | A web search found no open national dataset |

## Limits

- No complete forest map was rebuilt with these changes. The contour rules were run on Waikaia's cached contours: 264 of 650 lines were dropped (230 short form lines and 34 small rings).
- The new layers were checked for existence and licence, not compared with ground truth.
- The new 0.4 mm and 0.25 mm passage checks report gaps; they don't move features.

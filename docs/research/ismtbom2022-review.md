# ISMTBOM 2022 review: mountain bike maps (`map: mtbo`)

Reviewed 2026-12-28. This is what `map: mtbo` is built on, what it leaves out, and what a
mapper must still do. **Output is an ISMTBOM 2022 draft. It does not fully comply**, and
`report.md` says so on every build (see [Symbol set](#3-symbol-set)).

## 1. Sources read

| Document | Revision read | Source |
|---|---|---|
| ISMTBOM 2022, English | Original, valid January 2022 (32 pages, CC BY-ND 4.0) | <https://www.swiss-orienteering.ch/files/kommission_karten/ISMTBOM_2022_IOF.pdf> |
| ISMTBOM 2022, Czech translation | **Revision 4, January 2025**, with errata table | <https://orientacnisporty.archiv.ceskyorientak.cz/upload/dokumenty/csos/ismtbom2022rel4cz.pdf> |
| ISMTBOM 2022, Czech translation | Revision 3, April 2024 | <https://orientacnisporty.archiv.ceskyorientak.cz/upload/dokumenty/csos/ismtbom2022rev3cz.pdf> |
| IOF printing and colour definitions | February 2022 | <https://www.orienteering.sk/public/files/users/dusan.furucz/IOF%20Map%20specifications%20printing%20and%20colour%20definitions%20%28published%20February%202022%29.pdf> |
| IOF mapping wiki, ISMTBOM index page | A copy saved by hand, December 2026 (not in the repository) | <https://omapwiki.orienteering.sport/> |
| Mapper symbol sets | ISMTBOM and ISOM 2017-2 files of OpenOrienteering Mapper 0.9.6 | local install |
| Mapper pull request 2114, issue 1107 | open, June 2024; used only to cross-check dimensions | <https://github.com/OpenOrienteering/mapper/pull/2114> |

Revision 4 was the newest revision found. Its **English text was not available**: orienteering.sport
refuses automated requests. Values marked "Rev. 3" or "Rev. 4" come from the Czech translation.
A mapper should check them against the English original.

### Changes after the 2022 original that matter here

| Date | Change |
|---|---|
| 2023-02 | Edge lines of 501, 501.1 and 502 0.12 -> 0.18 mm; stairs (532) lose their infill; bare rock (214) black 30 -> 35 % |
| 2024-04 (Rev. 3) | Track or path limit 1.5 -> **1.8 m**; north lines every 1000 m (500 m at 1:7500 and 1:5000); new 501.4, 502.1 and 715 |
| 2025-01 (Rev. 4) | 502.1 becomes optional; 841 is a course symbol with larger chevrons |

## 2. Map standard

| Setting | ISMTBOM 2022 | mapgen |
|---|---|---|
| Scales | 1:15 000, 1:12 500, 1:10 000, 1:7 500, 1:5 000 by race format | 15000 (default), 10000, 7500, 5000 |
| Enlargement | 120 % at 1:12 500, 150 % at 1:10 000 and larger | 150 % at 10000, 7500, 5000; no 1:12 500, as no installed set has 120 % symbols |
| Contours | 5 m; 10 m in very hilly terrain; 2.5 m in flat terrain | 5 (default), 2.5, 10; the mapper chooses |
| Minimum sizes | paper mm at 1:15 000, enlarged with the symbols | 1 spec mm = 15, 15, 11.25 and 7.5 m on the ground at the four scales |
| Form lines | none | never drawn |

## 3. Symbol set

Mapper 0.9.6 has files named `ISMTBOM_*.omap`, but they are the **2010** specification:

- tracks are 831-838 with other dash lengths, not 815-822;
- man-made features are black 70 %, not 60 %;
- there is no orange, so no 824-830, and no 841, 719 or 522;
- codes such as 106, 309, 515-529 mean other things than in 2022.

There is no official 2022 set. The open pull request has one scale and the original geometry.
ISMTBOM 2022 was rebuilt on ISOM 2017-2, so the codes of the two agree almost everywhere.
mapgen therefore starts from Mapper's installed ISOM 2017-2 set and adapts it in memory
(`src/mapgen/omap/mtbo_symbols.py`). mapgen still bundles no symbol set.

- **Added:** 815-822, 823, 824, 825.1, 825.2, 826, 827-830, 716, 717, 718, 841.
- **Changed:** rock and man-made features to black 60 %, canopies 25 %, bare rock 35 %; blue bank
  lines (0.25 mm); road edges 0.18 mm; hedge 0.4 mm; walls and fences to ISMTBOM line widths;
  stairs without infill; blue north lines at the Rev. 3 spacing.
- **Renamed:** ISOM 410.4 -> 410, 501.1 -> 501.0, 501.2 -> 501.1, 601.3 -> 601.
- **Removed:** every ISOM symbol ISMTBOM does not have, so no stage can draw one by mistake.

### Remaining differences

- Contours, banks, water, vegetation, railways, power lines, towers and barrier tags keep the ISOM
  drawing. Small dimensions can differ, such as the dots of 402 and 404.
- 501.4 (unpaved area, fast riding) and 502.1 (wide unpaved road) are not included.
- Course symbols other than 709, 716, 717, 718 and 841 are not included.
- 716 is repeated every 6 mm; crossing gates are drawn by hand.
- Dashes are not placed at junctions and bends, and north lines are not broken.
- The set was checked by reading the XML. **It has not been opened in Mapper or test printed.**

## 4. Symbol mapping

| Data | Symbol |
|---|---|
| Paved road (OSM road classes) | 502, minimum width |
| Other road, track or path | 815-822 (section 5) |
| Steps; underpass | 532; 512 |
| Contours; index contours | 101; 102 |
| Lidar cliff, large and steep | 201 (201.1 when short); smaller cliffs are left out |
| Lakes, rivers, ponds, pools, shallow water | 301; shallow water has no symbol, so it is flagged |
| Streams; drains and races; canals; wetland | 305; 306; 304; 308 |
| Grass, turf, cultivated land; meadow, heath, scree, shingle | 401; 403 |
| Forest; ISOM greens 406, 408 and 410 | 405; 406 (ISMTBOM has one green for forest) |
| Orchard; vineyard | 413; 414 (optional) |
| Hedge, shelterbelt, tree row | 410 **line** (optional, flagged) |
| Paved area; building; canopy | 501; 521; 522 |
| Impassable wall; pipeline | 515; 529 |
| Garden, private land; construction | 520, broken along tracks with 0.15 mm white each side; 709 |
| Embankment, stopbank, tailings | 105 |
| Power line, cableway, ski lift; mast, tower; windmill | 510 or 511; 524; 525 |

Left out: passable walls, fences and cliffs, knolls, depressions, boulders, springs, single trees,
sinkholes, caves, trigs, monuments, tanks. ISMTBOM has no symbol for them, or an optional one that it
says should generally not be used. `report.md` counts what was dropped. Quarries, rifle ranges and mine
shafts are not drawn either: they are a safety check for the organiser.

Off-track riding is taken as forbidden, the usual case. mapgen never guesses 824-830.

## 5. Track classification

ISMTBOM needs two values for every way. **No New Zealand source records riding speed**, so mapgen
estimates it (`src/mapgen/features/rideability.py`), keeps the evidence in the object tag
`mapgen:ride-basis`, and flags every track for a field check.

| Speed (share of speed on a hard smooth surface) | Track, 1.8 m or wider | Path |
|---|---|---|
| Fast, 75-100 % | 815 | 816 |
| Medium, 50-75 % | 817 | 818 |
| Slow, 25-50 % | 819 | 820 |
| Very slow, 0-25 % | 821 | 822 |

**Width:** the OSM `width` or `est_width` tag. Without one, `track`, `service`, `cycleway` and
`pedestrian` are tracks; `path`, `footway` and `bridleway` are paths; DOC tracks are paths; Topo50
vehicle tracks are tracks. All of these are flagged.

**Speed:** the table is this project's own judgement, not part of ISMTBOM. With several kinds of
evidence, the slowest wins, because one bad property is enough to slow a rider.

| Evidence | Fast | Medium | Slow | Very slow |
|---|---|---|---|---|
| `smoothness` | excellent, good | intermediate, bad | very_bad, horrible | very_horrible, impassable |
| `tracktype` | grade1, grade2 | grade3 | grade4, grade5 | |
| `surface` | paved kinds, compacted, fine_gravel | gravel, unpaved, dirt, ground, wood | grass, woodchips, pebblestone, rock | sand, mud |
| `mtb:scale` | | 0, 1 | 2 | 3-6 |
| `mtb:scale:imba` | 0 | 1, 2 | 3 | 4 |
| `trail_visibility` | | | bad | horrible, no |
| `sac_scale` | | | mountain_hiking | harder |
| DOC mountain bike grade | 1 | 2, 3 | 4 | 5, 6 |
| DOC category, no grade | | cycle, walking and short walks, Great Walks | easy tramping | tramping, route |
| Topo50 `track_type` | | | | route |
| Road class, nothing else | roads, service roads | | | |
| **Nothing recorded** | | **neutral default** | | |

Weak points: difficulty grades are only a proxy for speed (a hard descent can be fast); gradient and
direction are ignored; mud and roots change with the season.

**Access:** `bicycle` decides, then `vehicle`, then `access`.

| Data | Result |
|---|---|
| Bikes forbidden or private | Track drawn, plus 716 along it, kept 1.5 mm off other routes; 718 where a zigzag does not fit |
| `bicycle=dismount` | Flag only: the organiser decides |
| One-way (`oneway:bicycle`, or `oneway` off roads) | 841 at the start, after each junction and at the end |
| DOC track without a bike grade | Flag: bikes are probably not allowed |
| Nothing recorded | Flag: access unknown |
| OSM driveway | Left out |

Track ends closer than 2 mm to another track, but not joined, are flagged: ISMTBOM wants an
unconnected end to show clearly.

## 6. Minimum sizes

Tables `ISMTBOM_AREA_RULES` and `ISMTBOM_LENGTH_RULES` in `src/mapgen/features/compliance.py`.

- **Building (521):** the text gives 1 mm², the drawing 0.5 x 0.5 mm. At 1:15 000 the text would remove
  most houses, so mapgen uses the drawing and turns smaller ones into the minimum-size point.
- **502 width:** the text still gives 0.12 mm edges, the errata and drawing 0.18 mm. mapgen uses 0.18.
- Minimum widths of 401, 403, 405 and 406 (0.6 to 0.8 mm) are not tested.
- The spec asks for 1 mm between buildings and 0.5 mm between parallel paths. mapgen tests neither.

## 7. Check against the saved wiki page

The page is an index with shortened texts.

- **Names and codes** of 715-719, 815-830, 823 and 841 match the PDFs. The rules file uses only codes
  that are on the page, plus minimum-size and helper codes.
- **Minimum sizes shown** (105, 107, 304-306, 405, 406, 410, 513, 515, 516, 518, 707, 817-822) match
  the PDFs and the tables above.
- **816** repeats the wording of 815 (road, track or *wide* path) in the wiki. The PDF says narrow path,
  which mapgen follows.
- **825** is one symbol in the wiki; the later text splits it into 825.1 and 825.2.
- **501.4 and 502.1** are not on the page, though 715, added at the same time, is.

The page cuts these off, and I could confirm the current wording only in Czech. Worth saving, all under
`https://omapwiki.orienteering.sport/symbols/`:

| Symbol | Page | Why |
|---|---|---|
| 716, 717, 718 | `716-forbidden-route/`, `717-obstacle-across-track-path-or-road/`, `718-forbidden-to-pass/` | gates, use on roads, choice between them |
| 841 | `841-one-way-compulsory/` | chevron size and placement changed in Rev. 4 |
| 501, 502 | `501-paved-area-3/`, `502-paved-road/` | edge width; relation to 501.4 and 502.1 |
| 601 | `601-magnetic-north-line-3/` | line spacing |
| 824, 825, 826 | `824-open-land-permitted-to-ride/`, `825-forested-area-permitted-to-ride/`, `826-rough-open-land-permitted-to-ride/` | split of 825, white mask |
| 816 | `816-path-fast-riding/` | wording above |
| 520, 532, 709 | `520-area-that-shall-not-be-entered-3/`, `532-stairs/`, `709-out-of-bounds-area-4/` | track gaps, infill, use instead of 716 |
| 214, 410 | `214-bare-rock-3/`, `410-impassable-vegetation/` | grey value; when a hedge counts |

## 8. New Zealand data for MTBO

### Used

| Source | Licence | Use |
|---|---|---|
| DOC Tracks (already fetched) | CC BY 4.0 | New: the mountain bike grade, set on 319 of 3272 tracks. Where OSM draws the same track without speed data, the OSM line takes the grade |
| OpenStreetMap | ODbL | the tags in section 5 |
| LINZ Topo50 track centrelines | CC BY 4.0 | `track_use` and `track_type`; connectors are dropped |

DOC's track attribute "One way" means a point-to-point walk, not a riding direction. DOC's field for
permitted activities is always empty.

### Not used

| Source | Reason |
|---|---|
| Herenga ā Nuku National Tracks Dataset (pilot, 25 396 tracks) | **The best candidate.** It has a bike field with "not allowed", a grade and an open or closed status, from DOC and about 20 councils and agencies. The item states open data principles but names no licence, and points to a page I could not open. Ask GIS@herengaanuku.govt.nz to confirm the licence, then add it |
| DOC Mountain Bike Tracks (198 routes) | CC BY 4.0, but titled "Deprecated Dataset" |
| Western Bay of Plenty District tracks | CC BY 4.0 with a bike field; 155 features in one district. A council config could add it |
| Far North cycle trail assets, Gisborne cycleways | Small; terms not clearly an open licence |
| Wellington City Council Tracks | Static copy from 2022 with its own conditions of use |
| NZTA cycle trail layers | No licence stated, or restricted access |
| Trailforks, Strava | Not open data |

## 9. Before a race

1. Ride every track in both directions and set its width and speed class.
2. Confirm bike access with the land manager, whatever the map shows.
3. State the off-track rule on the map, and draw 824-830 where riding off the tracks is allowed.
4. Move dashes to junctions and bends, add bridges, gates and 717 obstacles.
5. Compare symbols with the current English ISMTBOM 2022, and make a test print by laser at 150 lpi or finer.

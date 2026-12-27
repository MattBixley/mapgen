# ISSprOM 2019-2 review of the sprint map type

Reviewed 2026-12-28 against mapgen 0.5.0. It compares the sprint tables, rules and stages with the specification, and records what changed, what did not and why. Rules are paraphrased; symbol numbers are the specification's.

## Sources

| Document | Revision | Read | URL |
|---|---|---|---|
| ISSprOM 2019-2, English | **Revision 5**, September 2022 | in full | https://baoc.sfo3.cdn.digitaloceanspaces.com/2_22_IOF_IS_Spr_OM_2019_2_Revision_5_September_2022_191e22dce7.pdf |
| ISSprOM 2019-2, Czech federation's translation with comments | **Revision 6**, January 2024 | errata list and every changed symbol, not every line | https://orientacnisporty.archiv.ceskyorientak.cz/upload/dokumenty/csos/issprom2019-2rev6cz.pdf |
| Czech summary of the Revision 6 changes | Revision 6 | in full | same folder, `issprom2019-2rev6cz-popis-zmen.pdf` |
| British Orienteering, symbol set changes | Revision 6 | in full | https://www.britishorienteering.org.uk/doc/mapping/symbolsets2026 |
| IOF Printing and Colour Definitions | February 2022 | colour tables | copy at orienteering.sk |
| Guidelines for complex urban structures | January 2022 | in part | https://www.britishorienteering.org.uk/doc/guidelines-for-complex-urban-structures |
| Best practices for sprint mapping | May 2025 | already in `sprint_best_practices.md` | |
| omapwiki index page, saved by hand | no date | symbol list and visible text | https://omapwiki.orienteering.sport/ |

Limits:

- **The English Revision 6 text was not obtained.** Revision 6 values below come from the Czech translation and the British summary. Check them against the English text before relying on one in a dispute.
- The wiki and orienteering.sport refuse automated requests (403), so the wiki's symbol pages were not read. A search found no Revision 7, but the IOF page that would confirm it could not be opened.

## The wiki index against Revision 6

The wiki's sprint list has the Revision 6 numbering (105.1, 105.2, 302 "Shallow", 411, 512.3 "runnable at lower level", 533, 715), and every size visible on the page agrees with the tables: 108, 204, 205, 305, 306, 501.3, 506, 507, 525, 527 and 530. Differences:

- The wiki also lists 321 and 541 to 545 (hydrant, playground equipment, table, bench, pole, lamp post), described as extra symbols for **school orienteering maps** at their own scale. They are not in Revision 5 or 6 and are not used on sprint maps here.
- 108: the wiki says contours *shall* be broken; the Czech text reads as *should*.
- 309 refers to 310, and 513.2 is called "Passable retaining wall".

The index cuts the text of many symbols off with "…". These pages hold Revision 6 rules that no English source here confirms, so they are the ones worth saving by hand:

- https://omapwiki.orienteering.sport/symbols/101-contour-2/
- https://omapwiki.orienteering.sport/symbols/105-2-retaining-earth-wall-seen-only-from-one-side/
- https://omapwiki.orienteering.sport/symbols/108-small-erosion-gully-2/
- https://omapwiki.orienteering.sport/symbols/113-broken-ground-2/
- https://omapwiki.orienteering.sport/symbols/401-open-land-2/
- https://omapwiki.orienteering.sport/symbols/403-rough-open-land-2/
- https://omapwiki.orienteering.sport/symbols/410-vegetation-fight-2/
- https://omapwiki.orienteering.sport/symbols/411-uncrossable-vegetation/
- https://omapwiki.orienteering.sport/symbols/501-paved-area-2/
- https://omapwiki.orienteering.sport/symbols/505-unpaved-footpath-or-track/
- https://omapwiki.orienteering.sport/symbols/509-1-railway/
- https://omapwiki.orienteering.sport/symbols/512-2-underpass-or-tunnel/
- https://omapwiki.orienteering.sport/symbols/512-3-area-passable-at-two-levels/
- https://omapwiki.orienteering.sport/symbols/513-2-passable-retained-wall/
- https://omapwiki.orienteering.sport/symbols/520-area-that-shall-not-be-entered-2/
- https://omapwiki.orienteering.sport/symbols/525-small-tower-2/
- https://omapwiki.orienteering.sport/symbols/526-cairn-memorial-small-monument-or-boundary-stone/
- https://omapwiki.orienteering.sport/symbols/532-stairway-2/
- https://omapwiki.orienteering.sport/symbols/533-area-with-obstacles/
- https://omapwiki.orienteering.sport/symbols/541-playground-equipment/
- https://omapwiki.orienteering.sport/symbols/542-table/
- https://omapwiki.orienteering.sport/symbols/709-out-of-bounds-area-3/

## Changed

| Section or symbol | Rule | Before | Now |
|---|---|---|---|
| 3.1 scale | 1:4000; a 1:3000 map is the same map enlarged, symbols included (133 %) | 1:3000 used 1:4000 symbol sizes, and generalised at 3 m per mm | Every symbol is enlarged by 4/3 and generalisation uses 4 m per mm. North lines (601) come out 120 m apart at both scales |
| 3.2 contours | 2 or 2.5 m; 5 m in special steep cases | 5 m refused | 5 m accepted |
| 3.3 openings | openings in fences, hedges and walls at least 1.0 mm | not checked | Openings under 4 m between two loose barrier ends are listed in report.md |
| 101 contours | continuous through every symbol, buildings included | cut out of buildings | One straight stretch through a building. If the straight line would leave the building, the contour keeps its course. A contour that ends inside stops at the wall |
| 101 contours | cut where they touch 109 to 112, 115 and 532 | crossed them | Cut with the 0.15 mm gap of 3.3 |
| 201, 202 cliffs | at least 1.1 mm (4.4 m) | 0.9 mm | 1.1 mm |
| 206 boulder | at least 0.75 mm² | no rule | Smaller ones become 205 |
| 305 stream | at least 1 mm | every short piece dropped | Dropped only when isolated, as OSM splits streams at culverts |
| 308, 310 marsh | combined with a vegetation symbol to show runnability | white under the marsh lines | The gap fill gives them a ground colour |
| 401 to 408 | minimum widths 0.3 to 0.4 mm (403: 0.4 in Revision 6) | area only | Thin pieces dropped, and the gap fill gives the ground to a neighbour |
| 402, 404, 501.3 | too small or too thin for the dots: use the plain area | dropped | Become 401, 403 and 501 |
| 410 / 411 | Revision 6: 410 is barely passable; 411 is uncrossable vegetation such as hedges | 410 counted as impassable, hedges drawn as 410 | Mapped hedges are 411 (lines 411.1, 0.4 mm). 410 no longer counts as a barrier |
| 501, 505, 520, 301, 410 | minimum widths | some unchecked | Kept and flagged when too narrow |
| 501, 505, 532 | drawn to footprint | OSM `width` ignored | The nearest footprint is used |
| 506, 507 | small and less distinct paths | OSM width and visibility ignored | `width` under 1 m gives 506, poor `trail_visibility` gives 507 with a flag |
| 509.1, 510, 512.2 and other lines | minimum lengths | no rule | Rules added |
| 513.2 retaining wall | 1.4 mm in Revision 6 (was 2.4); 0.6 to 1.5 m high | 2.4 mm, height ignored | 1.4 mm. Mapped height picks 501.1, 513.2 or 515 |
| 513.1 / 515 walls | above 1.5 m is 515 | height ignored | Mapped height is used; the low wall keeps its flag |
| 519 crossing point | shown on the barrier | OSM gates ignored | OSM gates on a mapped barrier are placed and turned along it, flagged. Gates tagged locked or private are left out |
| 521 building | ground wholly inside a building is part of it | courtyards left open | Filled when no mapped path, stairs or canopy leads in. Every courtyard is flagged either way |
| 521, 524 | large tanks and silos in plan shape | ignored | 521 |
| 413, 414 | orchard, vineyard | ignored | Drawn, flagged |
| 526 | Revision 6 names statues and sculptures | all artwork was 531 | Statues and sculptures 526; plaques and murals left out |
| 532 stairs | at least three drawn steps | no rule | OSM steps with fewer than 3 are left out; shorter than 1.1 mm is flagged |

OOM 0.9.6 ships only the 2019 symbol set, at 1:4000. It has no 411, so mapgen adds it in the dark green of the IOF colour definitions (CMYK 100/0/80/30).

### Effect on two test areas

Built from cached data at 1:4000, with the lidar vegetation grids left out:

| | otago-campus | bayfield |
|---|---|---|
| Contour and index contour objects | 1057 to 321 | 1369 to 172 |
| Contour length outside buildings | 51.6 to 51.2 km | 90.7 to 90.7 km |
| Crossing points added from OSM gates (136 candidates on campus) | 30 | 0 |
| Courtyards filled (flagged buildings) | 13 | 5 |
| Openings under 4 m reported | 652 | 72 |
| Short stairs flagged | 81 | 0 |

The opening count on campus is high because lidar fences and hedges are broken lines. The report lists the first 200.

## Not changed

| Section or symbol | Rule | Why |
|---|---|---|
| 105.1, 113, 210, 214, 415, 509.2, 513.2, 709, 710.1 | Revision 6 redrew them | Belongs in the symbol set, not in mapgen. British Orienteering publishes a Revision 6 OOM set (https://www.britishorienteering.org.uk/doc/mapping/symbolsetsoom); its licence was not checked |
| 105.2, 533, 715 | new in Revision 6 | Not in OOM's set. 105.2 and 533 (area with obstacles) need a field visit. The playground flags now name 533 |
| 2.3, 512.3 | at most two running levels; how the lower one is shown | Data can't tell which level is runnable |
| 512.1 bridges | edges only where they can't be crossed | Flagged only |
| 513 to 520 crossability | set by height, ownership and the race rules | Field-check flags, never guessed |
| 410 from lidar | tall dense strips could be 411 | Lidar shows density, not whether it may be crossed |
| 520 | broken where a path passes; paths that can't be used are left out | Access is a course decision |
| 104 earth bank | no minimum given | Kept the derived 1.4 mm |
| 103 form lines | allowed | Off by an earlier project decision |
| 101 at 105 | cut there too | Not done: the sprint rules seldom draw 105 |
| 3.3 gap between lines of one colour | 0.15 mm | Not checked. Mapper shows it better than a report could |
| 3.4 | not larger than A3 | A2 is still accepted |
| 401 width | at least 0.3 mm | The gap fill can still make a thin piece when the hole is over 50 m² |
| OSM `leisure=track` with a hard surface | paved | Still not drawn |

No conflict was found with the tuned constants in `CALIBRATION.md`.

## New Zealand data

**Wired in: Upper Hutt City Council** (`config/council/upperhutt.yaml`). CC BY 4.0, stated on the ArcGIS Online items "Parks Information" and "District Plan Features". Winter sports fields, notable trees and urban tree groups. Fetched live on 2026-12-28 around the city centre. The summer sports fields are left out because they often cover the whole park.

More OSM tags are now read: gates, step count, width, height, trail visibility, orchards, vineyards, tanks, platforms, fountains and artwork type.

Not wired in:

| Source | Why |
|---|---|
| Upper Hutt Tracks (472 lines) | Has surface and width, but no matching council class; OSM covers the same paths |
| Porirua parks | CC BY 4.0 land and sports grounds, CC BY 3.0 walkways; adds little to OSM |
| Taupō notable trees and groups | CC BY 4.0, layers exist. A good next council |
| Gisborne walkways | Licence text not confirmed |
| Kāpiti trees | No open licence |
| Greater Wellington Regional Council layers | CC BY-NC |
| Hastings, Napier, Rotorua, Whanganui, Timaru, Invercargill, Marlborough, Whangārei | No useful open asset layer turned up in an ArcGIS Online search; not an exhaustive check |
| School and other campus data | A short ArcGIS Online search for school and campus paths, courts and fences gave nothing usable; other portals were not searched. LINZ's NZ Facilities (already used) gives the grounds only |

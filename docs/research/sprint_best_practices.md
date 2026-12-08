# IOF "Best practices for sprint mapping" (May 2025): rules for mapgen

Researched 2026-12-08 from the PDF (35 pages), extracted with `mutool draw -F txt`.
Page numbers ("p.N") are the PDF's printed page numbers, which match the physical pages. "#N" is the numbered example in the document.
Most pages are bad/good image pairs. Only the caption text was extracted, so some details visible only in the images are missing.
Every claim comes from the document unless it is marked **[ISSprOM / external knowledge, verify]**. Uncertain readings are marked **[unsure]**.

---

## 1. Document metadata

| Field | Value |
|---|---|
| Title | Best Practices for Sprint Mapping |
| Author/body | **IOF Map Commission**, compiled and edited January to May 2025 (p.2). The Swiss Orienteering commission (kommission_karten) hosts the file but did not write it. |
| Date | May 2025. The errata table on p.35 is empty. |
| URL | https://www.swiss-orienteering.ch/files/kommission_karten/Best_practices_for_sprint_mapping_May_2025.pdf |
| Licence | **CC BY-ND 4.0** (Attribution-NoDerivatives), p.2. We may quote it with attribution. We may not redistribute modified versions, for example re-cut figures. Paraphrasing its rules into code is fine. |
| Relationship | Builds on the IOF "Guidelines for sprint mapping and course planning in complex urban structures" (2022). Assumes the reader knows ISSprOM 2019-2 and does not replace it (p.3). |
| Content | Introduction and generalisation principles (pp.3-5), terminology (p.8), then 46 bad/good examples (pp.9-34). |

**Overall finding:** the document has only a few hard numbers: 0.15 mm, 0.4 mm, 3 steps, 1:4000 test print and 45°. Most of it covers generalisation judgement. Symbol dimensions, minimum areas and lengths, contour interval, paper size and north lines all come from ISSprOM 2019-2 itself. The document only says "strictly adhere to the minimum areas and lengths of symbols" (p.5).

---

## 2. Guidelines that can become automated rules

Map mm are at 1:4000, so 1 mm on the map is 4 m on the ground. 0.15 mm is 0.6 m and 0.4 mm is 1.6 m.

| # | Guideline | ISSprOM symbol(s) | Numeric threshold | Page | How mapgen could apply it |
|---|---|---|---|---|---|
| R1 | Keep a cartographic gap between features of the **same colour** | all | **0.15 mm** (0.6 m) | p.9 #1 | **Validation:** buffer each symbol's rendered outline. Flag same-colour pairs closer than 0.15 mm that do not touch by design. **Generalisation:** displace or merge the pair. |
| R2 | Passages between symbols for **uncrossable** features must be at least the minimum width | 515/518/520/521 etc. (uncrossable walls, fences, buildings, OB) **[codes: ISSprOM, verify]** | **0.4 mm** (1.6 m) | p.9 #1 | **Validation:** compute the gap between rendered uncrossable symbols (line width included). Flag gaps below 0.4 mm. **Fix:** widen the passage (see R4) or close it when the real gap is not runnable. The doc's own method is a "test disc" of 0.15 / 0.4 mm diameter, or the OCAD 2018+ legibility checker. |
| R3 | The same 0.4 mm also applies between **stair steps** | 532 Stairway **[code: verify]** | step lines ≥ **0.4 mm** apart; reduce the step count if needed | p.30 #37 | When rendering stairs from OSM `highway=steps`, space the step ticks at ≥0.4 mm. Draw fewer ticks rather than closer ones. |
| R4 | Widen narrow streets, stairways and passages by shrinking the adjacent buildings or OB areas, even when the minimum is already met | 521 building, 520 OB | ≥0.4 mm; more is better | p.10 #3 | **Generalisation:** negative-buffer the building/OB polygons that face a passage until the passage is ≥0.4 mm plus a margin. Never close a real passage. |
| R5 | A footpath beside a passable wall, retaining wall or passable fence needs its **full minimum width**, so runners can see a runnable gap | 505/506 footpaths, 513/513.1 walls, 516 fence **[codes: verify]** | minimum footpath width (from ISSprOM, not given here) | p.10 #4 | **Generalisation:** exaggerate the footpath or displace the wall. **Validation:** flag a path next to a wall where the gap is below 0.15 mm (same colour). |
| R6 | Survey or basemap data converted directly gives too-narrow paths and needless detail. Widen paved footpaths to the minimum. Omit very short and very narrow paths. | 501 paved area, footpaths | ISSprOM minimum widths and lengths | p.11 #5 | Directly relevant to LINZ/OSM import. **Rule:** enforce the minimum width of paved areas. Drop path segments shorter than the minimum length (ISSprOM). |
| R7 | **Do not draw paths inside 520** that are meant to be forbidden. A legal path through 520 must break the olive green (white gap preferred) | 520, paths | none | p.12 #7 | **Rule:** clip OSM paths to the outside of 520 polygons by default. When a path is marked as allowed, cut a white gap through the 520 fill. |
| R8 | Inside 520, draw **only prominent buildings, railways, big water features and prominent trees** | 520 + 521, 509 railway, water, 418/419 trees **[codes: verify]** | none | p.5, p.16 #12-13 | **Rule:** after placing 520, delete every other feature inside it: fences, garden borders, small buildings (shelters, sheds in backyards), paths and small trees. Keep buildings above an area threshold (**we choose the value; suggested ≥ ~50 m² [our heuristic]**), railways and water. |
| R9 | Do not draw fences, hedges or borders **inside** 520. Borders **along** 520 should be as simple as possible, even omitted (the "pure style" option) | 516/518 fences, 520 | none | p.15 #11, p.17 #14 | **Rule:** drop fence/wall lines whose length lies mostly (e.g. >80% **[our heuristic]**) inside a 520 polygon. Optionally drop fences that coincide with a 520 boundary. |
| R10 | Every 520 must be **totally surrounded by an outline**, even when the real-world border is hard to see. This is mandatory and helps colour-blind runners (yellow vs olive) | 520 boundary (ISSprOM 520 edge/outline line, or the adjacent wall/fence/building) | closed ring | p.17 #15 | **Validation:** every 520 polygon edge must be covered by a black boundary symbol (fence, wall, building edge or 520 outline). Generate an outline line wherever coverage is missing. |
| R11 | Areas **entirely enclosed** by uncrossable features (hedges, fences) get 520 fill | 520 | topology | p.18 #16 | **Rule:** polygonise uncrossable lines plus buildings. Fill any enclosed face that has no opening with 520. Typical source: LINZ/OSM fences around private yards. |
| R12 | Do not map **private yards** (even with an open gate), boundaries between houses, or fences inside private gardens | 520 | none | p.5 | **Rule:** OSM `landuse=residential` plots and `access=private` areas become 520 with no internal detail. |
| R13 | **No boundaries between adjacent buildings.** Merge touching building blocks into one polygon | 521 | touching or gap < 0.15 mm | p.14 #9 | **Generalisation:** unary-union LINZ building outlines that touch or nearly touch (gap below 0.15 mm, i.e. 0.6 m). This is essential, because LINZ supplies building outlines per title or unit. |
| R14 | Remove **inaccessible courtyards / areas inside building blocks** | 521 | none | p.14 #10 | **Rule:** fill holes in merged building polygons when the hole has no runnable entrance. Default to filling, with a field flag when the hole is large. |
| R15 | Remove **overdetailed building shapes**: minor outcrops (often only at roof level), detail in backyards | 521 | ISSprOM minimum; **simplification tolerance [our choice, e.g. 0.5-1 m]** | p.13 #8 | **Generalisation:** square and simplify LINZ footprints (roof-line outlines). Remove protrusions and notches below about 1 m. Buildings in backyards fall under R8. |
| R16 | **Short walls, gates and fences** below the minimum length: extend them along the building, or exaggerate them. On short fences, remove the tags | 515/518 walls/fences, 708 artificial barrier | ISSprOM minimum length (not given here) | p.18 #17 | **Validation:** flag barrier lines shorter than the ISSprOM minimum length. **Generalisation:** extend them, or render a "short fence" variant without tags. |
| R17 | Do not put openings above a fence line when the gate is **closed**. Do not map closed gates. Uncrossable fence plus an opening is rarely good, because the symbols look alike | 518 + opening | the opening must be ≥0.4 mm | p.9 #2 | **Rule:** OSM `barrier=gate` with no `access=yes`/`open` tag gives no opening and a field-check flag. |
| R18 | **Short paths:** the gap pattern must stay readable. Do not end a path inside the dash gap of another path. Junctions should fall on the centre of a dash. Very short indistinct paths should become a normal path with 2 or 3 dashes | 505/506/507 footpath classes **[codes: verify]** | at least **2-3 dashes** for a short dashed path | p.19 #18, p.32 #42 | **Rule:** for dashed path symbols with length below N×(dash+gap), switch to the next more solid symbol, or drop the path. OOM handles the dash phase; set the dash phase so that junction vertices are dash points/centres. |
| R19 | **Stairs:** at least **3 steps** drawn. Lengthen short stairs to fit 3 steps. Remove minor or ground-level steps. Remove central railings | 532 stairway | **≥3 step lines**; spacing ≥0.4 mm | p.29 #35, p.30 #37 | **Rule:** a stair polygon shorter than 2×0.4 mm plus the line widths gets lengthened or dropped. OSM `highway=steps` with `step_count` < ~3 **[our heuristic]** or under ~1 m long gets dropped. |
| R20 | **Minor stairs at building entrances** should be removed. Conspicuous ones may be drawn as **520** to simplify their footprint | 532, 520 | none | p.29 #36 | **Rule:** drop OSM steps that touch a building footprint and are shorter than about 3 m **[our heuristic]**. |
| R21 | **Unnecessary stairs** (forbidden, or leading nowhere) are drawn as 520 | 520 | none | p.31 #39 | **Rule:** steps with dangling ends (no connection to the network at the far end) become 520 or are dropped, with a field flag. |
| R22 | **Spiral stairs:** forbidden or dead-end ones are drawn as 520. Usable ones use the stair symbol as illustrated | 520, 532 | none | p.30 #38 | Field flag. Default to 520. |
| R23 | **Contours cross streets at right angles**, are straightened across streets, and form no hills or depressions on streets | 101/102 contour/index **[codes: verify]** | angle about 90° | p.27 #32, p.28 #34 | **Generalisation:** where a contour crosses a street/paved polygon, replace the segment with a straight line perpendicular to the street centreline. Delete closed contours (knolls/depressions) that lie mostly inside paved areas. |
| R24 | **Generalise contours broadly; smooth jagged contours** | contours | none (judgement) | p.27-28 #32-33 | **Generalisation:** apply strong smoothing to the karttapullautin contours (larger Gaussian/Chaikin, drop short closed loops) in sprint mode. This is a bigger change than ISOM-forest smoothing. |
| R25 | **Remove contours on surfaces that look flat**. **Totally simplify** them where the surface is neither visible nor reachable (inside 520, under buildings) | contours | none | p.28 #34 | **Rule:** clip contours out of buildings and 520. Suppress contours over flat paved plazas (e.g. local relief under 1 contour interval over the polygon). |
| R26 | **Cut contours where they cross stairs** | contours, 532 | none | p.28 #34, p.29 #35 | **Rule:** erase contour segments that intersect stair polygons plus a 0.15 mm buffer. |
| R27 | **Correct colour order** (drawing order) must be kept | all | ISSprOM colour table | p.27 #32 item 4 | **Validation:** check that the OOM colour priority matches the ISSprOM 2019-2 colour order. Use the official OOM ISSprOM 2019 template symbol set. |
| R28 | **Single trees vs area symbols:** trees too dense to keep the 0.15 mm gap should become **402** (open land with scattered trees) or **404** (rough open land with scattered trees **[name: verify]**), or white forest in narrow areas. Map only the largest, most conspicuous trees | 418/419 trees **[verify]**, 402, 404, 405 white forest **[verify]** | 0.15 mm gap between tree symbols; 402/404 "requires some width" (not quantified) | p.26 #29-30 | **Generalisation:** from lidar or OSM `natural=tree`, cluster the points. Where the density exceeds what 0.15 mm gaps allow, replace the cluster with a 402/404 polygon. Keep only trees above a height or crown threshold **[our choice]**. |
| R29 | **No trees inside small uncrossable/OB areas** (they make the area look crossable) | 520 + trees | none | p.27 #31 | Covered by R8. Drop the tree points inside small 520 polygons. |
| R30 | **Shark teeth (512.1) at inner corners:** draw two separate objects some distance apart so the triangles do not overlap. Shark teeth must not overlap other black objects | 512.1 | ≥0.15 mm gap to other black (same colour) | p.23 #24, p.34 #46 | **Validation:** no 512.1 symbol may intersect another black symbol. Split it at inner corners. Pull back the underpass walls and the paved-area outline to leave a gap. |
| R31 | Underpass white hatches (512.3) at **45°** to the underpass direction | 512.3 | **45°** | p.34 #46 | **Rule:** set the 512.3 pattern rotation to the underpass bearing + 45°. |
| R32 | **Step or edge of paved area (501.1)** is not drawn inside paved areas unless it is important. Sidewalks along heavy-traffic streets **should** be mapped | 501, 501.1 | none | p.32 #41, p.23 #25 | **Rule:** OSM `footway=sidewalk` gets 501.1 edges only when the adjacent road is `highway` ≥ secondary **[our heuristic]** (or a "busy" tag). Drop kerb lines elsewhere. Do not draw small steps at the lower level of two-level areas. |
| R33 | **Styled lines at sharp corners:** do not put a tag or dash point on the corner vertex. Use **corner points** to restart the pattern and avoid conflicts | fences, walls, paths | none | p.33 #43-44 | **OMAP writing:** mark sharp vertices (angle < ~120° **[our heuristic]**) as OOM corner points (`flags` dash/corner bit) so the tag pattern restarts. |
| R34 | **Paved footpaths on steep slopes:** the predefined combined symbol puts the black side lines under the brown contours. Redraw the side lines as **501.1** so they sit above the contours, or adjust the contours | 501.1, paved footpath, contours | none | p.34 #45 | **Rule:** in steep areas (several contours crossing the path), emit separate 501.1 edge lines instead of a combined paved-path symbol. |
| R35 | **Canopies in wall gates** (narrow portals) should be removed. Do not squeeze small stairs into gates | 522 canopy | none | p.12 #6 | **Rule:** drop canopy polygons narrower than about 1-2 mm on the map **[our heuristic]** that span an opening in a wall. |
| R36 | **Canopies over OB areas:** ground-level detail takes precedence over the canopy. Draw the canopy boundary over olive green with the **canopy outline** symbol, or remove the canopy inside 520 | 522, 522 outline **[code: verify]**, 520 | none | p.22 #23 | **Rule:** clip the canopy fill out of 520. Keep the canopy outline line. |
| R37 | **Tunnel entrance into OB** must not use shark teeth. Use a wall symbol that may not be crossed. Remove parking-cellar entrances (or draw them as canopy if deep). Bridges over OB use a wall symbol | 512.1, 515 impassable wall **[verify]**, 522 | none | p.21 #22 | **Rule:** OSM `tunnel=yes` + `highway` (road tunnel), and `parking=underground` ramps, get no 512.1. Use a barrier line or nothing, plus a field flag. |
| R38 | **Bridges:** if the upper level is fully OB, map only the lower level. If partly OB, use 512.3. Cut the upper railway line over underpasses. High bridges outside the competition plane may omit the bridge symbol altogether. OB walkways may be drawn as canopies | 509, 512.x, 522 | none | p.19-20 #19-21 | **Rule:** OSM `bridge=yes` + `railway=*` gets the rail line cut where the underpass is runnable. `layer≥2` / high bridges get omitted or drawn as canopy, with a field flag. |
| R39 | **Shark teeth vs two-level symbols must match.** If running under the bridge is not allowed, use the one-level symbol | 512.1/512.2/512.3 | none | p.25 #27 | **Validation:** 512.1 must not sit where the lower level is OB. |
| R40 | **Do not overuse 512.3** (area passable at two levels), e.g. parking cellars. Leaving them unmapped is fine | 512.3 | none | p.24 #26 | **Default:** never generate 512.3 automatically. Map the upper level only and flag possible lower levels for a human. |
| R41 | **Only two running levels** can be mapped. The upper level is mapped by default and in detail; the lower level only schematically | 512.x | max **2** levels | p.4, p.5 | **Rule:** OSM `layer`/`level` > 1 gets ignored. Prefer layer 0 or the upper level. |
| R42 | **Entrance walls to underpasses** are unnecessary; omit them | 513/515 walls | none | p.25 #28 | **Rule:** drop short walls (below about 5 m **[our heuristic]**) whose ends touch an underpass/tunnel portal. |
| R43 | **Small, frequent objects are not mapped:** trash bins, lamps, poles, benches, advertising banners, small bushes | point symbols | none | p.5 | **Rule:** filter out OSM `amenity=waste_basket|bench`, `highway=street_lamp`, `man_made=utility_pole/pole`, `advertising=*`, and single `natural=shrub`. |
| R44 | **Unique objects** (fountains, statues) and **all passages and barriers** are mapped | point features, barriers | none | p.5 | **Rule:** keep OSM `amenity=fountain`, `historic=memorial`/`tourism=artwork` (statue), and every `barrier=*` line, subject to the legibility checks. |
| R45 | **Area with obstacles (533)** may be combined with **any** background colour (30% brown, 100% yellow, 50% yellow, white forest). It is not white-only | 533 | none | p.31 #40 | **Rendering:** draw 533 as an overlay pattern, not as an opaque white area. |

---

## 3. Guidelines that need human judgement: "check in field" flags

The document says: "It is essential to try to resolve maximum of spatial conflicts ... directly in the field" (p.4). Decisions about which private areas are accessible and which features may be crossed are made **with the course planner, controller and event adviser** (p.4). mapgen should emit these as flags (e.g. an OOM "field check" layer, or a magenta/cyan template symbol).

| Flag | Trigger in mapgen | Source |
|---|---|---|
| **FC-ACCESS** Is this private area accessible / to be mapped? | every auto-generated 520 polygon from parcels, `access=private`, or enclosed faces (R11, R12) | p.4, p.5 |
| **FC-CROSS** Is this wall/fence crossable or uncrossable? (passable wall vs impassable wall; passable vs uncrossable fence; hedge) | every barrier line. Lidar height can pre-classify it (e.g. ≥1.5 m means probably uncrossable **[ISSprOM / external knowledge, verify]**), but a human confirms | p.4, p.10 #4 |
| **FC-GATE** Is the gate open or closed on race day? | OSM `barrier=gate` | p.9 #2 |
| **FC-PASSAGE** Is this narrow passage real and runnable? (widened on the map per R4) | any passage widened by generalisation, or any gap measured below about 1.6 m on the ground | p.10 #3 |
| **FC-STAIRS** Is the stair conspicuous, usable, does it lead somewhere? Spiral stairs | all `highway=steps`, especially those near building entrances | p.29-31 #36-39 |
| **FC-CANOPY** Canopy: runnable underneath? Over OB? A narrow gate portal? | all canopy polygons (e.g. LINZ/OSM `building=roof`, `covered=yes`) | p.12 #6, p.22 #23 |
| **FC-LEVELS** Multi-level structure: entries and exits, which level, how levels connect, steps up or down; bridge/underpass legality | OSM `bridge`, `tunnel`, `layer`, `level`, `parking=multi-storey/underground` | p.4, p.19-25 |
| **FC-TREES** Which trees are "large and conspicuous"? Is the area runnable (402 vs 404 vs white)? | auto-classified tree clusters | p.26 #29-30 |
| **FC-VEG** Vegetation runnability, hedges (uncrossable?) | lidar vegetation classes | p.18 #16 (hedges as enclosures) |
| **FC-SIDEWALK** Is the street "heavy traffic" so that sidewalks need edges? | R32 | p.32 #41 |
| **FC-BUILDING-DETAIL** Do outcrops exist at ground level or only on the roof? (LINZ outlines are roof-based) | R15 simplification candidates | p.13 #8 |
| **FC-STEP-EDGE** Does the kerb/edge (501.1) matter for navigation? | R32 | p.32 #41 |
| **FC-COMPLEX** Complex areas: test print at 1:4000 and review with an "opponent" (elite runner or experienced mapper) and the course setter | auto-detect high symbol density per cm² | p.5 |
| **FC-OOB-TEMP** The map may change shortly before the event: closures, construction, taped levels | n/a (organiser) | p.4 |

---

## 4. Generalisation and legibility rules (consolidated)

**Principles, p.5 ("in a nutshell"):**
- **Selective:** map only important objects. Map unique objects, passages and **all** barriers. Do not map small frequent objects. Do not map private yards or internal garden fences. Inside OB, map only big houses, big water and railways.
- **Graphical:** *simplification* (straighten curls, remove jagged lines, simplify shapes), *shifting* (symbols must not overlap or touch and must keep gaps), *enlargement* ("especially the passages!!"), and established practices (map the main running level; the base of the building decides, not its height; upper level in detail, lower level only schematic).
- **Legibility:** use the correct symbol sizes for the scale. Strictly respect minimum areas and lengths. Keep the minimum gaps. Draw cleanly and precisely.
- **Harmonisation:** generalise consistently across the whole map, even with several mappers (p.4). For mapgen this means using global, not per-tile, thresholds.
- Prefer **area symbols over many point symbols** (e.g. scattered-tree area instead of individual trees, p.4).

**Numbers:**
| Rule | Value | Ground at 1:4000 |
|---|---|---|
| Min gap, same colour | 0.15 mm | 0.6 m |
| Min passage between uncrossable symbols | 0.4 mm | 1.6 m |
| Min stair step spacing | 0.4 mm | 1.6 m |
| Min stair steps | 3 | - |
| Short dashed path | at least 2-3 dashes | - |
| Underpass hatch angle | 45° to the underpass direction | - |
| Max mapped levels | 2 | - |

**Exaggeration:** widen passages, streets and stairways by shrinking buildings and OB areas (#3). Widen footpaths to the minimum (#4, #5). Lengthen short walls and gates along buildings (#17). Lengthen stairs to 3 steps (#37).

**Omission (when to leave things out):** building outcrops and backyard detail (#8), boundaries between buildings (#9), inner courtyards (#10), everything inside 520 except big buildings, rail, water and prominent trees (#11-13), closed gates (#2), narrow canopies in gates (#6), entrance walls to underpasses (#28), minor and entrance stairs (#36-37), central railings (#37), lower-level steps (#25), unnecessary 501.1 in traffic-free paved areas (#41), parking cellars and 512.3 (#26), shark teeth on high bridges (#20), the tall fence behind shark teeth (#46), parking-cellar entrances (#22).

**Contours in urban areas:** generalise broadly and smooth (#32-33). Cross streets at right angles, straightened (#32, #34). No knolls or depressions on streets (#32). Cut at stairs (#34-35). Remove them on surfaces that appear flat (#34). Totally simplify them on invisible or unreachable surfaces (#34). Keep the colour order (#32). On steep paved paths, the path edges must render above the contours (#45). The document gives **no contour interval**. ISSprOM 2019-2 specifies **2 m** (2.5 m is also allowed in some cases) **[ISSprOM / external knowledge, verify]**.

**Line-drawing detail:** junctions on the centre of a dash (#42). No tags or dash points on sharp corners; use corner points (#43-44). Paths must not end in another path's gap (#18).

---

## 5. Colour, print and layout guidance

The document says little here. What it **does** say:
- **Make a test print at 1:4000** to assess legibility before finalising (p.5). The map must be legible at running speed and in different weather and light conditions (p.5).
- **Colour-blind runners:** 100% yellow and olive green (520) are hard to tell apart. Hence the mandatory 520 outline (#15). White gaps through 520 give the best contrast (#7).
- **Colour order** must follow the specification (#32).
- 533 can be combined with any background colour (#40).

**Not covered by this document** (take from ISSprOM 2019-2 **[ISSprOM / external knowledge, verify]**):
- Scale 1:4000. 1:3000 is permitted for some use (ISSprOM allows 1:3000 when 1:4000 is not suitable). Symbol sizes do **not** enlarge at 1:3000 under ISSprOM **[verify]**.
- Paper size (A3/A4), north lines (ISSprOM sprint maps have no mandatory north-line spacing like ISOM's 30 mm; check the spec), legend and map frame are not discussed here.
- The document examples were drawn in **OCAD** (it mentions the OCAD 2018+ legibility checker). OpenOrienteering Mapper has no equivalent built-in checker, so mapgen needs its own gap/passage checker (R1, R2).

---

## 6. Conflicts with, or additions to, plain ISSprOM 2019-2

The document claims to build on ISSprOM and not to contradict it. Practically, it **adds** these interpretations:

1. **533 Area with obstacles** goes on any background. The ISSprOM illustration and its §3.5 diagram imply white; the document says that implication is wrong (#40). **This is a correction/clarification of ISSprOM.**
2. **520 must always have a boundary line**, even where the ground has no visible border (#15). Stronger than the specification text **[unsure whether ISSprOM already says this explicitly]**.
3. **Enclosed areas become 520** (#16) and **private yards are never mapped, even with an open gate** (p.5).
4. **Borders along 520 may be omitted entirely** ("pure style", #11, #14). This is in tension with #15 (the 520 must be surrounded by an outline). Read together: drop the *fence symbols*, but keep a simple 520 outline. **[unsure, interpretation]**
5. **Spiral or dead-end stairs, and conspicuous entrance stairs, drawn as 520** (#36, #38, #39). This is a new use of 520 as a simplified footprint for features.
6. **Shark teeth only where the area underneath is runnable.** Never use them for road tunnels into OB or parking cellars (#22, #27). Bridges over OB use a wall symbol.
7. **Canopies can represent OB walkways or bridges** (#21). The canopy outline is used over olive green (#23).
8. **512.3 hatch at 45° to the underpass direction** (#46).
9. **Cut the upper railway over underpasses** (#19).
10. **Using 501.1 as the side lines of paved footpaths on steep slopes**, so that they draw above the contours (#45).
11. **Very short indistinct paths should become a normal path with 2-3 dashes**. This goes beyond the minimum lengths in ISSprOM (#18).
12. **Paths through 520:** permitted paths need a white (preferred) or yellow gap. Forbidden paths are not drawn (#7).
13. **Building merge / no internal boundaries / courtyards removed** (#9, #10). These are generalisation conventions, not specification rules.

**Document inconsistencies to note:**
- p.9 #1 reads "Obeying these rules is detrimental to the clarity and legibility". This is almost certainly a typo for "*Dis*obeying" **[unsure, typo inferred]**.
- The terminology (p.8) defines shark teeth = **512.1 Bridge or tunnel entrance**. #20 (p.20) calls **512.2** "Bridge or tunnel entrance", and #22 calls 512.2 "underpass marking". Verify the codes against the ISSprOM 2019-2 text before hard-coding them **[unsure]**.
- #19 refers to "white stripes (512.3)" and #26 to "512.3 area passable at two levels". These are consistent with each other.

---

## mapgen implications (short)

- Build a **legibility checker** (0.15 mm same-colour gap, 0.4 mm passage, 0.4 mm step spacing, symbol overlap, shark-teeth overlap) and run it as a validation pass on the final geometry. OOM does not provide one.
- **Default to omission:** strip detail inside 520, merge buildings, fill courtyards, drop minor stairs, canopies and street furniture. Raw LINZ/OSM imported "as-is" is the exact anti-pattern the document shows in #5 and #13.
- **Sprint contour mode:** heavy smoothing, perpendicular street crossings, clipping at buildings, 520 and stairs, and suppression on flat paved areas.
- Every 520, barrier, gate, stair, canopy and multi-level feature gets a **field-check flag**. Crossability and access are organiser decisions, not data.

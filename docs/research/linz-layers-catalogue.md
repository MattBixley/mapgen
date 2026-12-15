# LINZ vector layers for orienteering maps: catalogue and selection

Checked 2026-12-15. Builds on `docs/research/linz_vector_layers.md` (sprint
focus, Dunedin campus and Cromwell). This page covers forest and rural maps,
with Waikaia (Southland) as the test area, and above all water.

What mapgen does today:

- `config/lds_layers.yaml` fetches 101290 buildings (drawn as 521) and three
  mapping aids that are never drawn: 122657 property, 105588 facilities,
  53564 reserves.
- `config/topo50_layers.yaml` lists 141 Topo50 layers. `mapgen topo50`
  exports them as shapefiles for reference. No rule in `rules/isom2017.yaml`
  or `rules/issprom2019.yaml` draws any of them.
- Water on forest maps comes only from OSM (`waterway=*`, `natural=water`,
  `natural=wetland`; streams 305, ditches/drains 306) and lidar. At Waikaia the OSM cache has **no water at
  all**: 3 road lines and 4 vegetation polygons. Topo50 has 5 stream lines
  (1.57 km) inside the frame.

Licence: every LDS layer below is **CC BY 4.0**, EPSG:2193, unless marked.
Credit line: "Sourced from the LINZ Data Service and licensed for reuse under
CC BY 4.0."

Accuracy: Topo50 is captured for 1:50,000 and LINZ quotes about ±22 m. At
1:10,000 that is 2.2 mm on paper, at 1:15,000 1.5 mm. Good enough to say
*that* a stream, swamp or fence exists, not exactly *where*. Every Topo50
feature should be snapped to lidar (valley lines, canopy, slope) or drawn
with a field-check flag.

Waikaia counts: WFS GetFeature on the area frame
[1294409, 4953328, 1295038, 4954040] (629 x 712 m, 44.8 ha) and on the
frame plus 1 km each side (2.6 x 2.7 km). Shown as **buffer / frame**.
"0" means none in the 1 km buffer. Queried 2026-12-15.

## 1. Recommended selection

There is no LINZ hydro product finer than Topo50 for inland water. The best
water source for a 1:10,000 forest map is a lidar flow network built from
the 1 m DEM mapgen already has, with Topo50 lines used to decide which flow
lines are real streams and to carry names. Until that exists, the Topo50
layers below are the most useful additions.

| # | Layer | LDS id | ISOM 2017-2 symbol | Role | Waikaia (buffer / frame) | Why |
|---|---|---|---|---|---:|---|
| 1 | NZ River Centrelines (Topo, 1:50k) | 50327 | 305 small crossable watercourse; 304 if named or next to a 50328 polygon | draw, flag "check width / crossable" | 36 / 5 (1.57 km) | Only stream source at Waikaia; OSM has none |
| 2 | NZ River Polygons (Topo, 1:50k) | 50328 | 301 uncrossable water (or 302 shallow, flag) | draw | 1 / 0 (Waikaia River) | Wide rivers, braided beds |
| 3 | NZ Lake Polygons (Topo, 1:50k) | 50293 | 301 | draw | 0 / 0 | Standard water body |
| 4 | NZ Pond Polygons (Topo, 1:50k) | 50310 | 302 shallow body of water; 303 waterhole if < ~10 m | draw, flag | 0 / 0 | Farm ponds, stock ponds |
| 5 | NZ Drain Centrelines (Topo, 1:50k) | 50262 | 306 minor water channel (matches the OSM drain rule; 305 if wide) | draw | 0 / 0 | Farm drains on Southland plains; 40,532 nationally |
| 6 | NZ Water Race Centrelines (Topo, 1:50k) | 50369 | 306 minor water channel (305 if running) | draw, flag | 0 / 0 | Gold-era and irrigation races, common in Otago/Southland |
| 7 | NZ Swamp Polygons (Topo, 1:50k) | 50359 | 308 marsh (310 indistinct, 307 uncrossable: flag) | draw, flag | 0 / 0 | Wetland is a major runnability feature |
| 8 | NZ Spring Points (Topo, 1:50k) | 50356 | 312 spring | draw | 0 / 0 | Direct ISOM match |
| 9 | Waterfall points / centrelines / edges (Topo, 1:50k) | 50372 / 50370 / 50371 | 201 impassable cliff across the stream, or 313 prominent water feature | flag only | 0 / 0 | No ISOM waterfall symbol; worth a control-site check |
| 10 | NZ Dam Centrelines + Weir Centrelines + Ford Points (Topo, 1:50k) | 50260 / 50374 / 50275 | dam 105 earth wall or 515 impassable wall; weir 513 wall; ford 519 crossing point (or none) | flag only | 0 / 0 | Crossing points on watercourses matter for route choice |
| 11 | NZ Track Centrelines (Topo, 1:50k) | 50364 | 504 vehicle track (`track_use=vehicle`), 505 footpath (`foot`) | draw where OSM has no path within ~25 m | 6 / 1 (552 m) | Farm and forestry tracks missing from OSM |
| 12 | NZ Fence Centrelines (Topo, 1:50k) | 50268 | 516 fence | flag "fence here?" + template | 3 / 0 | Rural fences, often absent from OSM; position too rough to draw blind |
| 13 | NZ Powerline Centrelines + Pylon Points (Topo, 1:50k) | 50311 / 50313 | 510 power line; 511 major power line where pylons | draw | 2 / 0 ; 0 / 0 | Good linear handrail, rarely in OSM in rural areas |
| 14 | NZ Dredge Tailing Centrelines + Shaft Points + Mine Points (Topo, 1:50k) | 50264 / 50340 / 50300 | tailings 114 very broken ground (area around line); shaft 112 pit or 520 (danger, flag); mine 203.2 | flag only | 0 / 0 | Old goldfields around Waikaia and Central Otago; shafts are a safety issue |
| 15 | LINZ Managed Crown Property | 53358 | none (report) | access flag: "Crown pastoral / LINZ land, permission from LINZ and lessee" | 4 / 3 (23 ha of 44.8 ha) | Explains who to ask; complements 122657 property |

Also worth a look but not top 15:

- **NZ Native / Exotic / Scrub Polygons (50306 / 50267 / 50339)**: 405
  forest, 405 + flag "plantation rows?", 406/408 scrub. Use only as a hint
  where lidar canopy is missing. Native covers 41.8 ha of the 44.8 ha
  Waikaia frame (lidar nDSM already says that).
- **NZ Primary Hydro Parcels (50771)**: legal riverbed parcels. Template only;
  a good cross-check for where a river polygon should be (2 / 1 at Waikaia).
- **NZ River Name Lines (Pilot) (103632)**: same geometry as 50327 (36 / 5 at
  Waikaia, identical) plus `name` and `river_section_id`. Use 50327 and take
  names from 50280 instead; the pilot dates from 2019 and LINZ says it is
  unlikely to be updated.
- **NZ Cliff Edges (50257)**: 201 flag. Lidar cliff detection in `terrain`
  is better; use Topo50 only as a "cliff missed?" cross-check.

Suggested `config/lds_layers.yaml` additions (not applied):

```yaml
  - {id: 50327, name: streams}
  - {id: 50328, name: river_areas}
  - {id: 50293, name: lakes}
  - {id: 50310, name: ponds}
  - {id: 50262, name: drains}
  - {id: 50369, name: water_races}
  - {id: 50359, name: swamps}
  - {id: 50356, name: springs}
  - {id: 50372, name: waterfall_points}
  - {id: 50370, name: waterfall_lines}
  - {id: 50260, name: dams}
  - {id: 50275, name: fords}
  - {id: 50364, name: tracks, columns: [track_use, track_type, name]}
  - {id: 50268, name: fences}
  - {id: 50311, name: powerlines}
  - {id: 50313, name: pylons}
  - {id: 50264, name: tailings}
  - {id: 50340, name: shafts}
  - {id: 53358, name: crown_land, columns: [land_use, administered_under, purpose]}
```

Each needs a rule in `rules/isom2017.yaml` (`source: lds, layer: <name>`) and
a `symbol: null` rule in `rules/issprom2019.yaml` unless the sprint map wants
it. Topo50 fields are thin: most layers carry only `t50_fid` and sometimes
`name`, so the symbol choice (304 vs 305, 308 vs 307) cannot come from the
data. Those choices need lidar (channel width from the DEM) or a field flag.

## 2. Full catalogue

Columns: **Used** = what mapgen does with it now (`drawn`, `aid` = fetched but
not drawn, `export` = in `mapgen topo50` shapefile export only, `-` = not
fetched). **Rec** = yes / maybe / no. Waikaia = buffer / frame.

All Topo50 layers: "NZ <Thing> (Topo, 1:50k)", re-published 2026-09-30,
±22 m. Topo250 (501xx, 1:250k, ±125 m) exists for about 50 of the same
themes; it is a generalised subset of Topo50 and never worth using at
1:10,000. The 1:500k series is marked "(Deprecated)".

### 2.1 Hydro (water)

| Layer | LDS id | Geom | Used | ISOM 2017-2 | ISSprOM 2019 | Waikaia | Rec | Reason |
|---|---|---|---|---|---|---:|---|---|
| River Centrelines | 50327 | line | export | 305 / 304 | 305 / 304 | 36 / 5 | **yes** | Only stream data at Waikaia |
| River Polygons | 50328 | polygon | export | 301 / 302 | 301 / 302 | 1 / 0 | **yes** | Wide rivers |
| Lake Polygons | 50293 | polygon | export | 301 | 301 | 0 | **yes** | |
| Pond Polygons | 50310 | polygon | export | 302 / 303 | 302 | 0 | **yes** | Farm ponds |
| Reservoir Polygons | 50324 | polygon | export | 301 | 301 | 0 | yes | Same as lake |
| Lagoon Polygons | 50292 | polygon | export | 301 / 302 | 301 | 0 | maybe | Mostly coastal |
| Drain Centrelines | 50262 | line | export | 306 / 305 | 306 | 0 | **yes** | Farm drains |
| Canal Centrelines / Polygons | 50250 / 50251 | line / polygon | export | 304 / 301 | 304 / 301 | 0 | yes | Irrigation canals (Canterbury, Otago) |
| Water Race Centrelines | 50369 | line | export | 306 / 305 | 306 | 0 | **yes** | Gold-era and stock races |
| Flume Centrelines | 50273 | line | export | 528 prominent line feature | 528 | 0 | maybe | Raised water channel; rare |
| Siphon Points / Polygons | 50346 / 50347 | point / polygon | export | none | none | 0 | no | Underground |
| Swamp Polygons | 50359 | polygon | export | 308 / 307 / 310 | 308 | 0 | **yes** | Marsh |
| Swamp Points | 50358 | point | export | 308.1 marsh minimum size, flag | 308 | 0 | maybe | Small swamps; flag |
| Spring Points | 50356 | point | export | 312 | 312 | 0 | **yes** | |
| Well Points | 50375 | point | export | 311 | 311 | 0 | yes | Rare outside towns |
| Soakhole Points | 50353 | point | export | 111 small depression or 303 waterhole | 111 | 0 | maybe | Karst country only |
| Waterfall Points | 50372 | point | export | 313 or 201 | n/a | 0 | **yes** (flag) | No ISOM waterfall symbol |
| Waterfall Centrelines / Edges / Polygons | 50370 / 50371 / 50373 | line / line / polygon | export | 201 / 202 | n/a | 0 | yes (flag) | Larger falls |
| Rapid Centrelines / Polygons | 50320 / 50321 | line / polygon | export | none (watercourse continues) | none | 0 | no | Kayak information |
| Dam Centrelines | 50260 | line | export | 105 earth wall / 515 | 105 / 515 | 0 | **yes** (flag) | Crossing point, often a farm dam bank |
| Weir Centrelines | 50374 | line | export | 513 wall | 513 | 0 | yes (flag) | |
| Spillway Edges | 50354 | line | export | 201 / 104 | 201 | 0 | maybe | With dams |
| Floodgate Points | 50272 | point | export | 531 | 531 | 0 | no | Rarely relevant |
| Ford Points | 50275 | point | export | 519 crossing point / flag | 519 | 0 | **yes** (flag) | Where tracks cross streams |
| Island Polygons | 50288 | polygon | export | (hole in 301) | same | 0 | maybe | Islands in lakes and rivers |
| Coastlines / Coastlines and Islands Polygons | 50258 / 51153 | line / polygon | export | 301 bank line | 301 | 0 / 1 (South Island) | no | OSM and MHWS better |
| NZ Coastline - Mean High Water Springs (line / polygon) | 124388 / 124391 | line / polygon | - | 301 bank line | 301 | 0 | maybe | Lidar-derived, first published 2026; only for coastal maps |
| Mud / Shoal / Reef / Mangrove Polygons | 50305 / 50343 / 50323 / 50296 | polygon | export | 310 / 213 / 214 / 410 | same | 0 | no | Coastal |
| NZ River Name Lines (Pilot) | 103632 | line | - | labels only | labels | 36 / 5 | maybe | = 50327 + names; 2019 pilot, not maintained |
| NZ River Name Polygons (Pilot) | 103631 | polygon | - | labels only | labels | 1 / 0 | no | = 50328 + names |
| NZ Primary Hydro Parcels | 50771 | multipolygon | - | template | template | 2 / 1 | maybe | Legal riverbed; cross-checks river polygons |
| Topo250 River Centrelines / Polygons, Lake, Pond, Swamp | 50182 / 50183 / 50168 / 50176 / 50193 | line / polygon | - | - | - | 9 / 1 (river) | no | Generalised subset of Topo50 |
| "(Hydro, 1:4k-1:22k)" etc. chart layers (River polyline 50728, Water turbulence, Dam polyline 53535 ...) | 50xxx | various | - | - | - | 0 | no | Nautical charts, coast and harbours only |

### 2.2 Vegetation

| Layer | LDS id | Geom | Used | ISOM 2017-2 | ISSprOM 2019 | Waikaia | Rec | Reason |
|---|---|---|---|---|---|---:|---|---|
| Native Polygons | 50306 | polygon | export | 405 (hint) | 405 | 2 / 1 (41.8 ha) | maybe | Lidar nDSM already decides canopy |
| Exotic Polygons | 50267 | polygon | export | 405 + flag "plantation rows / felled?" | 405 | 0 | maybe | Forestry blocks change fast; Topo50 lags felling |
| Scrub Polygons | 50339 | polygon | export | 406 / 408 / 410 + flag | 406 | 9 / 1 | maybe | Runnability unknown; flag only |
| Scattered Scrub Polygons | 50337 | polygon | export | 404 / 404.1 | 404 | 4 / 0 | maybe | Hint only |
| Shelter Belt Centrelines | 50341 | line | export | 410.4 fight, minimum width, or 416 boundary + 405 strip | 410.4 | 0 | maybe | Farm shelter belts are strong features; position rough |
| Tree Points | 50365 | point | export | 417 / 418 | 418 | 24 / 2 | no | Cartographic symbols, not real trees (37-112 m off in earlier test) |
| Orchard Polygons | 50307 | polygon | export | 413 | 413 | 0 | maybe | Hint; OSM usually has it |
| Vineyard Polygons | 50367 | polygon | export | 414 | 414 | 0 | maybe | Central Otago maps |
| Mangrove Polygons | 50296 | polygon | export | 410 | 410 | 0 | no | North Island coast |
| Golf Course / Sportsfield / Showground Polygons | 50281 / 50355 / 50344 | polygon | export | 401 / 520 | 401 | 0 | no | OSM better |
| Topo250 Native / Exotic | 50174 / 50163 | polygon | - | - | - | 2 / 1 | no | Generalised |
| Vegetation polygon (Hydro chart) | 50757 etc. | polygon | - | - | - | 0 | no | Chart data |

### 2.3 Landform and rock

| Layer | LDS id | Geom | Used | ISOM 2017-2 | ISSprOM 2019 | Waikaia | Rec | Reason |
|---|---|---|---|---|---|---:|---|---|
| Cliff Edges | 50257 | line | export | 201 / 202 (flag) | 201 | 0 | maybe | Lidar cliffs better; cross-check only |
| Cutting Edges | 50259 | line | export | 104 earth bank | 104 | 0 | maybe | Road and rail cuttings |
| Embankment Centrelines | 50266 | line | export | 104 / 105 | 104 | 0 | maybe | Lidar shows them |
| Slip Edges | 50350 | line | export | 104 / 201 flag | n/a | 0 | maybe | Hill country slips |
| Rock Polygons | 50332 | polygon | export | 214 bare rock | 214 | 0 | maybe | Alpine / tor country |
| Rock Points | 50331 | point | export | 206 gigantic boulder | 206 | 0 | maybe | |
| Rock Outcrop Points | 50330 | point | export | 206 / 214 | 206 | 0 | maybe | Central Otago schist tors |
| Scree Polygons | 50338 | polygon | export | 210 / 211 / 212 stony ground | n/a | 0 | maybe | Alpine |
| Shingle Polygons | 50342 | polygon | export | 213 / 210 | 213 | 0 | maybe | Riverbeds |
| Sand Polygons | 50335 | polygon | export | 213 sandy ground | 213 | 0 | maybe | Dunes |
| Moraine / Moraine Wall Polygons | 50303 / 50304 | polygon | export | 113 broken ground / 105 | n/a | 0 | no | Alpine; lidar does better |
| Cave Points | 50253 | point | export | 203.2 | 203.2 | 0 | yes (flag) | Safety and feature |
| Sinkhole Points | 50345 | point | export | 111 / 112 | 111 | 0 | yes | Karst; easy match |
| Saddle Points | 50334 | point | export | none | none | 0 | no | Contours show it |
| Height Points | 50284 | point | export | none (ISOM has no spot height) | none | 2 / 0 | no | Lidar elevation better |
| Contours | 50768 | line | - | none | none | 109 / 5 | no | 20 m interval; lidar contours used |
| Snow / Ice Polygons | 50352 / 50287 | polygon | export | none | none | 0 | no | |
| Fumarole / Geo Bore Points | 50276 / 50279 | point | export | 531 | 531 | 0 | no | Thermal areas only |

### 2.4 Transport

| Layer | LDS id | Geom | Used | ISOM 2017-2 | ISSprOM 2019 | Waikaia | Rec | Reason |
|---|---|---|---|---|---|---:|---|---|
| Track Centrelines | 50364 | line | export | 504 / 505 | 505.2 | 6 / 1 | **yes** | Farm and forestry tracks; has `track_use` |
| Road Centrelines | 50329 | line | export | 503 / 502 | 501.x | 3 / 2 | no | OSM better; has `surface`, `lane_count` |
| NZ Addresses: Road Sections | 123109 | line | - | none | none | 4 / 2 | no | Addressing lines, not road edges |
| Bridge Centrelines | 50244 | line | export | 512 | 512 | 1 / 1 | yes | Bridges matter for stream crossings |
| Tunnel Centrelines | 50366 | line | export | 512 | 512 | 0 | maybe | |
| Railway Centrelines (Topo) / NZ Railway Centre Lines | 50319 / 50781 | line | export / - | 509 | 509.1 | 0 | maybe | OSM usually complete |
| Ford Points | 50275 | point | export | see 2.1 | | 0 | yes | |
| Gate Points | 50278 | point | export | 519 crossing point | 519 | 0 | maybe | Sparse in Topo50 |
| Ladder Centrelines / Points | 50290 / 50291 | line / point | export | 519 / 532 | 532 | 0 | maybe | Stiles on DOC tracks |
| Walkwire Centrelines | 50368 | line | export | 512.2 footbridge | 512.2 | 0 | maybe | Backcountry crossings |
| Cableway / Ski Lift / Ski Tow Centrelines | 50248 / 50249 / 50348 / 50349 | line | export | 510 | 510 | 0 | maybe | |
| Airport / Runway / Helipad | 50237 / 50333 / 50285 | polygon / point | export | 401 / 501.1 | 501 | 0 | no | |
| Boat Ramp / Slipway / Wharf / Ferry / Breakwater | 50241 / 50351 / 50376-7 / 50269 / 50243 | line | export | 501.1 / 513 | same | 0 | no | Coastal |

### 2.5 Structures

| Layer | LDS id | Geom | Used | ISOM 2017-2 | ISSprOM 2019 | Waikaia | Rec | Reason |
|---|---|---|---|---|---|---:|---|---|
| NZ Building Outlines | 101290 | polygon | **drawn** (521) | 521 | 521 | 1 / 0 | already | |
| NZ Building Outlines (All Sources) | 101292 | polygon | - | - | - | - | no | Includes Removed outlines |
| Building Points / Polygons (Topo) | 50245 / 50246 | point / polygon | export | 521 | - | 0 | no | Generalised; 101290 better |
| Fence Centrelines | 50268 | line | export | 516 | 516 | 3 / 0 | **yes** (flag) | Rural fences |
| Stockyard Points | 50357 | point | export | 516 enclosure / 531 flag | n/a | 0 | yes (flag) | Farm landmark, good control site |
| Powerline Centrelines | 50311 | line | export | 510 / 511 | 510 | 2 / 0 | **yes** | |
| Pylon Points | 50313 | point | export | 511.2 large carrying masts | 511 | 0 | yes | |
| Telephone Centrelines | 50362 | line | export | 510 | 510 | 0 | maybe | Mostly removed overhead lines |
| Pipeline Centrelines | 50309 | line | export | 528 / 529 prominent line feature | 528 | 0 | maybe | No ISOM pipeline symbol; only above-ground ones matter |
| Tank Points / Polygons | 50360 / 50361 | point / polygon | export | 311 water tank / 521 | 311 | 0 | yes | Farm water tanks |
| Windmill Points | 50378 | point | export | 524 / 525 | 524 | 0 | yes | Farm landmark |
| Mast / Tower / Chimney / Radar Dome / Satellite Station | 50299 / 50363 / 50256 / 50317 / 50336 | point | export | 524 high tower / 525 small tower | 524 | 0 | yes | |
| Monument / Historic Site / Grave / Pa / Redoubt | 50302 / 50286 / 50282 / 50308 / 50322 | point | export | 526 / 530 / 531, flag | same | 0 | maybe | Pa sites are earthworks (lidar) |
| Mine Points / Polygons / Shaft Points | 50300 / 50301 / 50340 | point / polygon | export | 203.2 / 112 / 520 | n/a | 0 | **yes** (flag) | Goldfield safety |
| Dredge Tailing Centrelines | 50264 | line | export | 114 very broken ground | n/a | 0 | **yes** (flag) | Waikaia valley and Otago tailings |
| Dredge Points | 50263 | point | export | 531 | n/a | 0 | maybe | |
| Gravel Pit / Quarry / Pumice Pit / Landfill | 50283 / 50314 / 50312 / 50294 | polygon | export | 213 / 214 + 201 edge, 520 if active | same | 0 | maybe | Flag "active? out of bounds?" |
| Cemetery Points / Polygons | 50254 / 50255 | point / polygon | export | 520 | 520 | 0 | no | OSM better |
| Racetrack / Rifle Range Polygons | 50316 / 50326 | polygon | export | 520 (rifle range danger) | 520 | 0 | maybe | Rifle range = safety flag |
| Residential Area Polygons | 50325 | polygon | export | 520 hint | - | 0 | no | |
| Trig Points | 103476 | point | export | 531 / 526 | 531 | 0 | maybe | Hill-top landmark |
| Bivouac Points | 50239 | point | export | 521 | 521 | 0 | maybe | DOC huts |
| Beacon / Buoy / Wreck / Flare / Gas Valve / Fish Farm / Marine Farm / Boom / Dry Dock | various | various | export | - | - | 0 | no | Marine or industrial |

### 2.6 Property, admin and names

| Layer | LDS id | Geom | Used | ISOM 2017-2 | ISSprOM 2019 | Waikaia | Rec | Reason |
|---|---|---|---|---|---|---:|---|---|
| NZ Property Boundaries | 122657 | multipolygon | **aid** | template / private flag | same | 20 / 6 | already | |
| Protected Areas (DOC data on LDS) | 53564 | multipolygon | **aid** | report | report | 3 / 2 | already | Waikaia: Marginal Strip - Waikaia River; Conservation Areas Whitecoomb Creek and Waikaiā Forest |
| NZ Facilities | 105588 | multipolygon | **aid** | report | report | 1 / 0 | already | |
| LINZ Managed Crown Property | 53358 | multipolygon | - | report | report | 4 / 3 | **yes** (flag) | `administered_under = Pastoral Legislation` at Waikaia: Crown pastoral lease, access needs LINZ + lessee |
| NZ Primary Parcels | 50772 | multipolygon | - | template | template | 18 / 8 | maybe | `parcel_intent` Road/Hydro/DCDB; State Forest and Crown Land blocks at Waikaia; road parcels show paper roads |
| NZ Primary Road Parcels | 50796 | multipolygon | - | template | template | 9 / 3 | maybe | Unformed legal roads = public access routes |
| NZ Primary Hydro Parcels | 50771 | multipolygon | - | template | template | 2 / 1 | maybe | See 2.1 |
| NZ Property Untitled Land (pilot) | 120944 | multipolygon | - | report | report | 7 / 5 | no | 43.1 ha of frame; says little about access |
| NZ Property Titles / Unit of Property / Parcels (all) | 50804 / 113968 / 51571 | multipolygon | - | - | - | - | no | Covered by 122657 |
| NZ Addresses | 123113 | point | - | flag support | flag support | 1 / 0 | no (forest) | Occupied dwellings near the map |
| NZ Geographic Names (Topo, 1:50k) | 50280 | point | export | map text | map text | 1 / 0 (Whitecoomb Creek) | maybe | Names for streams, hills, map title |
| NZ Place Names (NZGB): points / lines / polygons | 51681 / 52423 / 52424 | point / line / polygon | - | map text | map text | lines 4 / 1, polygons 11 / 2 | maybe | Official names and macrons; lines and polygons include huge regions (Southland Region, Bounty Trough) so filter by size |
| Tangata Whenua Place Names | 117263 | point | - | map text | map text | - | maybe | Te reo names for event naming |
| NZ Suburbs and Localities | 113764 | polygon | - | none | none | - | no | |
| Descriptive Texts (Topo) | 50261 | point | export | none | none | 0 | no | Cartographic labels |

### 2.7 Elevation (raster, for completeness)

| Layer | LDS id | Used | Note |
|---|---|---|---|
| New Zealand LiDAR 1m DEM / DSM | 121859 / 122082 | yes (via elevation / lidar fetch) | Waikaia uses OpenTopography NZ21_South point cloud |
| Southland LiDAR 1m DEM (2020-2024) | 113172 | covered by 121859 | |
| NZ 8m DEM (2012) | 51768 | no | Too coarse |

### 2.8 Other (non-LINZ) official sources, same themes

| Source | Publisher | Licence | What | Rec |
|---|---|---|---|---|
| LCDB v5 (Land Cover Database, 2018/19 classes) | Manaaki Whenua (LRIS portal) | CC BY 4.0 | National land cover polygons, ~1 ha minimum mapping unit; classes like Exotic Forest, Indigenous Forest, Manuka/Kanuka, Low Producing Grassland, Herbaceous Freshwater Vegetation | maybe: better classes than Topo50 (separates manuka scrub, tussock, wetland), still coarse |
| REC2 river network (River Environment Classification v2) | MfE / NIWA (data.govt.nz, LRIS) | CC BY 4.0 | DEM-derived national stream network with Strahler order and flow; coarser DEM than lidar | maybe: stream order helps pick 304 vs 305 vs 306, geometry coarser than Topo50 |
| Digital River Network 3 / NZWaM Hydro-Geofabric | NIWA, now Earth Sciences NZ | not stated | Lidar + 8 m hybrid DEM network, ~7x finer than REC2 | watch: no public download found |
| DOC Public Conservation Land, DOC Tracks, DOC Huts | DOC open data (doc-deptconservation.opendata.arcgis.com) | CC BY 4.0 | Conservation land boundaries; walking tracks better than Topo50 tracks | maybe: DOC Tracks for 505/506 in public forest |
| Environment Southland open data | Environment Southland ArcGIS Hub | varies | Drains, wetlands, consented water takes | maybe: check per area |

## 3. Surprises and notes

- **No large-scale inland hydro from LINZ.** The only "(Hydro, 1:4k)"
  layers are nautical-chart data. The River Name pilot (103631/103632) is a
  2019 pilot re-using Topo50 geometry and is not maintained. LINZ's 2025/26
  data improvement plan names coastline (MHWS) and a marine basemap, not a
  river network.
- **1:500k Topo layers are deprecated** (marked "(Deprecated)", 2025-11-25).
  Topo250 is current but has nothing Topo50 lacks.
- **OSM is empty for water at Waikaia**, so Topo50 streams are the only water
  input today. 1.57 km of Whitecoomb Creek tributaries cross the frame.
- **Topo50 attributes are thin.** Streams have no width, swamps no
  crossability, fences no type. Symbol choice needs lidar or field check.
- **Crown pastoral land** (53358) covers 23 of 44.8 ha of the Waikaia frame;
  it is the most useful extra for the private-land report on high-country
  maps.
- Place-name line and polygon layers return giant features (regions,
  ocean basins) for any rural bbox; filter by feature area before use.

## Sources

- LDS layer search API (keyless): `https://data.linz.govt.nz/services/api/v1.x/layers/?q=<term>`; details `.../layers/<id>/`
- LDS WFS (key in path, not shown): `https://data.linz.govt.nz/services;key=<redacted>/wfs`
- NZ River Centrelines (Topo, 1:50k): https://data.linz.govt.nz/layer/50327-nz-river-centrelines-topo-150k/
- Topo50 data dictionary: https://docs.topo.linz.govt.nz/data-dictionary/
- NZ River Name Lines (Pilot): https://data.linz.govt.nz/layer/103632-nz-river-name-lines-pilot/ and https://medium.com/on-location/new-pilot-datasets-for-river-names-df858a26de52
- LINZ Managed Crown Property: https://data.linz.govt.nz/layer/53358-linz-managed-crown-property/
- LINZ key datasets priority plan 2025/26: https://www.linz.govt.nz/sites/default/files/doc/Key%20datasets%20for%20resilience%20and%20climate%20change%20-%20Priority%20data%20improvement%20plan%202025_26.pdf
- NIWA NZWaM Hydro-Geofabric: https://niwa.co.nz/node/112935
- REC2 river network: https://environment.govt.nz/publications/national-river-digital-networks-and-the-river-environment-classification/
- LCDB v5: https://lris.scinfo.org.nz/layer/104400-lcdb-v50-land-cover-database-version-5-mainland-new-zealand/
- ISOM 2017-2 symbol codes: OOM 0.9.6 `symbol sets/10000/ISOM 2017-2_10000.omap`
- Earlier research: `docs/research/linz_vector_layers.md`

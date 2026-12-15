# Build performance review (2026-12-15)

Scope: where `mapgen build` spends its time, what was changed, what is left,
and whether moving hot code to a compiled language is worth it.

Machine: WSL2 on Windows, 14 cores, 15 GB RAM, Python 3.14, numpy 2,
shapely 2. The repo sits on `/mnt/c` (a Windows drive mounted through
drvfs); `/tmp` and `$HOME` are on the Linux ext4 disk.

Method. The stage table below comes from the timestamps in
`output/<area>/build.log`. Stage benchmarks ran directly on cached data
(`data/cache/<area>`). The bayfield before/after comparison is a whole
offline build: the cache was copied to the Linux disk, the network was
removed (`unshare -rn`), the LDS fetch was stubbed to return the cached
`lds.gpkg` (it otherwise always refetches), and cProfile was on. Pullauta and
the lidar grid were cached in both runs, so those builds measure everything
after the terrain stage.

## 1. Before: stage times from the build logs

Seconds between log lines. The "terrain" row covers pullauta, then `las2las`
decompression, then the lidar grid, then the water, intensity and roughness
templates. Bethunes and mac had pullauta and the grid cached.

| Stage | piggies | bayfield | obhs | mac | bethunes |
|---|---:|---:|---:|---:|---:|
| fetch (OSM, LDS, council, aerial, DEM) | 27 | 91 | 112 | 31 | 34 |
| lidar fetch + LAStools clip + `lasinfo` | 80 | 77 | 67 | 14 | 48 |
| terrain: pullauta + decompress + grid + templates | **1914** | 375 | 265 | 12 | 25 |
| landcover (DSM, NIR, NDVI) | 175 | 28 | 29 | 9 | 17 |
| classify + private land + lidar greens | 58 | 51 | 47 | 27 | 37 |
| merge landcover + add greens + shelterbelts | 30 | **185** | **150** | 74 | 22 |
| retaining walls + nDSM barriers | 8 | **411** | **385** | 88 | **178** |
| steep rock | 41 | **457** | **437** | 5 | 11 |
| clean + compliance | 2 | 10 | 16 | 8 | 3 |
| fill gaps | 5 | 14 | 22 | 13 | 9 |
| **total (log span)** | **2348** | **1699** | **1530** | **281** | **384** |

The piggies terrain row (1:10000 forest map, 129 M points, 664 MB LAZ, grid
4106 x 3978 cells) breaks down as follows. The timings come from
`pullauta.log`, plus the mtimes of `decompress.log` and the grid TIFs.

| piggies terrain step | s |
|---|---:|
| pullauta (single-file mode, one thread, work folder on drvfs) | 272 |
| `las2las` LAZ -> 3.9 GB LAS, written into the cache folder on drvfs | ~1290 |
| grid: two reads of the LAS on drvfs, numpy gridding, write two TIFs | ~320 |
| water, intensity and roughness templates | 24 |

The steep-rock times in the bayfield and obhs logs predate the earlier
`_along_edges` fix (local edge unions). On today's code, steep rock already
took 10 s on bayfield.

## 2. Changes, with before/after timings

Each change keeps outputs identical, or equivalent to within floating-point
noise. The differences are stated per item.

### 2.1 Lidar grid (`terrain/lidar_grid.py`)

| Change | Measurement | Before | After |
|---|---|---:|---:|
| `las2las` writes the temporary LAS to the system temp folder (new `scratch_dir`: `TMPDIR` if it has 12x the LAZ size free, otherwise the cache folder as before) | bethunes decompress, 42 M points | 175 s | 27 s |
| Reading that LAS back twice (two gridding passes) from Linux instead of drvfs | bethunes `grid_points` | 116 s | 55 s |
| Voxel thinning keeps a boolean occupancy array per height layer instead of collecting voxel ids for `np.unique` (which was 41 % of gridding) | | | |
| Counts are int64 `bincount`s added in place, with no float64 `astype` copy of a grid-sized array per call | | | |
| `fill_holes` runs its second `fillnodata` pass only if a filled cell is exactly 0 | bethunes `grid_points` (on Linux) | 54.8 s | 15.6 s |
| GeoTIFF writes use deflate with `num_threads=ALL_CPUS` (same codec, same size) | bethunes grid stack write | 10.5 s | 3.1 s |
| **All of the above** | **piggies `grid_lidar`, LAZ to cached TIFs, cache on drvfs** | **~1610 s** | **290 s** |

Outputs: all 12 bands of `lidar_1m.tif` and `lidar_05m.tif` are bit-identical
on piggies (old cache vs new run), and all 13 arrays are bit-identical on
bethunes.

An earlier variant shifted values so that a single `fillnodata` pass could
also find unreached cells. That moved the DEM by up to 6e-5 m, and
mm-quantised point heights on band edges then changed class (26 825 `below`
cells differed on bethunes). It was dropped in favour of the exact version
above.

Peak memory of the piggies grid step is 8.3 GB RSS. The fine-grid accumulators
(65 M cells x 8 bytes, four of them) and the 7-layer voxel occupancy (457 MB)
dominate. The chunk size (2-16 M points) made no difference: 17-21 s on
bethunes, so it stays at 4 M.

Caching: `lidar_grid.json` works. A rebuild with an unchanged `points.laz`
and parameters reads the TIFs in about 5 s (bayfield). The stamp is keyed on
file name, size, mtime, bounds and `GridParams`.

### 2.2 Pullauta and `lasinfo` (`terrain/pullauta.py`, `terrain/lastools.py`)

| Change | Measurement | Before | After |
|---|---|---:|---:|
| Pullauta runs in a scratch folder on the Linux disk; only its products (`.dxf .png .pgw .txt .ini`) are copied to `cache/<area>/terrain/pullauta` | bethunes pullauta | 130 s | 51 s (65 s including the copy) |
| | bethunes pullauta cache folder | 1.3 GB | 259 MB |
| The `lasinfo -cd` report is reused while `points.laz` keeps its size and mtime (`lasinfo.stamp.json`); it used to run on every build | bayfield / piggies | 19 s / ~78 s | ~0 s |

Outputs: contours, dot knolls, all vegetation and undergrowth rasters, and
all world files are byte-identical. Pullauta's cliff DXFs (`c2g`, `c3g`) and
its rendered `pullautus*.png` differ between any two pullauta runs on the
same input, including two plain runs outside mapgen. That is pullauta's own
nondeterminism. Mapgen only ever read the products, so the `.bin`, `.hmap`
and `.xyz` intermediates are no longer kept.

### 2.3 Vector stages (`terrain/barriers.py`, `terrain/rock.py`, `features/merge.py`)

| Change | bayfield stage | Before | After |
|---|---|---:|---:|
| `cliffs_to_retaining_walls` buffered one union of every building outline and wall (about 285 s in a single `buffer` call). It now unions and buffers only the edges near each cliff, through the STRtree helper that steep rock already used (now `barriers.along_edges`). | retaining walls + nDSM barriers | 318 s | 4 s |
| `add_greens` subtracted one union of every building, road and water area from each of 7160 greens. It now subtracts the union of the blockers each green intersects, and forest is cut the same way by nearby greens. | merge + greens + shelterbelts | 163 s | 49 s |
| `detect_shelterbelts` rasterizes and thins each candidate in its own window, not the whole grid. Duplicate zones are prepared and tested with `intersects` before the costly `intersection`. The same applies in `detect_barriers`. | (in the row above) | | |
| `zhang_suen` tests only the cells still set, so cost follows the mask rather than the grid. | sparse 8000 x 8000 mask, synthetic | 103 s | 2.0 s |
| `trace` builds its segments vectorised, in the same order with the same arithmetic. | 308 k skeleton cells, synthetic | 4.7 s | 2.2 s |
| **Whole offline build** (fetch cached, pullauta and grid cached, cProfile on) | **bayfield** | **580 s** | **156 s** |

The bayfield "after" build ran before the `lasinfo` cache existed, so a
build today saves a further ~19 s.

Outputs: the bayfield `.omap` keeps 6868 objects. Per symbol, the union of
before and after geometries has a symmetric difference below 1e-6 (m² for
areas, m for lines). Vertex order and ring start points differ, because a
difference against a local union is noded differently from one against the
global union. `zhang_suen` and `trace` give bit-identical results against
the old code on 90 random masks, including a rotated transform.

### 2.4 Estimated piggies build now

| Step | Before (log) | Now |
|---|---:|---:|
| clip + `lasinfo` (clip already cached) | 80 | ~2 (cached report) |
| pullauta | 272 | ~110 (2.5x as on bethunes; not measured on piggies) |
| decompress + grid + TIFs | ~1610 | 290 (measured) |
| other stages (barely affected on this area) | ~390 | ~370 |
| **total** | **2348** | **~770** |

Rebuilds with an unchanged cloud skip pullauta and the grid, and land near
6 minutes, most of it landcover (175 s on piggies, mainly DSM hole filling)
and fetches.

## 3. Remaining hot spots

From the bayfield "after" profile (156 s), plus piggies:

1. **`las2las` LAZ decoding**: 171 s on piggies, single-threaded and
   closed to tuning. The LAS it writes exists only to be read by numpy.
   See 4.1.
2. **Grid passes**: about 120 s on piggies. The time goes to numpy
   temporaries (index arithmetic, masks and `bincount`s over 129 M points,
   twice) and to memory traffic on 65 M-cell fine grids. See 4.2.
3. **DXF parsing in `read_terrain`**: 29 s on bayfield. ezdxf's tag loader
   (11 s) and `cluster_cliffs`/`cluster_labels` (12 s) dominate. A
   purpose-built reader for the few entity types pullauta writes
   (LWPOLYLINE/POLYLINE/POINT) would cut most of the 11 s in plain Python and
   numpy.
4. **Shelterbelts**: 18 s on bayfield. `_mostly_inside` still intersects
   candidates with one buffered union of all 405/410/521 features (9 s, plus
   6.6 s to build the zones). The same local-union trick would apply.
5. **`add_greens` / `merge_landcover` / `clean` / `fill_gaps`**: 9-16 s each,
   all GEOS overlay calls (already C++).
6. **Landcover on large areas**: 175 s on piggies. The log points at DSM
   hole filling (3.9 M no-data pixels). Not profiled here because it needs
   the network.
7. **Pullauta**: still single-threaded. Its `batch=1` mode with
   `processes=N` tiles the cloud and runs tiles in parallel. That changes the
   output at tile seams and needs the tiles merged, so it was not adopted.
   It is worth a trial on forest maps.
8. **Overlap**: pullauta (a subprocess) and the lidar grid (numpy, releasing
   the GIL) are independent and could run at the same time. That would hide
   ~110 s on piggies, but peak memory would be 8.3 GB (grid) plus pullauta's
   (about 0.9 GB on bethunes, more on piggies) on a 15 GB machine. Not done.

## 4. Language-port assessment

Pullauta is already Rust, GDAL is C++, and shapely runs GEOS (C++). Most of
the remaining time is already in compiled code, so a port pays off only
where Python or numpy orchestration dominates.

### 4.1 LAZ decoding: replace `las2las` + LAS memmap with `laspy` + `lazrs` (recommended)

- **What**: `iter_points` would read the LAZ directly through
  `laspy.open(...).chunk_iterator()` with the `lazrs` backend (laz-rs, a Rust
  port of LASzip, which decompresses chunks in parallel). No temporary 3.9 GB
  LAS, and no `las2las` dependency for gridding.
- **Expected**: decoding 171 s -> roughly 25-45 s on 14 cores for piggies,
  about 4-6x, because LAZ chunks of 50 k points decode independently. The
  two gridding passes would decode twice, unless pass 1 keeps the few columns
  it needs (x, y, z, class, return info: about 25 bytes/point, 3.2 GB for
  piggies, too much) or the passes are fused as in 4.2.
- **Cost**: two new dependencies. Both ship binary wheels, so users build
  nothing; check that Python 3.14 wheels exist before adopting. Code change:
  about 40 lines in `lidar_grid.py`.
- **Packaging**: wheels only, no compiler for users.

### 4.2 Gridding kernel: numba or a small Rust extension (worth it only after 4.1)

- **What**: one compiled loop per point that updates every 1 m and 0.5 m
  accumulator, max-CHM and voxel flag in place, instead of about 20 numpy
  temporaries per chunk. Pass 2 still needs the DEM, so there are still two
  passes, but each streams once with no temporaries.
- **Expected**: the numpy part of gridding (~120 s on piggies, 15.6 s on
  bethunes) -> about 20-30 s on piggies single-threaded, about 4-5x. The
  loop is memory-bound on the fine grids; parallel tiles could add another
  2-3x. This is an estimate from the profile (index arithmetic, masks and
  `bincount` make up nearly all of the time), not a measurement.
- **Cost**:
  - numba: one dependency (~40 MB with llvmlite), JIT warm-up of 1-2 s, and
    numba usually lags new CPython releases (check 3.14 support).
  - Rust via maturin/PyO3: about 200 lines plus a build matrix for Linux,
    Windows and macOS wheels, and contributors then need a Rust toolchain.
- **Verdict**: after 4.1 the grid step for piggies would be about 60-80 s,
  of which this saves about 40-60 s. Worth doing only if large forest maps
  are the norm.

### 4.3 Morphology, thinning and tracing (not worth porting)

`zhang_suen` is now sparse and 50x faster on big sparse masks; `trace` is
vectorised and dominated by GEOS `unary_union`/`linemerge`; `dilate` and
`erode` (shift-and-or) and `box_sum` (summed-area table) are already
vectorised and took about 1.4 s in total on bayfield. A compiled version
would save seconds.

### 4.4 Vector stages (not worth porting)

Merge, greens, barriers, clean, gaps and compliance spend their time in GEOS
overlay calls. The wins came from algorithmic changes (local unions,
prepared geometries, STRtree filtering), not from the language. The same
local-union pattern should be the first tool for the next slow stage (see
3.4).

## 5. Recommendations, in order

1. Keep build caches on the Linux disk under WSL (for example, clone the repo
   to `~/code/map_app` or point `data/` there). Every stage that does large
   file I/O is 2-6x slower on drvfs, and this change now covers only the
   LAS and the pullauta scratch.
2. Adopt `laspy` + `lazrs` for reading the point cloud (4.1): the largest
   remaining single cost on forest maps, wheels only.
3. Apply the local-union pattern to `detect_shelterbelts` zones (3.4), and
   write a small DXF reader for pullauta's output (3.3).
4. Trial pullauta `batch=1, processes=N` on a forest map and compare its
   contours and vegetation at tile seams with single-file mode.
5. Consider a numba or Rust gridding kernel (4.2) only after 2, and only if
   1:10000 forest areas of 15 km² or more are common.

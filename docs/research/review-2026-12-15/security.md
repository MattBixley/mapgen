# Security review: mapgen (2026-12-15)

Scope: `main` at aea0f4d. Python 3.14 CLI, `mapgen pick` web picker, fetchers,
external tools, map readers and writer. Threat models: (a) the author's own
machine today; (b) a packaged app installed by other club members on their own
or shared machines, who exchange area files, club maps and project folders.

The previous fixes S1 to S4 (docs/research/review-2026-12/README.md) still hold;
see section 3. Every finding below is new.

> Update 2026-12-23: S5, S6, S7 and S11 are fixed on `dev` and will ship in the release after 0.4.0.

## 1. Findings

| id | severity | file:line | issue | fix |
|----|----------|-----------|-------|-----|
| S5 | high | area.py:202, cache.py:74-110, pipeline.py:648 | An area YAML's `name` is never validated outside the picker. `mapgen build some.yaml` with `name: ../../../x` or `/abs/path` points the cache and the output at any folder. `cache_for` then deletes everything in `<name>/<kind>` (osm, lds, council, basemaps, elevation, landcover, lidar, topo50, terrain) and writes `<name>.omap` and report.md there. | Run `valid_name()` (move it out of picker.py into area.py) inside `area_from_dict`. Also check in `Workspace` that each resolved path stays under its root. |
| S6 | medium | cli.py:26, fetch/basemaps.py:78, tools.py:69-77, web/picker.py:316, fetch/council.py:37, area.py:16 | An untrusted working folder can run code. `.env` is loaded from the current folder, and it can set `MAPGEN_PULLAUTA`/`MAPGEN_LAS2LAS` to any program, `LD_PRELOAD`/`PYTHONPATH` for child processes, `GDAL_DRIVER_PATH` (GDAL plugins load in the process), or `HTTPS_PROXY` plus `REQUESTS_CA_BUNDLE` (a proxy that reads the keys). On Windows, `shutil.which` searches the current folder first. The picker's `python -c` build puts the current folder first on `sys.path`. `config/` and `rules/` are also read from the current folder. | Read settings from a per-user config folder (platformdirs) and ship config and rules as package data. Accept only known keys from `.env` (`LINZ_*`, `MAPGEN_*`), never loader or proxy variables. Resolve tools to absolute paths from the per-user config. Start builds with `[sys.executable, "-P", "-m", "mapgen.cli", ...]` or an explicit `cwd`. |
| S7 | medium | web/picker.html:418 | Stored XSS. `bindTooltip(a.title || a.name)` passes the area title as HTML (Leaflet sets `innerHTML` for string content). A shared `areas/*.yaml` with `title: "<img src=x onerror=...>"` runs script in the picker origin. That script passes the Host and Origin checks, so it can overwrite area files and start builds. A title typed into the picker is not escaped either. | Use `bindTooltip(esc(a.title \|\| a.name))`, or pass a DOM node with `textContent`. Strip `<>` in `_one_line` as well. Add a CSP (see S9). |
| S8 | medium (distribution) | web/picker.py:352-362 | The picker API has no authentication. The Host and Origin checks stop browsers, not local programs. On a shared machine (club PC, lab, terminal server), any local user can call 127.0.0.1:8765: save areas and start builds as the victim's user, and pull tiles on the victim's LINZ key. | Create a random token at startup (`secrets.token_urlsafe(32)`) and open the page at `/#t=<token>`. Require it in an `X-Mapgen-Token` header on every `/api/*` and `/tiles/*` request, and check it with `hmac.compare_digest`. |
| S9 | medium | web/picker.html:7-8 | Leaflet loads from unpkg with no Subresource Integrity, and the server sends no Content-Security-Policy. A compromised CDN or a TLS-intercepting proxy gets script in an origin that can write files and start builds. | Ship leaflet.js and leaflet.css in the package and serve them from the picker, or add `integrity="sha384-..."`. Send a `Content-Security-Policy` header: `default-src 'self'; img-src 'self' https://*.tile.openstreetmap.org data:; script-src 'self'`. |
| S10 | low | web/picker.py:374-387, 432-449 | GETs without an `Origin` header are allowed. Any web page open while the picker runs can embed `<img src="http://127.0.0.1:8765/tiles/aerial/z/x/y">` and spend the user's Basemaps quota (it cannot read the key). | Require the S8 token, or reject `Sec-Fetch-Site: cross-site`. Rate-limit the proxy. |
| S11 | low | area.py:220, fetch/lidar.py:123,226-230, fetch/council.py:200 | Other area-file fields are joined into paths: `lidar.dataset` (used as a stub when it is not in the catalogue) goes into the cache file name, and `council` goes into `config/council/<name>.yaml`, which loads any `*.yaml` on disk as a council config and sends GET requests to its URLs (SSRF to LAN hosts). The picker checks `dataset` but not `council`. | Check `dataset` with `DATASET_RE`, and check each council name against the shipped config names (`[a-z0-9_-]+`). |
| S12 | low | cache.py:129-153, fetch/council.py:387-418, fetch/lds.py:80-98 | Downloads and replies have no size limit, and paging runs while the server says "more" (council: `exceededTransferLimit` with a non-empty page). A faulty or hostile endpoint, or a whole-of-NZ bbox in a shared area file, can fill the disk or memory. | Cap bytes per download and features or pages per layer. Cap bbox area per map type (sprint about 4 km², forest about 100 km²) in `Area.__post_init__`. |
| S13 | low | web/picker.py:368-369 | `Content-Length` is trusted. A negative value blocks the thread in `read(-1)`; a large value buffers the whole body. | Reject values below 0 or above 64 KiB with 413. Set a socket timeout on the handler. |
| S14 | low | calibrate/ocd_reader.py:171-195 | A crafted .ocd can make many index entries point at one large object, so the work grows with (entries × points), quadratic in file size. Bounds checks are otherwise sound (no out-of-range reads; the block chain loop ends). | Skip repeated `pos` values (keep a seen set), and cap the total points and objects. |
| S15 | low | fetch/elevation.py:206, fetch/lidar.py:242 | URLs from remote catalogues are trusted. A STAC asset href that does not start with `http` goes to GDAL as is (local path or any `/vsi*` handler). Tile-index URLs may use any scheme or host, and the file name is the last URL segment, which on Windows may contain `..\`. Only matters if LINZ or OpenTopography is compromised (TLS covers the network). | Allow only `https://` on the expected hosts. Make the file name safe with `re.fullmatch(r"[\w.-]+\.la[sz]", name)`. |
| S16 | low | calibrate/omap_reader.py:130, fetch/basemaps.py:84, omap/symbols.py:171,211 | XML parsing relies on library defaults. With lxml 6.2.1 and libxml2 2.14.6, XXE (`Entity 'x' not defined`) and billion laughs ("Maximum entity amplification factor exceeded") were both tested and blocked, but nothing in the code says so. A PROJ string or WKT from a .omap goes to pyproj as is (PROJ network access is off by default). | Use an explicit `etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, load_dtd=False)`. Keep `lxml>=6` pinned. |
| S17 | low | omap/writer.py:165 | Control characters in OSM or council tag values make lxml raise `ValueError`, and the whole build fails: anyone who can edit OSM can break builds. | Drop non-XML characters before setting `t.text`, as `_one_line` does. |
| S18 | low | terrain/lastools.py:50, web/picker.py:320 | Child processes (pullauta, LAStools, the build subprocess) inherit the whole environment, LINZ keys included, so third-party binaries get them. | Pass `env=` without `LINZ_*` to pullauta and LAStools. |
| S19 | low | web/picker.py:306-320, cache.py:80-110 | Builds are serialised only inside one picker. A CLI build of the same area at the same time can empty a cache folder that the other build is reading. A build keeps running after the picker stops. | Take a lock file per area (`output/<area>/.lock`, opened with O_EXCL). Terminate the child process on server shutdown. |
| S20 | info | fetch/osm.py:35-38, fetch/declination.py | Privacy: the map area goes to third-party Overpass mirrors (kumi.systems, private.coffee) and to the BGS. The User-Agent names the GitHub repo. | Mention this in the docs and allow a choice of mirrors. |

Counts: critical 0, high 1, medium 4, low 10, info 1.

## 2. Details (high and medium)

### S5: area name path traversal (high)

`load_area` → `area_from_dict` copies `name` straight from YAML (area.py:202).
Every path is then `Path("data/cache") / area.name / kind` or
`Path("output") / area.name`, and `pathlib` does not stop `..` or an absolute
name:

```
'../../../Documents/club'  -> data/cache/../../../Documents/club/osm
'/home/someone/projects/x' -> /home/someone/projects/x/osm, /home/someone/projects/x.omap
```

`Workspace.cache_for` (cache.py:80-110) compares the folder's manifest.json
with the new stamp. When they differ (always, for a folder it did not make),
it runs `shutil.rmtree` or `unlink` on every entry except manifest.json.

**Exploit:** a club member shares `bethunes.yaml` (or an area pack in a zip)
with `name: ../../../../home/<user>/Documents`. The victim runs
`mapgen build bethunes.yaml` (the CLI takes a path, cli.py:14). The fetch stage
calls `cache_for("osm"| "lds" | "council" | "landcover" | ...)`, which empties
any of `~/Documents/osm`, `~/Documents/terrain` and so on, and writes the map
and report.md outside `output/`. An attacker cannot pick the leaf folder name,
but `terrain`, `lidar` and `data` are common GIS folder names. On Windows,
`C:\\` paths work the same way.

**Evidence:** the picker checks names (`valid_name`, picker.py:182), which shows
the fix was meant to apply. The CLI path goes around it.

### S6: untrusted working folder runs code (medium)

The current folder controls far too much:

- `load_dotenv(Path.cwd() / ".env")` (cli.py:26, basemaps.py:78) loads every
  variable. It does not override variables that are already set, but
  `MAPGEN_PULLAUTA`, `LD_PRELOAD`, `PYTHONPATH`, `GDAL_DRIVER_PATH`,
  `HTTPS_PROXY` and `REQUESTS_CA_BUNDLE` are usually unset.
  `MAPGEN_PULLAUTA=./evil` runs on the next lidar build (pipeline.py:342 →
  lastools.run_logged). `PYTHONPATH` applies to the picker's build subprocess.
  `HTTPS_PROXY` together with a CA bundle exposes `LINZ_LDS_KEY`, which is
  sent in the URL path.
- On Windows, `shutil.which("pullauta")` (tools.py:75) searches the current
  folder before PATH (Python 3.12+ asks `NeedCurrentDirectoryForExePathW`,
  which is true unless `NoDefaultCurrentDirectoryInExePath` is set). A
  `pullauta.exe` or `las2las.exe` in a shared project folder runs.
- `[sys.executable, "-c", ...]` (picker.py:316) puts `''` (the current folder)
  first on `sys.path`, so a `yaml.py` or `requests.py` there runs on import.
  The `mapgen` console script does not do this.
- `config/council/*.yaml`, `config/*.yaml`, `rules/*.yaml` and
  `config/pullauta-sprint.ini` are read from the current folder, so a project
  folder can redirect every council fetch to any host.

**Exploit:** a club shares a "Dunedin sprint maps" folder (Dropbox, USB stick,
git repo) that holds `.env`, `areas/` and a planted `las2las.exe` or `.env`
line. A member runs `mapgen build` or `mapgen pick` inside it, and code runs as
that member. Today this is only a risk if the author opens someone else's
folder. Once the app is distributed, this kind of folder sharing is the normal
way to work.

### S7: XSS in the picker tooltip (medium)

`picker.html:418`, `.bindTooltip(a.title || a.name)`: Leaflet 1.9
`DivOverlay._updateContent` sets `innerHTML` when the content is a string. The
title comes from `existing_areas()` → `load_area()` for every
`areas/*.yaml`, with no escaping. `_one_line` removes only control characters,
so `<` and `>` survive a picker save too. The rest of the page uses `esc()` and
`textContent` correctly; this call is the one place that does not.

**Exploit:** a shared area file holds `title: '<img src=x onerror="fetch(\"/api/save\",{method:\"POST\",headers:{\"Content-Type\":\"application/json\"},body:JSON.stringify({...overwrite:true})})">'`.
When the victim opens the picker, the request is same-origin, so
`_local_request()` passes. The script can overwrite any area file with valid
content, start builds, and load tiles on the victim's key. It cannot write
outside `areas/`, because `valid_name` blocks that. Combined with S5 it adds
nothing: the attacker already supplied the area file.

### S8: no authentication on the picker (medium, distribution)

The picker binds 127.0.0.1 only (picker.py:452, cli.py:113), which is right.
But 127.0.0.1 is shared by every user and process on the host. `curl -H
'Host: 127.0.0.1:8765' -H 'Content-Type: application/json'` passes
`_local_request()`. On a multi-user Windows terminal server, a Linux lab
machine, or WSL with mirrored networking, another user can:
- `POST /api/save` and `/api/build`: write files in the victim's `areas/`, and
  run builds as the victim, using the victim's network and quota;
- `GET /tiles/...`: unlimited Basemaps tiles on the victim's key.

A per-launch token fixes S8 and S10, and limits S7 if the token is kept in a
closure rather than in the DOM.

### S9: Leaflet from a CDN without SRI (medium)

`<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js" crossorigin="">`
has no `integrity` attribute, and responses carry no CSP. The page is
privileged: it drives an API that writes files and starts processes. A
compromised unpkg, a hijacked npm package, or a corporate proxy that rewrites
TLS gets full control of that API. The fix is small: bundle the files (about
150 KB, BSD-2) or pin the SRI hash.

## 3. Prior fixes S1 to S4: verified

| id | status | evidence |
|----|--------|----------|
| S1 key leak | holds | `_tile` (picker.py:437-447) logs only `type(err).__name__` and returns "basemaps unreachable" or a bare status code. Every other error path goes through `_redact` (picker.py:391-421). `request_with_retry` (osm.py:150-173) never puts the URL in errors (`from None`). The LDS key sits in the URL path (lds.py:30) but goes only through `request_with_retry`, and the WFS error body is not echoed (lds.py:89-92). The cached WMTS capabilities keep only the parsed matrices (basemaps.py comment at the call). A scan of 4,854 text files (.md, .log, .json, .geojson, .yaml, .omap, .xml, .ini and others) in output/, data/, areas/, docs/, .wolf/, src/, tests/ and config/ for the three key values in .env found none. Only file names were printed. |
| S2 CSRF/rebinding | holds for browsers | Host allowlist `127.0.0.1:<port>`/`localhost:<port>`, Origin must match or be absent, POST bodies must be `application/json` (picker.py:352-372). Gaps: other local users (S8) and cross-site no-cors GETs to `/tiles` (S10). |
| S3 build name | holds | `BuildJob.start` runs `valid_name` and requires an existing `areas/<name>.yaml`; the argv list has no shell; `valid_name` stops option injection (the first character must be `[a-z0-9]`); the log path is fixed at `output/<name>/build.log`. |
| S4 YAML injection | holds | `NAME_RE.fullmatch` (no trailing newline); `_one_line` strips non-printables; values are written with `json.dumps` (valid YAML scalars); the result is parsed back with `area_from_dict`. Remaining gap: `council` is any string (S11), and HTML survives into the title (S7). |

## 4. Areas checked with no finding

- **Subprocess:** every call uses an argv list, never `shell=True`
  (lastools.py:50, pullauta.py:89, picker.py:320). las2las arguments are
  formatted floats and paths under the cache. `run_logged` writes the command
  line (no secrets) to the log.
- **YAML:** every load uses `yaml.safe_load` (area.py:232, pipeline.py:93,
  classes.py:115, rules.py:174, council.py:203, topo50.py:46). No pickle,
  eval or exec.
- **Zip slip:** nothing is ever extracted. The OpenTopography tile index is
  read in place through GDAL `zip://` (lidar.py:236), and Topo50 uses WFS
  GeoJSON, not zips.
- **TLS:** no `verify=False` anywhere. Every endpoint constant is `https://`.
  requests uses certifi 2026.11.20.
- **Timeouts:** every `requests` call has one (30 to 300 s; `download` 60 s per
  read). Gaps: no total-time or size cap (S12), and none on the picker socket
  (S13).
- **Picker binding:** `127.0.0.1` is hard-coded (no `--host` option). One build
  at a time is enforced with a lock. Tile coordinates are checked with a regex,
  and the upstream host is fixed, so the proxy cannot be used for SSRF.
- **OCD bounds:** every read is checked against `len(buf)`, the block chain
  loop ends (seen set plus range check), and `n` is checked before
  `np.frombuffer`. Only the amplification issue S14 remains.
- **.omap output:** lxml escapes every attribute and text node. Template paths
  are relative (no user name leaks into shared maps).
- **Temp files:** `.part` files are written next to their target and
  `os.replace` moves them into place. `TemporaryDirectory(dir=cache)` is used
  in lidar_grid. Nothing is written to a shared `/tmp`.
- **Secrets in git:** `.env` is in .gitignore. Only `.env.example` is tracked.
  No key-shaped value appears anywhere in git history (`git log --all -p`).

## 5. Dependencies

`uv audit --frozen` (OSV, 61 locked packages): **no known vulnerabilities**.
Key versions installed: requests 2.34.2, urllib3 2.8.0, certifi 2026.11.20,
idna 3.21, lxml 6.2.1 (libxml2 2.14.6), rasterio 1.5.2 (bundled GDAL 3.12.2),
pyogrio 0.13.0 (bundled GDAL 3.12.4), shapely 2.2.0, numpy 2.5.5,
pyyaml 6.0.4, pyproj 3.8.0, geopandas 1.2.1, ezdxf 1.4.5, python-dotenv 1.2.4,
typer 0.29.3. No Jinja or other templating library is used.

Not covered by the audit: native libraries bundled inside wheels (GDAL, PROJ,
libxml2, libcurl, libtiff in the rasterio/pyogrio/lxml wheels; their CVEs reach
users only through wheel releases), and the external binaries (pullauta,
LAStools), which have no version pin or checksum. Two GDAL wheels with
different GDAL versions in one process is a robustness risk, not a security
one.

pyproject.toml uses `>=` floors with no upper bounds. uv.lock pins exact
versions for development, but a pip install of a published wheel takes
whatever is newest.

## 6. Distribution hardening checklist

- [ ] Check area files in one place: name (`valid_name`), dataset
      (`DATASET_RE`), council (shipped names only), bbox size cap (S5, S11, S12).
- [ ] Add `Workspace` containment: `resolve()` every cache or output path and
      `is_relative_to(root)`. Refuse to `rmtree` any folder that lacks a
      manifest mapgen wrote.
- [ ] Move settings out of the current folder: keys in a per-user config file
      (platformdirs, mode 0600) or the OS keyring; load only an allowlist of
      variable names; never load `.env` from the current folder by default
      (S6).
- [ ] Ship `config/`, `rules/`, `pullauta-sprint.ini` and the Leaflet assets as
      package data (`importlib.resources`). The hatch wheel currently packages
      only `src/mapgen`, so an installed wheel would read these from the current
      folder, or fail to find them.
- [ ] Resolve external tools to absolute paths set once by
      `mapgen doctor --setup`. On Windows, set
      `NoDefaultCurrentDirectoryInExePath=1` before calling `shutil.which`, or
      search PATH by hand.
- [ ] Publish checksums for the pullauta and LAStools downloads the docs point
      to, and check them in `doctor` (optional).
- [ ] Start the picker's build subprocess with `-P` (or `-I`), a fixed `cwd`
      and a cleaned `env`.
- [ ] Picker: per-launch token (S8/S10), escape tooltips (S7), bundled Leaflet
      plus CSP, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`
      (S9), body size limit and socket timeout (S13), a lock per area and child
      process cleanup on exit (S19).
- [ ] Do not add a `--host` option, or require the token and print a warning
      with it. Never bind 0.0.0.0 by default.
- [ ] Explicit hardened `XMLParser` for every untrusted XML (S16); caps on
      objects and points in the OCD/OMAP readers (S14).
- [ ] Byte and page caps on every download and pager (S12). Allow only
      `https://` and known hosts for URLs taken from catalogues (S15).
- [ ] Remove `LINZ_*` from the environment passed to third-party binaries
      (S18). Keep `_redact` covering every key variable, not only Basemaps.
- [ ] Release pipeline: build from uv.lock, run `uv audit` in CI, and pin upper
      bounds or publish a constraints file for installs from the wheel. Sign the
      release artifacts (or use PyPI Trusted Publishing).
- [ ] Docs: note that the map area goes to Overpass, BGS, OpenTopography and
      LINZ (S20), and that shared area files and club maps are untrusted input.
- [ ] GPL-3.0 note (security-relevant only): users must be able to rebuild from
      source, so publish the lock file and build steps with each release. This
      also lets others check the supply chain.

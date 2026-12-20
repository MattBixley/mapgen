# Making mapgen available through GitHub

Status: plan only, nothing implemented. Researched 2026-12-15 and revised the same day to put GitHub first. Versions were checked on that date; recheck them before each phase. Security hardening is out of scope here (see `docs/research/review-2026-12-15/security.md` section 6) and is picked up later.

## 1. Recommendation

**Users install mapgen with one pasted line that pulls a wheel from a GitHub Release and installs it with `uv tool install`.** No PyPI, no git, no admin rights, no code signing.

```powershell
# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://github.com/MattBixley/mapgen/releases/latest/download/install.ps1 | iex"
```

```sh
# macOS / Linux
curl -LsSf https://github.com/MattBixley/mapgen/releases/latest/download/install.sh | sh
```

The script installs uv if it is missing, runs `uv tool install --python 3.14 <wheel URL of the latest release>`, puts `mapgen` on PATH (`uv tool update-shell`), then runs `mapgen setup` to fetch pullauta. The user then sets the two LINZ keys with `mapgen keys set` and runs `mapgen pick`.

Why a release wheel rather than `git+https://...`: uv needs the `git` program to install from a git URL, and most Windows users do not have it. A wheel URL needs only uv. The git form stays available for testers and developers:

```sh
uv tool install --python 3.14 git+https://github.com/MattBixley/mapgen@v0.2.0   # a tag
uv tool install --python 3.14 git+https://github.com/MattBixley/mapgen@dev      # latest code
```

PyPI stays an optional later step (section 9). Everything here carries over to it unchanged.

## 2. Where things stand

**GitHub (checked with `gh`, read-only):** `MattBixley/mapgen` is **public**, default branch `main`, licence GPL-3.0 detected, Issues on. No releases, no tags. One workflow, `.github/workflows/ci.yml`: ruff, mypy and pytest on `ubuntu-latest` only, on push to `main` and on PRs. No issue templates, no CONTRIBUTING, no CHANGELOG.

**Public vs private.** Public is what makes the one-liner work. If the repo were private, every user would need a GitHub account, an invite as a collaborator, and a personal access token. The install script, the wheel download and `uv tool install git+...` would all need that token, and it would sit on each club member's machine. That is not workable for club mappers. **Keep it public.**

**Code (facts that drive the plan; line numbers from commit `aea0f4d`):**

| Area | Today | Problem for an installed copy |
|---|---|---|
| Install | `git clone` + `uv sync` + `uv run mapgen` from the repo folder | Needs git and a terminal; works only in the repo folder. |
| Data files | `rules/` and `config/` (17 council configs, `pullauta-sprint.ini`, layer lists) at repo root, opened by relative path: `area.py:16`, `pipeline.py:78-79`, `fetch/topo50.py:32`, `fetch/council.py:37`, `web/picker.py:257,281` | Not in the wheel (`[tool.hatch.build.targets.wheel] packages = ["src/mapgen"]`). An installed mapgen cannot find them. |
| Work folders | `areas/`, `output/`, `data/cache/` relative to the current folder: `cache.py:71-72`, `area.py:225`, `cli.py:145,166`, `web/picker.py:267,306,313,334` | Results land wherever the terminal is. The cache reaches many GB with no hint where. |
| Keys and settings | `.env` loaded from the current folder in four places: `cli.py:26`, `fetch/lds.py:50`, `fetch/basemaps.py:78`, `omap/symbols.py:256`. `.env.example` shows WSL paths. | Users must hand-edit a dotfile in the right folder. |
| External tools | `tools.py`: env var, then PATH. `mapgen doctor` reports. | Users must download pullauta, LAStools and Mapper, and set paths. |
| LAStools | `las2las` clips/merges/drops noise (`terrain/lastools.py`), decompresses LAZ (`terrain/lidar_grid.py:440`); `lasinfo` counts | No macOS binaries; Linux build needs libjpeg62 + `LD_LIBRARY_PATH`. |
| OOM symbols | `omap/symbols.py` finds the ISSprOM/ISOM `.omap` files under `MAPGEN_OOM_SYMBOLS` | Users must install Mapper and find its symbol sets folder. |
| Picker builds | `web/picker.py:316` runs `[sys.executable, "-c", "from mapgen.cli import app; app()", ...]` | Works under uv; switch to `-m mapgen` for clarity. |
| Version | `version = "0.1.0"` hard-coded | No link between tags and versions. |
| Python | Dev runs 3.14.4; `requires-python = ">=3.12"` | Install should pin the version CI tests. |

## 3. Options compared (unchanged research, re-ranked)

| Option | Effort | User friction | Verdict |
|---|---|---|---|
| **A. GitHub Release wheel + `uv tool install`, via install script** | Low | Paste one line. No admin, no SmartScreen/Gatekeeper prompt (uv downloads carry no mark-of-the-web or quarantine flag). | **Recommended.** |
| A'. `uv tool install git+https://...@tag` | None | Needs git installed | For testers and developers. |
| B. PyPI + `uv tool install` | Low, plus a new name (`mapgen` is taken on PyPI by an unrelated 2018 project) | Same as A, shorter command | Optional later (section 9). |
| C. pipx | Same as A | Users install Python and pipx first | Mention as an alternative only. |
| D. PyApp `mapgen.exe` + Inno Setup installer | Medium (3-5 days) + signing | Double-click; unsigned triggers SmartScreen | Later, Windows only, if pilots find the terminal too much. |
| E. PyInstaller / Nuitka | High, every release | 150-300 MB; no rasterio hook; two GDAL data folders; AV false positives | Not recommended. |
| F. Briefcase | Medium-high | Native installers, still needs signing | Wrong fit for a CLI + local web server. |
| G. conda-forge / pixi | High | Users learn conda/pixi | Second toolchain; not worth it. |
| H. Docker | Low-medium | Windows needs WSL 2 + Docker Desktop | Later extra for Linux users only. |

Wheel coverage: rasterio, pyogrio, pyproj and shapely all have cp313/cp314 wheels for Windows x64/arm64, macOS arm64/x86_64 (rasterio's Intel wheels need macOS 15+) and Linux x86_64/aarch64. GDAL/PROJ come inside the rasterio and pyogrio wheels.

Sources: [rasterio](https://pypi.org/project/rasterio/), [pyogrio](https://pypi.org/project/pyogrio/), [pyproj](https://pypi.org/project/pyproj/), [shapely](https://pypi.org/project/shapely/); [uv tools guide](https://docs.astral.sh/uv/guides/tools/), [uv install](https://docs.astral.sh/uv/getting-started/installation/), [uv Python downloads](https://docs.astral.sh/uv/concepts/python-versions/), [uv git sources](https://docs.astral.sh/uv/concepts/projects/dependencies/#git); [PyApp](https://ofek.dev/pyapp/latest/runtime/); [pyinstaller-hooks-contrib](https://github.com/pyinstaller/pyinstaller-hooks-contrib/tree/master/_pyinstaller_hooks_contrib/stdhooks); [rasterio FAQ on GDAL/PROJ data](https://rasterio.readthedocs.io/en/stable/faq.html); [Docker Desktop on Windows](https://docs.docker.com/desktop/setup/install/windows-install/); [GitHub latest-release download links](https://docs.github.com/en/repositories/releasing-projects-on-github/linking-to-releases).

## 4. Making a wheel work outside the repo

### 4.1 Bundled data
- Move `rules/*.yaml` and `config/**` into `src/mapgen/data/` and read them with `importlib.resources.files("mapgen.data")`. Touches `area.py:16`, `pipeline.py:78-79`, `fetch/topo50.py:32`, `fetch/council.py:37`, `web/picker.py:257,281`. (`calibrate/classes.py:12` already uses `Path(__file__)`, the right pattern.)
- Users can add or override council configs in `<config dir>/council/*.yaml`, read before the packaged ones, so a new council needs no release.
- **OOM symbol files** (if you agree, decision 5): copy `4000/ISSprOM 2019_4000.omap`, `15000/ISOM 2017-2_15000.omap` and `10000/ISOM 2017-2_10000.omap` unmodified from the [Mapper v0.9.6 tag](https://github.com/OpenOrienteering/mapper/tree/master/symbol%20sets) into `src/mapgen/data/symbols/`, with a `NOTICE`. `MAPGEN_OOM_SYMBOLS` becomes an optional override. They are GPL-3.0-or-later under Mapper's [COPYING](https://github.com/OpenOrienteering/mapper/blob/master/COPYING) (Debian lists them as GPL-3+), so shipping them in a GPL-3 project is fine. The IOF owns the standards documents; do not ship the IOF PDFs.
- Add `src/mapgen/__main__.py` so `python -m mapgen` works, and change `web/picker.py:316` to `[sys.executable, "-m", "mapgen", ...]`.
- Check: `uv build`, then `unzip -l dist/*.whl` lists `mapgen/data/rules/`, `mapgen/data/config/` and `mapgen/data/symbols/`. Hatch includes non-Python files under the package folder by default.

### 4.2 Folders (new `mapgen/paths.py`, [platformdirs](https://platformdirs.readthedocs.io/en/latest/platforms.html), MIT)

| Folder | Default | Override |
|---|---|---|
| Home: `areas/`, `output/` (user-visible) | `Documents\mapgen` (Windows), `~/Documents/mapgen` (macOS), `~/mapgen` (Linux) | `MAPGEN_HOME` or `--home`. If the current folder has `areas/` (a dev checkout), use it as now. |
| Cache (many GB) | `%LOCALAPPDATA%\mapgen\Cache`, `~/Library/Caches/mapgen`, `~/.cache/mapgen` | `MAPGEN_CACHE` (for users with a small C: drive) |
| Config and keys | `user_config_dir("mapgen")` → `config.toml` | `MAPGEN_CONFIG` |
| Tools (pullauta) | `user_data_dir("mapgen")/tools/pullauta/<version>/` | `MAPGEN_PULLAUTA` |

- `cache.Workspace`, `cli.py:145,166`, `area.load_area` and the picker take roots from `paths.py`.
- `mapgen doctor` prints every resolved folder. Add `mapgen cache info` and `mapgen cache clean [area]`.
- Test paths with spaces (`C:\Users\Jane Smith\...`) and OneDrive-redirected Documents.
- At startup, clear `GDAL_DATA`, `PROJ_DATA`, `PROJ_LIB` if they point outside our environment (QGIS/OSGeo4W set them; a stale value breaks EPSG lookups).

### 4.3 Keys and settings
- One lookup order, in a new `mapgen/settings.py`: environment variable → `config.toml` in the config folder → `.env` in the current folder (dev checkouts only). Replace the four `load_dotenv(Path.cwd() / ".env")` calls with it.
- `mapgen keys set lds` / `mapgen keys set basemaps` prompt without echo and write `config.toml`. `mapgen keys show` says only whether each key is set and where. On Unix, write the file with mode 0600.
- OS keyring storage and a picker "Settings" page with a Test button are later work (phase 6); the security review covers them.

### 4.4 External tools

| Tool | Licence | Plan |
|---|---|---|
| **karttapullautin** `pullauta` v2.16.1 | GPL-3.0 | `mapgen setup` (also run on first `build` if missing) picks the [release asset](https://github.com/karttapullautin/karttapullautin/releases/tag/v2.16.1) for `platform.system()`/`platform.machine()` (Win/macOS/Linux, x86_64 and arm64), downloads it, checks a SHA-256 pinned in code, unpacks it into the tools folder and sets the exec bit on Unix. `MAPGEN_PULLAUTA` stays as an override. Because the user's machine fetches it from upstream, we do not convey it and owe no source offer. `tools.py` gains a "managed" source: env var → managed folder → PATH (add `.exe` on Windows). |
| **LAStools** `las2las`, `lasinfo` v2.0.5 | LGPL-2.1 (open tools) | Replace with [laspy 2.7](https://pypi.org/project/laspy/) (BSD-2) + [lazrs 0.9](https://pypi.org/project/lazrs/) (MIT) in a new `terrain/laz.py`: loop tiles with `laspy.open`, skip tiles whose header bounds miss the bbox, `chunk_iterator(5_000_000)`, mask to bbox, drop classes 7/18 and withheld points, write one LAZ with `LazrsParallel`, count classes with `np.bincount`. Keep the `LasReport` shape. `lidar_grid.py:436-440` reads chunks via laspy. Benchmark one sprint and one forest area against las2las, and add a regression test (same point count and class histogram on a fixture tile). Keep LAStools as an optional path when `MAPGEN_LAS2LAS` is set. Reasons: no macOS binaries ([README](https://github.com/LAStools/LAStools#open-source-tools)), libjpeg62 on Linux, release archives mix in the paid tools. |
| **Mapper** | GPL-3.0 | Still needed to open and edit the map; no longer needed to build it once the symbol files are bundled. |

## 5. GitHub Releases

### 5.1 Versioning
- Tags `vX.Y.Z`, SemVer, staying on `0.x` until the pilot is done. First release: `v0.2.0`.
- Version comes from the tag with `hatch-vcs` (`dynamic = ["version"]`), so a release is just a tag. CI checkouts need `fetch-depth: 0`. Add `mapgen --version`.
- `CHANGELOG.md` in [Keep a Changelog](https://keepachangelog.com/) form: an `## [Unreleased]` section that each PR adds to, renamed to `## [0.2.0] - YYYY-MM-DD` when tagging.
- Release steps for you:
  ```sh
  # edit CHANGELOG.md: move Unreleased to [0.2.0]
  git commit -am "chore: release 0.2.0"
  git tag v0.2.0 && git push origin main v0.2.0
  ```

### 5.2 Release workflow (`.github/workflows/release.yml`, on `push: tags: ["v*"]`)
1. **build** (ubuntu): `uv build` → `dist/mapgen-X.Y.Z-py3-none-any.whl` and `.tar.gz`.
2. **smoke** (matrix: `ubuntu-latest`, `windows-latest`, `macos-latest`): `uv tool install --python 3.14 dist/*.whl`, then `mapgen --version`, `mapgen doctor` (allowed to report missing tools), and `mapgen setup` to prove the pullauta download works on each OS.
3. **publish** (ubuntu, `permissions: contents: write`):
   ```sh
   cd dist && sha256sum * > SHA256SUMS.txt && cd ..
   # release notes = this tag's section of CHANGELOG.md
   awk "/^## \[${VERSION}\]/{f=1;next} /^## \[/{f=0} f" CHANGELOG.md > notes.md
   gh release create "$GITHUB_REF_NAME" dist/* scripts/install.sh scripts/install.ps1 \
     --title "mapgen $VERSION" --notes-file notes.md
   ```
   Optionally add [actions/attest-build-provenance](https://github.com/actions/attest-build-provenance) (free on public repos) so anyone can run `gh attestation verify`.

Release assets: the wheel, the sdist (also meets GPL source availability), `SHA256SUMS.txt`, `install.sh`, `install.ps1`. Because the scripts have fixed names, `releases/latest/download/install.sh` always gets the newest one. The wheel name carries the version, so the script asks `https://api.github.com/repos/MattBixley/mapgen/releases/latest` for the wheel URL (unauthenticated limit: 60 calls/hour per IP, fine here). Scripts also accept a version, e.g. `MAPGEN_VERSION=0.2.0`.

### 5.3 Install scripts (`scripts/install.sh`, `scripts/install.ps1`)
1. If `uv` is missing, run Astral's installer (`irm https://astral.sh/uv/install.ps1 | iex` / `curl -LsSf https://astral.sh/uv/install.sh | sh`).
2. Find the wheel URL for the latest (or requested) release.
3. `uv tool install --force --python 3.14 <wheel URL>` (pinning Python stops a brand-new CPython without wheels being chosen).
4. `uv tool update-shell` so `mapgen` is on PATH in new terminals.
5. `mapgen setup`, then print "Next: `mapgen keys set lds`, `mapgen keys set basemaps`, `mapgen pick`".

Upgrading is re-running the same line (`--force` replaces the old version). `uv tool upgrade` does not move a URL install to a new release, so the docs should say "re-run the install line". Uninstall: `uv tool uninstall mapgen`.

### 5.4 Test matrix (`ci.yml`)
- Run on `ubuntu-latest`, `windows-latest`, `macos-latest` (arm64), Python 3.14. Keep ruff/format/mypy on ubuntu only.
- Start Windows and macOS with `continue-on-error: true` until the first green run, then make them required. Known Windows risks: path separators in `.omap` template references, YAML line endings, file locks.
- Steps that need external tools or keys already skip themselves: `tests/test_omap.py:368` and `tests/test_map_types.py:136` (no OOM symbols), `tests/test_feature_stage.py:33`, `tests/test_lidar_terrain.py:176` (no `MAPGEN_LAS2LAS`). Once the symbol files are bundled, those tests run everywhere with no setup. After the laspy switch, the LAStools test becomes the optional-path test.
- CI has no LINZ keys and should not get any. Any test that calls a live API gets `@pytest.mark.network` and is excluded by default (`-m "not network"`).
- Optional nightly job on ubuntu: `mapgen setup`, then a small end-to-end build from cached fixture data, to catch pullauta upgrades breaking.

## 6. Docs and GitHub setup for users

- **README:** replace "Requirements: Linux or WSL" with a short "Install" section: the two one-liners, then a link to `docs/INSTALL.md`. Move clone-and-`uv sync` under "Development".
- **`docs/INSTALL.md`** (USER-INSTALL):
  - Windows 10/11 without WSL: open PowerShell (Start → type "PowerShell"), paste the line, close and reopen PowerShell, `mapgen doctor`.
  - macOS: open Terminal, paste the line, reopen Terminal. Install Mapper from openorienteering.org to view maps.
  - Linux: same as macOS.
  - Upgrade, uninstall, where files live (from `mapgen doctor`), how to move the cache to another drive.
- **Getting LINZ keys:** the steps already in `PLAN.md` section 3 (LDS key and Basemaps key), with links, then `mapgen keys set ...`.
- **`docs/FIRST-MAP.md`:** `mapgen pick` → draw the area → Build → open `output/<area>/map.omap` in Mapper. Use the Cromwell sprint area as the worked example, with 3-4 screenshots.
- **Issue templates** (`.github/ISSUE_TEMPLATE/`):
  - `bug_report.yml`: mapgen version (`mapgen --version`), OS, `mapgen doctor` output (keys are never printed), the area YAML, what happened vs expected, the log tail.
  - `feature_request.yml`: what you want to map, which council or region, example.
  - `config.yml`: `blank_issues_enabled: false`, plus a link to Discussions for questions if you turn them on.
- **`CONTRIBUTING.md`:** dev setup (`uv sync`, `pre-commit install`), checks (`ruff`, `mypy`, `pytest`), Conventional Commits, add a line to CHANGELOG `Unreleased`, how to add a council config, GPL-3 contributions.
- **GitHub Pages (optional, later):** publish `docs/` with mkdocs-material from a workflow. Only worth it once INSTALL and FIRST-MAP are stable.

## 7. Licensing checklist

- [ ] mapgen stays GPL-3.0-or-later; `LICENSE` in wheel and sdist (`license-files` already set). The sdist on every release is the source.
- [ ] New dependencies GPL-3-compatible: laspy BSD-2, lazrs MIT, platformdirs MIT, hatch-vcs MIT.
- [ ] Bundled OOM symbol files: unmodified from Mapper v0.9.6; `src/mapgen/data/symbols/NOTICE` names OpenOrienteering Mapper, GPL-3.0-or-later, source URL and tag, and that the IOF owns the ISSprOM/ISOM standards; no IOF PDFs. Update the README licence section, which says the symbol sets are "not redistributed".
- [ ] pullauta fetched by `mapgen setup`: not conveyed by us; name the upstream release and licence in `doctor` and the README. If it is ever bundled (Windows installer), attach its source tarball for that tag to our release (GPL-3 §6(d); [FAQ](https://www.gnu.org/licenses/gpl-faq.html#SourceAndBinaryOnDifferentSites)).
- [ ] LAStools never bundled. If ever, only `las2las`/`lasinfo` with `COPYING.txt`, never the closed tools.
- [ ] Never bundle API keys; CI holds no LINZ keys.

## 8. Phased plan

Rough estimates for one developer working with Claude. Each phase ends in something usable.

| Phase | Work | Effort | Needs a decision? | Done when |
|---|---|---|---|---|
| **0. Decide** | Say yes/no to section 10. Pick 2-3 pilot mappers (at least one Windows, one macOS). | 0.5 day | Yes | Decisions recorded |
| **1. Repo housekeeping** | `CHANGELOG.md`, `CONTRIBUTING.md`, issue templates, CI matrix (Windows/macOS non-blocking), `__main__.py`, `--version`, hatch-vcs. | 1 day | No: can start now | CI runs on 3 OSes; templates show on "New issue" |
| **2. Installable wheel** | 4.1 bundled data (+ symbol files if yes), 4.2 platformdirs folders, 4.3 `config.toml` keys + `mapgen keys`, GDAL env cleanup. Tests for path resolution and settings order. | 3-4 days | Keys storage, symbol files | `uv tool install .` in a clean VM, then `mapgen pick` from any folder builds a map |
| **3. External tools** | `mapgen setup` for pullauta (6 platform/arch pairs, SHA-256 pinned). laspy + lazrs replacement, benchmark, regression test; LAStools optional. | 1 day + 2-3 days | LAStools | A fresh macOS machine builds Cromwell with only the install line + keys |
| **4. Release pipeline** | `release.yml` (build, 3-OS smoke install, checksums, notes from CHANGELOG, `gh release create`); `install.sh`/`install.ps1`; tag `v0.2.0` as a pre-release. | 1.5-2 days | No | The one-liners work in clean Windows 11, macOS and Ubuntu VMs |
| **5. User docs + pilot** | README Install, `docs/INSTALL.md`, LINZ keys, `docs/FIRST-MAP.md` with screenshots. Pilots install and build one map each; fix what they hit; tag `v0.3.0`. | ~2 days work, 1-2 weeks elapsed | No | Pilots build a map without help |
| **6. Later, optional** | Picker settings page for keys and cache; OS keyring; daily update notice from the releases API (opt-out `MAPGEN_NO_UPDATE_CHECK=1`); GitHub Pages; security checklist items; PyPI (section 9); Windows installer (section 3 option D); winget/Homebrew/Docker. | 1-5 days each | Some | As demand appears |

Total to a public pilot release (phases 0-5): about 10-13 working days, plus pilot time. Phase 1 and the pullauta half of phase 3 need no decisions and can start today.

## 9. PyPI later (optional)

Once the GitHub route is stable, PyPI gives a shorter command (`uv tool install nz-mapgen`) and makes `uv tool upgrade` work. It needs:
- A new distribution name, because `mapgen` is taken on PyPI (e.g. `nz-mapgen`). The command stays `mapgen`. Renaming the `[project] name` changes the wheel filename and the `uv tool uninstall` name, so do it before many people install, or accept one migration note.
- A `pypi` job in `release.yml` using [trusted publishing](https://docs.pypi.org/trusted-publishers/) (no token stored), which needs a public repo.
- Install scripts switch from the wheel URL to the PyPI name.

## 10. Decisions (recommended default in bold; say "yes to all" to accept)

1. **Name:** **keep `mapgen` for the repo, the package and the command.** Only pick a new package name (`nz-mapgen`) if and when we publish to PyPI.
2. **Public or private:** **stay public** (it already is). Private would mean a GitHub account, collaborator invite and personal access token for every club user.
3. **Install form for users:** **release wheel via the one-line install script**; `git+https://...@tag` documented for testers and developers.
4. **Keys storage:** **plain `config.toml` in the user config folder, written by `mapgen keys set`** (0600 on Unix); env vars still override; `.env` only in dev checkouts. OS keyring later with the security work.
5. **OOM symbol files:** **bundle the three `.omap` files from Mapper v0.9.6 with a NOTICE**, and send the OpenOrienteering maintainers a courtesy note.
6. **pullauta:** **download in `mapgen setup` from its GitHub release, pinned to v2.16.1 with SHA-256 checks; do not bundle.**
7. **LAStools:** **replace with laspy + lazrs; keep LAStools as an optional path when `MAPGEN_LAS2LAS` is set**, and drop it entirely if the benchmark shows no real speed gain.
8. **Python pin:** **3.14** (what you develop and test on).
9. **Platforms:** **Windows x64, macOS arm64, Linux x86_64 tested in CI**; Intel Mac and arm64 Windows/Linux "should work, untested".
10. **First release:** **`v0.2.0` marked as a pre-release** until the pilot finishes.

# Installing mapgen

mapgen is a command-line program. You install it with one pasted line; it needs no admin rights, no git and no Python install of your own. It runs on Windows 10/11 (no WSL needed), macOS and Linux.

!!! warning "Maps from lidar do not work on macOS"

    LAStools, which mapgen needs to read lidar, has no macOS version. Use Windows or Linux for lidar maps. [What a Mac can do](#macs).

Tested in CI: Windows x64 and Ubuntu x64. Macs and arm64 Linux (both without lidar) and arm64 Windows should work but are not tested for each release.

## 1. Install

### Windows

1. Open PowerShell: press Start, type `PowerShell`, press Enter.
2. Paste this line and press Enter:

    ```powershell
    powershell -ExecutionPolicy ByPass -c "irm https://github.com/MattBixley/mapgen/releases/latest/download/install.ps1 | iex"
    ```

3. Close PowerShell and open a new window, so it finds the `mapgen` command.
4. Run `mapgen doctor`.

### macOS and Linux

1. Open Terminal.
2. Paste this line and press Enter:

    ```sh
    curl -LsSf https://github.com/MattBixley/mapgen/releases/latest/download/install.sh | sh
    ```

3. Open a new Terminal window and run `mapgen doctor`.

### What the install line does

1. Installs [uv](https://docs.astral.sh/uv/) from Astral if you do not have it. uv fetches Python 3.14 for mapgen and keeps it separate from any other Python on your machine.
2. Downloads the mapgen wheel from the latest [GitHub Release](https://github.com/MattBixley/mapgen/releases) and installs it with `uv tool install`.
3. Runs `mapgen setup`, which:
    - downloads [karttapullautin](https://github.com/karttapullautin/karttapullautin) v2.16.1 (GPL-3.0) for your system from its official GitHub release and checks its SHA-256 checksum;
    - downloads [LAStools](https://github.com/LAStools/LAStools) v2.0.5 the same way (about 60 MB) and keeps only the open-source `las2las` and `lasinfo` (LGPL-2.1); not on macOS or Linux arm64, which have no LAStools build, so maps from lidar do not work there;
    - asks for your two LINZ keys (press Enter to skip and add them later);
    - runs `mapgen doctor`.

To install a particular version, set `MAPGEN_VERSION` first: `$env:MAPGEN_VERSION="0.2.0"` in PowerShell, or `curl -LsSf .../install.sh | MAPGEN_VERSION=0.2.0 sh`. This is also how to try a pre-release (for example `0.3.0-rc1`); the plain install line never installs one.

## 2. Get the two LINZ keys

Both are free.

**LINZ Data Service key** (buildings, Topo50 layers):

1. Go to <https://data.linz.govt.nz> and create a free account.
2. Open your account menu (top right), then **API keys**.
3. Create a key that can query layer data.
4. Run `mapgen keys set lds` and paste it. Nothing shows as you paste; press Enter.

**LINZ Basemaps key** (aerial imagery):

1. Go to <https://basemaps.linz.govt.nz>.
2. Copy the key from the site's developer or share links (it appears as `api=c01...`). This standard key expires after 90 days; for one that does not, email LINZ Basemaps and ask for a developer key.
3. Run `mapgen keys set basemaps` and paste it.

`mapgen keys show` says which keys are set and where, with all but the last 4 characters hidden. Environment variables `LINZ_LDS_KEY` and `LINZ_BASEMAPS_KEY` override the saved keys.

## 3. Other programs

`mapgen doctor` lists what it found. `mapgen setup` installs karttapullautin and LAStools. You install Mapper yourself:

- **OpenOrienteering Mapper** 0.9.6, to open and edit the maps: download from <https://www.openorienteering.org/apps/mapper/>. mapgen also reads Mapper's ISSprOM and ISOM symbol sets. It finds them in Mapper's usual install folder. If `doctor` reports them missing, set `MAPGEN_OOM_SYMBOLS` to Mapper's `symbol sets` folder, e.g. `C:\Program Files\OpenOrienteering Mapper\symbol sets` on Windows.
- **LAStools** `las2las` and `lasinfo`, for builds from lidar. There is no version for macOS or Linux arm64. To use your own copy on Windows or Linux, put it on PATH, or set `MAPGEN_LAS2LAS` and `MAPGEN_LASINFO` to the full paths. Builds with `--no-lidar` do not need them.

To set a variable permanently on Windows: Start, type `environment`, choose **Edit environment variables for your account**. On macOS/Linux, add `export NAME=value` to `~/.zshrc` or `~/.bashrc`.

### Macs

Maps from lidar do not work on macOS, because LAStools has no macOS version. Linux on arm64 has the same limit.

| On a Mac | |
|---|---|
| Works, but not tested for each release | Choosing an area, maps without lidar, fixing an old map |
| Does not work | Contours, cliffs, vegetation, walls and fences from lidar |

Build with `--no-lidar`, or set the lidar `source` to `none` in the area file:

```sh
mapgen build <name> --no-lidar
```

Contours and cliffs then come from the LINZ 1 m elevation, where it covers the area. For a map from lidar, build it on a Windows or Linux computer: the finished `.omap` opens in Mapper on a Mac.

## 4. Where files go

| What | Where |
|---|---|
| Keys (`config.toml`) | Windows `%LOCALAPPDATA%\mapgen\config.toml`, macOS `~/Library/Application Support/mapgen/config.toml`, Linux `~/.config/mapgen/config.toml`. `mapgen keys path` prints it. Override the folder with `MAPGEN_CONFIG`. |
| karttapullautin, LAStools | `tools/pullauta/2.16.1/` and `tools/lastools/2.0.5/` in the user data folder (Windows `%LOCALAPPDATA%\mapgen`, macOS `~/Library/Application Support/mapgen`, Linux `~/.local/share/mapgen`). `mapgen doctor` prints it. Override with `MAPGEN_DATA`, or point `MAPGEN_PULLAUTA` at your own copy. |
| mapgen itself | uv's tool folder (`uv tool dir`). |
| Areas, maps, downloads | `areas/`, `output/` and `data/cache/` inside the folder you run mapgen from. Make a folder for your maps (e.g. `Documents\mapgen`), `cd` into it and run mapgen there. The download cache can grow to several GB. |

`config.toml` holds your keys in plain text. On macOS and Linux it is readable only by you. Do not share it or paste it into an issue.

## 5. Updating

Re-run the install line. It replaces the old version (`uv tool upgrade` does not move a release install to a new release). `mapgen --version` shows what you have.

## 6. Uninstalling

```sh
uv tool uninstall mapgen
```

Then delete the config and data folders above if you want your keys and karttapullautin gone, and your maps folder if you no longer need the maps. To remove uv too, see [uv's uninstall guide](https://docs.astral.sh/uv/getting-started/installation/#uninstallation).

## For testers and developers

With git installed you can install any branch or tag directly. `dev` has the latest unreleased work, and `main` the latest release:

```sh
uv tool install --force --python 3.14 git+https://github.com/MattBixley/mapgen@dev
```

To run mapgen from a git checkout, so it follows your local code, use the path of your checkout:

```sh
cd ~/Code/map_app && uv tool install --editable . --python 3.14 && mapgen --version
```

Re-run it after pulling a new release or new dependencies. Both commands replace the release install; re-run the install line in section 1 to go back.

To work on mapgen itself, see [CONTRIBUTING.md](https://github.com/MattBixley/mapgen/blob/main/CONTRIBUTING.md).

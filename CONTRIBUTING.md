# Contributing to mapgen

Thanks for helping. Bug reports with `mapgen doctor` output and the area YAML are as useful as code.

## Set up

You need [uv](https://docs.astral.sh/uv/) and git. Python 3.14 is fetched by uv if you do not have it.

```sh
git clone https://github.com/MattBixley/mapgen && cd mapgen
uv sync
uv run pre-commit install
uv tool install --editable . --python 3.14 && mapgen --version   # `mapgen` runs this checkout; use it from this folder
uv run mapgen setup --non-interactive   # downloads karttapullautin into your user data folder
uv run mapgen keys set lds              # and basemaps; or put them in .env in the checkout
```

Run commands as `mapgen ...`, or as `uv run mapgen ...` from the checkout if you skip the `uv tool install` line. Code changes take effect at once; re-run that line after dependencies change, or to refresh the number `mapgen --version` prints. It replaces a release install of mapgen. Keys are read from environment variables, then `config.toml` (`mapgen keys path`), then `.env` in the current folder. Tool paths (`MAPGEN_PULLAUTA` and so on) are read from `.env` only in the checkout mapgen is installed from. Never commit `.env` or a key.

## Checks

Every pull request must pass, on Python 3.14:

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest            # coverage must stay at 80% or more
```

Tests that need Mapper's symbol sets skip themselves unless `MAPGEN_OOM_SYMBOLS` is set; the LAStools test needs `MAPGEN_LAS2LAS`. Tests that call a live web service must be marked `@pytest.mark.network`; they are excluded by default and run with `uv run pytest -m network`. CI has no LINZ keys.

CI runs on Ubuntu and Windows. macOS works only without lidar (LAStools has no macOS build) and is not tested in CI (GitHub's macOS machines were too often unavailable); say so in the pull request if you tested on one.

## Branches

- `dev` is where work happens. Commit to it directly, or open a pull request against `dev` for anything you want reviewed first. CI runs on every push to `dev`.
- `main` holds released code only and is what visitors see first. It takes changes only through a reviewed pull request from `dev` (see Releasing). Every tag and GitHub Release is made from `main`.
- Neither branch can be force-pushed or deleted.

## Commits and changelog

- Use [Conventional Commits](https://www.conventionalcommits.org/): `feat(council): ...`, `fix(gaps): ...`, `docs: ...`, `test: ...`, `chore: ...`. One logical change per commit.
- Add a line to `## [Unreleased]` in [CHANGELOG.md](CHANGELOG.md) for anything users will notice.
- New external tools, libraries, data sources or published methods get an entry in [CREDITS.md](CREDITS.md) with a link and licence.

## Adding a council

1. Find the council's open data (ArcGIS REST or WFS) and check its licence allows reuse with attribution.
2. Write `src/mapgen/resources/config/council/<code>.yaml` with `districts:` (the LINZ territorial authority names it covers), its layers and a `classes:` mapping to symbols. Copy an existing config such as `dcc.yaml`.
3. Add the council to the list in the README and a test case if the mapping is unusual.

See `docs/research/linz_vector_layers.md` section 6.

## Versions

Versions follow [Semantic Versioning](https://semver.org/). From 1.0.0, these change in a breaking way only with a new major version:

- the commands and options in `mapgen --help`;
- the settings in an area file, and what they mean;
- where files are read from and written to: `areas/`, `output/<name>/<name>.omap` and `report.md`, `config.toml` and the `MAPGEN_*` and `LINZ_*` variables.

These can change in any release: what is drawn on a map and which symbols are used, the wording of the report, the background templates, the contents of `data/cache/`, and the Python modules.

## The website

The look follows the [REANNZ support docs](https://docs.nesi.org.nz/). Colours are the Kākāpō palette from the [Manu](https://github.com/G-Thomson/Manu) R package, set at the top of `docs/stylesheets/theme.css`; change them there to use another bird. Start a guide that needs something first with a `!!! prerequisite "Before you start"` box.

<https://mattbixley.github.io/mapgen/> is built from `docs/` by [Zensical](https://zensical.org), set up in `mkdocs.yml`. Preview it with:

```sh
uv run --only-group docs zensical serve
```

- Add a new page to `nav` in `mkdocs.yml`. Working notes go in `docs/research/`, which is left off the site.
- Link to files outside `docs/` by their full GitHub address.
- Every pull request builds the site and fails on a broken link. It is published only from `main`, so it always describes the latest release.

## Releasing (maintainers)

1. Move the `Unreleased` notes in `CHANGELOG.md` under a new `## [X.Y.Z] - YYYY-MM-DD` heading and update the links at the bottom.
2. Commit that to `dev` as `chore: release X.Y.Z`, then open a pull request from `dev` to `main`. Once it is reviewed and CI passes, merge it with **Create a merge commit**, not squash or rebase, so `dev` and `main` keep the same history. The merge also publishes the website. After the merge: `git switch main && git pull && git tag vX.Y.Z`. Do not push the tag yet.
3. Install the tagged checkout as your own `mapgen` command and check the version:

   ```sh
   cd ~/Code/map_app && uv tool install --editable . --python 3.14 && mapgen --version
   ```

   Use the path of your own checkout. It must print `mapgen X.Y.Z`. A `.dev` version means the tag is not on the current commit or there are uncommitted changes: fix that and re-tag before pushing.
4. `git push origin vX.Y.Z`.
5. Bring `dev` up to date with the merge commit: `git switch dev && git merge --ff-only main && git push`.
6. The release workflow builds the wheel and sdist, repeats the checkout install, smoke-installs the wheel on Ubuntu and Windows and publishes the GitHub Release with the install scripts. A plain `vX.Y.Z` tag becomes the Latest release, which the install line uses. Tags such as `vX.Y.Z-rc1`, `-beta1` or `-alpha1` are marked pre-release and are installed only when asked for with `MAPGEN_VERSION`. Their changelog heading uses the Python form, e.g. `## [X.Y.Zrc1]`.

## Licence

mapgen is GPL-3.0-or-later. By contributing you agree your contribution is licensed under the same terms. Only copy code that is under a GPL-3.0-compatible licence, and credit it in CREDITS.md.

# Contributing to mapgen

Thanks for helping. Bug reports with `mapgen doctor` output and the area YAML are as useful as code.

## Set up

You need [uv](https://docs.astral.sh/uv/) and git. Python 3.14 is fetched by uv if you do not have it.

```sh
git clone https://github.com/MattBixley/mapgen && cd mapgen
uv sync
uv run pre-commit install
uv run mapgen setup --non-interactive   # downloads karttapullautin into your user data folder
uv run mapgen keys set lds              # and basemaps; or put them in .env in the checkout
```

Run commands with `uv run mapgen ...` from the checkout. Keys are read from environment variables, then `config.toml` (`mapgen keys path`), then `.env` in the current folder. Never commit `.env` or a key.

## Checks

Every pull request must pass, on Python 3.14:

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest            # coverage must stay at 80% or more
```

Tests that need Mapper's symbol sets skip themselves unless `MAPGEN_OOM_SYMBOLS` is set; the LAStools test needs `MAPGEN_LAS2LAS`. Tests that call a live web service must be marked `@pytest.mark.network`; they are excluded by default and run with `uv run pytest -m network`. CI has no LINZ keys.

CI runs on Ubuntu, Windows and macOS. Windows and macOS are not yet required to pass; please do not make them worse.

## Commits and changelog

- Use [Conventional Commits](https://www.conventionalcommits.org/): `feat(council): ...`, `fix(gaps): ...`, `docs: ...`, `test: ...`, `chore: ...`. One logical change per commit.
- Add a line to `## [Unreleased]` in [CHANGELOG.md](CHANGELOG.md) for anything users will notice.
- New external tools, libraries, data sources or published methods get an entry in [CREDITS.md](CREDITS.md) with a link and licence.

## Adding a council

1. Find the council's open data (ArcGIS REST or WFS) and check its licence allows reuse with attribution.
2. Write `config/council/<code>.yaml` with `districts:` (the LINZ territorial authority names it covers), its layers and a `classes:` mapping to symbols. Copy an existing config such as `dcc.yaml`.
3. Add the council to the list in the README and a test case if the mapping is unusual.

See `docs/research/linz_vector_layers.md` section 6.

## Releasing (maintainers)

1. Move the `Unreleased` notes in `CHANGELOG.md` under a new `## [X.Y.Z] - YYYY-MM-DD` heading and update the links at the bottom.
2. `git commit -am "chore: release X.Y.Z"`, then `git tag vX.Y.Z && git push origin main vX.Y.Z`.
3. The release workflow builds the wheel and sdist, smoke-installs them on three OSes and publishes the GitHub Release with the install scripts. Versions `0.x` and tags with `-rc`/`-beta`/`-alpha` are marked pre-release.

## Licence

mapgen is GPL-3.0-or-later. By contributing you agree your contribution is licensed under the same terms. Only copy code that is under a GPL-3.0-compatible licence, and credit it in CREDITS.md.

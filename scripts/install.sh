#!/bin/sh
# Install mapgen on macOS or Linux:
#   curl -LsSf https://github.com/MattBixley/mapgen/releases/latest/download/install.sh | sh
#
# Installs uv (if missing), then the mapgen wheel from a GitHub Release with
# `uv tool install`, then runs `mapgen setup`. Re-run to update.
#
# Options (environment variables):
#   MAPGEN_VERSION=0.2.0    install this version instead of the latest release
#                           (the only way to get a pre-release, e.g. 0.3.0-rc1)
#   MAPGEN_NO_SETUP=1       skip `mapgen setup`
#   MAPGEN_REPO=owner/name  install from a fork
set -eu

REPO="${MAPGEN_REPO:-MattBixley/mapgen}"
PYTHON="3.14"
API="https://api.github.com/repos/$REPO/releases"

say() { printf '%s\n' "mapgen-install: $*"; }
die() { say "error: $*" >&2; exit 1; }

fetch() {
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL "$1"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO- "$1"
    else
        die "need curl or wget"
    fi
}

# 1. uv
if ! command -v uv >/dev/null 2>&1; then
    for d in "$HOME/.local/bin" "$HOME/.cargo/bin"; do
        [ -x "$d/uv" ] && PATH="$d:$PATH"
    done
fi
if ! command -v uv >/dev/null 2>&1; then
    say "installing uv (https://docs.astral.sh/uv/)"
    fetch https://astral.sh/uv/install.sh | sh
    PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
    command -v uv >/dev/null 2>&1 || die "uv installed but not found; open a new terminal and re-run"
fi

# 2. Wheel URL. /releases/latest skips pre-releases; ask for those by version,
# as in the tag (0.3.0-rc1) or as `mapgen --version` prints it (0.3.0rc1).
if [ -n "${MAPGEN_VERSION:-}" ]; then
    tag="v${MAPGEN_VERSION#v}"
    dashed=$(printf '%s\n' "$tag" | sed -e 's/\([0-9]\)rc\([0-9]\)/\1-rc\2/' \
        -e 's/\([0-9]\)b\([0-9]\)/\1-beta\2/' -e 's/\([0-9]\)a\([0-9]\)/\1-alpha\2/')
    json=$(fetch "$API/tags/$tag" 2>/dev/null) || json=$(fetch "$API/tags/$dashed") \
        || die "no release $tag in $REPO"
else
    json=$(fetch "$API/latest") || die "could not find the latest release of $REPO"
fi
wheel=$(printf '%s\n' "$json" \
    | grep -o '"browser_download_url": *"[^"]*\.whl"' \
    | head -n 1 \
    | sed 's/.*"\(https[^"]*\)"$/\1/')
[ -n "$wheel" ] || die "no wheel found in the release"
say "installing $wheel"

# 3. Install (or replace) the tool, and put its folder on PATH for new shells.
uv tool install --force --python "$PYTHON" "$wheel"
uv tool update-shell >/dev/null 2>&1 || true
PATH="$(uv tool dir --bin):$PATH"
export PATH

# 4. Download karttapullautin and ask for the LINZ keys.
if [ -z "${MAPGEN_NO_SETUP:-}" ]; then
    if [ -t 1 ] && [ -r /dev/tty ]; then
        mapgen setup </dev/tty
    else
        mapgen setup --non-interactive
    fi
fi

say "done: $(mapgen --version)"
say "open a new terminal, then: mapgen keys set lds, mapgen keys set basemaps, mapgen pick"
say "help: https://github.com/$REPO/blob/main/docs/INSTALL.md"

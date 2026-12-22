# Install mapgen on Windows (PowerShell, no admin rights or WSL needed):
#   powershell -ExecutionPolicy ByPass -c "irm https://github.com/MattBixley/mapgen/releases/latest/download/install.ps1 | iex"
#
# Installs uv (if missing), then the mapgen wheel from a GitHub Release with
# `uv tool install`, then runs `mapgen setup`. Re-run to update.
#
# Options (environment variables, set before running):
#   $env:MAPGEN_VERSION = "0.2.0"   install this version instead of the latest release
#                                   (the only way to get a pre-release, e.g. 0.3.0-rc1)
#   $env:MAPGEN_NO_SETUP = "1"      skip `mapgen setup`
#   $env:MAPGEN_REPO = "owner/name" install from a fork

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo = if ($env:MAPGEN_REPO) { $env:MAPGEN_REPO } else { "MattBixley/mapgen" }
$Python = "3.14"
$Api = "https://api.github.com/repos/$Repo/releases"

function Say($msg) { Write-Host "mapgen-install: $msg" }

function Add-UserPath($dir) {
    if ($dir -and (Test-Path $dir) -and -not (($env:Path -split ";") -contains $dir)) {
        $env:Path = "$dir;$env:Path"
    }
}

# 1. uv
Add-UserPath (Join-Path $env:USERPROFILE ".local\bin")
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Say "installing uv (https://docs.astral.sh/uv/)"
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    Add-UserPath (Join-Path $env:USERPROFILE ".local\bin")
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        throw "uv installed but not found; open a new PowerShell window and re-run"
    }
}

# 2. Wheel URL. /releases/latest skips pre-releases; ask for those by version,
# as in the tag (0.3.0-rc1) or as `mapgen --version` prints it (0.3.0rc1).
$headers = @{ "User-Agent" = "mapgen-install" }
if ($env:MAPGEN_VERSION) {
    $tag = "v" + $env:MAPGEN_VERSION.TrimStart("v")
    $dashed = $tag -replace '(\d)rc(\d)', '$1-rc$2' -replace '(\d)b(\d)', '$1-beta$2' -replace '(\d)a(\d)', '$1-alpha$2'
    try {
        $release = Invoke-RestMethod -Headers $headers "$Api/tags/$tag"
    } catch {
        if ($dashed -eq $tag) { throw "no release $tag in ${Repo}: $_" }
        $release = Invoke-RestMethod -Headers $headers "$Api/tags/$dashed"
    }
} else {
    $release = Invoke-RestMethod -Headers $headers "$Api/latest"
}
$asset = $release.assets | Where-Object { $_.name -like "*.whl" } | Select-Object -First 1
if (-not $asset) { throw "no wheel found in the release" }
$wheel = $asset.browser_download_url
Say "installing $wheel"

# 3. Install (or replace) the tool, and put its folder on PATH for new windows.
uv tool install --force --python $Python $wheel
if ($LASTEXITCODE -ne 0) { throw "uv tool install failed" }
# uv reports on stderr. Windows PowerShell 5.1 makes redirected stderr an error,
# which "Stop" would turn into the end of the install.
& { $ErrorActionPreference = "Continue"; uv tool update-shell 2>$null | Out-Null }
Add-UserPath ((uv tool dir --bin) | Out-String).Trim()

# 4. Download karttapullautin and ask for the LINZ keys.
if (-not $env:MAPGEN_NO_SETUP) {
    mapgen setup
}

Say "done: $(mapgen --version)"
Say "open a new PowerShell window, then: mapgen keys set lds, mapgen keys set basemaps, mapgen pick"
Say "help: https://github.com/$Repo/blob/main/docs/INSTALL.md"

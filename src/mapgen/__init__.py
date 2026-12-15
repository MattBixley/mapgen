"""mapgen: draft orienteering maps from NZ lidar, LINZ and OpenStreetMap data."""

from importlib.metadata import PackageNotFoundError, version

try:
    # Set from the git tag at build time (hatch-vcs): v0.2.0 -> "0.2.0".
    __version__ = version("mapgen")
except PackageNotFoundError:  # pragma: no cover - running from a source tree
    __version__ = "0.0.0+unknown"

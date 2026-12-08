"""Command-line entry point."""

from __future__ import annotations

from pathlib import Path

import typer
from dotenv import load_dotenv

from mapgen import __version__
from mapgen.tools import locate_all

app = typer.Typer(help="Generate draft orienteering maps from NZ lidar, LINZ and OSM data.")


@app.callback()
def main() -> None:
    """Load settings from a .env file in the current folder, if there is one."""
    load_dotenv(Path.cwd() / ".env")


@app.command()
def version() -> None:
    """Print the mapgen version."""
    typer.echo(__version__)


@app.command()
def doctor() -> None:
    """Check that the external tools mapgen needs can be found."""
    statuses = locate_all()
    for status in statuses:
        mark = "ok     " if status.found else "MISSING"
        where = (
            f"{status.path} ({status.source})"
            if status.found
            else (f"set {status.spec.env_var} in .env")
        )
        typer.echo(f"{mark} {status.spec.name:<16} {where}")
        typer.echo(f"        {status.spec.purpose}")
    if not all(s.found for s in statuses):
        raise typer.Exit(code=1)


if __name__ == "__main__":  # pragma: no cover
    app()

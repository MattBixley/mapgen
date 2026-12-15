"""Command-line entry point."""

from __future__ import annotations

import logging
from pathlib import Path

import typer
from dotenv import load_dotenv

from mapgen import __version__
from mapgen.tools import locate_all

AREA_HELP = "Area name (areas/<name>.yaml) or path to an area YAML file."
REFRESH_HELP = (
    "Refetch every source, ignoring the cache (lidar tiles included). "
    "Caches are also refetched by themselves when the area's extent or settings change."
)

app = typer.Typer(help="Generate draft orienteering maps from NZ lidar, LINZ and OSM data.")


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", "-v", help="Show progress.")) -> None:
    """Load settings from a .env file in the current folder, if there is one."""
    load_dotenv(Path.cwd() / ".env")
    logging.basicConfig(
        level=logging.INFO if verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )


@app.command()
def fetch(
    area: str = typer.Argument(..., help=AREA_HELP),
    lidar: bool = typer.Option(
        True, help="Lidar terrain; --no-lidar derives terrain from the LINZ 1 m DEM."
    ),
    refresh: bool = typer.Option(False, "--refresh", help=REFRESH_HELP),
) -> None:
    """Download all sources for an area into data/cache and run the terrain stage."""
    from mapgen.area import load_area
    from mapgen.cache import Workspace
    from mapgen.pipeline import fetch_all

    a = load_area(area)
    src = fetch_all(a, Workspace(a.name), lidar=lidar, refresh=refresh)
    for name in ("osm", "lds", "terrain", "aerial", "hillshade", "steepness", "vegetation"):
        typer.echo(f"{name:<11} {getattr(src, name) or '-'}")
    for reason in src.skipped:
        typer.echo(f"skipped    {reason}")


@app.command()
def build(
    area: str = typer.Argument(..., help=AREA_HELP),
    lidar: bool = typer.Option(
        True, help="Lidar terrain; --no-lidar derives terrain from the LINZ 1 m DEM."
    ),
    rules: Path | None = typer.Option(
        None, help="Symbol rules file (default: by map type, e.g. rules/isom2017.yaml)."
    ),
    refresh: bool = typer.Option(False, "--refresh", help=REFRESH_HELP),
) -> None:
    """Fetch (cached), classify, clean and write output/<area>/<area>.omap."""
    from mapgen.area import load_area
    from mapgen.cache import Workspace
    from mapgen.pipeline import build as run_build

    a = load_area(area)
    result = run_build(a, Workspace(a.name), rules_path=rules, lidar=lidar, refresh=refresh)
    typer.echo(result.write.summary())
    typer.echo(f"field-check flags: {sum(result.flags.values())}")
    typer.echo(f"narrow passages:   {len(result.passages)}")
    typer.echo(f"report:            {result.report_path}")
    typer.echo(f"map:               {result.omap}")


@app.command()
def topo50(
    area: str = typer.Argument(..., help=AREA_HELP),
    refresh: bool = typer.Option(False, "--refresh", help=REFRESH_HELP),
) -> None:
    """Export LINZ Topo50 (1:50k) layers for an area as shapefiles in output/<area>/topo50."""
    from mapgen.area import load_area
    from mapgen.cache import Workspace
    from mapgen.extent import data_area
    from mapgen.fetch.topo50 import CREDIT, export_topo50

    a = load_area(area)
    ws = Workspace(a.name)
    # The whole printed frame, when the declination says how it is turned.
    darea = data_area(a) if a.declination_deg is not None else a
    ws.cache_for("topo50", {"extent": [round(v, 1) for v in darea.buffered_bbox]}, refresh=refresh)
    res = export_topo50(darea, ws)
    for name, n in sorted(res.counts.items()):
        typer.echo(f"{name:<32} {n}")
    typer.echo(f"{len(res.counts)} non-empty layers -> {res.folder}")
    typer.echo(f"credit: {CREDIT}")


@app.command()
def pick(
    port: int = typer.Option(8765, help="Local port for the picker page."),
    browser: bool = typer.Option(True, help="Open the page in a web browser."),
) -> None:
    """Open a web page to choose a map area on an aerial/OSM map and save areas/<name>.yaml."""
    import webbrowser

    from mapgen.web.picker import make_server

    server = make_server(port)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    typer.echo(f"map area picker: {url}  (Ctrl+C to stop)")
    if browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        typer.echo("stopped")
    finally:
        server.server_close()


@app.command()
def calibrate(
    area: str = typer.Argument(..., help=AREA_HELP),
    reference: Path = typer.Option(..., help="Field-checked map of the same ground (.ocd/.omap)."),
    built: list[Path] = typer.Option(
        [], help="Built map(s) to score; repeat to compare variants. Default output/<area>."
    ),
    cell: float = typer.Option(0.5, help="Grid cell size in metres."),
    tolerance: float = typer.Option(2.0, help="Line match tolerance in metres."),
    classes: Path | None = typer.Option(None, help="Symbol class YAML (default: built in)."),
    out: Path | None = typer.Option(None, help="Report path [output/<area>/calibration.md]."),
    crs: str | None = typer.Option(
        None, help="CRS of an OCAD file without georeferencing, e.g. EPSG:2193."
    ),
) -> None:
    """Score output/<area>/<area>.omap against a reference map; write a markdown + JSON report.

    Only cells inside the area's printed frame are scored (the bbox when the
    area has no declination to place the frame).
    """
    from mapgen.area import load_area
    from mapgen.calibrate import load_classes, read_map, score
    from mapgen.calibrate.report import write_report
    from mapgen.calibrate.score import overlap
    from mapgen.omap.georef import georef_for_area
    from mapgen.omap.surround import frame_polygon

    a = load_area(area)
    built_paths = built or [Path("output") / a.name / f"{a.name}.omap"]
    config = load_classes(classes)
    ref = read_map(reference, crs=crs)
    try:
        frame = frame_polygon(a, georef_for_area(a))
    except ValueError as err:
        typer.echo(f"scoring the area bbox, not the printed frame: {err}")
        frame = None
    results = []
    for path in built_paths:
        bld = read_map(path, crs=crs)
        both = overlap(ref, bld)
        minx, miny, maxx, maxy = frame.bounds if frame is not None else a.bbox
        region = both and (
            max(both[0], minx),
            max(both[1], miny),
            min(both[2], maxx),
            min(both[3], maxy),
        )
        if not region or region[0] >= region[2] or region[1] >= region[3]:
            raise typer.BadParameter(f"{path} and {reference} do not overlap inside {a.name}")
        s = score(bld, ref, region, cell=cell, tolerance_m=tolerance, classes=config, within=frame)
        results.append(s)
        typer.echo(
            f"{path}: accuracy {s.accuracy:.3f}  kappa {s.kappa:.3f}  area kappa {s.area_kappa:.3f}"
        )
    report = out or Path("output") / a.name / "calibration.md"
    json_path = write_report(results, report, title=f"Calibration: {a.name}")
    typer.echo(f"report: {report}")
    typer.echo(f"json:   {json_path}")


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
        if status.found:
            where = f"{status.path} ({status.source})"
        elif status.configured:
            where = f"{status.spec.env_var} points to a missing path: {status.configured}"
        else:
            where = f"set {status.spec.env_var} in .env"
        typer.echo(f"{mark} {status.spec.name:<16} {where}")
        typer.echo(f"        {status.spec.purpose}")
    if not all(s.found for s in statuses):
        raise typer.Exit(code=1)


if __name__ == "__main__":  # pragma: no cover
    app()

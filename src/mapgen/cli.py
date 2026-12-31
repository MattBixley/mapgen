"""Command-line entry point."""

from __future__ import annotations

import contextlib
import errno
import logging
from pathlib import Path
from typing import Any

import typer
import yaml
from typer.core import TyperGroup

from mapgen import __version__, settings
from mapgen.resources import COUNCIL_DIR, RESOURCES, RULES_DIR
from mapgen.settings import checkout_dir
from mapgen.tools import check_build, locate_all

HELP_URL = "https://mattbixley.github.io/mapgen/troubleshooting/"
AREA_HELP = "Area name (areas/<name>.yaml) or path to an area YAML file."
REFRESH_HELP = (
    "Refetch every source, ignoring the cache (lidar tiles included). "
    "Caches are also refetched by themselves when the area's extent or settings change."
)

# Mistakes and outages a user can act on: a missing key or program, a wrong area
# file, a server that is down. Anything else is a bug and keeps its traceback.
EXPECTED_ERRORS = (OSError, RuntimeError, ValueError, LookupError, yaml.YAMLError)
BUGS = (KeyError, IndexError, NotImplementedError, RecursionError, UnicodeError)


class PlainErrors(TyperGroup):
    """Shows an expected error as one line; ``mapgen -v`` shows the traceback too."""

    def invoke(self, ctx: Any) -> Any:
        try:
            return super().invoke(ctx)
        except (typer.Exit, typer.Abort):  # RuntimeErrors, but not errors
            raise
        except EXPECTED_ERRORS as err:
            if ctx.params.get("verbose") or isinstance(err, BUGS) or not str(err):
                raise
            typer.echo(f"mapgen: {err}", err=True)
            command = ctx.invoked_subcommand or "..."
            typer.echo(f"For more detail: mapgen -v {command} ...  Help: {HELP_URL}", err=True)
            raise typer.Exit(1) from err


app = typer.Typer(
    cls=PlainErrors, help="Generate draft orienteering maps from NZ lidar, LINZ and OSM data."
)
keys_app = typer.Typer(
    help="Store and check the LINZ API keys (see https://mattbixley.github.io/mapgen/INSTALL/)."
)
app.add_typer(keys_app, name="keys")


def _show_version(value: bool) -> None:
    if value:
        typer.echo(f"mapgen {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Show progress."),
    version: bool = typer.Option(
        False,
        "--version",
        callback=_show_version,
        is_eager=True,
        help="Print the mapgen version and exit.",
    ),
) -> None:
    """Load tool paths from .env when run from the source checkout."""
    ignored = settings.load_dev_env()
    if ignored:
        typer.echo(
            f"warning: ignored {', '.join(ignored)} in {Path.cwd() / '.env'}: only LINZ keys are "
            "read from a maps folder. Set tool paths as environment variables.",
            err=True,
        )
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
    force: bool = typer.Option(
        False,
        "--force",
        help="Replace a map you have edited, after copying it to <area>-backup.omap. "
        "Without this it is kept and the new map is written to <area>-new.omap.",
    ),
) -> None:
    """Fetch (cached), classify, clean and write output/<area>/<area>.omap."""
    from mapgen.area import load_area
    from mapgen.cache import Workspace
    from mapgen.pipeline import build as run_build

    a = load_area(area)
    result = run_build(
        a, Workspace(a.name), rules_path=rules, lidar=lidar, refresh=refresh, force=force
    )
    typer.echo(result.write.summary())
    typer.echo(f"field-check flags: {sum(result.flags.values())}")
    typer.echo(f"narrow passages:   {len(result.passages)}")
    typer.echo(f"report:            {result.report_path}")
    if result.kept is not None:
        typer.echo(f"kept your edits:   {result.kept} (--force replaces it, with a backup)")
    if result.backup is not None:
        typer.echo(f"backup:            {result.backup}")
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
    from mapgen.fetch.declination import with_declination
    from mapgen.fetch.topo50 import CREDIT, export_topo50

    a = load_area(area)
    ws = Workspace(a.name)
    a = with_declination(a, ws, online=False)
    # The whole printed frame, when the declination says how it is turned.
    darea = data_area(a) if a.declination_deg is not None else a
    ws.cache_for("topo50", {"extent": [round(v, 1) for v in darea.buffered_bbox]}, refresh=refresh)
    res = export_topo50(darea, ws)
    for name, n in sorted(res.counts.items()):
        typer.echo(f"{name:<32} {n}")
    typer.echo(f"{len(res.counts)} non-empty layers -> {res.folder}")
    typer.echo(f"credit: {CREDIT}")


def _check_pick_folder(folder: Path) -> None:
    """Stop before the user draws an area that could not be built from this folder."""
    check = check_build()
    if check.blocking:
        typer.echo(f"mapgen pick: maps can't be built from {folder}. Missing:", err=True)
        for item in [*check.blocking, *check.lidar_only]:
            typer.echo(f"  - {item}", err=True)
        checkout = checkout_dir()
        if checkout is not None and checkout != folder.resolve():
            typer.echo(f'Your settings are in {checkout / ".env"}: cd "{checkout}"', err=True)
        else:
            typer.echo("`mapgen doctor` lists everything mapgen looks for.", err=True)
        raise typer.Exit(code=1)
    if check.lidar_only:
        typer.echo("warning: lidar builds will fail, missing:", err=True)
        for item in check.lidar_only:
            typer.echo(f"  - {item}", err=True)


@app.command()
def pick(
    port: int = typer.Option(8765, help="Local port for the picker page."),
    browser: bool = typer.Option(True, help="Open the page in a web browser."),
) -> None:
    """Open a web page to choose a map area on an aerial/OSM map and save areas/<name>.yaml."""
    import webbrowser

    from mapgen.web.picker import make_server

    _check_pick_folder(Path.cwd())
    try:
        server = make_server(port)
    except OSError as err:
        if err.errno != errno.EADDRINUSE:
            raise
        typer.echo(
            f"mapgen pick: port {port} is in use, probably by a picker that is still running. "
            f"Press Ctrl+C in its terminal, or use: mapgen pick --port {port + 1}",
            err=True,
        )
        raise typer.Exit(code=1) from None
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
    from mapgen.cache import Workspace
    from mapgen.calibrate import load_classes, read_map, score
    from mapgen.calibrate.report import write_report
    from mapgen.calibrate.score import overlap
    from mapgen.fetch.declination import with_declination
    from mapgen.omap.georef import georef_for_area
    from mapgen.omap.surround import frame_polygon

    a = load_area(area)
    a = with_declination(a, Workspace(a.name), online=False)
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


def _latlon(text: str) -> tuple[float, float]:
    try:
        lat, lon = (float(v) for v in text.split(","))
    except ValueError:
        raise ValueError(f'--at must be "latitude,longitude", not {text!r}') from None
    return lat, lon


@app.command()
def georef(
    old_map: Path = typer.Argument(..., exists=True, dir_okay=False, help="Old .ocd/.omap map."),
    area: str | None = typer.Option(
        None,
        help=AREA_HELP + " The old map is fitted to the map you built of it. "
        "Leave out to fit to LINZ, OpenStreetMap and council data instead.",
    ),
    at: str | None = typer.Option(
        None,
        help='Without --area: where the middle of the old map is, as "latitude,longitude". '
        "For a map with no coordinates, or far from its place.",
    ),
    reshape: bool = typer.Option(
        True, help="Reshape the drawing; --no-reshape only corrects its georeferencing."
    ),
    model: str = typer.Option("auto", help="Fit: auto, similarity, affine or local."),
    crs: str | None = typer.Option(
        None, help="Grid of an old map that names none or the wrong one, e.g. EPSG:27200."
    ),
    out: Path | None = typer.Option(
        None, help="Output folder [output/<area>/georef or output/old-maps/<map>]."
    ),
) -> None:
    """Georeference an old map by fitting it to a new map, or to LINZ and OpenStreetMap data.

    Writes a corrected copy and a report; the old file is not changed. `mapgen pick`
    does the same in its "Fix an old map" tab, where you can also mark points by hand.
    """
    from mapgen.area import load_area
    from mapgen.regeo.public import place
    from mapgen.regeo.report import summary
    from mapgen.regeo.run import Options, georeference

    try:
        if at and area:
            raise ValueError("--at is only for a map fitted without --area")
        where = _latlon(at) if at else None
        opts = Options(model=model, reshape=reshape, crs=crs, at=place(*where) if where else None)
        result = georeference(old_map, load_area(area) if area else None, opts, out_dir=out)
    except (ValueError, RuntimeError, FileNotFoundError) as err:
        typer.echo(f"mapgen georef: {err}", err=True)
        raise typer.Exit(code=1) from None
    for line in summary(result):
        typer.echo(line)
    typer.echo(f"report: {result.html} (and .md)")
    typer.echo(f"map:    {result.path}")


@app.command()
def version() -> None:
    """Print the mapgen version."""
    typer.echo(__version__)


def _key_lines() -> list[str]:
    lines = []
    for short, var in settings.KEYS.items():
        kv = settings.resolve_key(var)
        where = {
            "env": "environment variable",
            "config": str(settings.config_path()),
            ".env": str(Path.cwd() / ".env"),
        }.get(kv.source, f"run `mapgen keys set {short}`")
        mark = "ok     " if kv.found else "MISSING"
        lines.append(f"{mark} {var:<17} {settings.mask(kv.value)}  {where}")
    return lines


@keys_app.command("set")
def keys_set(
    name: str = typer.Argument(..., help="Which key: lds or basemaps."),
    value: str | None = typer.Option(
        None, "--value", help="The key (default: ask without echoing it)."
    ),
) -> None:
    """Save a LINZ key to config.toml in your user config folder."""
    if name not in settings.KEYS:
        raise typer.BadParameter(f"choose one of: {', '.join(settings.KEYS)}", param_hint="NAME")
    if value is None:
        typer.echo(settings.KEY_HELP[name])
        value = typer.prompt(f"{settings.KEYS[name]}", hide_input=True)
    path = settings.write_key(name, value.strip())
    typer.echo(f"saved {settings.KEYS[name]} to {path}")


@keys_app.command("show")
def keys_show() -> None:
    """Say which keys are set and where (values are masked)."""
    for line in _key_lines():
        typer.echo(line)


@keys_app.command("path")
def keys_path() -> None:
    """Print the path of config.toml."""
    typer.echo(settings.config_path())


def _setup_lastools(force: bool) -> None:
    """Download las2las and lasinfo, unless the user has their own."""
    from mapgen.setup_tools import LASTOOLS_REPO, LASTOOLS_VERSION, install_lastools

    own = [s for s in locate_all() if s.spec.name in ("las2las", "lasinfo")]
    if all(s.found and s.source != "managed" for s in own):
        typer.echo(f"LAStools: using your own ({own[0].path})")
        return
    typer.echo(
        f"LAStools {LASTOOLS_VERSION}, las2las and lasinfo only, LGPL-2.1, by rapidlasso GmbH: "
        f"{LASTOOLS_REPO}"
    )
    typer.echo("  official release (about 60 MB), SHA-256 checked, run unmodified")
    try:
        got = install_lastools(force=force)
    except (RuntimeError, OSError) as err:
        typer.echo(f"LAStools not installed: {err}", err=True)
        typer.echo("  without it, build with `--no-lidar`", err=True)
    else:
        typer.echo(f"  {'installed' if got.downloaded else 'already installed'}: {got.path}")


@app.command()
def setup(
    interactive: bool = typer.Option(
        True, "--interactive/--non-interactive", help="Ask for missing LINZ keys."
    ),
    force: bool = typer.Option(False, "--force", help="Download the tools again."),
) -> None:
    """Download pullauta and LAStools, ask for missing LINZ keys, then run `mapgen doctor`."""
    from mapgen.setup_tools import PULLAUTA_REPO, PULLAUTA_VERSION, install_pullauta

    typer.echo(
        f"karttapullautin {PULLAUTA_VERSION}, GPL-3.0, by Jarkko Ryyppö and the "
        f"karttapullautin contributors: {PULLAUTA_REPO}"
    )
    typer.echo("  official release binary, SHA-256 checked, run unmodified (see CREDITS.md)")
    try:
        got = install_pullauta(force=force)
    except (RuntimeError, OSError) as err:
        typer.echo(f"pullauta not installed: {err}", err=True)
    else:
        verb = "installed" if got.downloaded else "already installed"
        typer.echo(f"  {verb}: {got.path}")
    _setup_lastools(force)
    for short, var in settings.KEYS.items():
        if settings.get_key(var):
            continue
        if not interactive:
            typer.echo(f"{var} not set: run `mapgen keys set {short}` later")
            continue
        typer.echo(settings.KEY_HELP[short])
        value = typer.prompt(f"{var} (Enter to skip)", default="", hide_input=True)
        if value.strip():
            typer.echo(f"saved {var} to {settings.write_key(short, value.strip())}")
    typer.echo("")
    # doctor lists anything still missing; setup itself has succeeded.
    with contextlib.suppress(typer.Exit):
        doctor()


@app.command()
def doctor() -> None:
    """Check that the external tools and LINZ keys mapgen needs can be found."""
    typer.echo(f"mapgen {__version__}")
    statuses = locate_all()
    for status in statuses:
        mark = "ok     " if status.found else "MISSING"
        if status.found:
            where = f"{status.path} ({status.source})"
        elif status.configured:
            where = f"{status.spec.env_var} points to a missing path: {status.configured}"
        else:
            where = f"{status.spec.remedy}, or set {status.spec.env_var}"
        typer.echo(f"{mark} {status.spec.name:<16} {where}")
        typer.echo(f"        {status.spec.purpose}")
        if status.spec.source_url:
            typer.echo(f"        {status.spec.source_url} ({status.spec.licence})")
    for line in _key_lines():
        typer.echo(line)
    rules, councils = len(list(RULES_DIR.glob("*.yaml"))), len(list(COUNCIL_DIR.glob("*.yaml")))
    typer.echo(f"data    {rules} rule sets, {councils} council configs ({RESOURCES})")
    typer.echo(f"config  {settings.config_path()}")
    typer.echo(f"tools   {settings.tools_dir()}")
    if not all(s.found for s in statuses):
        raise typer.Exit(code=1)


if __name__ == "__main__":  # pragma: no cover
    app()

"""Run karttapullautin on the merged, cleaned LAZ.

pullauta reads ``pullauta.ini`` from its working directory (and writes a
default one if it is missing), so each run gets its own folder under
``<cache>/terrain/pullauta`` with our sprint ini copied in. In single-file
mode it writes vector and raster products to ``temp/`` and the rendered map
(``pullautus*.png`` + ``.pgw``) to the run folder.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from mapgen.cache import Workspace
from mapgen.terrain.lastools import ToolError, run_logged

# DXFs pullauta writes in temp/ (with output_dxf=1). Keys are our names.
DXF_FILES = {
    "contours": "out2.dxf",
    "formlines": "formlines.dxf",
    "dotknolls": "dotknolls.dxf",
    "cliffs_small": "c2g.dxf",
    "cliffs_large": "c3g.dxf",
}
TEMP_RASTERS = ("vegetation", "undergrowth", "vegetation_bit", "undergrowth_bit")
MAP_RASTERS = ("pullautus", "pullautus_depr")


@dataclass(frozen=True)
class PullautaOutputs:
    workdir: Path
    dxf: dict[str, Path] = field(default_factory=dict)  # key from DXF_FILES
    png: dict[str, Path] = field(default_factory=dict)  # stem -> .png
    pgw: dict[str, Path] = field(default_factory=dict)  # stem -> .pgw world file
    log: Path | None = None


def _recipe(laz: Path, ini: Path) -> dict[str, object]:
    st = laz.stat()
    return {
        "laz": str(laz.resolve()),
        "laz_size": st.st_size,
        "laz_mtime": int(st.st_mtime),
        "ini_sha256": hashlib.sha256(ini.read_bytes()).hexdigest(),
    }


def collect_outputs(workdir: Path, log: Path | None = None) -> PullautaOutputs:
    """List the products found in a pullauta run folder."""
    temp = workdir / "temp"
    dxf = {k: temp / name for k, name in DXF_FILES.items() if (temp / name).is_file()}
    png: dict[str, Path] = {}
    pgw: dict[str, Path] = {}
    for folder, stems in ((temp, TEMP_RASTERS), (workdir, MAP_RASTERS)):
        for stem in stems:
            if (folder / f"{stem}.png").is_file():
                png[stem] = folder / f"{stem}.png"
            if (folder / f"{stem}.pgw").is_file():
                pgw[stem] = folder / f"{stem}.pgw"
    return PullautaOutputs(workdir, dxf, png, pgw, log)


def run_pullauta(
    laz: Path, ws: Workspace, pullauta: Path, ini: Path, *, force: bool = False
) -> PullautaOutputs:
    """Run pullauta in single-file mode on laz; cached by LAZ and ini contents."""
    if not laz.is_file():
        raise FileNotFoundError(f"no point cloud at {laz}")
    if not ini.is_file():
        raise FileNotFoundError(f"no pullauta ini at {ini}")
    workdir = ws.cache("terrain") / "pullauta"
    stamp = workdir / "run.json"
    log = workdir / "pullauta.log"
    recipe = _recipe(laz, ini)

    if not force and stamp.is_file() and json.loads(stamp.read_text()) == recipe:
        outputs = collect_outputs(workdir, log)
        if "contours" in outputs.dxf:
            return outputs

    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    shutil.copyfile(ini, workdir / "pullauta.ini")
    run_logged([str(pullauta), str(laz.resolve())], log, cwd=workdir)

    outputs = collect_outputs(workdir, log)
    if "contours" not in outputs.dxf:
        raise ToolError(f"pullauta wrote no contours (temp/out2.dxf), see {log}")
    stamp.write_text(json.dumps(recipe))
    return outputs

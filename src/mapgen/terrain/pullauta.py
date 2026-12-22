"""Run karttapullautin on the merged, cleaned LAZ.

pullauta reads ``pullauta.ini`` from its working directory (and writes a
default one if it is missing), so each run gets its own folder under
``<cache>/terrain/pullauta`` with our sprint ini copied in. In single-file
mode it writes vector and raster products to ``temp/`` and the rendered map
(``pullautus*.png`` + ``.pgw``) to the run folder.

pullauta runs in a folder on the system temp filesystem when it has room
(2.5x faster than on a WSL drvfs drive), and only its products are copied to
the cache folder: not the GBs of point and height-map intermediates
(``*.bin``, ``*.hmap``, ``*.xyz``) it leaves in ``temp/``.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from mapgen.cache import Workspace
from mapgen.terrain.lastools import ToolError, run_logged, scratch_dir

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
PRODUCT_SUFFIXES = frozenset({".dxf", ".png", ".pgw", ".txt", ".ini"})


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


def copy_products(run_dir: Path, workdir: Path) -> None:
    """Copy pullauta's products (vectors, rasters, world files, notes, its ini)
    from ``run_dir`` to ``workdir``, keeping the ``temp/`` layout."""
    for path in sorted(run_dir.rglob("*")):
        if path.is_file() and path.suffix.lower() in PRODUCT_SUFFIXES:
            target = workdir / path.relative_to(run_dir)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)


def run_pullauta(
    laz: Path,
    ws: Workspace,
    pullauta: Path,
    ini: Path,
    *,
    force: bool = False,
    folder: str = "pullauta",
) -> PullautaOutputs:
    """Run pullauta in single-file mode on laz; cached by LAZ and ini contents.

    ``folder`` (under the terrain cache) keeps a second run beside the first.
    """
    if not laz.is_file():
        raise FileNotFoundError(f"no point cloud at {laz}")
    if not ini.is_file():
        raise FileNotFoundError(f"no pullauta ini at {ini}")
    workdir = ws.cache("terrain") / folder
    stamp = workdir / "run.json"
    log = workdir / "pullauta.log"
    recipe = _recipe(laz, ini)

    if not force and stamp.is_file() and json.loads(stamp.read_text(encoding="utf-8")) == recipe:
        outputs = collect_outputs(workdir, log)
        if "contours" in outputs.dxf:
            return outputs

    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=scratch_dir(laz, workdir)) as tmp:
        run_dir = Path(tmp)
        shutil.copyfile(ini, run_dir / "pullauta.ini")
        run_logged([str(pullauta), str(laz.resolve())], log, cwd=run_dir)
        copy_products(run_dir, workdir)

    outputs = collect_outputs(workdir, log)
    if "contours" not in outputs.dxf:
        raise ToolError(f"pullauta wrote no contours (temp/out2.dxf), see {log}")
    stamp.write_text(json.dumps(recipe), encoding="utf-8")
    return outputs

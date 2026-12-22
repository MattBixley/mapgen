"""Clip, clean and merge lidar tiles with LAStools (open-source tools only).

One ``las2las`` call reads every tile, keeps the points inside the buffered
bbox, drops noise (classes 7 and 18) and withheld points, and writes a single
merged LAZ. ``lasinfo`` then reports point and class counts and density.

The LAStools Linux builds need ``libjpeg.so.62`` (Ubuntu package ``libjpeg62``).
If it is missing the loader fails before the tool starts; that is reported
with the fix rather than as a bare exit code.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from mapgen.area import Area, BBox
from mapgen.cache import Workspace

DROP_CLASSES = (7, 18)  # low noise, high noise
MERGED_NAME = "points.laz"


class ToolError(RuntimeError):
    """An external program failed."""


@dataclass(frozen=True)
class LasReport:
    points: int
    classes: dict[int, int] = field(default_factory=dict)
    density: float | None = None  # all returns per m²
    min_xyz: tuple[float, float, float] | None = None
    max_xyz: tuple[float, float, float] | None = None


@dataclass(frozen=True)
class PreparedPoints:
    laz: Path
    report: LasReport | None
    report_path: Path | None


SCRATCH_PER_LAZ = 12  # LAS is ~6-7x its LAZ, pullauta temp/ ~6.5x: headroom


def scratch_dir(points: Path, fallback: Path) -> Path:
    """Where to put large scratch files made from ``points`` (a decompressed
    LAS, pullauta's temp/): the system temp folder (``TMPDIR``) when it has
    room, else ``fallback``. Under WSL the repo usually sits on a Windows
    drive (drvfs), where writing and re-reading GBs of scratch is 2.5-6x
    slower than on the Linux filesystem that holds /tmp."""
    tmp = Path(tempfile.gettempdir())
    try:
        free = shutil.disk_usage(tmp).free
    except OSError:
        return fallback
    return tmp if free > SCRATCH_PER_LAZ * points.stat().st_size else fallback


def run_logged(cmd: list[str], log: Path, *, cwd: Path | None = None) -> str:
    """Run a program, save stdout+stderr to log, raise ToolError on failure."""
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise ToolError(f"could not start {cmd[0]}: {exc}") from exc
    output = proc.stdout + proc.stderr
    log.write_text(f"$ {' '.join(cmd)}\n{output}", encoding="utf-8")
    if "error while loading shared libraries" in proc.stderr:
        raise ToolError(
            f"{Path(cmd[0]).name} is missing a shared library: {proc.stderr.strip()}\n"
            "For LAStools install libjpeg62 (sudo apt install libjpeg62), or point "
            "LD_LIBRARY_PATH at a folder holding libjpeg.so.62."
        )
    if proc.returncode != 0:
        tail = "\n".join(output.strip().splitlines()[-10:])
        raise ToolError(f"{Path(cmd[0]).name} failed (exit {proc.returncode}), see {log}:\n{tail}")
    return output


def las2las_command(list_file: Path, out: Path, bbox: BBox, las2las: Path) -> list[str]:
    minx, miny, maxx, maxy = bbox
    return [
        str(las2las),
        "-lof",
        str(list_file),
        "-merged",
        "-keep_xy",
        *(f"{v:.3f}" for v in (minx, miny, maxx, maxy)),
        "-drop_class",
        *(str(c) for c in DROP_CLASSES),
        "-drop_withheld",
        "-o",
        str(out),
    ]


_CLASS_LINE = re.compile(r"^\s*(\d+)\s+.*\((\d+)\)\s*$")
_NUM = r"(-?\d+(?:\.\d+)?)"


def parse_lasinfo(text: str) -> LasReport:
    """Read point count, class histogram, density and bounds from lasinfo output."""
    points = 0
    for key in ("extended number of point records", "number of point records"):
        m = re.search(rf"^\s*{key}:\s+(\d+)", text, re.MULTILINE)
        if m and int(m.group(1)) > 0:
            points = int(m.group(1))
            break

    classes: dict[int, int] = {}
    in_hist = False
    for line in text.splitlines():
        if "histogram of classification of points" in line:
            in_hist = True
            continue
        if in_hist:
            m = _CLASS_LINE.match(line)
            if not m:
                in_hist = False
                continue
            classes[int(m.group(2))] = classes.get(int(m.group(2)), 0) + int(m.group(1))

    density = None
    m = re.search(rf"point density:\s+all returns\s+{_NUM}", text)
    if m:
        density = float(m.group(1))

    def xyz(label: str) -> tuple[float, float, float] | None:
        found = re.search(rf"^\s*{label} x y z:\s+{_NUM}\s+{_NUM}\s+{_NUM}", text, re.MULTILINE)
        if not found:
            return None
        return (float(found.group(1)), float(found.group(2)), float(found.group(3)))

    return LasReport(points, classes, density, xyz("min"), xyz("max"))


def _file_stamp(path: Path) -> tuple[int, int]:
    st = path.stat()
    return st.st_size, st.st_mtime_ns


def prepare_points(
    tiles: list[Path],
    area: Area,
    ws: Workspace,
    las2las: Path,
    lasinfo: Path | None,
    *,
    force: bool = False,
) -> PreparedPoints:
    """Clip tiles to area.buffered_bbox, drop noise, merge to one LAZ (cached)."""
    if not tiles:
        raise ValueError("no lidar tiles to prepare")
    folder = ws.cache("terrain")
    out = folder / MERGED_NAME
    stamp = folder / "points.json"
    recipe = {
        # Surveys share tile names, and --refresh rewrites the same files.
        "tiles": [[t.parent.name, t.name, *_file_stamp(t)] for t in sorted(tiles)],
        "bbox": list(area.buffered_bbox),
        "drop_classes": list(DROP_CLASSES),
    }
    cached = (
        out.exists() and stamp.exists() and json.loads(stamp.read_text(encoding="utf-8")) == recipe
    )
    if force or not cached:
        list_file = folder / "tiles.txt"
        list_file.write_text("".join(f"{t.resolve()}\n" for t in tiles), encoding="utf-8")
        tmp = folder / "points.part.laz"
        tmp.unlink(missing_ok=True)
        run_logged(
            las2las_command(list_file, tmp, area.buffered_bbox, las2las), folder / "las2las.log"
        )
        if not tmp.exists() or tmp.stat().st_size == 0:
            raise ToolError("las2las wrote no points: does the bbox overlap the tiles?")
        tmp.replace(out)
        stamp.write_text(json.dumps(recipe), encoding="utf-8")

    if lasinfo is None:
        return PreparedPoints(out, None, None)
    report_path = folder / "lasinfo.json"
    info_stamp = folder / "lasinfo.stamp.json"
    st = out.stat()
    info_recipe = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
    if (
        report_path.exists()
        and info_stamp.exists()
        and json.loads(info_stamp.read_text(encoding="utf-8")) == info_recipe
    ):  # lasinfo -cd reads every point: 20-80 s on a merged cloud
        return PreparedPoints(out, report_from_json(report_path), report_path)
    text = run_logged(
        [str(lasinfo), "-i", str(out), "-cd", "-nv", "-stdout"], folder / "lasinfo.log"
    )
    report = parse_lasinfo(text)
    report_path.write_text(json.dumps(asdict(report), indent=2) + "\n", encoding="utf-8")
    info_stamp.write_text(json.dumps(info_recipe), encoding="utf-8")
    return PreparedPoints(out, report, report_path)


def report_from_json(path: Path) -> LasReport:
    """The LasReport that prepare_points saved as lasinfo.json."""
    d = json.loads(path.read_text(encoding="utf-8"))

    def xyz(v: list[float] | None) -> tuple[float, float, float] | None:
        return (float(v[0]), float(v[1]), float(v[2])) if v else None

    return LasReport(
        int(d["points"]),
        {int(k): int(v) for k, v in d.get("classes", {}).items()},
        d.get("density"),
        xyz(d.get("min_xyz")),
        xyz(d.get("max_xyz")),
    )

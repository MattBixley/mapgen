"""Expected errors are one line; misspelt settings are named."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from mapgen import cli
from mapgen.area import load_area, unknown_settings

runner = CliRunner()
AREA = "name: demo\nbbox: [1299812, 5004931, 1300640, 5006001]\n"


@pytest.fixture(autouse=True)
def _maps_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "areas").mkdir()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (None, "no area file at"),
        (AREA + "scale: 10000\n", "use map: forest"),
        (AREA + "title: [oops\n", "expected ',' or ']'"),
        ("name: demo\n", "needs a value for bbox"),
    ],
)
def test_a_wrong_area_file_is_one_line_of_error(text: str | None, message: str) -> None:
    if text is not None:
        Path("areas/demo.yaml").write_text(text, encoding="utf-8")
    result = runner.invoke(cli.app, ["build", "demo"])
    assert result.exit_code == 1
    assert result.output.startswith("mapgen: ") and message in result.output
    assert "Traceback" not in result.output and "mapgen -v build" in result.output


def test_verbose_and_bugs_keep_their_traceback(monkeypatch: pytest.MonkeyPatch) -> None:
    result = runner.invoke(cli.app, ["-v", "build", "demo"])
    assert isinstance(result.exception, FileNotFoundError)

    def bug(*args: object) -> None:
        raise KeyError("a bug")

    monkeypatch.setattr("mapgen.area.load_area", bug)
    assert isinstance(runner.invoke(cli.app, ["build", "demo"]).exception, KeyError)


def test_unknown_settings_name_the_closest(caplog: pytest.LogCaptureFixture) -> None:
    path = Path("areas/demo.yaml")
    path.write_text(AREA + "vegitation: lidar\nlidar: {sorce: none}\nzzz: 1\n", encoding="utf-8")
    load_area("demo")
    assert "'vegitation' is ignored, did you mean 'vegetation'?" in caplog.text
    assert "unknown lidar setting 'sorce' is ignored, did you mean 'source'?" in caplog.text
    assert "'zzz' is ignored\n" in caplog.text


def test_shipped_areas_have_no_unknown_settings() -> None:
    import yaml

    for path in (Path(__file__).parents[1] / "areas").glob("*.yaml"):
        assert unknown_settings(yaml.safe_load(path.read_text(encoding="utf-8"))) == [], path

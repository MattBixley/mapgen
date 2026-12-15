"""``python -m mapgen`` runs the command-line interface."""

from mapgen.cli import app

if __name__ == "__main__":  # pragma: no cover
    app(prog_name="mapgen")

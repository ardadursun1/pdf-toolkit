"""Application entry point: ``python -m pdftoolkit.main``."""

import argparse
import logging
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from pdftoolkit import strings
from pdftoolkit.ui.main_window import MainWindow
from pdftoolkit.ui.theme import (
    apply_language,
    apply_theme,
    capture_system_palette,
    load_language_mode,
    load_theme_mode,
)


def _parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("pdf_path", nargs="?", default=None)
    return parser.parse_known_args(argv[1:])


def main() -> int:
    """Start the Qt application and return its exit code."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    args, qt_args = _parse_args(sys.argv)
    app = QApplication([sys.argv[0], *qt_args])
    app.setStyle("Fusion")
    capture_system_palette(app)
    apply_theme(app, load_theme_mode())

    apply_language(load_language_mode())
    app.setApplicationName(strings.get("app_title"))

    window = MainWindow()
    window.show()

    if args.pdf_path:
        window.load_pdf(Path(args.pdf_path))

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

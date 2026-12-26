"""Application entry point: ``python -m pdftoolkit.main``."""

import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QFileOpenEvent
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


def extract_startup_paths(args: Sequence[str]) -> list[Path]:
    """Extract candidate file paths from Qt-stripped CLI arguments (skipping ``-*`` flags)."""
    return [Path(arg) for arg in args if arg and not arg.startswith("-")]


class FileOpenEventFilter(QObject):
    """Intercepts macOS ``QFileOpenEvent`` and routes the PDF path to ``MainWindow``."""

    def __init__(self, window: MainWindow, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._window = window

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FileOpen and isinstance(event, QFileOpenEvent):
            file_path = event.file()
            if file_path:
                self._window.open_startup_files([Path(file_path)])
                return True
        return super().eventFilter(watched, event)


def main() -> int:
    """Start the Qt application and return its exit code."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    capture_system_palette(app)
    apply_theme(app, load_theme_mode())

    apply_language(load_language_mode())
    app.setApplicationName(strings.get("app_title"))

    window = MainWindow()
    open_filter = FileOpenEventFilter(window, parent=app)
    app.installEventFilter(open_filter)
    window.show()

    startup_paths = extract_startup_paths(app.arguments()[1:])
    if startup_paths:
        window.open_startup_files(startup_paths)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

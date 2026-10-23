"""Application entry point: ``python -m pdftoolkit.main``."""

import logging
import sys

from PySide6.QtCore import QLocale
from PySide6.QtWidgets import QApplication

from pdftoolkit import strings
from pdftoolkit.ui.main_window import MainWindow


def main() -> int:
    """Start the Qt application and return its exit code."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    app = QApplication(sys.argv)
    strings.set_language(QLocale.system().name())
    app.setApplicationName(strings.get("app_title"))

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

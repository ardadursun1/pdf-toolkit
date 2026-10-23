"""Main application window."""

import logging
from pathlib import Path

from PySide6.QtWidgets import QMainWindow, QVBoxLayout, QWidget

from pdftoolkit import strings
from pdftoolkit.core import (
    CorruptedPdfError,
    EncryptedPdfError,
    PdfAccessError,
    PdfNotFoundError,
    PdfToolkitError,
    get_pdf_info,
)
from pdftoolkit.ui.drop_area import DropArea

logger = logging.getLogger(__name__)

_ERROR_KEYS: dict[type[PdfToolkitError], str] = {
    PdfNotFoundError: "error_not_found",
    PdfAccessError: "error_access",
    EncryptedPdfError: "error_encrypted",
    CorruptedPdfError: "error_corrupted",
}

_SIZE_UNITS = ("B", "KB", "MB", "GB", "TB")
_BYTES_PER_UNIT = 1024


def format_file_size(size_in_bytes: int) -> str:
    """Return a human-readable size such as ``"1.4 MB"``."""
    size = float(size_in_bytes)
    unit_index = 0
    while size >= _BYTES_PER_UNIT and unit_index < len(_SIZE_UNITS) - 1:
        size /= _BYTES_PER_UNIT
        unit_index += 1
    if unit_index == 0:
        return f"{size_in_bytes} {_SIZE_UNITS[0]}"
    return f"{size:.1f} {_SIZE_UNITS[unit_index]}"


class MainWindow(QMainWindow):
    """Top-level window hosting the PDF drop area."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(strings.get("app_title"))
        self.resize(640, 420)

        self._drop_area = DropArea()
        self._drop_area.file_selected.connect(self.load_pdf)
        self._drop_area.invalid_file.connect(
            lambda: self._drop_area.show_status(strings.get("error_not_pdf"), is_error=True)
        )

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.addWidget(self._drop_area)
        self.setCentralWidget(container)

    def load_pdf(self, path: Path) -> None:
        """Read basic info for ``path`` and show it, or show a localized error."""
        try:
            info = get_pdf_info(path)
        except PdfToolkitError as exc:
            logger.warning("Could not read PDF: %s", exc)
            key = _ERROR_KEYS.get(type(exc), "error_unexpected")
            self._drop_area.show_status(strings.get(key, name=path.name), is_error=True)
            return

        summary = strings.get(
            "file_summary", name=info.path.name, size=format_file_size(info.file_size)
        )
        self._drop_area.show_status(summary)

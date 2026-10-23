"""Drag-and-drop target for PDF files."""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent
from PySide6.QtWidgets import QFileDialog, QFrame, QLabel, QPushButton, QVBoxLayout

from pdftoolkit import strings

PDF_SUFFIX = ".pdf"
ERROR_COLOR = "#d9534f"  # readable on both light and dark backgrounds

# Colors come from the active palette so the widget follows light/dark themes.
_STYLE_SHEET = """
#dropArea {
    border: 2px dashed palette(placeholder-text);
    border-radius: 12px;
}
#dropArea[dragActive="true"] {
    border-color: palette(highlight);
    background-color: palette(alternate-base);
}
"""


class DropArea(QFrame):
    """Accepts a PDF via drag-and-drop or a file dialog and displays a status line."""

    file_selected = Signal(Path)
    invalid_file = Signal()

    def __init__(self, parent: QFrame | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("dropArea")
        self.setAcceptDrops(True)
        self.setStyleSheet(_STYLE_SHEET)
        self.setMinimumSize(420, 260)

        hint_label = QLabel(strings.get("drop_hint"))
        hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint_font = hint_label.font()
        hint_font.setPointSizeF(hint_font.pointSizeF() * 1.3)
        hint_label.setFont(hint_font)

        browse_button = QPushButton(strings.get("browse_button"))
        browse_button.clicked.connect(self._open_file_dialog)

        self._status_label = QLabel()
        self._status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_label.setWordWrap(True)
        self._status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        layout = QVBoxLayout(self)
        layout.addStretch()
        layout.addWidget(hint_label)
        layout.addWidget(browse_button, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addSpacing(16)
        layout.addWidget(self._status_label)
        layout.addStretch()

    def show_status(self, text: str, is_error: bool = False) -> None:
        """Display a status line below the drop hint."""
        self._status_label.setStyleSheet(f"color: {ERROR_COLOR};" if is_error else "")
        self._status_label.setText(text)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()
            self._set_drag_active(True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_drag_active(False)
        local_paths = [
            Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()
        ]
        pdf_paths = [path for path in local_paths if path.suffix.lower() == PDF_SUFFIX]
        event.acceptProposedAction()
        if pdf_paths:
            self.file_selected.emit(pdf_paths[0])
        else:
            self.invalid_file.emit()

    def _open_file_dialog(self) -> None:
        file_name, _ = QFileDialog.getOpenFileName(
            self,
            strings.get("file_dialog_title"),
            "",
            strings.get("file_dialog_filter"),
        )
        if file_name:
            self.file_selected.emit(Path(file_name))

    def _set_drag_active(self, active: bool) -> None:
        self.setProperty("dragActive", active)
        self.style().unpolish(self)
        self.style().polish(self)

"""Drag-and-drop target for single or multiple PDF files."""

from pathlib import Path

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent
from PySide6.QtWidgets import QFileDialog, QFrame, QLabel, QPushButton, QVBoxLayout

from pdftoolkit import strings
from pdftoolkit.ui.theme import load_last_input_dir, save_last_input_dir

PDF_SUFFIX = ".pdf"

# Colors come exclusively from the active palette so the widget follows light/dark themes.
_STYLE_SHEET = """
#dropArea {
    border: 2px dashed palette(placeholder-text);
    border-radius: 12px;
    background-color: palette(base);
}
#dropArea:disabled {
    border: 2px dashed palette(mid);
    background-color: palette(window);
}
#dropArea[dragActive="true"] {
    border-color: palette(highlight);
    background-color: palette(alternate-base);
}
#dropStatusLabel {
    color: palette(window-text);
    padding: 4px 8px;
}
#dropStatusLabel[error="true"] {
    color: palette(window-text);
    background-color: palette(alternate-base);
    border: 1px solid palette(highlight);
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
}
"""


class DropArea(QFrame):
    """Accepts PDF file(s) via drag-and-drop or a file dialog and displays a status line."""

    file_selected = Signal(Path)
    files_selected = Signal(list)
    invalid_file = Signal()
    multiple_files_dropped = Signal()

    def __init__(
        self,
        parent: QFrame | None = None,
        *,
        multiple: bool = False,
        min_height: int = 150,
        dialog_title_key: str | None = None,
        compact: bool = False,
        allowed_extensions: frozenset[str] | None = None,
        file_filter_key: str = "file_dialog_filter",
        hint_key: str | None = None,
        button_key: str | None = None,
        settings: QSettings | None = None,
    ) -> None:
        super().__init__(parent)
        self._multiple = multiple
        self._settings = settings
        self._allowed_extensions: frozenset[str] = (
            frozenset(ext.lower() for ext in allowed_extensions)
            if allowed_extensions is not None
            else frozenset({PDF_SUFFIX})
        )
        self._file_filter_key = file_filter_key
        self._dialog_title_key = dialog_title_key or (
            "merge_file_dialog_title" if multiple else "file_dialog_title"
        )
        self.setObjectName("dropArea")
        self.setAcceptDrops(True)
        self.setStyleSheet(_STYLE_SHEET)
        self.setMinimumSize(420, min_height)

        self._hint_key = hint_key or ("merge_drop_hint" if multiple else "drop_hint")
        self._button_key = button_key or ("merge_add_button" if multiple else "browse_button")

        self._hint_label = QLabel(strings.get(self._hint_key))
        self._hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint_font = self._hint_label.font()
        hint_font.setPointSizeF(hint_font.pointSizeF() * 1.25)
        hint_font.setBold(True)
        self._hint_label.setFont(hint_font)

        self._browse_button = QPushButton(strings.get(self._button_key))
        self._browse_button.clicked.connect(self._open_file_dialog)

        self._status_label = QLabel()
        self._status_label.setObjectName("dropStatusLabel")
        self._status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_label.setWordWrap(True)
        self._status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._status_label.setVisible(False)

        layout = QVBoxLayout(self)
        v_pad = 8 if compact else 14
        gap_1 = 3 if compact else 6
        gap_2 = 4 if compact else 8
        layout.setContentsMargins(16, v_pad, 16, v_pad)
        layout.addStretch()
        layout.addWidget(self._hint_label)
        layout.addSpacing(gap_1)
        layout.addWidget(self._browse_button, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addSpacing(gap_2)
        layout.addWidget(self._status_label)
        layout.addStretch()

    @property
    def multiple(self) -> bool:
        """Return ``True`` when configured for multi-file PDF selection."""
        return self._multiple

    @property
    def browse_button(self) -> QPushButton:
        """Button that opens the file chooser dialog."""
        return self._browse_button

    @property
    def status_label(self) -> QLabel:
        """Label displaying the loaded PDF info or error status."""
        return self._status_label

    def status_text(self) -> str:
        """Return the current text shown in the status label."""
        return self._status_label.text()

    def is_error_status(self) -> bool:
        """Return ``True`` if the current status line represents an error."""
        return bool(self._status_label.property("error"))

    def show_status(self, text: str, is_error: bool = False) -> None:
        """Display a status line below the drop hint."""
        self._status_label.setProperty("error", is_error)
        self._status_label.setText(text)
        self._status_label.setVisible(bool(text))
        self._status_label.style().unpolish(self._status_label)
        self._status_label.style().polish(self._status_label)

    def retranslate_ui(self) -> None:
        """Refresh static hint and browse button labels without clearing status."""
        self._hint_label.setText(strings.get(self._hint_key))
        self._browse_button.setText(strings.get(self._button_key))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if not self.isEnabled():
            event.ignore()
            return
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
        if not self.isEnabled():
            event.ignore()
            return
        local_paths = [
            Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()
        ]
        accepted_paths = [
            path
            for path in local_paths
            if path.suffix.lower() in self._allowed_extensions and not path.is_dir()
        ]
        event.acceptProposedAction()

        if self._multiple:
            if accepted_paths:
                # Pass all dropped local paths so mixed drops report rejected items too.
                self.files_selected.emit(local_paths)
            else:
                self.invalid_file.emit()
            return

        if accepted_paths:
            self.file_selected.emit(accepted_paths[0])
            if len(local_paths) > 1:
                self.multiple_files_dropped.emit()
        else:
            self.invalid_file.emit()

    def open_file_dialog(self) -> None:
        """Open the file chooser dialog if this drop area is enabled."""
        if not self.isEnabled():
            return
        self._open_file_dialog()

    def _open_file_dialog(self) -> None:
        start_dir = load_last_input_dir(self._settings)
        if self._multiple:
            file_names, _ = QFileDialog.getOpenFileNames(
                self,
                strings.get(self._dialog_title_key),
                start_dir,
                strings.get(self._file_filter_key),
            )
            if file_names:
                save_last_input_dir(Path(file_names[0]).parent, self._settings)
                self.files_selected.emit([Path(name) for name in file_names])
            return

        file_name, _ = QFileDialog.getOpenFileName(
            self,
            strings.get(self._dialog_title_key),
            start_dir,
            strings.get(self._file_filter_key),
        )
        if file_name:
            save_last_input_dir(Path(file_name).parent, self._settings)
            self.file_selected.emit(Path(file_name))

    def _set_drag_active(self, active: bool) -> None:
        self.setProperty("dragActive", active)
        self.style().unpolish(self)
        self.style().polish(self)

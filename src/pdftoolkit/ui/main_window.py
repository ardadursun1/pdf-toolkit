"""Main application window for PDF compression."""

import logging
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QUrl
from PySide6.QtGui import QCloseEvent, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from pdftoolkit import strings
from pdftoolkit.core import (
    CompressionPreset,
    CompressionResult,
    CorruptedPdfError,
    EncryptedPdfError,
    PdfAccessError,
    PdfInfo,
    PdfNotFoundError,
    PdfToolkitError,
    PdfWriteError,
    get_pdf_info,
)
from pdftoolkit.core.compress import OUTPUT_TAG
from pdftoolkit.core.paths import default_output_path
from pdftoolkit.ui.drop_area import DropArea
from pdftoolkit.ui.worker import CompressionWorker

logger = logging.getLogger(__name__)

_ERROR_KEYS: dict[type[PdfToolkitError], str] = {
    PdfNotFoundError: "error_not_found",
    PdfAccessError: "error_access",
    EncryptedPdfError: "error_encrypted",
    CorruptedPdfError: "error_corrupted",
    PdfWriteError: "error_write",
}

_SIZE_UNITS = ("B", "KB", "MB", "GB", "TB")
_BYTES_PER_UNIT = 1024

_WINDOW_STYLE_SHEET = """
QGroupBox {
    border: 1px solid palette(mid);
    border-radius: 8px;
    margin-top: 8px;
    padding-top: 8px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}
#resultHeadlineLabel {
    font-weight: 600;
}
#warningsBox {
    background-color: palette(alternate-base);
    color: palette(window-text);
    border: 1px solid palette(highlight);
    border-radius: 6px;
    padding: 6px 10px;
}
#detailsBox {
    background-color: palette(alternate-base);
    border: 1px solid palette(mid);
    border-radius: 6px;
    padding: 6px 10px;
}
#errorDetailsText {
    background-color: palette(base);
    color: palette(window-text);
    border: 1px solid palette(mid);
    border-radius: 6px;
}
"""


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
    """Top-level window hosting PDF selection, preset options, progress, and results."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(strings.get("app_title"))
        self.resize(680, 620)
        self.setStyleSheet(_WINDOW_STYLE_SHEET)

        self._current_pdf: PdfInfo | None = None
        self._output_dir: Path | None = None
        self._last_result: CompressionResult | None = None
        self._thread: QThread | None = None
        self._worker: CompressionWorker | None = None
        self._close_after_stop: bool = False

        self._drop_area = DropArea()
        self._drop_area.file_selected.connect(self.load_pdf)
        self._drop_area.invalid_file.connect(self._on_invalid_file)
        self._drop_area.multiple_files_dropped.connect(self._on_multiple_files_dropped)

        # Preset selection group
        self._preset_group = QGroupBox(strings.get("preset_group_title"))
        preset_layout = QVBoxLayout(self._preset_group)
        preset_layout.setSpacing(6)

        self._radio_low = QRadioButton(strings.get("preset_low_label"))
        self._radio_medium = QRadioButton(strings.get("preset_medium_label"))
        self._radio_high = QRadioButton(strings.get("preset_high_label"))
        self._radio_medium.setChecked(True)

        self._preset_buttons = QButtonGroup(self)
        self._preset_buttons.addButton(self._radio_low)
        self._preset_buttons.addButton(self._radio_medium)
        self._preset_buttons.addButton(self._radio_high)

        preset_layout.addWidget(self._radio_low)
        preset_layout.addWidget(self._radio_medium)
        preset_layout.addWidget(self._radio_high)

        # Output folder group
        self._output_group = QGroupBox(strings.get("output_group_title"))
        output_layout = QHBoxLayout(self._output_group)
        self._output_path_label = QLabel(strings.get("output_path_placeholder"))
        self._output_path_label.setWordWrap(True)
        self._output_path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._change_folder_button = QPushButton(strings.get("change_folder_button"))
        self._change_folder_button.setEnabled(False)
        self._change_folder_button.clicked.connect(self._choose_output_folder)
        output_layout.addWidget(self._output_path_label, stretch=1)
        output_layout.addWidget(self._change_folder_button)

        # Action & progress bar row
        action_row = QHBoxLayout()
        self._compress_button = QPushButton(strings.get("compress_button"))
        self._compress_button.setEnabled(False)
        self._compress_button.setMinimumHeight(34)
        self._compress_button.clicked.connect(self.start_compression)

        self._progress_bar = QProgressBar()
        self._progress_bar.setVisible(False)
        self._progress_bar.setTextVisible(True)

        self._cancel_button = QPushButton(strings.get("cancel_button"))
        self._cancel_button.setVisible(False)
        self._cancel_button.setMinimumHeight(34)
        self._cancel_button.clicked.connect(self.cancel_compression)

        action_row.addWidget(self._compress_button)
        action_row.addWidget(self._progress_bar, stretch=1)
        action_row.addWidget(self._cancel_button)

        self._progress_status_label = QLabel()
        self._progress_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._progress_status_label.setVisible(False)

        # Result panel
        self._result_group = QGroupBox(strings.get("result_group_title"))
        self._result_group.setVisible(False)
        result_layout = QVBoxLayout(self._result_group)
        result_layout.setSpacing(6)

        self._result_headline_label = QLabel()
        self._result_headline_label.setObjectName("resultHeadlineLabel")
        self._result_headline_label.setWordWrap(True)
        self._result_headline_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self._result_size_label = QLabel()
        self._result_size_label.setWordWrap(True)
        self._result_size_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self._result_images_label = QLabel()
        self._result_images_label.setWordWrap(True)
        self._result_images_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self._warnings_title_label = QLabel(strings.get("warnings_title"))
        warnings_font = self._warnings_title_label.font()
        warnings_font.setBold(True)
        self._warnings_title_label.setFont(warnings_font)
        self._warnings_title_label.setVisible(False)

        self._warnings_label = QLabel()
        self._warnings_label.setObjectName("warningsBox")
        self._warnings_label.setWordWrap(True)
        self._warnings_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._warnings_label.setVisible(False)

        self._details_title_label = QLabel(strings.get("details_title"))
        details_font = self._details_title_label.font()
        details_font.setBold(True)
        self._details_title_label.setFont(details_font)
        self._details_title_label.setVisible(False)

        self._details_label = QLabel()
        self._details_label.setObjectName("detailsBox")
        self._details_label.setWordWrap(True)
        self._details_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._details_label.setVisible(False)

        result_button_row = QHBoxLayout()
        result_button_row.addStretch()
        self._show_in_folder_button = QPushButton(strings.get("show_in_folder_button"))
        self._show_in_folder_button.clicked.connect(self._open_output_folder)
        result_button_row.addWidget(self._show_in_folder_button)

        result_layout.addWidget(self._result_headline_label)
        result_layout.addWidget(self._result_size_label)
        result_layout.addWidget(self._result_images_label)
        result_layout.addWidget(self._warnings_title_label)
        result_layout.addWidget(self._warnings_label)
        result_layout.addWidget(self._details_title_label)
        result_layout.addWidget(self._details_label)
        result_layout.addLayout(result_button_row)

        # Unexpected error details panel
        self._error_group = QGroupBox(strings.get("error_details_title"))
        self._error_group.setVisible(False)
        error_layout = QVBoxLayout(self._error_group)
        self._error_details_text = QPlainTextEdit()
        self._error_details_text.setObjectName("errorDetailsText")
        self._error_details_text.setReadOnly(True)
        self._error_details_text.setMaximumHeight(90)

        error_btn_row = QHBoxLayout()
        error_btn_row.addStretch()
        self._copy_error_button = QPushButton(strings.get("copy_error_button"))
        self._copy_error_button.clicked.connect(self._copy_error_details)
        error_btn_row.addWidget(self._copy_error_button)

        error_layout.addWidget(self._error_details_text)
        error_layout.addLayout(error_btn_row)

        # Central layout
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        layout.addWidget(self._drop_area)
        layout.addWidget(self._preset_group)
        layout.addWidget(self._output_group)
        layout.addLayout(action_row)
        layout.addWidget(self._progress_status_label)
        layout.addWidget(self._result_group)
        layout.addWidget(self._error_group)
        layout.addStretch()
        self.setCentralWidget(container)

    # --- Properties for inspection & testing ------------------------------------

    @property
    def drop_area(self) -> DropArea:
        """Drag-and-drop area widget."""
        return self._drop_area

    @property
    def current_pdf(self) -> PdfInfo | None:
        """Currently loaded PDF metadata, or ``None``."""
        return self._current_pdf

    @property
    def compress_button(self) -> QPushButton:
        """Button that starts compression."""
        return self._compress_button

    @property
    def cancel_button(self) -> QPushButton:
        """Button that cancels an in-progress compression."""
        return self._cancel_button

    @property
    def change_folder_button(self) -> QPushButton:
        """Button that selects a different output folder."""
        return self._change_folder_button

    @property
    def show_in_folder_button(self) -> QPushButton:
        """Button that opens the output folder in the system file manager."""
        return self._show_in_folder_button

    @property
    def progress_bar(self) -> QProgressBar:
        """Progress bar widget."""
        return self._progress_bar

    @property
    def result_group(self) -> QGroupBox:
        """Group box displaying compression results."""
        return self._result_group

    @property
    def warnings_label(self) -> QLabel:
        """Label displaying document integrity warnings inside the result panel."""
        return self._warnings_label

    @property
    def error_group(self) -> QGroupBox:
        """Group box displaying copyable unexpected error details."""
        return self._error_group

    def is_running(self) -> bool:
        """Return ``True`` while a background compression job is active."""
        return self._thread is not None and self._thread.isRunning()

    def selected_preset(self) -> CompressionPreset:
        """Return the currently selected ``CompressionPreset``."""
        if self._radio_low.isChecked():
            return CompressionPreset.LOW
        if self._radio_high.isChecked():
            return CompressionPreset.HIGH
        return CompressionPreset.MEDIUM

    def set_selected_preset(self, preset: CompressionPreset) -> None:
        """Select the radio button matching ``preset``."""
        if preset is CompressionPreset.LOW:
            self._radio_low.setChecked(True)
        elif preset is CompressionPreset.HIGH:
            self._radio_high.setChecked(True)
        else:
            self._radio_medium.setChecked(True)

    def desired_output_path(self) -> Path | None:
        """Return the desired output file path for the loaded PDF, or ``None``."""
        if self._current_pdf is None:
            return None
        default_path = default_output_path(self._current_pdf.path, OUTPUT_TAG)
        if self._output_dir is None or self._output_dir == self._current_pdf.path.parent:
            return default_path
        return self._output_dir / default_path.name

    def set_output_directory(self, folder: Path) -> None:
        """Set a custom output directory and refresh the target path label."""
        self._output_dir = Path(folder)
        self._update_output_label()

    # --- PDF loading & folder selection -----------------------------------------

    def load_pdf(self, path: Path) -> None:
        """Read basic info for ``path`` and show it, or show a localized error."""
        if self.is_running():
            return

        pdf_path = Path(path)
        self._clear_feedback_panels()

        if pdf_path.is_dir() or pdf_path.suffix.lower() != ".pdf":
            self._reset_loaded_pdf()
            self._drop_area.show_status(strings.get("error_not_pdf"), is_error=True)
            return

        try:
            info = get_pdf_info(pdf_path)
        except PdfToolkitError as exc:
            logger.warning("Could not read PDF: %s", exc)
            self._reset_loaded_pdf()
            key = _ERROR_KEYS.get(type(exc), "error_unexpected")
            self._drop_area.show_status(strings.get(key, name=pdf_path.name), is_error=True)
            return
        except Exception as exc:
            logger.exception("Unexpected error reading PDF %s", pdf_path)
            self._reset_loaded_pdf()
            self._show_unexpected_error(exc)
            return

        self._current_pdf = info
        self._output_dir = info.path.parent
        summary = strings.get(
            "file_info_summary",
            name=info.path.name,
            pages=info.page_count,
            size=format_file_size(info.file_size),
        )
        self._drop_area.show_status(summary, is_error=False)
        self._update_output_label()
        self._change_folder_button.setEnabled(True)
        self._compress_button.setEnabled(True)

    def _on_invalid_file(self) -> None:
        if self.is_running():
            return
        self._clear_feedback_panels()
        self._reset_loaded_pdf()
        self._drop_area.show_status(strings.get("error_not_pdf"), is_error=True)

    def _on_multiple_files_dropped(self) -> None:
        current = self._drop_area.status_text()
        notice = strings.get("single_file_notice")
        if current:
            self._drop_area.show_status(
                f"{current}\n{notice}", is_error=self._drop_area.is_error_status()
            )
        else:
            self._drop_area.show_status(notice, is_error=False)

    def _reset_loaded_pdf(self) -> None:
        self._current_pdf = None
        self._output_dir = None
        self._output_path_label.setText(strings.get("output_path_placeholder"))
        self._change_folder_button.setEnabled(False)
        self._compress_button.setEnabled(False)

    def _update_output_label(self) -> None:
        desired = self.desired_output_path()
        if desired is None:
            self._output_path_label.setText(strings.get("output_path_placeholder"))
        else:
            self._output_path_label.setText(strings.get("output_path_label", path=str(desired)))

    def _choose_output_folder(self) -> None:
        if self._current_pdf is None or self.is_running():
            return
        start_dir = str(self._output_dir or self._current_pdf.path.parent)
        chosen = QFileDialog.getExistingDirectory(
            self,
            strings.get("output_folder_dialog_title"),
            start_dir,
        )
        if chosen:
            self.set_output_directory(Path(chosen))

    # --- Compression execution & worker lifecycle -------------------------------

    def start_compression(self) -> None:
        """Start compressing the loaded PDF on a background ``QThread``."""
        if self._current_pdf is None or self.is_running():
            return

        desired_output = self.desired_output_path()
        preset = self.selected_preset()

        self._clear_feedback_panels()
        self._set_running_state(True)
        # Indeterminate progress until the first progress(done, total) callback arrives.
        self._progress_bar.setRange(0, 0)
        self._progress_status_label.setText(strings.get("status_preparing"))
        self._progress_status_label.setVisible(True)

        thread = QThread(self)
        worker = CompressionWorker(
            source=self._current_pdf.path,
            preset=preset,
            output=desired_output,
        )
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.progress.connect(self._on_worker_progress)
        worker.finished.connect(self._on_worker_finished)
        worker.cancelled.connect(self._on_worker_cancelled)
        worker.failed.connect(self._on_worker_failed)

        worker.finished.connect(thread.quit)
        worker.cancelled.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._on_thread_finished)

        self._thread = thread
        self._worker = worker
        thread.start()

    def cancel_compression(self) -> None:
        """Request cooperative cancellation of the active compression job."""
        if self._worker is not None and self.is_running():
            self._cancel_button.setEnabled(False)
            self._progress_status_label.setText(strings.get("status_cancelling"))
            self._progress_status_label.setVisible(True)
            self._worker.cancel()

    def _on_worker_progress(self, done: int, total: int) -> None:
        if total > 0:
            self._progress_bar.setRange(0, total)
            self._progress_bar.setValue(done)
            self._progress_status_label.setText(
                strings.get("status_compressing", done=done, total=total)
            )
        else:
            self._progress_bar.setRange(0, 0)
            self._progress_status_label.setText(strings.get("status_preparing"))
        self._progress_status_label.setVisible(True)

    def _on_worker_finished(self, result: CompressionResult) -> None:
        self._last_result = result
        self._progress_status_label.setVisible(False)
        self._populate_result_panel(result)

    def _on_worker_cancelled(self) -> None:
        self._progress_status_label.setText(strings.get("status_cancelled"))
        self._progress_status_label.setVisible(True)

    def _on_worker_failed(self, exc: Exception) -> None:
        self._progress_status_label.setVisible(False)
        if isinstance(exc, PdfToolkitError):
            logger.warning("Compression failed with expected error: %s", exc)
            key = _ERROR_KEYS.get(type(exc), "error_unexpected")
            self._drop_area.show_status(strings.get(key, name=exc.path.name), is_error=True)
        else:
            logger.exception("Compression failed with unexpected error: %s", exc)
            self._show_unexpected_error(exc)

    def _on_thread_finished(self) -> None:
        if self._thread is not None:
            self._thread.deleteLater()
        self._thread = None
        self._worker = None
        self._set_running_state(False)
        if self._close_after_stop:
            self._close_after_stop = False
            self.close()

    def _set_running_state(self, running: bool) -> None:
        has_pdf = self._current_pdf is not None
        self._drop_area.setEnabled(not running)
        self._preset_group.setEnabled(not running)
        self._radio_low.setEnabled(not running)
        self._radio_medium.setEnabled(not running)
        self._radio_high.setEnabled(not running)
        self._change_folder_button.setEnabled(not running and has_pdf)
        self._compress_button.setEnabled(not running and has_pdf)

        self._progress_bar.setVisible(running)
        self._cancel_button.setVisible(running)
        self._cancel_button.setEnabled(running)

    # --- Result and error panels ------------------------------------------------

    def _clear_feedback_panels(self) -> None:
        self._last_result = None
        self._result_group.setVisible(False)
        self._warnings_title_label.setVisible(False)
        self._warnings_label.setVisible(False)
        self._warnings_label.clear()
        self._details_title_label.setVisible(False)
        self._details_label.setVisible(False)
        self._details_label.clear()
        self._error_group.setVisible(False)
        self._error_details_text.clear()
        self._copy_error_button.setText(strings.get("copy_error_button"))
        self._progress_status_label.setVisible(False)
        self._progress_status_label.clear()

    def _populate_result_panel(self, result: CompressionResult) -> None:
        size_text = strings.get(
            "result_size_summary",
            original=format_file_size(result.original_size),
            compressed=format_file_size(result.compressed_size),
            savings=f"{result.savings_percent:.1f}",
        )
        if result.already_optimized:
            self._result_headline_label.setText(strings.get("result_already_optimized"))
            self._result_size_label.setText(size_text)
            self._show_in_folder_button.setVisible(False)
        else:
            self._result_headline_label.setText(size_text)
            output_name = result.output_path.name if result.output_path is not None else ""
            self._result_size_label.setText(strings.get("result_output_file", name=output_name))
            self._show_in_folder_button.setVisible(result.output_path is not None)

        self._result_images_label.setText(
            strings.get(
                "result_images_summary",
                processed=result.images_processed,
                unchanged=result.images_unchanged,
                skipped=result.images_skipped,
            )
        )

        warning_lines: list[str] = []
        if not result.already_optimized:
            if result.has_digital_signature:
                warning_lines.append(
                    strings.get("warning_item", warning=strings.get("warning_digital_signature"))
                )
            if result.encryption_removed:
                warning_lines.append(
                    strings.get("warning_item", warning=strings.get("warning_encryption_removed"))
                )
            if result.is_pdfa:
                warning_lines.append(
                    strings.get("warning_item", warning=strings.get("warning_pdfa"))
                )

        if warning_lines:
            self._warnings_label.setText("\n".join(warning_lines))
            self._warnings_title_label.setVisible(True)
            self._warnings_label.setVisible(True)
        else:
            self._warnings_title_label.setVisible(False)
            self._warnings_label.setVisible(False)

        detail_lines: list[str] = []
        for reason_code, count in result.unchanged_reasons.items():
            detail_lines.append(
                strings.get("reason_item", reason=strings.format_reason(reason_code), count=count)
            )
        for reason_code, count in result.skip_reasons.items():
            detail_lines.append(
                strings.get("reason_item", reason=strings.format_reason(reason_code), count=count)
            )

        if detail_lines:
            self._details_label.setText("\n".join(detail_lines))
            self._details_title_label.setVisible(True)
            self._details_label.setVisible(True)
        else:
            self._details_title_label.setVisible(False)
            self._details_label.setVisible(False)

        self._result_group.setVisible(True)

    def _show_unexpected_error(self, exc: Exception) -> None:
        self._drop_area.show_status(strings.get("error_unexpected_general"), is_error=True)
        self._error_details_text.setPlainText(f"{type(exc).__name__}: {exc}")
        self._copy_error_button.setText(strings.get("copy_error_button"))
        self._error_group.setVisible(True)

    def _copy_error_details(self) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._error_details_text.toPlainText())
            self._copy_error_button.setText(strings.get("copied_error_button"))

    def _open_output_folder(self) -> None:
        if self._last_result is not None and self._last_result.output_path is not None:
            folder = self._last_result.output_path.parent
        elif self._current_pdf is not None:
            folder = self._output_dir or self._current_pdf.path.parent
        else:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve())))

    # --- Window close handling --------------------------------------------------

    def closeEvent(self, event: QCloseEvent) -> None:
        """If compression is running, cancel cleanly first and close once finished."""
        if self.is_running():
            self._close_after_stop = True
            self.cancel_compression()
            event.ignore()
            return
        super().closeEvent(event)

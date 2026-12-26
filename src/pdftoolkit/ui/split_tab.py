"""Split tab widget hosting single-PDF splitting modes, folder selection, and results."""

import logging
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from pdftoolkit import strings
from pdftoolkit.core import (
    InvalidPageRangeError,
    PdfInfo,
    PdfToolkitError,
    SplitMode,
    SplitResult,
    get_pdf_info,
    parse_page_ranges,
)
from pdftoolkit.core.paths import default_split_output_path
from pdftoolkit.ui._shared import (
    build_integrity_warning_lines,
    format_file_size,
    format_toolkit_error,
)
from pdftoolkit.ui.drop_area import DropArea
from pdftoolkit.ui.theme import load_last_output_dir, save_last_output_dir
from pdftoolkit.ui.worker import SplitWorker

logger = logging.getLogger(__name__)


class SplitTab(QWidget):
    """Tab widget for splitting a single PDF by ranges, single pages, or fixed chunks."""

    running_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None, *, settings: QSettings | None = None) -> None:
        super().__init__(parent)

        self._settings = settings
        self._current_pdf: PdfInfo | None = None
        self._output_dir: Path | None = None
        self._last_result: SplitResult | None = None
        self._thread: QThread | None = None
        self._worker: SplitWorker | None = None
        self._running: bool = False

        self._drop_area = DropArea(multiple=False, min_height=120, settings=self._settings)
        self._drop_area.file_selected.connect(self.load_pdf)
        self._drop_area.invalid_file.connect(self._on_invalid_file)
        self._drop_area.multiple_files_dropped.connect(self._on_multiple_files_dropped)

        # Split mode group
        self._mode_group = QGroupBox(strings.get("split_mode_group_title"))
        mode_layout = QVBoxLayout(self._mode_group)
        mode_layout.setSpacing(6)

        self._radio_ranges = QRadioButton(strings.get("split_mode_ranges_label"))
        self._radio_ranges.setChecked(True)

        ranges_input_row = QHBoxLayout()
        ranges_input_row.setContentsMargins(22, 0, 0, 0)
        self._ranges_input = QLineEdit()
        self._ranges_input.setPlaceholderText(strings.get("split_ranges_placeholder"))
        self._ranges_input.textChanged.connect(self._on_mode_or_params_changed)
        ranges_input_row.addWidget(self._ranges_input)

        self._radio_every_page = QRadioButton(strings.get("split_mode_every_page_label"))

        every_n_row = QHBoxLayout()
        self._radio_every_n = QRadioButton(strings.get("split_mode_every_n_label"))
        self._every_n_spinbox = QSpinBox()
        self._every_n_spinbox.setRange(1, 9999)
        self._every_n_spinbox.setValue(2)
        self._every_n_spinbox.setSuffix(strings.get("split_every_n_suffix"))
        self._every_n_spinbox.valueChanged.connect(self._on_mode_or_params_changed)
        every_n_row.addWidget(self._radio_every_n)
        every_n_row.addWidget(self._every_n_spinbox)
        every_n_row.addStretch()

        self._mode_buttons = QButtonGroup(self)
        self._mode_buttons.addButton(self._radio_ranges)
        self._mode_buttons.addButton(self._radio_every_page)
        self._mode_buttons.addButton(self._radio_every_n)
        self._mode_buttons.buttonToggled.connect(self._on_mode_toggled)

        mode_layout.addWidget(self._radio_ranges)
        mode_layout.addLayout(ranges_input_row)
        mode_layout.addWidget(self._radio_every_page)
        mode_layout.addLayout(every_n_row)

        # Output folder group
        self._output_group = QGroupBox(strings.get("output_group_title"))
        output_layout = QHBoxLayout(self._output_group)
        self._output_path_label = QLabel(strings.get("split_output_placeholder"))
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
        self._split_button = QPushButton(strings.get("split_button"))
        self._split_button.setEnabled(False)
        self._split_button.setMinimumHeight(34)
        self._split_button.clicked.connect(self.start_split)

        self._progress_bar = QProgressBar()
        self._progress_bar.setVisible(False)
        self._progress_bar.setTextVisible(True)

        self._cancel_button = QPushButton(strings.get("cancel_button"))
        self._cancel_button.setVisible(False)
        self._cancel_button.setMinimumHeight(34)
        self._cancel_button.clicked.connect(self.cancel_split)

        action_row.addWidget(self._split_button)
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

        self._result_folder_label = QLabel()
        self._result_folder_label.setWordWrap(True)
        self._result_folder_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self._files_title_label = QLabel(strings.get("split_files_title"))
        files_font = self._files_title_label.font()
        files_font.setBold(True)
        self._files_title_label.setFont(files_font)

        self._files_list_text = QPlainTextEdit()
        self._files_list_text.setObjectName("splitFilesText")
        self._files_list_text.setReadOnly(True)
        self._files_list_text.setMaximumHeight(85)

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

        result_button_row = QHBoxLayout()
        result_button_row.addStretch()
        self._show_in_folder_button = QPushButton(strings.get("show_in_folder_button"))
        self._show_in_folder_button.clicked.connect(self._open_output_folder)
        result_button_row.addWidget(self._show_in_folder_button)

        result_layout.addWidget(self._result_headline_label)
        result_layout.addWidget(self._result_folder_label)
        result_layout.addWidget(self._files_title_label)
        result_layout.addWidget(self._files_list_text)
        result_layout.addWidget(self._warnings_title_label)
        result_layout.addWidget(self._warnings_label)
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

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(self._drop_area)
        layout.addWidget(self._mode_group)
        layout.addWidget(self._output_group)
        layout.addLayout(action_row)
        layout.addWidget(self._progress_status_label)
        layout.addWidget(self._result_group)
        layout.addWidget(self._error_group)
        layout.addStretch()

        self._update_controls_state()

    # --- Properties for inspection & testing ------------------------------------

    @property
    def drop_area(self) -> DropArea:
        """Single-file drag-and-drop area widget."""
        return self._drop_area

    @property
    def current_pdf(self) -> PdfInfo | None:
        """Currently loaded PDF metadata, or ``None``."""
        return self._current_pdf

    @property
    def radio_ranges(self) -> QRadioButton:
        """Radio button selecting ``SplitMode.RANGES``."""
        return self._radio_ranges

    @property
    def radio_every_page(self) -> QRadioButton:
        """Radio button selecting ``SplitMode.EVERY_PAGE``."""
        return self._radio_every_page

    @property
    def radio_every_n(self) -> QRadioButton:
        """Radio button selecting ``SplitMode.EVERY_N_PAGES``."""
        return self._radio_every_n

    @property
    def ranges_input(self) -> QLineEdit:
        """Text field for page ranges such as ``1-3, 5, 8-10``."""
        return self._ranges_input

    @property
    def every_n_spinbox(self) -> QSpinBox:
        """Spin box specifying chunk size ``N`` for ``SplitMode.EVERY_N_PAGES``."""
        return self._every_n_spinbox

    @property
    def change_folder_button(self) -> QPushButton:
        """Button that selects a different output folder."""
        return self._change_folder_button

    @property
    def split_button(self) -> QPushButton:
        """Button that starts splitting the loaded PDF."""
        return self._split_button

    @property
    def cancel_button(self) -> QPushButton:
        """Button that cancels an in-progress split job."""
        return self._cancel_button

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
        """Group box displaying split results."""
        return self._result_group

    @property
    def result_headline_label(self) -> QLabel:
        """Headline summary label inside the result panel."""
        return self._result_headline_label

    @property
    def result_folder_label(self) -> QLabel:
        """Output folder label inside the result panel."""
        return self._result_folder_label

    @property
    def files_list_text(self) -> QPlainTextEdit:
        """Scrollable read-only text box listing generated filenames."""
        return self._files_list_text

    @property
    def warnings_label(self) -> QLabel:
        """Label displaying document integrity warnings inside the result panel."""
        return self._warnings_label

    @property
    def error_group(self) -> QGroupBox:
        """Group box displaying copyable unexpected error details."""
        return self._error_group

    def is_running(self) -> bool:
        """Return ``True`` while a background split job is active."""
        return self._running or (self._thread is not None and self._thread.isRunning())

    def selected_mode(self) -> SplitMode:
        """Return the currently selected ``SplitMode``."""
        if self._radio_every_page.isChecked():
            return SplitMode.EVERY_PAGE
        if self._radio_every_n.isChecked():
            return SplitMode.EVERY_N_PAGES
        return SplitMode.RANGES

    def set_selected_mode(self, mode: SplitMode) -> None:
        """Select the radio button matching ``mode``."""
        if mode is SplitMode.EVERY_PAGE:
            self._radio_every_page.setChecked(True)
        elif mode is SplitMode.EVERY_N_PAGES:
            self._radio_every_n.setChecked(True)
        else:
            self._radio_ranges.setChecked(True)
        self._update_controls_state()
        self._update_output_label()

    def desired_output_dir(self) -> Path | None:
        """Return the target folder for split outputs, or ``None`` if no PDF is loaded."""
        if self._current_pdf is None:
            return None
        return self._output_dir or self._current_pdf.path.parent

    def set_output_directory(self, folder: Path) -> None:
        """Set a custom output directory and refresh the target folder label."""
        self._output_dir = Path(folder)
        self._update_output_label()

    def retranslate_ui(self) -> None:
        """Refresh all visible texts for the active language without losing loaded state."""
        self._drop_area.retranslate_ui()
        self._mode_group.setTitle(strings.get("split_mode_group_title"))
        self._radio_ranges.setText(strings.get("split_mode_ranges_label"))
        self._ranges_input.setPlaceholderText(strings.get("split_ranges_placeholder"))
        self._radio_every_page.setText(strings.get("split_mode_every_page_label"))
        self._radio_every_n.setText(strings.get("split_mode_every_n_label"))
        self._every_n_spinbox.setSuffix(strings.get("split_every_n_suffix"))
        self._output_group.setTitle(strings.get("output_group_title"))
        self._change_folder_button.setText(strings.get("change_folder_button"))
        self._split_button.setText(strings.get("split_button"))
        self._cancel_button.setText(strings.get("cancel_button"))
        self._result_group.setTitle(strings.get("result_group_title"))
        self._files_title_label.setText(strings.get("split_files_title"))
        self._warnings_title_label.setText(strings.get("warnings_title"))
        self._show_in_folder_button.setText(strings.get("show_in_folder_button"))
        self._error_group.setTitle(strings.get("error_details_title"))
        self._copy_error_button.setText(strings.get("copy_error_button"))

        if self._current_pdf is not None and not self._drop_area.is_error_status():
            self._show_loaded_pdf_summary()
        self._update_output_label()
        if self._last_result is not None and self._result_group.isVisible():
            self._populate_result_panel(self._last_result)

    # --- PDF loading, mode switching & folder selection -------------------------

    def load_pdf(self, path: Path) -> None:
        """Validate ``path`` with ``get_pdf_info`` and show summary or localized error."""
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
            logger.warning("Could not read PDF for split: %s", exc)
            self._reset_loaded_pdf()
            self._drop_area.show_status(
                format_toolkit_error(exc, fallback_name=pdf_path.name),
                is_error=True,
            )
            return
        except Exception as exc:
            logger.exception("Unexpected error reading PDF %s", pdf_path)
            self._reset_loaded_pdf()
            self._show_unexpected_error(exc)
            return

        self._current_pdf = info
        self._output_dir = info.path.parent
        self._show_loaded_pdf_summary()
        self._update_output_label()
        self._update_controls_state()

    def _show_loaded_pdf_summary(self) -> None:
        if self._current_pdf is None:
            return
        summary = strings.get(
            "file_info_summary",
            name=self._current_pdf.path.name,
            pages=self._current_pdf.page_count,
            size=format_file_size(self._current_pdf.file_size),
        )
        self._drop_area.show_status(summary, is_error=False)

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
                f"{current}\n{notice}",
                is_error=self._drop_area.is_error_status(),
            )
        else:
            self._drop_area.show_status(notice, is_error=False)

    def _reset_loaded_pdf(self) -> None:
        self._current_pdf = None
        self._output_dir = None
        self._update_output_label()
        self._update_controls_state()

    def _on_mode_toggled(self) -> None:
        self._update_controls_state()
        self._update_output_label()

    def _on_mode_or_params_changed(self) -> None:
        self._update_output_label()

    def _compute_preview_summary(self) -> tuple[int, str] | None:
        """Return ``(file_count, first_example_filename)`` when current settings are valid."""
        if self._current_pdf is None:
            return None
        total = self._current_pdf.page_count
        src = self._current_pdf.path
        out_dir = self.desired_output_dir()
        mode = self.selected_mode()

        if mode is SplitMode.RANGES:
            try:
                parsed = parse_page_ranges(self._ranges_input.text(), total)
            except InvalidPageRangeError:
                return None
            first_start, first_end = parsed[0]
            suffix = (
                f"page_{first_start}"
                if first_start == first_end
                else f"pages_{first_start}-{first_end}"
            )
            example = default_split_output_path(src, suffix, out_dir).name
            return len(parsed), example

        if mode is SplitMode.EVERY_PAGE:
            width = len(str(total))
            suffix = f"page_{1:0{width}d}"
            example = default_split_output_path(src, suffix, out_dir).name
            return total, example

        n_pages = self._every_n_spinbox.value()
        if n_pages >= total:
            count = 1
            suffix = f"pages_1-{total}"
        else:
            count = (total + n_pages - 1) // n_pages
            first_end = min(n_pages, total)
            suffix = "page_1" if first_end == 1 else f"pages_1-{first_end}"
        example = default_split_output_path(src, suffix, out_dir).name
        return count, example

    def _update_output_label(self) -> None:
        folder = self.desired_output_dir()
        if folder is None:
            self._output_path_label.setText(strings.get("split_output_placeholder"))
            return

        folder_line = strings.get("split_output_folder_label", path=str(folder))
        preview = self._compute_preview_summary()
        if preview is None:
            self._output_path_label.setText(folder_line)
        else:
            count, example = preview
            preview_line = strings.get("split_output_preview", count=count, example=example)
            self._output_path_label.setText(f"{folder_line}\n{preview_line}")

    def open_file_dialog(self) -> None:
        """Open the PDF chooser dialog for this tab unless a worker is running."""
        if self.is_running():
            return
        self._drop_area.open_file_dialog()

    def _choose_output_folder(self) -> None:
        if self._current_pdf is None or self.is_running():
            return
        start_dir = load_last_output_dir(self._settings) or str(
            self._output_dir or self._current_pdf.path.parent
        )
        chosen = QFileDialog.getExistingDirectory(
            self,
            strings.get("output_folder_dialog_title"),
            start_dir,
        )
        if chosen:
            save_last_output_dir(Path(chosen), self._settings)
            self.set_output_directory(Path(chosen))

    # --- Split execution & worker lifecycle -------------------------------------

    def start_split(self) -> None:
        """Validate mode inputs and start splitting the loaded PDF on a ``QThread``."""
        if self._current_pdf is None or self.is_running():
            return

        self._clear_feedback_panels()

        mode = self.selected_mode()
        page_ranges: str | None = None
        every_n: int | None = None

        if mode is SplitMode.RANGES:
            raw_ranges = self._ranges_input.text()
            if not raw_ranges.strip():
                self._drop_area.show_status(strings.get("error_empty_page_range"), is_error=True)
                return
            try:
                parse_page_ranges(raw_ranges, self._current_pdf.page_count)
            except InvalidPageRangeError:
                self._drop_area.show_status(
                    strings.get(
                        "error_invalid_page_range_with_max",
                        max_page=self._current_pdf.page_count,
                    ),
                    is_error=True,
                )
                return
            page_ranges = raw_ranges
        elif mode is SplitMode.EVERY_N_PAGES:
            every_n = self._every_n_spinbox.value()

        if self._drop_area.is_error_status():
            self._show_loaded_pdf_summary()

        target_dir = self.desired_output_dir()
        self._set_running_state(True)
        self._progress_bar.setRange(0, 0)
        self._progress_status_label.setText(strings.get("status_preparing"))
        self._progress_status_label.setVisible(True)

        thread = QThread(self)
        worker = SplitWorker(
            source=self._current_pdf.path,
            mode=mode,
            output_dir=target_dir,
            page_ranges=page_ranges,
            every_n=every_n,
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
        thread.finished.connect(self._on_thread_finished)

        self._thread = thread
        self._worker = worker
        thread.start()

    def cancel_split(self) -> None:
        """Request cooperative cancellation of the active split job."""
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
                strings.get("status_splitting", done=done, total=total)
            )
        else:
            self._progress_bar.setRange(0, 0)
            self._progress_status_label.setText(strings.get("status_preparing"))
        self._progress_status_label.setVisible(True)

    def _on_worker_finished(self, result: SplitResult) -> None:
        self._last_result = result
        self._progress_status_label.setVisible(False)
        self._populate_result_panel(result)

    def _on_worker_cancelled(self) -> None:
        self._progress_status_label.setText(strings.get("status_cancelled"))
        self._progress_status_label.setVisible(True)

    def _on_worker_failed(self, exc: Exception) -> None:
        self._progress_status_label.setVisible(False)
        if isinstance(exc, PdfToolkitError):
            logger.warning("Split failed with expected error: %s", exc)
            self._drop_area.show_status(format_toolkit_error(exc), is_error=True)
        else:
            logger.exception("Split failed with unexpected error: %s", exc)
            self._show_unexpected_error(exc)

    def _on_thread_finished(self) -> None:
        thread = self._thread
        worker = self._worker
        if thread is not None:
            thread.wait()
            thread.deleteLater()
        if worker is not None:
            worker.deleteLater()
        self._thread = None
        self._worker = None
        self._set_running_state(False)

    def _set_running_state(self, running: bool) -> None:
        self._running = running
        self._update_controls_state()
        self.running_changed.emit(running)

    def _update_controls_state(self) -> None:
        running = self._running
        has_pdf = self._current_pdf is not None

        self._drop_area.setEnabled(not running)
        self._mode_group.setEnabled(not running)
        self._radio_ranges.setEnabled(not running)
        self._radio_every_page.setEnabled(not running)
        self._radio_every_n.setEnabled(not running)
        self._ranges_input.setEnabled(not running and self._radio_ranges.isChecked())
        self._every_n_spinbox.setEnabled(not running and self._radio_every_n.isChecked())

        self._change_folder_button.setEnabled(not running and has_pdf)
        self._split_button.setEnabled(not running and has_pdf)

        self._progress_bar.setVisible(running)
        self._cancel_button.setVisible(running)
        self._cancel_button.setEnabled(running)

    # --- Result and error panels ------------------------------------------------

    def _clear_feedback_panels(self) -> None:
        self._last_result = None
        self._result_group.setVisible(False)
        self._files_list_text.clear()
        self._warnings_title_label.setVisible(False)
        self._warnings_label.setVisible(False)
        self._warnings_label.clear()
        self._error_group.setVisible(False)
        self._error_details_text.clear()
        self._copy_error_button.setText(strings.get("copy_error_button"))
        self._progress_status_label.setVisible(False)
        self._progress_status_label.clear()

    def _populate_result_panel(self, result: SplitResult) -> None:
        self._result_headline_label.setText(
            strings.get(
                "split_result_summary",
                count=result.output_count,
                size=format_file_size(result.total_output_size),
            )
        )
        self._result_folder_label.setText(
            strings.get("split_result_folder", path=str(result.output_dir))
        )
        self._files_list_text.setPlainText("\n".join(path.name for path in result.output_paths))

        warning_lines = build_integrity_warning_lines(
            has_digital_signature=result.has_digital_signature,
            encryption_removed=result.encryption_removed,
            is_pdfa=result.is_pdfa,
        )
        if warning_lines:
            self._warnings_label.setText("\n".join(warning_lines))
            self._warnings_title_label.setVisible(True)
            self._warnings_label.setVisible(True)
        else:
            self._warnings_title_label.setVisible(False)
            self._warnings_label.setVisible(False)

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
        if self._last_result is not None:
            folder = self._last_result.output_dir
        elif self._current_pdf is not None:
            folder = self._output_dir or self._current_pdf.path.parent
        else:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve())))

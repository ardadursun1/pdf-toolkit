"""Compress tab widget supporting single-file, target-size, and multi-file batch compression."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QSettings, QSignalBlocker, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from pdftoolkit import strings
from pdftoolkit.core import (
    BatchCompressionResult,
    BatchItemResult,
    CompressionPreset,
    CompressionResult,
    PdfInfo,
    PdfToolkitError,
    TargetSizeResult,
    get_pdf_info,
)
from pdftoolkit.core.compress import OUTPUT_TAG
from pdftoolkit.core.paths import default_output_path
from pdftoolkit.ui._shared import (
    build_integrity_warning_lines,
    format_file_size,
    format_toolkit_error,
)
from pdftoolkit.ui.drop_area import DropArea
from pdftoolkit.ui.theme import (
    load_last_input_dir,
    load_last_output_dir,
    save_last_input_dir,
    save_last_output_dir,
)
from pdftoolkit.ui.worker import (
    BatchCompressionWorker,
    CompressionWorker,
    TargetSizeWorker,
)

logger = logging.getLogger(__name__)

_ActiveCompressWorker = CompressionWorker | TargetSizeWorker | BatchCompressionWorker


@dataclass(frozen=True, slots=True)
class _QueuedPdf:
    """Single queued PDF path along with pre-inspected metadata or read error."""

    path: Path
    info: PdfInfo | None = None
    error: PdfToolkitError | None = None


class CompressTab(QWidget):
    """Tab widget for single-PDF, target-size, and multi-PDF batch compression."""

    running_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None, *, settings: QSettings | None = None) -> None:
        super().__init__(parent)

        self._settings = settings
        self._queue: list[_QueuedPdf] = []
        self._custom_output_dir: Path | None = None
        self._last_result: CompressionResult | None = None
        self._last_target_result: TargetSizeResult | None = None
        self._last_batch_result: BatchCompressionResult | None = None
        self._thread: QThread | None = None
        self._worker: _ActiveCompressWorker | None = None
        self._running: bool = False

        self._drop_area = DropArea(
            multiple=True,
            min_height=82,
            dialog_title_key="compress_file_dialog_title",
            compact=True,
            settings=self._settings,
        )
        self._drop_area.files_selected.connect(self.add_pdfs)
        self._drop_area.invalid_file.connect(self._on_invalid_file)

        # Compact queue management bar + collapsible multi-file queue view (shown for 2+ files)
        queue_toolbar = QHBoxLayout()
        queue_toolbar.setSpacing(6)

        self._add_pdfs_button = QPushButton(strings.get("compress_add_pdfs_button"))
        self._add_pdfs_button.clicked.connect(self._open_add_pdfs_dialog)

        self._add_folder_button = QPushButton(strings.get("compress_add_folder_button"))
        self._add_folder_button.clicked.connect(self._open_add_folder_dialog)

        self._remove_selected_button = QPushButton(strings.get("remove_selected_button"))
        self._remove_selected_button.clicked.connect(self.remove_selected)

        self._clear_queue_button = QPushButton(strings.get("clear_list_button"))
        self._clear_queue_button.clicked.connect(self.clear_files)

        queue_toolbar.addWidget(self._add_pdfs_button)
        queue_toolbar.addWidget(self._add_folder_button)
        queue_toolbar.addStretch()
        queue_toolbar.addWidget(self._remove_selected_button)
        queue_toolbar.addWidget(self._clear_queue_button)

        self._queue_container = QWidget(self)
        self._queue_container.setVisible(False)
        queue_box_layout = QVBoxLayout(self._queue_container)
        queue_box_layout.setContentsMargins(0, 0, 0, 0)
        queue_box_layout.setSpacing(4)

        self._queue_summary_label = QLabel()
        self._queue_summary_label.setWordWrap(True)

        self._queue_list = QListWidget()
        self._queue_list.setObjectName("compressQueueList")
        self._queue_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._queue_list.setFixedHeight(58)
        self._queue_list.currentRowChanged.connect(self._on_queue_selection_changed)

        queue_box_layout.addWidget(self._queue_summary_label)
        queue_box_layout.addWidget(self._queue_list)

        # Compression mode group (3 presets + 4th Target Size option)
        self._preset_group = QGroupBox(strings.get("preset_group_title"))
        preset_layout = QVBoxLayout(self._preset_group)
        preset_layout.setContentsMargins(10, 5, 10, 6)
        preset_layout.setSpacing(3)

        self._radio_low = QRadioButton(strings.get("preset_low_label"))
        self._radio_medium = QRadioButton(strings.get("preset_medium_label"))
        self._radio_high = QRadioButton(strings.get("preset_high_label"))
        self._radio_target_size = QRadioButton(strings.get("preset_target_size_label"))
        self._radio_medium.setChecked(True)

        self._target_size_spinbox = QDoubleSpinBox()
        self._target_size_spinbox.setDecimals(1)
        self._target_size_spinbox.setRange(0.1, 10000.0)
        self._target_size_spinbox.setSingleStep(0.5)
        self._target_size_spinbox.setValue(2.0)
        self._target_size_spinbox.setEnabled(False)

        self._target_unit_combo = QComboBox()
        self._target_unit_combo.addItem(strings.get("unit_mb"), "MB")
        self._target_unit_combo.addItem(strings.get("unit_kb"), "KB")
        self._target_unit_combo.setCurrentIndex(0)
        self._target_unit_combo.setEnabled(False)

        target_row = QHBoxLayout()
        target_row.setSpacing(6)
        target_row.addWidget(self._radio_target_size)
        target_row.addWidget(self._target_size_spinbox)
        target_row.addWidget(self._target_unit_combo)
        target_row.addStretch()

        self._preset_buttons = QButtonGroup(self)
        self._preset_buttons.addButton(self._radio_low)
        self._preset_buttons.addButton(self._radio_medium)
        self._preset_buttons.addButton(self._radio_high)
        self._preset_buttons.addButton(self._radio_target_size)
        self._preset_buttons.buttonToggled.connect(self._on_mode_toggled)

        preset_layout.addWidget(self._radio_low)
        preset_layout.addWidget(self._radio_medium)
        preset_layout.addWidget(self._radio_high)
        preset_layout.addLayout(target_row)

        # Output folder group
        self._output_group = QGroupBox(strings.get("output_group_title"))
        output_layout = QHBoxLayout(self._output_group)
        output_layout.setContentsMargins(10, 4, 10, 6)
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
        self._compress_button.setMinimumHeight(32)
        self._compress_button.clicked.connect(self.start_compression)

        self._progress_bar = QProgressBar()
        self._progress_bar.setVisible(False)
        self._progress_bar.setTextVisible(True)

        self._cancel_button = QPushButton(strings.get("cancel_button"))
        self._cancel_button.setVisible(False)
        self._cancel_button.setMinimumHeight(32)
        self._cancel_button.clicked.connect(self.cancel_compression)

        action_row.addWidget(self._compress_button)
        action_row.addWidget(self._progress_bar, stretch=1)
        action_row.addWidget(self._cancel_button)

        self._progress_status_label = QLabel()
        self._progress_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._progress_status_label.setVisible(False)

        # Result panel (supports single-file preset, single-file target size, and batch summary)
        self._result_group = QGroupBox(strings.get("result_group_title"))
        self._result_group.setVisible(False)
        result_layout = QVBoxLayout(self._result_group)
        result_layout.setContentsMargins(10, 5, 10, 6)
        result_layout.setSpacing(4)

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

        self._batch_files_title_label = QLabel(strings.get("batch_files_title"))
        batch_files_font = self._batch_files_title_label.font()
        batch_files_font.setBold(True)
        self._batch_files_title_label.setFont(batch_files_font)
        self._batch_files_title_label.setVisible(False)

        self._batch_files_text = QPlainTextEdit()
        self._batch_files_text.setObjectName("batchFilesText")
        self._batch_files_text.setReadOnly(True)
        self._batch_files_text.setFixedHeight(58)
        self._batch_files_text.setVisible(False)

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
        result_layout.addWidget(self._batch_files_title_label)
        result_layout.addWidget(self._batch_files_text)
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
        self._error_details_text.setMaximumHeight(85)

        error_btn_row = QHBoxLayout()
        error_btn_row.addStretch()
        self._copy_error_button = QPushButton(strings.get("copy_error_button"))
        self._copy_error_button.clicked.connect(self._copy_error_details)
        error_btn_row.addWidget(self._copy_error_button)

        error_layout.addWidget(self._error_details_text)
        error_layout.addLayout(error_btn_row)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(6)
        layout.addWidget(self._drop_area)
        layout.addLayout(queue_toolbar)
        layout.addWidget(self._queue_container)
        layout.addWidget(self._preset_group)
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
        """Multi-file drag-and-drop area widget."""
        return self._drop_area

    @property
    def current_pdf(self) -> PdfInfo | None:
        """Metadata of the primary (first valid) loaded PDF, or ``None``."""
        for item in self._queue:
            if item.info is not None:
                return item.info
        return None

    @property
    def queued_paths(self) -> tuple[Path, ...]:
        """Ordered tuple of all queued PDF paths."""
        return tuple(item.path for item in self._queue)

    @property
    def entries(self) -> tuple[PdfInfo | None, ...]:
        """Pre-inspected ``PdfInfo`` (or ``None`` if unreadable) for each queued path."""
        return tuple(item.info for item in self._queue)

    @property
    def queue_container(self) -> QWidget:
        """Collapsible container holding the multi-file queue summary and list."""
        return self._queue_container

    @property
    def queue_summary_label(self) -> QLabel:
        """Summary label above the multi-file queue list."""
        return self._queue_summary_label

    @property
    def queue_list(self) -> QListWidget:
        """``QListWidget`` displaying queued PDFs when 2+ files are loaded."""
        return self._queue_list

    @property
    def add_pdfs_button(self) -> QPushButton:
        """Button that opens the multi-PDF file dialog."""
        return self._add_pdfs_button

    @property
    def add_folder_button(self) -> QPushButton:
        """Button that adds top-level ``*.pdf`` files from a chosen directory."""
        return self._add_folder_button

    @property
    def remove_selected_button(self) -> QPushButton:
        """Button that removes the selected item from the compression queue."""
        return self._remove_selected_button

    @property
    def clear_queue_button(self) -> QPushButton:
        """Button that clears all queued PDFs."""
        return self._clear_queue_button

    @property
    def radio_low(self) -> QRadioButton:
        """Radio button for ``CompressionPreset.LOW``."""
        return self._radio_low

    @property
    def radio_medium(self) -> QRadioButton:
        """Radio button for ``CompressionPreset.MEDIUM``."""
        return self._radio_medium

    @property
    def radio_high(self) -> QRadioButton:
        """Radio button for ``CompressionPreset.HIGH``."""
        return self._radio_high

    @property
    def radio_target_size(self) -> QRadioButton:
        """Radio button selecting target-size compression mode."""
        return self._radio_target_size

    @property
    def target_size_spinbox(self) -> QDoubleSpinBox:
        """Numeric spinbox for target file size."""
        return self._target_size_spinbox

    @property
    def target_unit_combo(self) -> QComboBox:
        """Unit combo box (``MB`` or ``KB``) for target file size."""
        return self._target_unit_combo

    @property
    def compress_button(self) -> QPushButton:
        """Button that starts single-file, target-size, or batch compression."""
        return self._compress_button

    @property
    def cancel_button(self) -> QPushButton:
        """Button that cancels an in-progress compression job."""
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
    def result_headline_label(self) -> QLabel:
        """Headline summary label inside the result panel."""
        return self._result_headline_label

    @property
    def result_size_label(self) -> QLabel:
        """Secondary size / target metadata label inside the result panel."""
        return self._result_size_label

    @property
    def result_images_label(self) -> QLabel:
        """Images processed/unchanged/skipped summary label inside the result panel."""
        return self._result_images_label

    @property
    def batch_files_text(self) -> QPlainTextEdit:
        """Scrollable read-only per-file summary box for batch compression results."""
        return self._batch_files_text

    @property
    def warnings_label(self) -> QLabel:
        """Label displaying document integrity warnings inside the result panel."""
        return self._warnings_label

    @property
    def error_group(self) -> QGroupBox:
        """Group box displaying copyable unexpected error details."""
        return self._error_group

    def is_running(self) -> bool:
        """Return ``True`` while any compression worker thread is active."""
        return self._running or (self._thread is not None and self._thread.isRunning())

    def is_target_size_mode(self) -> bool:
        """Return ``True`` when the **Target size** radio option is selected."""
        return self._radio_target_size.isChecked()

    def target_size_bytes(self) -> int:
        """Convert the spinbox value and unit (``MB`` / ``KB``) into exact bytes."""
        val = self._target_size_spinbox.value()
        unit = self._target_unit_combo.currentData()
        if unit == "KB":
            return int(round(val * 1024))
        return int(round(val * 1024 * 1024))

    def set_target_size_mode(self, value: float | None = None, unit: str = "MB") -> None:
        """Select target-size mode and optionally set numeric value and ``MB``/``KB`` unit."""
        unit_upper = unit.upper()
        for idx in range(self._target_unit_combo.count()):
            if self._target_unit_combo.itemData(idx) == unit_upper:
                self._target_unit_combo.setCurrentIndex(idx)
                break
        if value is not None:
            self._target_size_spinbox.setValue(value)
        self._radio_target_size.setChecked(True)
        self._update_controls_state()

    def selected_preset(self) -> CompressionPreset:
        """Return the active ``CompressionPreset`` (defaults to ``MEDIUM`` in target mode)."""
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
        self._update_controls_state()

    def desired_output_path(self) -> Path | None:
        """Return the single-file desired output path, or ``None`` for empty/batch state."""
        if len(self._queue) != 1:
            return None
        only = self._queue[0]
        if only.info is None:
            return None
        return default_output_path(
            only.path,
            OUTPUT_TAG,
            output_dir=self._custom_output_dir,
        )

    def set_output_directory(self, folder: Path) -> None:
        """Set a custom output directory for single-file or batch outputs."""
        self._custom_output_dir = Path(folder)
        self._update_output_label()

    def retranslate_ui(self) -> None:
        """Refresh all visible texts for the active language without losing queued state."""
        self._drop_area.retranslate_ui()
        self._add_pdfs_button.setText(strings.get("compress_add_pdfs_button"))
        self._add_folder_button.setText(strings.get("compress_add_folder_button"))
        self._remove_selected_button.setText(strings.get("remove_selected_button"))
        self._clear_queue_button.setText(strings.get("clear_list_button"))
        self._preset_group.setTitle(strings.get("preset_group_title"))
        self._radio_low.setText(strings.get("preset_low_label"))
        self._radio_medium.setText(strings.get("preset_medium_label"))
        self._radio_high.setText(strings.get("preset_high_label"))
        self._radio_target_size.setText(strings.get("preset_target_size_label"))
        with QSignalBlocker(self._target_unit_combo):
            if self._target_unit_combo.count() >= 1:
                self._target_unit_combo.setItemText(0, strings.get("unit_mb"))
            if self._target_unit_combo.count() >= 2:
                self._target_unit_combo.setItemText(1, strings.get("unit_kb"))
        self._output_group.setTitle(strings.get("output_group_title"))
        self._change_folder_button.setText(strings.get("change_folder_button"))
        self._compress_button.setText(strings.get("compress_button"))
        self._cancel_button.setText(strings.get("cancel_button"))
        self._result_group.setTitle(strings.get("result_group_title"))
        self._batch_files_title_label.setText(strings.get("batch_files_title"))
        self._warnings_title_label.setText(strings.get("warnings_title"))
        self._details_title_label.setText(strings.get("details_title"))
        self._show_in_folder_button.setText(strings.get("show_in_folder_button"))
        self._error_group.setTitle(strings.get("error_details_title"))
        self._copy_error_button.setText(strings.get("copy_error_button"))

        self._refresh_queue_widgets(select_row=self._queue_list.currentRow())
        if (
            len(self._queue) == 1
            and self._queue[0].info is not None
            and not self._drop_area.is_error_status()
        ):
            self._show_single_file_summary(self._queue[0].info)
        self._update_output_label()

        if self._result_group.isVisible():
            if self._last_batch_result is not None:
                self._populate_batch_result_panel(self._last_batch_result)
            elif self._last_target_result is not None:
                self._populate_target_result_panel(self._last_target_result)
            elif self._last_result is not None:
                self._populate_result_panel(self._last_result)

    # --- PDF loading, multi-file queue & folder import --------------------------

    def load_pdf(self, path: Path) -> None:
        """Replace the queue with a single validated PDF, or show a localized error."""
        if self.is_running():
            return

        pdf_path = Path(path)
        self._clear_feedback_panels()

        if pdf_path.is_dir() or pdf_path.suffix.lower() != ".pdf":
            self._reset_loaded_queue()
            self._drop_area.show_status(strings.get("error_not_pdf"), is_error=True)
            return

        try:
            info = get_pdf_info(pdf_path)
        except PdfToolkitError as exc:
            logger.warning("Could not read PDF: %s", exc)
            self._reset_loaded_queue()
            self._drop_area.show_status(
                format_toolkit_error(exc, fallback_name=pdf_path.name),
                is_error=True,
            )
            return
        except Exception as exc:
            logger.exception("Unexpected error reading PDF %s", pdf_path)
            self._reset_loaded_queue()
            self._show_unexpected_error(exc)
            return

        self._queue = [_QueuedPdf(path=info.path, info=info)]
        self._custom_output_dir = None
        self._refresh_queue_widgets(select_row=0)
        self._show_single_file_summary(info)
        self._update_output_label()
        self._update_controls_state()

    def add_pdfs(self, paths: Sequence[Path]) -> int:
        """Append one or more PDF files to the compression queue; return added count."""
        if self.is_running():
            return 0

        raw_list = [Path(p) for p in paths]
        if not raw_list:
            return 0

        # Single file dropped/chosen onto an empty queue uses strict single-file UX.
        if not self._queue and len(raw_list) == 1:
            before_count = len(self._queue)
            self.load_pdf(raw_list[0])
            return len(self._queue) - before_count

        self._clear_feedback_panels()

        first_new_index = len(self._queue)
        non_pdf_rejected = 0
        last_non_pdf_error = strings.get("error_not_pdf")
        staged_candidates: list[_QueuedPdf] = []

        for candidate in raw_list:
            if candidate.is_dir() or candidate.suffix.lower() != ".pdf":
                non_pdf_rejected += 1
                continue

            try:
                info = get_pdf_info(candidate)
                staged_candidates.append(_QueuedPdf(path=info.path, info=info))
            except PdfToolkitError as exc:
                logger.warning("Queued PDF has read issue (isolated for batch): %s", exc)
                staged_candidates.append(_QueuedPdf(path=candidate, info=None, error=exc))
            except Exception as exc:
                logger.exception("Unexpected error inspecting PDF %s", candidate)
                self._show_unexpected_error(exc)
                return 0

        if not staged_candidates:
            self._drop_area.show_status(last_non_pdf_error, is_error=True)
            self._update_controls_state()
            return 0

        # If total queue would be just 1 file and that sole file is unreadable, reject it cleanly.
        if (
            not self._queue
            and len(staged_candidates) == 1
            and staged_candidates[0].error is not None
        ):
            only_bad = staged_candidates[0]
            assert only_bad.error is not None
            self._drop_area.show_status(
                format_toolkit_error(only_bad.error, fallback_name=only_bad.path.name),
                is_error=True,
            )
            self._update_controls_state()
            return 0

        self._queue.extend(staged_candidates)
        added = len(staged_candidates)
        selected_row = self._queue_list.currentRow()
        target_row = selected_row if selected_row >= 0 else first_new_index
        self._refresh_queue_widgets(select_row=target_row)

        if len(self._queue) == 1 and self._queue[0].info is not None and non_pdf_rejected == 0:
            self._show_single_file_summary(self._queue[0].info)
        elif non_pdf_rejected > 0:
            self._drop_area.show_status(
                strings.get(
                    "compress_partial_rejected",
                    added=added,
                    rejected=non_pdf_rejected,
                    last_error=last_non_pdf_error,
                ),
                is_error=True,
            )
        else:
            unreadable_count = sum(1 for item in self._queue if item.error is not None)
            if unreadable_count > 0:
                self._drop_area.show_status(
                    strings.get(
                        "compress_queue_has_warnings",
                        count=len(self._queue),
                        warnings=unreadable_count,
                    ),
                    is_error=False,
                )
            else:
                self._drop_area.show_status(
                    strings.get("compress_added_status", count=added),
                    is_error=False,
                )

        self._update_output_label()
        self._update_controls_state()
        return added

    def add_folder(self, folder: Path) -> int:
        """Add top-level ``*.pdf`` regular files from ``folder`` in alphabetical order."""
        if self.is_running():
            return 0

        folder_path = Path(folder)
        self._clear_feedback_panels()

        if not folder_path.exists() or not folder_path.is_dir():
            self._drop_area.show_status(strings.get("compress_empty_folder_notice"), is_error=True)
            return 0

        pdf_files = sorted(
            (
                entry
                for entry in folder_path.iterdir()
                if entry.is_file() and entry.suffix.lower() == ".pdf"
            ),
            key=lambda p: (p.name.lower(), p.name),
        )
        if not pdf_files:
            self._drop_area.show_status(strings.get("compress_empty_folder_notice"), is_error=True)
            self._update_controls_state()
            return 0

        return self.add_pdfs(pdf_files)

    def remove_selected(self) -> None:
        """Remove the currently selected PDF from the queue."""
        if self.is_running() or not self._queue:
            return
        row = self._queue_list.currentRow()
        if row < 0 or row >= len(self._queue):
            return

        self._clear_feedback_panels()
        self._queue.pop(row)

        # If a lone unreadable item remains, drop it and report its error cleanly.
        if len(self._queue) == 1 and self._queue[0].error is not None:
            bad = self._queue.pop(0)
            self._custom_output_dir = None
            self._refresh_queue_widgets(select_row=-1)
            assert bad.error is not None
            self._drop_area.show_status(
                format_toolkit_error(bad.error, fallback_name=bad.path.name),
                is_error=True,
            )
            self._update_output_label()
            self._update_controls_state()
            return

        if not self._queue:
            self._custom_output_dir = None
            self._drop_area.show_status("", is_error=False)
            self._refresh_queue_widgets(select_row=-1)
        elif len(self._queue) == 1 and self._queue[0].info is not None:
            self._refresh_queue_widgets(select_row=0)
            self._show_single_file_summary(self._queue[0].info)
        else:
            next_row = min(row, len(self._queue) - 1)
            self._refresh_queue_widgets(select_row=next_row)

        self._update_output_label()
        self._update_controls_state()

    def clear_files(self) -> None:
        """Clear all queued PDFs and reset output preview."""
        if self.is_running():
            return
        self._clear_feedback_panels()
        self._reset_loaded_queue()
        self._drop_area.show_status("", is_error=False)

    def open_file_dialog(self) -> None:
        """Open the PDF chooser dialog for this tab unless a worker is running."""
        if self.is_running():
            return
        self._drop_area.open_file_dialog()

    def _open_add_pdfs_dialog(self) -> None:
        if self.is_running():
            return
        start_dir = load_last_input_dir(self._settings)
        file_names, _ = QFileDialog.getOpenFileNames(
            self,
            strings.get("compress_file_dialog_title"),
            start_dir,
            strings.get("file_dialog_filter"),
        )
        if file_names:
            save_last_input_dir(Path(file_names[0]).parent, self._settings)
            self.add_pdfs([Path(name) for name in file_names])

    def _open_add_folder_dialog(self) -> None:
        if self.is_running():
            return
        start_dir = load_last_input_dir(self._settings)
        if not start_dir and self._queue:
            start_dir = str(self._queue[0].path.parent)
        chosen = QFileDialog.getExistingDirectory(
            self,
            strings.get("compress_folder_dialog_title"),
            start_dir,
        )
        if chosen:
            save_last_input_dir(Path(chosen), self._settings)
            self.add_folder(Path(chosen))

    def _show_single_file_summary(self, info: PdfInfo) -> None:
        summary = strings.get(
            "file_info_summary",
            name=info.path.name,
            pages=info.page_count,
            size=format_file_size(info.file_size),
        )
        self._drop_area.show_status(summary, is_error=False)

    def _on_invalid_file(self) -> None:
        if self.is_running():
            return
        self._clear_feedback_panels()
        if not self._queue:
            self._reset_loaded_queue()
        self._drop_area.show_status(strings.get("error_not_pdf"), is_error=True)

    def _on_queue_selection_changed(self, _current_row: int) -> None:
        self._update_controls_state()

    def _on_mode_toggled(self) -> None:
        self._update_controls_state()

    def _reset_loaded_queue(self) -> None:
        self._queue.clear()
        self._custom_output_dir = None
        self._refresh_queue_widgets(select_row=-1)
        self._update_output_label()
        self._update_controls_state()

    def _refresh_queue_widgets(self, *, select_row: int) -> None:
        self._queue_list.blockSignals(True)
        try:
            self._queue_list.clear()
            for idx, item in enumerate(self._queue, start=1):
                if item.info is not None:
                    label = strings.get(
                        "compress_queue_item_valid",
                        index=idx,
                        name=item.path.name,
                        pages=item.info.page_count,
                        size=format_file_size(item.info.file_size),
                    )
                else:
                    err_text = (
                        format_toolkit_error(item.error, fallback_name=item.path.name)
                        if item.error is not None
                        else item.path.name
                    )
                    label = strings.get(
                        "compress_queue_item_invalid",
                        index=idx,
                        name=item.path.name,
                        error=err_text,
                    )
                self._queue_list.addItem(label)
            if 0 <= select_row < len(self._queue):
                self._queue_list.setCurrentRow(select_row)
        finally:
            self._queue_list.blockSignals(False)

        total_known_bytes = sum(
            item.info.file_size for item in self._queue if item.info is not None
        )
        self._queue_summary_label.setText(
            strings.get(
                "compress_queue_summary",
                files=len(self._queue),
                size=format_file_size(total_known_bytes),
            )
        )
        self._queue_container.setVisible(len(self._queue) >= 2)

    def _update_output_label(self) -> None:
        count = len(self._queue)
        if count == 0:
            self._output_path_label.setText(strings.get("output_path_placeholder"))
            return
        if count == 1:
            desired = self.desired_output_path()
            if desired is None:
                self._output_path_label.setText(strings.get("output_path_placeholder"))
            else:
                self._output_path_label.setText(strings.get("output_path_label", path=str(desired)))
            return

        if self._custom_output_dir is not None:
            self._output_path_label.setText(
                strings.get(
                    "compress_batch_output_custom_folder",
                    path=str(self._custom_output_dir),
                    count=count,
                )
            )
        else:
            self._output_path_label.setText(strings.get("compress_batch_output_same_folders"))

    def _choose_output_folder(self) -> None:
        if not self._queue or self.is_running():
            return
        start_dir = (
            str(self._custom_output_dir)
            if self._custom_output_dir is not None
            else (load_last_output_dir(self._settings) or str(self._queue[0].path.parent))
        )
        chosen = QFileDialog.getExistingDirectory(
            self,
            strings.get("output_folder_dialog_title"),
            start_dir,
        )
        if chosen:
            save_last_output_dir(Path(chosen), self._settings)
            self.set_output_directory(Path(chosen))

    # --- Compression execution & worker lifecycle -------------------------------

    def start_compression(self) -> None:
        """Start single-file, target-size, or batch compression on a background ``QThread``."""
        if not self._queue or self.is_running():
            return

        if len(self._queue) == 1 and self._queue[0].info is None:
            err = self._queue[0].error
            if err is not None:
                self._drop_area.show_status(
                    format_toolkit_error(err, fallback_name=self._queue[0].path.name),
                    is_error=True,
                )
            return

        self._clear_feedback_panels()
        self._set_running_state(True)
        self._progress_bar.setRange(0, 0)
        self._progress_status_label.setText(strings.get("status_preparing"))
        self._progress_status_label.setVisible(True)

        thread = QThread(self)
        worker: _ActiveCompressWorker
        if len(self._queue) == 1:
            only_path = self._queue[0].path
            desired_output = self.desired_output_path()
            if self.is_target_size_mode():
                target_worker = TargetSizeWorker(
                    source=only_path,
                    target_bytes=self.target_size_bytes(),
                    output=desired_output,
                )
                target_worker.finished.connect(self._on_target_worker_finished)
                worker = target_worker
            else:
                single_worker = CompressionWorker(
                    source=only_path,
                    preset=self.selected_preset(),
                    output=desired_output,
                )
                single_worker.finished.connect(self._on_worker_finished)
                worker = single_worker
        else:
            sources = [item.path for item in self._queue]
            target_bytes = self.target_size_bytes() if self.is_target_size_mode() else None
            batch_worker = BatchCompressionWorker(
                sources=sources,
                preset=self.selected_preset(),
                target_bytes=target_bytes,
                output_dir=self._custom_output_dir,
            )
            batch_worker.finished.connect(self._on_batch_worker_finished)
            worker = batch_worker

        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.progress.connect(self._on_worker_progress)
        worker.cancelled.connect(self._on_worker_cancelled)
        worker.failed.connect(self._on_worker_failed)

        worker.finished.connect(thread.quit)
        worker.cancelled.connect(thread.quit)
        worker.failed.connect(thread.quit)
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
        self._last_target_result = None
        self._last_batch_result = None
        self._progress_status_label.setVisible(False)
        self._populate_result_panel(result)

    def _on_target_worker_finished(self, result: TargetSizeResult) -> None:
        self._last_result = result.result
        self._last_target_result = result
        self._last_batch_result = None
        self._progress_status_label.setVisible(False)
        self._populate_target_result_panel(result)

    def _on_batch_worker_finished(self, result: BatchCompressionResult) -> None:
        self._last_result = None
        self._last_target_result = None
        self._last_batch_result = result
        self._progress_status_label.setVisible(False)
        self._populate_batch_result_panel(result)

    def _on_worker_cancelled(self) -> None:
        self._progress_status_label.setText(strings.get("status_cancelled"))
        self._progress_status_label.setVisible(True)

    def _on_worker_failed(self, exc: Exception) -> None:
        self._progress_status_label.setVisible(False)
        if isinstance(exc, PdfToolkitError):
            logger.warning("Compression failed with expected error: %s", exc)
            self._drop_area.show_status(format_toolkit_error(exc), is_error=True)
        else:
            logger.exception("Compression failed with unexpected error: %s", exc)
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
        count = len(self._queue)
        can_run = count >= 2 or (count == 1 and self._queue[0].info is not None)
        row = self._queue_list.currentRow()
        has_selection = 0 <= row < count
        target_checked = self._radio_target_size.isChecked()

        self._drop_area.setEnabled(not running)
        self._add_pdfs_button.setEnabled(not running)
        self._add_folder_button.setEnabled(not running)
        self._remove_selected_button.setEnabled(not running and has_selection)
        self._clear_queue_button.setEnabled(not running and count > 0)
        self._queue_list.setEnabled(not running)

        self._preset_group.setEnabled(not running)
        self._radio_low.setEnabled(not running)
        self._radio_medium.setEnabled(not running)
        self._radio_high.setEnabled(not running)
        self._radio_target_size.setEnabled(not running)
        self._target_size_spinbox.setEnabled(not running and target_checked)
        self._target_unit_combo.setEnabled(not running and target_checked)

        self._change_folder_button.setEnabled(not running and count > 0)
        self._compress_button.setEnabled(not running and can_run)

        self._progress_bar.setVisible(running)
        self._cancel_button.setVisible(running)
        self._cancel_button.setEnabled(running)

    # --- Result and error panels ------------------------------------------------

    def _clear_feedback_panels(self) -> None:
        self._last_result = None
        self._last_target_result = None
        self._last_batch_result = None
        self._result_group.setVisible(False)
        self._batch_files_title_label.setVisible(False)
        self._batch_files_text.setVisible(False)
        self._batch_files_text.clear()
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

    def _apply_warnings_and_reasons(
        self,
        *,
        warning_lines: list[str],
        result_for_reasons: CompressionResult | None,
    ) -> None:
        if warning_lines:
            self._warnings_label.setText("\n".join(warning_lines))
            self._warnings_title_label.setVisible(True)
            self._warnings_label.setVisible(True)
        else:
            self._warnings_title_label.setVisible(False)
            self._warnings_label.setVisible(False)

        detail_lines: list[str] = []
        if result_for_reasons is not None:
            for reason_code, count in result_for_reasons.unchanged_reasons.items():
                detail_lines.append(
                    strings.get(
                        "reason_item",
                        reason=strings.format_reason(reason_code),
                        count=count,
                    )
                )
            for reason_code, count in result_for_reasons.skip_reasons.items():
                detail_lines.append(
                    strings.get(
                        "reason_item",
                        reason=strings.format_reason(reason_code),
                        count=count,
                    )
                )

        if detail_lines:
            self._details_label.setText("\n".join(detail_lines))
            self._details_title_label.setVisible(True)
            self._details_label.setVisible(True)
        else:
            self._details_title_label.setVisible(False)
            self._details_label.setVisible(False)

    def _populate_result_panel(self, result: CompressionResult) -> None:
        self._batch_files_title_label.setVisible(False)
        self._batch_files_text.setVisible(False)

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

        self._result_size_label.setVisible(True)
        self._result_images_label.setText(
            strings.get(
                "result_images_summary",
                processed=result.images_processed,
                unchanged=result.images_unchanged,
                skipped=result.images_skipped,
            )
        )
        self._result_images_label.setVisible(True)

        warning_lines: list[str] = []
        if not result.already_optimized:
            warning_lines = build_integrity_warning_lines(
                has_digital_signature=result.has_digital_signature,
                encryption_removed=result.encryption_removed,
                is_pdfa=result.is_pdfa,
            )

        self._apply_warnings_and_reasons(
            warning_lines=warning_lines,
            result_for_reasons=result,
        )
        self._result_group.setVisible(True)

    def _populate_target_result_panel(self, target_result: TargetSizeResult) -> None:
        self._batch_files_title_label.setVisible(False)
        self._batch_files_text.setVisible(False)

        comp = target_result.result
        target_str = format_file_size(target_result.target_bytes)
        orig_str = format_file_size(comp.original_size)
        new_str = format_file_size(comp.compressed_size)
        savings_str = f"{comp.savings_percent:.1f}"

        if target_result.already_under_target:
            self._result_headline_label.setText(
                strings.get(
                    "target_result_already_under_headline",
                    original=orig_str,
                    target=target_str,
                )
            )
            self._result_size_label.setText(
                strings.get("target_result_attempts_only", attempts=target_result.attempts)
            )
            self._result_images_label.setVisible(False)
            self._show_in_folder_button.setVisible(False)
        elif target_result.target_met and comp.output_path is not None:
            self._result_headline_label.setText(
                strings.get(
                    "target_result_met_headline",
                    target=target_str,
                    original=orig_str,
                    compressed=new_str,
                    savings=savings_str,
                )
            )
            self._result_size_label.setText(
                strings.get(
                    "target_result_meta",
                    dpi=target_result.chosen_dpi,
                    quality=target_result.chosen_quality,
                    attempts=target_result.attempts,
                    name=comp.output_path.name,
                )
            )
            self._result_images_label.setText(
                strings.get(
                    "result_images_summary",
                    processed=comp.images_processed,
                    unchanged=comp.images_unchanged,
                    skipped=comp.images_skipped,
                )
            )
            self._result_images_label.setVisible(True)
            self._show_in_folder_button.setVisible(True)
        elif not comp.already_optimized and comp.output_path is not None:
            self._result_headline_label.setText(
                strings.get(
                    "target_result_floor_headline",
                    target=target_str,
                    original=orig_str,
                    compressed=new_str,
                    savings=savings_str,
                )
            )
            self._result_size_label.setText(
                strings.get(
                    "target_result_meta",
                    dpi=target_result.chosen_dpi,
                    quality=target_result.chosen_quality,
                    attempts=target_result.attempts,
                    name=comp.output_path.name,
                )
            )
            self._result_images_label.setText(
                strings.get(
                    "result_images_summary",
                    processed=comp.images_processed,
                    unchanged=comp.images_unchanged,
                    skipped=comp.images_skipped,
                )
            )
            self._result_images_label.setVisible(True)
            self._show_in_folder_button.setVisible(True)
        else:
            self._result_headline_label.setText(
                strings.get("target_result_floor_skipped_headline", target=target_str)
            )
            self._result_size_label.setText(
                strings.get("target_result_attempts_only", attempts=target_result.attempts)
            )
            self._result_images_label.setVisible(False)
            self._show_in_folder_button.setVisible(False)

        self._result_size_label.setVisible(True)

        warning_lines: list[str] = []
        if not comp.already_optimized:
            warning_lines = build_integrity_warning_lines(
                has_digital_signature=comp.has_digital_signature,
                encryption_removed=comp.encryption_removed,
                is_pdfa=comp.is_pdfa,
            )

        self._apply_warnings_and_reasons(
            warning_lines=warning_lines,
            result_for_reasons=None if target_result.already_under_target else comp,
        )
        self._result_group.setVisible(True)

    def _format_batch_item_line(self, item: BatchItemResult) -> str:
        source_name = item.source_path.name
        if item.failed:
            err_msg = (
                format_toolkit_error(item.error, fallback_name=source_name)
                if item.error is not None
                else (item.error_message or strings.get("error_unexpected_general"))
            )
            return strings.get("batch_item_failed", source=source_name, error=err_msg)

        assert item.result is not None
        comp = item.result
        if item.skipped:
            if item.target_result is not None and item.target_result.already_under_target:
                return strings.get(
                    "batch_item_skipped_under_target",
                    source=source_name,
                    size=format_file_size(comp.original_size),
                )
            return strings.get("batch_item_skipped_optimized", source=source_name)

        output_name = comp.output_path.name if comp.output_path is not None else ""
        if item.target_result is not None and not item.target_result.target_met:
            return strings.get(
                "batch_item_target_unmet",
                source=source_name,
                output=output_name,
                original=format_file_size(comp.original_size),
                compressed=format_file_size(comp.compressed_size),
            )
        return strings.get(
            "batch_item_succeeded",
            source=source_name,
            output=output_name,
            original=format_file_size(comp.original_size),
            compressed=format_file_size(comp.compressed_size),
            savings=f"{comp.savings_percent:.1f}",
        )

    def _populate_batch_result_panel(self, batch_result: BatchCompressionResult) -> None:
        self._result_headline_label.setText(
            strings.get(
                "batch_result_summary",
                succeeded=batch_result.succeeded_count,
                skipped=batch_result.skipped_count,
                failed=batch_result.failed_count,
            )
        )
        self._result_size_label.setText(
            strings.get(
                "batch_result_size_summary",
                original=format_file_size(batch_result.total_original_size),
                compressed=format_file_size(batch_result.total_compressed_size),
                savings=f"{batch_result.savings_percent:.1f}",
            )
        )
        self._result_size_label.setVisible(True)
        self._result_images_label.setVisible(False)

        lines = [self._format_batch_item_line(item) for item in batch_result.items]
        self._batch_files_text.setPlainText("\n".join(lines))
        self._batch_files_title_label.setVisible(True)
        self._batch_files_text.setVisible(True)

        written_results = [
            item.result for item in batch_result.items if item.succeeded and item.result is not None
        ]
        warning_lines = build_integrity_warning_lines(
            has_digital_signature=any(r.has_digital_signature for r in written_results),
            encryption_removed=any(r.encryption_removed for r in written_results),
            is_pdfa=any(r.is_pdfa for r in written_results),
        )
        self._apply_warnings_and_reasons(
            warning_lines=warning_lines,
            result_for_reasons=None,
        )
        self._show_in_folder_button.setVisible(
            batch_result.succeeded_count > 0 or self._custom_output_dir is not None
        )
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
        folder: Path | None = None
        if self._last_result is not None and self._last_result.output_path is not None:
            folder = self._last_result.output_path.parent
        elif self._last_batch_result is not None:
            if self._custom_output_dir is not None:
                folder = self._custom_output_dir
            else:
                for item in self._last_batch_result.items:
                    if item.result is not None and item.result.output_path is not None:
                        folder = item.result.output_path.parent
                        break
        if folder is None and self._queue:
            folder = self._custom_output_dir or self._queue[0].path.parent
        if folder is None:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve())))

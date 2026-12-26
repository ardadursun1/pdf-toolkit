"""Merge tab widget hosting multi-PDF ordering, folder selection, progress, and results."""

import logging
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pdftoolkit import strings
from pdftoolkit.core import (
    MergeResult,
    PdfInfo,
    PdfToolkitError,
    get_pdf_info,
)
from pdftoolkit.core.merge import MIN_MERGE_FILES
from pdftoolkit.core.paths import default_merged_output_path
from pdftoolkit.ui._shared import (
    build_integrity_warning_lines,
    format_file_size,
    format_toolkit_error,
)
from pdftoolkit.ui.drop_area import DropArea
from pdftoolkit.ui.theme import load_last_output_dir, save_last_output_dir
from pdftoolkit.ui.worker import MergeWorker

logger = logging.getLogger(__name__)


class MergeTab(QWidget):
    """Tab widget for selecting, ordering, and merging multiple PDF files."""

    running_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None, *, settings: QSettings | None = None) -> None:
        super().__init__(parent)

        self._settings = settings
        self._entries: list[PdfInfo] = []
        self._output_dir: Path | None = None
        self._last_result: MergeResult | None = None
        self._thread: QThread | None = None
        self._worker: MergeWorker | None = None
        self._running: bool = False

        self._drop_area = DropArea(multiple=True, min_height=115, settings=self._settings)
        self._drop_area.files_selected.connect(self.add_pdfs)
        self._drop_area.invalid_file.connect(self._on_invalid_file)

        # Ordered file list & ordering buttons
        self._files_group = QGroupBox(strings.get("merge_files_group_title"))
        files_group_layout = QVBoxLayout(self._files_group)
        files_group_layout.setSpacing(8)

        self._list_summary_label = QLabel(strings.get("merge_list_empty"))
        self._list_summary_label.setWordWrap(True)

        list_row = QHBoxLayout()
        self._file_list = QListWidget()
        self._file_list.setObjectName("mergeFileList")
        self._file_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._file_list.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop)
        self._file_list.setMinimumHeight(130)
        self._file_list.currentRowChanged.connect(self._on_selection_changed)

        list_buttons_layout = QVBoxLayout()
        list_buttons_layout.setSpacing(6)

        self._move_up_button = QPushButton(strings.get("move_up_button"))
        self._move_up_button.clicked.connect(self.move_selected_up)

        self._move_down_button = QPushButton(strings.get("move_down_button"))
        self._move_down_button.clicked.connect(self.move_selected_down)

        self._remove_selected_button = QPushButton(strings.get("remove_selected_button"))
        self._remove_selected_button.clicked.connect(self.remove_selected)

        self._clear_list_button = QPushButton(strings.get("clear_list_button"))
        self._clear_list_button.clicked.connect(self.clear_files)

        list_buttons_layout.addWidget(self._move_up_button)
        list_buttons_layout.addWidget(self._move_down_button)
        list_buttons_layout.addWidget(self._remove_selected_button)
        list_buttons_layout.addWidget(self._clear_list_button)
        list_buttons_layout.addStretch()

        list_row.addWidget(self._file_list, stretch=1)
        list_row.addLayout(list_buttons_layout)

        files_group_layout.addWidget(self._list_summary_label)
        files_group_layout.addLayout(list_row)

        # Output folder group
        self._output_group = QGroupBox(strings.get("output_group_title"))
        output_layout = QHBoxLayout(self._output_group)
        self._output_path_label = QLabel(strings.get("merge_output_placeholder"))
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
        self._merge_button = QPushButton(strings.get("merge_button"))
        self._merge_button.setEnabled(False)
        self._merge_button.setMinimumHeight(34)
        self._merge_button.clicked.connect(self.start_merge)

        self._progress_bar = QProgressBar()
        self._progress_bar.setVisible(False)
        self._progress_bar.setTextVisible(True)

        self._cancel_button = QPushButton(strings.get("cancel_button"))
        self._cancel_button.setVisible(False)
        self._cancel_button.setMinimumHeight(34)
        self._cancel_button.clicked.connect(self.cancel_merge)

        action_row.addWidget(self._merge_button)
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

        self._result_output_label = QLabel()
        self._result_output_label.setWordWrap(True)
        self._result_output_label.setTextInteractionFlags(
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

        result_button_row = QHBoxLayout()
        result_button_row.addStretch()
        self._show_in_folder_button = QPushButton(strings.get("show_in_folder_button"))
        self._show_in_folder_button.clicked.connect(self._open_output_folder)
        result_button_row.addWidget(self._show_in_folder_button)

        result_layout.addWidget(self._result_headline_label)
        result_layout.addWidget(self._result_output_label)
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
        layout.addWidget(self._files_group)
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
    def add_button(self) -> QPushButton:
        """Button that opens the multi-PDF file dialog."""
        return self._drop_area.browse_button

    @property
    def file_list(self) -> QListWidget:
        """Ordered ``QListWidget`` of queued PDF files."""
        return self._file_list

    @property
    def entries(self) -> tuple[PdfInfo, ...]:
        """Current ordered ``PdfInfo`` entries queued for merging."""
        return tuple(self._entries)

    @property
    def move_up_button(self) -> QPushButton:
        """Button that moves the selected PDF one row up."""
        return self._move_up_button

    @property
    def move_down_button(self) -> QPushButton:
        """Button that moves the selected PDF one row down."""
        return self._move_down_button

    @property
    def remove_selected_button(self) -> QPushButton:
        """Button that removes the selected PDF from the list."""
        return self._remove_selected_button

    @property
    def clear_list_button(self) -> QPushButton:
        """Button that clears all PDFs from the list."""
        return self._clear_list_button

    @property
    def change_folder_button(self) -> QPushButton:
        """Button that selects a different output folder."""
        return self._change_folder_button

    @property
    def merge_button(self) -> QPushButton:
        """Button that starts merging (enabled when 2+ valid PDFs are queued)."""
        return self._merge_button

    @property
    def cancel_button(self) -> QPushButton:
        """Button that cancels an in-progress merge."""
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
        """Group box displaying merge results."""
        return self._result_group

    @property
    def result_headline_label(self) -> QLabel:
        """Headline summary label inside the result panel."""
        return self._result_headline_label

    @property
    def result_output_label(self) -> QLabel:
        """Output filename label inside the result panel."""
        return self._result_output_label

    @property
    def warnings_label(self) -> QLabel:
        """Label displaying document integrity warnings inside the result panel."""
        return self._warnings_label

    @property
    def error_group(self) -> QGroupBox:
        """Group box displaying copyable unexpected error details."""
        return self._error_group

    def is_running(self) -> bool:
        """Return ``True`` while a background merge job is active."""
        return self._running or (self._thread is not None and self._thread.isRunning())

    def desired_output_path(self) -> Path | None:
        """Return the previewed output path based on the first queued PDF, or ``None``."""
        if not self._entries:
            return None
        return default_merged_output_path(self._entries[0].path, self._output_dir)

    def set_output_directory(self, folder: Path) -> None:
        """Set a custom output directory and refresh the target path label."""
        self._output_dir = Path(folder)
        self._update_output_label()

    def retranslate_ui(self) -> None:
        """Refresh all visible texts for the active language without losing queued state."""
        self._drop_area.retranslate_ui()
        self._files_group.setTitle(strings.get("merge_files_group_title"))
        self._move_up_button.setText(strings.get("move_up_button"))
        self._move_down_button.setText(strings.get("move_down_button"))
        self._remove_selected_button.setText(strings.get("remove_selected_button"))
        self._clear_list_button.setText(strings.get("clear_list_button"))
        self._output_group.setTitle(strings.get("output_group_title"))
        self._change_folder_button.setText(strings.get("change_folder_button"))
        self._merge_button.setText(strings.get("merge_button"))
        self._cancel_button.setText(strings.get("cancel_button"))
        self._result_group.setTitle(strings.get("result_group_title"))
        self._warnings_title_label.setText(strings.get("warnings_title"))
        self._show_in_folder_button.setText(strings.get("show_in_folder_button"))
        self._error_group.setTitle(strings.get("error_details_title"))
        self._copy_error_button.setText(strings.get("copy_error_button"))

        self._refresh_file_list(select_row=self._file_list.currentRow())
        self._update_output_label()
        if self._last_result is not None and self._result_group.isVisible():
            self._populate_result_panel(self._last_result)

    # --- List management & validation -------------------------------------------

    def add_pdfs(self, paths: Sequence[Path]) -> int:
        """Validate and append each PDF in ``paths``; return count of added files."""
        if self.is_running():
            return 0

        self._clear_feedback_panels()

        first_new_index = len(self._entries)
        added = 0
        rejected = 0
        last_error_msg = ""

        for raw_path in paths:
            pdf_path = Path(raw_path)
            if pdf_path.is_dir() or pdf_path.suffix.lower() != ".pdf":
                rejected += 1
                last_error_msg = strings.get("error_not_pdf")
                continue

            try:
                info = get_pdf_info(pdf_path)
            except PdfToolkitError as exc:
                logger.warning("Rejected PDF for merge: %s", exc)
                rejected += 1
                last_error_msg = format_toolkit_error(exc, fallback_name=pdf_path.name)
                continue
            except Exception as exc:
                logger.exception("Unexpected error reading PDF %s", pdf_path)
                rejected += 1
                last_error_msg = strings.get("error_unexpected", name=pdf_path.name)
                self._show_unexpected_error(exc)
                continue

            self._entries.append(info)
            added += 1

        if added > 0:
            selected_row = self._file_list.currentRow()
            target_row = selected_row if selected_row >= 0 else first_new_index
            self._refresh_file_list(select_row=target_row)

        if added > 0 and rejected == 0:
            self._drop_area.show_status(
                strings.get("merge_added_status", count=added),
                is_error=False,
            )
        elif added == 0 and rejected > 0:
            self._drop_area.show_status(last_error_msg, is_error=True)
        elif added > 0 and rejected > 0:
            self._drop_area.show_status(
                strings.get(
                    "merge_partial_rejected",
                    added=added,
                    rejected=rejected,
                    last_error=last_error_msg,
                ),
                is_error=True,
            )

        self._update_output_label()
        self._update_controls_state()
        return added

    def move_selected_up(self) -> None:
        """Move the currently selected PDF one position earlier in the merge order."""
        if self.is_running():
            return
        row = self._file_list.currentRow()
        if row <= 0 or row >= len(self._entries):
            return
        self._clear_feedback_panels()
        self._entries[row - 1], self._entries[row] = self._entries[row], self._entries[row - 1]
        self._refresh_file_list(select_row=row - 1)
        self._update_output_label()
        self._update_controls_state()

    def move_selected_down(self) -> None:
        """Move the currently selected PDF one position later in the merge order."""
        if self.is_running():
            return
        row = self._file_list.currentRow()
        if row < 0 or row >= len(self._entries) - 1:
            return
        self._clear_feedback_panels()
        self._entries[row + 1], self._entries[row] = self._entries[row], self._entries[row + 1]
        self._refresh_file_list(select_row=row + 1)
        self._update_output_label()
        self._update_controls_state()

    def remove_selected(self) -> None:
        """Remove the currently selected PDF from the merge list."""
        if self.is_running():
            return
        row = self._file_list.currentRow()
        if row < 0 or row >= len(self._entries):
            return
        self._clear_feedback_panels()
        self._entries.pop(row)
        if not self._entries:
            self._output_dir = None
            self._drop_area.show_status("", is_error=False)
        next_row = min(row, len(self._entries) - 1)
        self._refresh_file_list(select_row=next_row)
        self._update_output_label()
        self._update_controls_state()

    def clear_files(self) -> None:
        """Remove all queued PDFs and reset output preview."""
        if self.is_running():
            return
        self._clear_feedback_panels()
        self._entries.clear()
        self._output_dir = None
        self._drop_area.show_status("", is_error=False)
        self._refresh_file_list(select_row=-1)
        self._update_output_label()
        self._update_controls_state()

    def _on_invalid_file(self) -> None:
        if self.is_running():
            return
        self._clear_feedback_panels()
        self._drop_area.show_status(strings.get("error_not_pdf"), is_error=True)

    def _on_selection_changed(self, _current_row: int) -> None:
        self._update_controls_state()

    def _refresh_file_list(self, *, select_row: int) -> None:
        self._file_list.blockSignals(True)
        try:
            self._file_list.clear()
            for idx, info in enumerate(self._entries, start=1):
                label = strings.get(
                    "merge_item_label",
                    index=idx,
                    name=info.path.name,
                    pages=info.page_count,
                    size=format_file_size(info.file_size),
                )
                self._file_list.addItem(label)
            if 0 <= select_row < len(self._entries):
                self._file_list.setCurrentRow(select_row)
        finally:
            self._file_list.blockSignals(False)

        if self._entries:
            total_pages = sum(item.page_count for item in self._entries)
            self._list_summary_label.setText(
                strings.get(
                    "merge_list_summary",
                    files=len(self._entries),
                    pages=total_pages,
                )
            )
        else:
            self._list_summary_label.setText(strings.get("merge_list_empty"))

    def _update_output_label(self) -> None:
        desired = self.desired_output_path()
        if desired is None:
            self._output_path_label.setText(strings.get("merge_output_placeholder"))
        else:
            self._output_path_label.setText(strings.get("output_path_label", path=str(desired)))

    def open_file_dialog(self) -> None:
        """Open the PDF chooser dialog for this tab unless a worker is running."""
        if self.is_running():
            return
        self._drop_area.open_file_dialog()

    def _choose_output_folder(self) -> None:
        if not self._entries or self.is_running():
            return
        start_dir = (
            str(self._output_dir)
            if self._output_dir is not None
            else (load_last_output_dir(self._settings) or str(self._entries[0].path.parent))
        )
        chosen = QFileDialog.getExistingDirectory(
            self,
            strings.get("output_folder_dialog_title"),
            start_dir,
        )
        if chosen:
            save_last_output_dir(Path(chosen), self._settings)
            self.set_output_directory(Path(chosen))

    # --- Merge execution & worker lifecycle -------------------------------------

    def start_merge(self) -> None:
        """Start merging the ordered PDFs on a background ``QThread``."""
        if len(self._entries) < MIN_MERGE_FILES or self.is_running():
            return

        sources = [entry.path for entry in self._entries]
        desired_output = self.desired_output_path()

        self._clear_feedback_panels()
        self._set_running_state(True)
        self._progress_bar.setRange(0, 0)
        self._progress_status_label.setText(strings.get("status_preparing"))
        self._progress_status_label.setVisible(True)

        thread = QThread(self)
        worker = MergeWorker(sources=sources, output=desired_output)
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

    def cancel_merge(self) -> None:
        """Request cooperative cancellation of the active merge job."""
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
                strings.get("status_merging", done=done, total=total)
            )
        else:
            self._progress_bar.setRange(0, 0)
            self._progress_status_label.setText(strings.get("status_preparing"))
        self._progress_status_label.setVisible(True)

    def _on_worker_finished(self, result: MergeResult) -> None:
        self._last_result = result
        self._progress_status_label.setVisible(False)
        self._populate_result_panel(result)

    def _on_worker_cancelled(self) -> None:
        self._progress_status_label.setText(strings.get("status_cancelled"))
        self._progress_status_label.setVisible(True)

    def _on_worker_failed(self, exc: Exception) -> None:
        self._progress_status_label.setVisible(False)
        if isinstance(exc, PdfToolkitError):
            logger.warning("Merge failed with expected error: %s", exc)
            self._drop_area.show_status(format_toolkit_error(exc), is_error=True)
        else:
            logger.exception("Merge failed with unexpected error: %s", exc)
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
        count = len(self._entries)
        row = self._file_list.currentRow()
        has_selection = 0 <= row < count

        self._drop_area.setEnabled(not running)
        self._file_list.setEnabled(not running)
        self._move_up_button.setEnabled(not running and has_selection and row > 0)
        self._move_down_button.setEnabled(not running and has_selection and row < count - 1)
        self._remove_selected_button.setEnabled(not running and has_selection)
        self._clear_list_button.setEnabled(not running and count > 0)
        self._change_folder_button.setEnabled(not running and count > 0)
        self._merge_button.setEnabled(not running and count >= MIN_MERGE_FILES)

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
        self._error_group.setVisible(False)
        self._error_details_text.clear()
        self._copy_error_button.setText(strings.get("copy_error_button"))
        self._progress_status_label.setVisible(False)
        self._progress_status_label.clear()

    def _populate_result_panel(self, result: MergeResult) -> None:
        self._result_headline_label.setText(
            strings.get(
                "merge_result_summary",
                files=result.input_count,
                pages=result.total_pages,
                size=format_file_size(result.output_size),
            )
        )
        self._result_output_label.setText(
            strings.get("result_output_file", name=result.output_path.name)
        )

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
            folder = self._last_result.output_path.parent
        elif self._entries:
            folder = self._output_dir or self._entries[0].path.parent
        else:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve())))

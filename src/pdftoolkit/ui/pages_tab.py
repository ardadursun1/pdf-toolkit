"""Pages tab widget hosting thumbnail grid, page rotation/reordering/deletion, and saving."""

import contextlib
import logging
from pathlib import Path

from PySide6.QtCore import QRect, QSettings, QSize, Qt, QThread, QUrl, Signal
from PySide6.QtGui import (
    QDesktopServices,
    QGuiApplication,
    QIcon,
    QImage,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QTransform,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pdftoolkit import strings
from pdftoolkit.core import (
    PageEditResult,
    PageSpec,
    PdfInfo,
    PdfToolkitError,
    get_pdf_info,
)
from pdftoolkit.core.paths import default_edited_output_path
from pdftoolkit.ui._shared import (
    build_integrity_warning_lines,
    format_file_size,
    format_toolkit_error,
)
from pdftoolkit.ui.drop_area import DropArea
from pdftoolkit.ui.theme import load_last_output_dir, save_last_output_dir
from pdftoolkit.ui.worker import PageEditWorker, ThumbnailWorker

logger = logging.getLogger(__name__)

ROLE_SOURCE_INDEX = int(Qt.ItemDataRole.UserRole)
ROLE_ROTATION = int(Qt.ItemDataRole.UserRole) + 1

ICON_BOX_SIZE = 116
GRID_CELL_WIDTH = 146
GRID_CELL_HEIGHT = 152

# Keeps running thumbnail threads alive (without parent) if stop() timed out,
# preventing Qt from aborting on "QThread: Destroyed while thread is still running".
_DETACHED_THUMB_THREADS: set[QThread] = set()


class PagesTab(QWidget):
    """Tab widget for previewing, rotating, reordering, and deleting pages of a PDF."""

    running_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None, *, settings: QSettings | None = None) -> None:
        super().__init__(parent)

        self._settings = settings
        self._current_pdf: PdfInfo | None = None
        self._output_dir: Path | None = None
        self._last_result: PageEditResult | None = None

        # Write/save worker lifecycle
        self._thread: QThread | None = None
        self._worker: PageEditWorker | None = None
        self._running: bool = False

        # Background thumbnail worker & raw QImage cache keyed by 0-based source_index
        self._thumb_thread: QThread | None = None
        self._thumb_worker: ThumbnailWorker | None = None
        self._thumbnail_cache: dict[int, QImage] = {}
        self._failed_thumbnails: set[int] = set()
        self._thumbs_done_count: int = 0
        self._preview_unavailable: bool = False

        self._drop_area = DropArea(multiple=False, min_height=105, settings=self._settings)
        self._drop_area.file_selected.connect(self.load_pdf)
        self._drop_area.invalid_file.connect(self._on_invalid_file)
        self._drop_area.multiple_files_dropped.connect(self._on_multiple_files_dropped)

        # Pages grid & editing toolbar group
        self._pages_group = QGroupBox(strings.get("pages_group_title"))
        pages_layout = QVBoxLayout(self._pages_group)
        pages_layout.setSpacing(6)

        info_row = QHBoxLayout()
        self._summary_label = QLabel(strings.get("pages_empty_hint"))
        self._summary_label.setWordWrap(True)
        self._preview_status_label = QLabel()
        self._preview_status_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._preview_status_label.setVisible(False)
        info_row.addWidget(self._summary_label, stretch=1)
        info_row.addWidget(self._preview_status_label)

        self._page_grid = QListWidget()
        self._page_grid.setObjectName("pagesGrid")
        self._page_grid.setViewMode(QListView.ViewMode.IconMode)
        self._page_grid.setResizeMode(QListView.ResizeMode.Adjust)
        self._page_grid.setMovement(QListView.Movement.Static)
        self._page_grid.setWrapping(True)
        self._page_grid.setWordWrap(True)
        self._page_grid.setUniformItemSizes(True)
        self._page_grid.setIconSize(QSize(ICON_BOX_SIZE, ICON_BOX_SIZE))
        self._page_grid.setGridSize(QSize(GRID_CELL_WIDTH, GRID_CELL_HEIGHT))
        self._page_grid.setSpacing(6)
        self._page_grid.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._page_grid.setMinimumHeight(160)
        self._page_grid.itemSelectionChanged.connect(self._update_controls_state)

        toolbar_row = QHBoxLayout()
        toolbar_row.setSpacing(6)

        self._rotate_left_button = QPushButton(strings.get("rotate_left_button"))
        self._rotate_left_button.clicked.connect(self.rotate_selected_left)

        self._rotate_right_button = QPushButton(strings.get("rotate_right_button"))
        self._rotate_right_button.clicked.connect(self.rotate_selected_right)

        self._move_earlier_button = QPushButton(strings.get("move_earlier_button"))
        self._move_earlier_button.clicked.connect(self.move_selected_earlier)

        self._move_later_button = QPushButton(strings.get("move_later_button"))
        self._move_later_button.clicked.connect(self.move_selected_later)

        self._delete_button = QPushButton(strings.get("delete_pages_button"))
        self._delete_button.clicked.connect(self.delete_selected)

        self._reset_button = QPushButton(strings.get("reset_pages_button"))
        self._reset_button.clicked.connect(self.reset_pages)

        toolbar_row.addWidget(self._rotate_left_button)
        toolbar_row.addWidget(self._rotate_right_button)
        toolbar_row.addWidget(self._move_earlier_button)
        toolbar_row.addWidget(self._move_later_button)
        toolbar_row.addWidget(self._delete_button)
        toolbar_row.addStretch()
        toolbar_row.addWidget(self._reset_button)

        pages_layout.addLayout(info_row)
        pages_layout.addWidget(self._page_grid, stretch=1)
        pages_layout.addLayout(toolbar_row)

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
        self._save_button = QPushButton(strings.get("save_pages_button"))
        self._save_button.setEnabled(False)
        self._save_button.setMinimumHeight(34)
        self._save_button.clicked.connect(self.start_save)

        self._progress_bar = QProgressBar()
        self._progress_bar.setVisible(False)
        self._progress_bar.setTextVisible(True)

        self._cancel_button = QPushButton(strings.get("cancel_button"))
        self._cancel_button.setVisible(False)
        self._cancel_button.setMinimumHeight(34)
        self._cancel_button.clicked.connect(self.cancel_save)

        action_row.addWidget(self._save_button)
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
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        layout.addWidget(self._drop_area)
        layout.addWidget(self._pages_group, stretch=1)
        layout.addWidget(self._output_group)
        layout.addLayout(action_row)
        layout.addWidget(self._progress_status_label)
        layout.addWidget(self._result_group)
        layout.addWidget(self._error_group)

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
    def page_grid(self) -> QListWidget:
        """Icon-mode ``QListWidget`` displaying page cards."""
        return self._page_grid

    @property
    def summary_label(self) -> QLabel:
        """Label summarizing kept, deleted, rotated, and reordered state."""
        return self._summary_label

    @property
    def preview_status_label(self) -> QLabel:
        """Label showing background thumbnail rendering progress or fallback notice."""
        return self._preview_status_label

    @property
    def rotate_left_button(self) -> QPushButton:
        """Button that rotates selected page(s) counter-clockwise (-90°)."""
        return self._rotate_left_button

    @property
    def rotate_right_button(self) -> QPushButton:
        """Button that rotates selected page(s) clockwise (+90°)."""
        return self._rotate_right_button

    @property
    def move_earlier_button(self) -> QPushButton:
        """Button that moves a single selected page one slot earlier."""
        return self._move_earlier_button

    @property
    def move_later_button(self) -> QPushButton:
        """Button that moves a single selected page one slot later."""
        return self._move_later_button

    @property
    def delete_button(self) -> QPushButton:
        """Button that deletes selected page(s) while keeping at least 1 page."""
        return self._delete_button

    @property
    def reset_button(self) -> QPushButton:
        """Button that restores all pages to their original order and 0° rotation."""
        return self._reset_button

    @property
    def change_folder_button(self) -> QPushButton:
        """Button that chooses a custom output directory."""
        return self._change_folder_button

    @property
    def save_button(self) -> QPushButton:
        """Button that writes the edited PDF via ``PageEditWorker``."""
        return self._save_button

    @property
    def cancel_button(self) -> QPushButton:
        """Button that cancels an active ``PageEditWorker`` job."""
        return self._cancel_button

    @property
    def show_in_folder_button(self) -> QPushButton:
        """Button that opens the output folder in the system file manager."""
        return self._show_in_folder_button

    @property
    def progress_bar(self) -> QProgressBar:
        """Progress bar widget for page saving."""
        return self._progress_bar

    @property
    def result_group(self) -> QGroupBox:
        """Group box displaying page editing results."""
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
        """Return ``True`` while ``PageEditWorker`` is actively saving."""
        return self._running or (self._thread is not None and self._thread.isRunning())

    def is_thumbnail_running(self) -> bool:
        """Return ``True`` while ``ThumbnailWorker`` is rendering previews."""
        return self._thumb_thread is not None and self._thumb_thread.isRunning()

    def has_cached_thumbnail(self, source_index: int) -> bool:
        """Return ``True`` if a rendered ``QImage`` is cached for ``source_index``."""
        return source_index in self._thumbnail_cache

    def current_page_specs(self) -> tuple[PageSpec, ...]:
        """Return the current ordered ``PageSpec`` tuple from the grid items."""
        specs: list[PageSpec] = []
        for row in range(self._page_grid.count()):
            item = self._page_grid.item(row)
            if item is None:
                continue
            source_idx = int(item.data(ROLE_SOURCE_INDEX))
            rotation = int(item.data(ROLE_ROTATION))
            specs.append(PageSpec(source_index=source_idx, rotation=rotation))
        return tuple(specs)

    def has_modifications(self) -> bool:
        """Return ``True`` if any page was deleted, reordered, or rotated."""
        if self._current_pdf is None:
            return False
        specs = self.current_page_specs()
        if len(specs) != self._current_pdf.page_count:
            return True
        for expected_idx, spec in enumerate(specs):
            if spec.source_index != expected_idx or spec.rotation != 0:
                return True
        return False

    def desired_output_path(self) -> Path | None:
        """Return the previewed output file path, or ``None`` if no PDF is loaded."""
        if self._current_pdf is None:
            return None
        return default_edited_output_path(self._current_pdf.path, self._output_dir)

    def set_output_directory(self, folder: Path) -> None:
        """Set a custom output directory and refresh the target path label."""
        self._output_dir = Path(folder)
        self._update_output_label()

    def retranslate_ui(self) -> None:
        """Refresh all visible texts for the active language without losing edits or cache."""
        self._drop_area.retranslate_ui()
        self._pages_group.setTitle(strings.get("pages_group_title"))
        self._rotate_left_button.setText(strings.get("rotate_left_button"))
        self._rotate_right_button.setText(strings.get("rotate_right_button"))
        self._move_earlier_button.setText(strings.get("move_earlier_button"))
        self._move_later_button.setText(strings.get("move_later_button"))
        self._delete_button.setText(strings.get("delete_pages_button"))
        self._reset_button.setText(strings.get("reset_pages_button"))
        self._output_group.setTitle(strings.get("output_group_title"))
        self._change_folder_button.setText(strings.get("change_folder_button"))
        self._save_button.setText(strings.get("save_pages_button"))
        self._cancel_button.setText(strings.get("cancel_button"))
        self._result_group.setTitle(strings.get("result_group_title"))
        self._warnings_title_label.setText(strings.get("warnings_title"))
        self._show_in_folder_button.setText(strings.get("show_in_folder_button"))
        self._error_group.setTitle(strings.get("error_details_title"))
        self._copy_error_button.setText(strings.get("copy_error_button"))

        if self._current_pdf is not None and not self._drop_area.is_error_status():
            self._show_loaded_pdf_summary()

        for row in range(self._page_grid.count()):
            item = self._page_grid.item(row)
            if item is None:
                continue
            page_num = int(item.data(ROLE_SOURCE_INDEX)) + 1
            rotation = int(item.data(ROLE_ROTATION))
            label = (
                strings.get("pages_card_label", page=page_num)
                if rotation == 0
                else strings.get("pages_card_rotated_label", page=page_num, degrees=rotation)
            )
            item.setText(label)

        if self._preview_unavailable:
            self._preview_status_label.setText(strings.get("pages_preview_unavailable"))
        elif self._preview_status_label.isVisible():
            self._update_preview_progress()

        self._update_summary_label()
        self._update_output_label()
        if self._last_result is not None and self._result_group.isVisible():
            self._populate_result_panel(self._last_result)

    # --- PDF loading & background thumbnail lifecycle ---------------------------

    def load_pdf(
        self,
        path: Path,
        *,
        auto_start_thumbnails: bool = True,
    ) -> None:
        """Validate ``path`` with ``get_pdf_info``, populate cards, and start thumbnails."""
        if self.is_running():
            return

        pdf_path = Path(path)
        self.stop_thumbnail_worker()
        self._clear_feedback_panels()

        if pdf_path.is_dir() or pdf_path.suffix.lower() != ".pdf":
            self._reset_loaded_pdf()
            self._drop_area.show_status(strings.get("error_not_pdf"), is_error=True)
            return

        try:
            info = get_pdf_info(pdf_path)
        except PdfToolkitError as exc:
            logger.warning("Could not read PDF for page editing: %s", exc)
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
        self._thumbnail_cache.clear()
        self._failed_thumbnails.clear()
        self._thumbs_done_count = 0
        self._preview_unavailable = False

        self._show_loaded_pdf_summary()
        self._populate_initial_cards(info.page_count)
        self._update_output_label()
        self._update_summary_label()
        self._update_controls_state()

        if auto_start_thumbnails:
            self._start_thumbnail_worker(info.path, info.page_count)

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
        self.stop_thumbnail_worker()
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
        self._thumbnail_cache.clear()
        self._failed_thumbnails.clear()
        self._thumbs_done_count = 0
        self._preview_unavailable = False
        self._page_grid.clear()
        self._preview_status_label.setVisible(False)
        self._preview_status_label.clear()
        self._update_output_label()
        self._update_summary_label()
        self._update_controls_state()

    def _start_thumbnail_worker(self, pdf_path: Path, total_pages: int) -> None:
        self._preview_status_label.setText(
            strings.get("pages_preview_loading", done=0, total=total_pages)
        )
        self._preview_status_label.setVisible(True)

        thread = QThread(self)
        worker = ThumbnailWorker(source=pdf_path)
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.thumbnail_ready.connect(self._on_thumbnail_ready)
        worker.page_failed.connect(self._on_thumbnail_page_failed)
        worker.preview_unavailable.connect(self._on_preview_unavailable)
        worker.finished.connect(self._on_thumbnails_finished)

        worker.finished.connect(thread.quit)
        worker.cancelled.connect(thread.quit)
        worker.preview_unavailable.connect(thread.quit)
        thread.finished.connect(self._on_thumb_thread_finished)

        self._thumb_thread = thread
        self._thumb_worker = worker
        thread.start()

    def stop_thumbnail_worker(self, wait_ms: int = 3000) -> None:
        """Cooperatively cancel any active ``ThumbnailWorker`` and wait for thread exit."""
        worker = self._thumb_worker
        thread = self._thumb_thread
        if worker is not None:
            with_signals_disconnected = (
                worker.thumbnail_ready,
                worker.page_failed,
                worker.preview_unavailable,
                worker.finished,
            )
            for sig in with_signals_disconnected:
                with contextlib.suppress(RuntimeError, TypeError):
                    sig.disconnect()
            worker.cancel()

        if thread is not None:
            finished = True
            if thread.isRunning():
                thread.quit()
                finished = thread.wait(wait_ms)
            if finished:
                thread.deleteLater()
            else:
                thread.setParent(None)
                _DETACHED_THUMB_THREADS.add(thread)

                def _cleanup_detached(t: QThread = thread) -> None:
                    _DETACHED_THUMB_THREADS.discard(t)
                    t.deleteLater()

                thread.finished.connect(_cleanup_detached)

        self._thumb_worker = None
        self._thumb_thread = None

    def _on_thumbnail_ready(self, source_index: int, image: QImage) -> None:
        if self._current_pdf is None or image.isNull():
            return
        if self.sender() is not None and self.sender() is not self._thumb_worker:
            return

        self._thumbnail_cache[source_index] = image
        self._failed_thumbnails.discard(source_index)
        self._thumbs_done_count += 1
        self._update_preview_progress()
        self._refresh_item_by_source_index(source_index)

    def _on_thumbnail_page_failed(self, source_index: int) -> None:
        if self._current_pdf is None:
            return
        if self.sender() is not None and self.sender() is not self._thumb_worker:
            return

        self._failed_thumbnails.add(source_index)
        self._thumbs_done_count += 1
        self._update_preview_progress()
        self._refresh_item_by_source_index(source_index)

    def _on_preview_unavailable(self, _reason: str) -> None:
        if self.sender() is not None and self.sender() is not self._thumb_worker:
            return
        self._preview_unavailable = True
        self._preview_status_label.setText(strings.get("pages_preview_unavailable"))
        self._preview_status_label.setVisible(True)

    def _on_thumbnails_finished(self) -> None:
        if self.sender() is not None and self.sender() is not self._thumb_worker:
            return
        if not self._preview_unavailable:
            self._preview_status_label.setVisible(False)

    def _on_thumb_thread_finished(self) -> None:
        thread = self.sender()
        if isinstance(thread, QThread):
            thread.wait()
            thread.deleteLater()
        if thread is self._thumb_thread:
            if self._thumb_worker is not None:
                self._thumb_worker.deleteLater()
            self._thumb_thread = None
            self._thumb_worker = None

    def _update_preview_progress(self) -> None:
        if self._current_pdf is None or self._preview_unavailable:
            return
        total = self._current_pdf.page_count
        done = min(self._thumbs_done_count, total)
        if done < total:
            self._preview_status_label.setText(
                strings.get("pages_preview_loading", done=done, total=total)
            )
            self._preview_status_label.setVisible(True)
        else:
            self._preview_status_label.setVisible(False)

    # --- Card rendering & lookup by immutable source_index ----------------------

    def _populate_initial_cards(self, page_count: int) -> None:
        self._page_grid.blockSignals(True)
        try:
            self._page_grid.clear()
            for source_idx in range(page_count):
                item = QListWidgetItem()
                item.setData(ROLE_SOURCE_INDEX, source_idx)
                item.setData(ROLE_ROTATION, 0)
                item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
                self._apply_card_visuals(item)
                self._page_grid.addItem(item)
            if page_count > 0:
                self._page_grid.setCurrentRow(0)
        finally:
            self._page_grid.blockSignals(False)

    def _refresh_item_by_source_index(self, source_index: int) -> None:
        """Locate the card matching ``source_index`` regardless of current row and refresh it."""
        for row in range(self._page_grid.count()):
            item = self._page_grid.item(row)
            if item is not None and int(item.data(ROLE_SOURCE_INDEX)) == source_index:
                self._apply_card_visuals(item)
                return

    def _apply_card_visuals(self, item: QListWidgetItem) -> None:
        source_index = int(item.data(ROLE_SOURCE_INDEX))
        rotation = int(item.data(ROLE_ROTATION))
        page_num = source_index + 1

        if rotation == 0:
            label = strings.get("pages_card_label", page=page_num)
        else:
            label = strings.get("pages_card_rotated_label", page=page_num, degrees=rotation)
        item.setText(label)

        cached = self._thumbnail_cache.get(source_index)
        if cached is not None and not cached.isNull():
            pixmap = self._build_thumbnail_pixmap(cached, rotation)
        else:
            pixmap = self._build_placeholder_pixmap(
                page_num=page_num,
                rotation=rotation,
                failed=source_index in self._failed_thumbnails,
            )
        item.setIcon(QIcon(pixmap))

    def _build_thumbnail_pixmap(self, raw_image: QImage, rotation: int) -> QPixmap:
        """Rotate cached ``raw_image`` on the GUI thread and frame it inside ``ICON_BOX_SIZE``."""
        if rotation != 0:
            rotated = raw_image.transformed(
                QTransform().rotate(float(rotation)),
                Qt.TransformationMode.SmoothTransformation,
            )
        else:
            rotated = raw_image

        inner_max = ICON_BOX_SIZE - 8
        scaled = rotated.scaled(
            inner_max,
            inner_max,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

        canvas = QPixmap(ICON_BOX_SIZE, ICON_BOX_SIZE)
        canvas.fill(Qt.GlobalColor.transparent)

        pal = self.palette()
        border_color = pal.color(QPalette.ColorRole.Mid)

        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        x = (ICON_BOX_SIZE - scaled.width()) // 2
        y = (ICON_BOX_SIZE - scaled.height()) // 2
        painter.drawImage(x, y, scaled)
        painter.setPen(QPen(border_color, 1))
        painter.drawRect(x, y, max(1, scaled.width() - 1), max(1, scaled.height() - 1))
        painter.end()
        return canvas

    def _build_placeholder_pixmap(
        self,
        *,
        page_num: int,
        rotation: int,
        failed: bool,
    ) -> QPixmap:
        """Build a theme-aware numbered placeholder page card using active ``QPalette`` roles."""
        canvas = QPixmap(ICON_BOX_SIZE, ICON_BOX_SIZE)
        canvas.fill(Qt.GlobalColor.transparent)

        pal = self.palette()
        page_bg = pal.color(QPalette.ColorRole.AlternateBase)
        border_color = pal.color(QPalette.ColorRole.Mid)
        text_color = pal.color(QPalette.ColorRole.WindowText)

        # Swap aspect ratio for 90° / 270° so rotated placeholders also look rotated.
        if rotation in (90, 270):
            rect_w, rect_h = 102, 74
        else:
            rect_w, rect_h = 74, 102
        x = (ICON_BOX_SIZE - rect_w) // 2
        y = (ICON_BOX_SIZE - rect_h) // 2
        card_rect = QRect(x, y, rect_w, rect_h)

        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(card_rect, page_bg)
        painter.setPen(QPen(border_color, 1))
        painter.drawRect(card_rect.adjusted(0, 0, -1, -1))

        font = painter.font()
        font.setBold(True)
        font.setPointSize(max(11, font.pointSize() + 3))
        painter.setFont(font)
        painter.setPen(text_color)
        badge = f"{page_num} !" if failed else str(page_num)
        painter.drawText(card_rect, Qt.AlignmentFlag.AlignCenter, badge)
        painter.end()
        return canvas

    # --- Page editing toolbar actions -------------------------------------------

    def _selected_rows(self) -> list[int]:
        rows = sorted(
            {
                self._page_grid.row(item)
                for item in self._page_grid.selectedItems()
                if self._page_grid.row(item) >= 0
            }
        )
        return rows

    def rotate_selected_left(self) -> None:
        """Rotate selected page(s) 90° counter-clockwise (``-90 mod 360``)."""
        self._rotate_selected(-90)

    def rotate_selected_right(self) -> None:
        """Rotate selected page(s) 90° clockwise (``+90 mod 360``)."""
        self._rotate_selected(90)

    def _rotate_selected(self, delta_degrees: int) -> None:
        if self.is_running():
            return
        rows = self._selected_rows()
        if not rows:
            return
        self._clear_feedback_panels()
        if self._drop_area.is_error_status():
            self._show_loaded_pdf_summary()

        for row in rows:
            item = self._page_grid.item(row)
            if item is None:
                continue
            old_rot = int(item.data(ROLE_ROTATION))
            new_rot = (old_rot + delta_degrees) % 360
            item.setData(ROLE_ROTATION, new_rot)
            self._apply_card_visuals(item)

        self._update_summary_label()
        self._update_controls_state()

    def move_selected_earlier(self) -> None:
        """Move a single selected page one position earlier in the grid."""
        if self.is_running():
            return
        rows = self._selected_rows()
        if len(rows) != 1 or rows[0] <= 0:
            return
        self._move_single_row(rows[0], rows[0] - 1)

    def move_selected_later(self) -> None:
        """Move a single selected page one position later in the grid."""
        if self.is_running():
            return
        rows = self._selected_rows()
        if len(rows) != 1 or rows[0] >= self._page_grid.count() - 1:
            return
        self._move_single_row(rows[0], rows[0] + 1)

    def _move_single_row(self, from_row: int, to_row: int) -> None:
        self._clear_feedback_panels()
        if self._drop_area.is_error_status():
            self._show_loaded_pdf_summary()

        self._page_grid.blockSignals(True)
        try:
            item = self._page_grid.takeItem(from_row)
            if item is None:
                return
            self._page_grid.insertItem(to_row, item)
            self._page_grid.clearSelection()
            item.setSelected(True)
            self._page_grid.setCurrentRow(to_row)
        finally:
            self._page_grid.blockSignals(False)

        self._update_summary_label()
        self._update_controls_state()

    def delete_selected(self) -> None:
        """Delete selected page(s), refusing to delete all remaining pages."""
        if self.is_running():
            return
        rows = self._selected_rows()
        if not rows:
            return
        total_remaining = self._page_grid.count()
        if len(rows) >= total_remaining:
            self._drop_area.show_status(
                strings.get("error_cannot_delete_all_pages"),
                is_error=True,
            )
            return

        self._clear_feedback_panels()
        if self._drop_area.is_error_status():
            self._show_loaded_pdf_summary()

        first_deleted = rows[0]
        self._page_grid.blockSignals(True)
        try:
            for row in reversed(rows):
                self._page_grid.takeItem(row)
            if self._page_grid.count() > 0:
                next_row = min(first_deleted, self._page_grid.count() - 1)
                self._page_grid.clearSelection()
                self._page_grid.setCurrentRow(next_row)
                next_item = self._page_grid.item(next_row)
                if next_item is not None:
                    next_item.setSelected(True)
        finally:
            self._page_grid.blockSignals(False)

        self._update_summary_label()
        self._update_controls_state()

    def reset_pages(self) -> None:
        """Restore all pages to original order and 0° rotation, keeping cached thumbnails."""
        if self.is_running() or self._current_pdf is None:
            return
        self._clear_feedback_panels()
        if self._drop_area.is_error_status():
            self._show_loaded_pdf_summary()

        self._populate_initial_cards(self._current_pdf.page_count)
        self._update_summary_label()
        self._update_controls_state()

    # --- Summary, output path & folder chooser ----------------------------------

    def _update_summary_label(self) -> None:
        if self._current_pdf is None:
            self._summary_label.setText(strings.get("pages_empty_hint"))
            return

        specs = self.current_page_specs()
        total = self._current_pdf.page_count
        kept = len(specs)
        removed = total - kept
        rotated = sum(1 for spec in specs if spec.rotation != 0)
        indices = [spec.source_index for spec in specs]
        reordered = indices != sorted(indices)
        order_text = (
            strings.get("pages_order_changed") if reordered else strings.get("pages_order_original")
        )
        self._summary_label.setText(
            strings.get(
                "pages_live_summary",
                kept=kept,
                total=total,
                removed=removed,
                rotated=rotated,
                order=order_text,
            )
        )

    def _update_output_label(self) -> None:
        desired = self.desired_output_path()
        if desired is None:
            self._output_path_label.setText(strings.get("output_path_placeholder"))
        else:
            self._output_path_label.setText(strings.get("output_path_label", path=str(desired)))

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

    # --- PageEditWorker execution & lifecycle -----------------------------------

    def start_save(self) -> None:
        """Start saving the edited PDF pages on a background ``QThread``."""
        if self._current_pdf is None or self.is_running():
            return

        specs = self.current_page_specs()
        if not specs:
            self._drop_area.show_status(
                strings.get("error_cannot_delete_all_pages"),
                is_error=True,
            )
            return

        self._clear_feedback_panels()
        if self._drop_area.is_error_status():
            self._show_loaded_pdf_summary()

        desired_output = self.desired_output_path()
        self._set_running_state(True)
        self._progress_bar.setRange(0, 0)
        self._progress_status_label.setText(strings.get("status_preparing"))
        self._progress_status_label.setVisible(True)

        thread = QThread(self)
        worker = PageEditWorker(
            source=self._current_pdf.path,
            pages=specs,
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
        thread.finished.connect(self._on_thread_finished)

        self._thread = thread
        self._worker = worker
        thread.start()

    def cancel_save(self) -> None:
        """Request cooperative cancellation of the active page edit save job."""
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
                strings.get("status_saving_pages", done=done, total=total)
            )
        else:
            self._progress_bar.setRange(0, 0)
            self._progress_status_label.setText(strings.get("status_preparing"))
        self._progress_status_label.setVisible(True)

    def _on_worker_finished(self, result: PageEditResult) -> None:
        self._last_result = result
        self._progress_status_label.setVisible(False)
        self._populate_result_panel(result)

    def _on_worker_cancelled(self) -> None:
        self._progress_status_label.setText(strings.get("status_cancelled"))
        self._progress_status_label.setVisible(True)

    def _on_worker_failed(self, exc: Exception) -> None:
        self._progress_status_label.setVisible(False)
        if isinstance(exc, PdfToolkitError):
            logger.warning("Page editing failed with expected error: %s", exc)
            self._drop_area.show_status(format_toolkit_error(exc), is_error=True)
        else:
            logger.exception("Page editing failed with unexpected error: %s", exc)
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
        count = self._page_grid.count()
        rows = self._selected_rows()
        sel_count = len(rows)

        self._drop_area.setEnabled(not running)
        self._page_grid.setEnabled(not running)
        self._rotate_left_button.setEnabled(not running and sel_count >= 1)
        self._rotate_right_button.setEnabled(not running and sel_count >= 1)
        self._move_earlier_button.setEnabled(not running and sel_count == 1 and rows[0] > 0)
        self._move_later_button.setEnabled(not running and sel_count == 1 and rows[0] < count - 1)
        self._delete_button.setEnabled(not running and 0 < sel_count < count)
        self._reset_button.setEnabled(not running and has_pdf and self.has_modifications())

        self._change_folder_button.setEnabled(not running and has_pdf)
        self._save_button.setEnabled(not running and has_pdf and count >= 1)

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

    def _populate_result_panel(self, result: PageEditResult) -> None:
        order_text = (
            strings.get("pages_order_changed")
            if result.reordered
            else strings.get("pages_order_original")
        )
        self._result_headline_label.setText(
            strings.get(
                "pages_result_summary",
                pages=result.output_pages,
                removed=result.removed_count,
                rotated=result.rotated_count,
                order=order_text,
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
        elif self._current_pdf is not None:
            folder = self._output_dir or self._current_pdf.path.parent
        else:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve())))

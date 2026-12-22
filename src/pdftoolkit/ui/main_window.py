"""Main application window hosting Compress, Merge, Split, and Pages tabs."""

from pathlib import Path

from PySide6.QtCore import QThread
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QGroupBox,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from pdftoolkit import strings
from pdftoolkit.core import CompressionPreset, CompressionResult, PdfInfo
from pdftoolkit.ui._shared import format_file_size
from pdftoolkit.ui.compress_tab import CompressTab
from pdftoolkit.ui.drop_area import DropArea
from pdftoolkit.ui.merge_tab import MergeTab
from pdftoolkit.ui.pages_tab import PagesTab
from pdftoolkit.ui.split_tab import SplitTab

__all__ = ["MainWindow", "format_file_size"]

# Colors come exclusively from palette(...) roles so light and dark themes render cleanly.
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
#compressQueueList, #mergeFileList, #pagesGrid {
    background-color: palette(base);
    color: palette(text);
    border: 1px solid palette(mid);
    border-radius: 6px;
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
#batchFilesText, #splitFilesText {
    background-color: palette(alternate-base);
    color: palette(window-text);
    border: 1px solid palette(mid);
    border-radius: 6px;
}
#errorDetailsText {
    background-color: palette(base);
    color: palette(window-text);
    border: 1px solid palette(mid);
    border-radius: 6px;
}
"""


class MainWindow(QMainWindow):
    """Top-level tabbed window hosting PDF compression, merging, splitting, and page editing."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(strings.get("app_title"))
        self.resize(720, 720)
        self.setStyleSheet(_WINDOW_STYLE_SHEET)

        self._close_after_stop: bool = False

        self._compress_tab = CompressTab(self)
        self._merge_tab = MergeTab(self)
        self._split_tab = SplitTab(self)
        self._pages_tab = PagesTab(self)

        self._compress_tab.running_changed.connect(self._on_tab_running_changed)
        self._merge_tab.running_changed.connect(self._on_tab_running_changed)
        self._split_tab.running_changed.connect(self._on_tab_running_changed)
        self._pages_tab.running_changed.connect(self._on_tab_running_changed)

        self._tab_widget = QTabWidget(self)
        self._tab_widget.addTab(self._compress_tab, strings.get("tab_compress"))
        self._tab_widget.addTab(self._merge_tab, strings.get("tab_merge"))
        self._tab_widget.addTab(self._split_tab, strings.get("tab_split"))
        self._tab_widget.addTab(self._pages_tab, strings.get("tab_pages"))

        container = QWidget(self)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.addWidget(self._tab_widget)
        self.setCentralWidget(container)

    # --- Tab accessors ----------------------------------------------------------

    @property
    def tab_widget(self) -> QTabWidget:
        """Primary ``QTabWidget`` containing the Compress and Merge tabs."""
        return self._tab_widget

    @property
    def compress_tab(self) -> CompressTab:
        """Single-PDF compression tab widget."""
        return self._compress_tab

    @property
    def merge_tab(self) -> MergeTab:
        """Multi-PDF merge tab widget."""
        return self._merge_tab

    @property
    def split_tab(self) -> SplitTab:
        """Single-PDF split tab widget."""
        return self._split_tab

    @property
    def pages_tab(self) -> PagesTab:
        """Interactive page preview, rotate, reorder, and delete tab widget."""
        return self._pages_tab

    def is_running(self) -> bool:
        """Return ``True`` while any tab is running a background write worker."""
        return (
            self._compress_tab.is_running()
            or self._merge_tab.is_running()
            or self._split_tab.is_running()
            or self._pages_tab.is_running()
        )

    def _on_tab_running_changed(self, _tab_running: bool) -> None:
        running = self.is_running()
        active_index = self._tab_widget.currentIndex()
        for idx in range(self._tab_widget.count()):
            self._tab_widget.setTabEnabled(idx, not running or idx == active_index)
        self._tab_widget.tabBar().setEnabled(not running)

        if not running and self._close_after_stop:
            self._close_after_stop = False
            self.close()

    # --- Compress-tab compatibility delegation ----------------------------------

    @property
    def drop_area(self) -> DropArea:
        """Compress tab drag-and-drop area widget."""
        return self._compress_tab.drop_area

    @property
    def current_pdf(self) -> PdfInfo | None:
        """Currently loaded PDF metadata on the Compress tab, or ``None``."""
        return self._compress_tab.current_pdf

    @property
    def compress_button(self) -> QPushButton:
        """Button that starts compression on the Compress tab."""
        return self._compress_tab.compress_button

    @property
    def cancel_button(self) -> QPushButton:
        """Button that cancels compression on the Compress tab."""
        return self._compress_tab.cancel_button

    @property
    def change_folder_button(self) -> QPushButton:
        """Button that selects a different output folder on the Compress tab."""
        return self._compress_tab.change_folder_button

    @property
    def show_in_folder_button(self) -> QPushButton:
        """Button that opens the output folder on the Compress tab."""
        return self._compress_tab.show_in_folder_button

    @property
    def progress_bar(self) -> QProgressBar:
        """Progress bar widget on the Compress tab."""
        return self._compress_tab.progress_bar

    @property
    def result_group(self) -> QGroupBox:
        """Group box displaying compression results on the Compress tab."""
        return self._compress_tab.result_group

    @property
    def warnings_label(self) -> QLabel:
        """Label displaying document integrity warnings on the Compress tab."""
        return self._compress_tab.warnings_label

    @property
    def error_group(self) -> QGroupBox:
        """Group box displaying copyable unexpected error details on the Compress tab."""
        return self._compress_tab.error_group

    @property
    def _preset_group(self) -> QGroupBox:
        return self._compress_tab._preset_group

    @property
    def _details_label(self) -> QLabel:
        return self._compress_tab._details_label

    @property
    def _error_details_text(self) -> QPlainTextEdit:
        return self._compress_tab._error_details_text

    @property
    def _thread(self) -> QThread | None:
        if self._pages_tab._thread is not None:
            return self._pages_tab._thread
        if self._split_tab._thread is not None:
            return self._split_tab._thread
        if self._merge_tab._thread is not None:
            return self._merge_tab._thread
        return self._compress_tab._thread

    def selected_preset(self) -> CompressionPreset:
        """Return the currently selected ``CompressionPreset`` on the Compress tab."""
        return self._compress_tab.selected_preset()

    def set_selected_preset(self, preset: CompressionPreset) -> None:
        """Select the radio button matching ``preset`` on the Compress tab."""
        self._compress_tab.set_selected_preset(preset)

    def desired_output_path(self) -> Path | None:
        """Return the desired output file path for the Compress tab, or ``None``."""
        return self._compress_tab.desired_output_path()

    def set_output_directory(self, folder: Path) -> None:
        """Set a custom output directory on the Compress tab."""
        self._compress_tab.set_output_directory(folder)

    def load_pdf(self, path: Path) -> None:
        """Load ``path`` into the Compress tab."""
        self._compress_tab.load_pdf(path)

    def start_compression(self) -> None:
        """Start compression on the Compress tab."""
        self._compress_tab.start_compression()

    def cancel_compression(self) -> None:
        """Cancel active compression on the Compress tab."""
        self._compress_tab.cancel_compression()

    def _on_worker_finished(self, result: CompressionResult) -> None:
        self._compress_tab._on_worker_finished(result)

    def _on_worker_failed(self, exc: Exception) -> None:
        self._compress_tab._on_worker_failed(exc)

    def _copy_error_details(self) -> None:
        self._compress_tab._copy_error_details()

    # --- Window close handling --------------------------------------------------

    def closeEvent(self, event: QCloseEvent) -> None:
        """Cancel any active thumbnail or write worker cooperatively before closing."""
        self._pages_tab.stop_thumbnail_worker()
        if self.is_running():
            self._close_after_stop = True
            if self._compress_tab.is_running():
                self._compress_tab.cancel_compression()
            if self._merge_tab.is_running():
                self._merge_tab.cancel_merge()
            if self._split_tab.is_running():
                self._split_tab.cancel_split()
            if self._pages_tab.is_running():
                self._pages_tab.cancel_save()
            event.ignore()
            return
        super().closeEvent(event)

"""Main application window with left navigation sidebar, stacked tools, and theme switcher."""

from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QSettings, QSignalBlocker, Qt, QThread
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pdftoolkit import strings
from pdftoolkit.core import (
    CompressionPreset,
    CompressionResult,
    EncryptedPdfError,
    PdfInfo,
    get_pdf_info,
)
from pdftoolkit.ui._shared import format_file_size
from pdftoolkit.ui.compress_tab import CompressTab
from pdftoolkit.ui.convert_tab import ConvertTab
from pdftoolkit.ui.drop_area import DropArea
from pdftoolkit.ui.merge_tab import MergeTab
from pdftoolkit.ui.pages_tab import PagesTab
from pdftoolkit.ui.security_tab import SecurityTab
from pdftoolkit.ui.split_tab import SplitTab
from pdftoolkit.ui.theme import (
    LanguageMode,
    ThemeMode,
    apply_language,
    apply_theme,
    load_language_mode,
    load_theme_mode,
    save_language_mode,
    save_theme_mode,
)
from pdftoolkit.ui.watermark_tab import WatermarkTab

__all__ = ["MainWindow", "format_file_size"]

_SIDEBAR_WIDTH = 165

# Colors come exclusively from palette(...) roles so light and dark themes render cleanly.
_WINDOW_STYLE_SHEET = """
#sidebar {
    background-color: palette(alternate-base);
    border-right: 1px solid palette(mid);
}
#sidebarNav {
    background-color: transparent;
    color: palette(window-text);
    border: none;
    outline: 0;
    font-weight: 600;
}
#sidebarNav::item {
    padding: 9px 12px;
    margin: 2px 0;
    border-radius: 6px;
}
#sidebarNav::item:hover:!selected {
    background-color: palette(button);
}
#sidebarNav::item:selected {
    background-color: palette(highlight);
    color: palette(highlighted-text);
}
#sidebarDivider {
    background-color: palette(mid);
    border: none;
    max-height: 1px;
}
#sidebarLanguageLabel, #sidebarThemeLabel {
    color: palette(window-text);
    font-weight: 600;
}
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
#compressQueueList, #mergeFileList, #convertImageList, #pagesGrid {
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
#batchFilesText, #splitFilesText, #convertFilesText, #metadataPreviewText {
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
    """Top-level window with left sidebar navigation, tool stack, and persistent theme selector."""

    def __init__(self, *, settings: QSettings | None = None) -> None:
        super().__init__()
        self._settings = settings
        self._close_after_stop: bool = False

        initial_language_mode = load_language_mode(self._settings)
        if self._settings is not None:
            apply_language(initial_language_mode)

        self.setWindowTitle(strings.get("app_title"))
        self.resize(880, 740)
        self.setStyleSheet(_WINDOW_STYLE_SHEET)

        self._compress_tab = CompressTab(self, settings=self._settings)
        self._merge_tab = MergeTab(self, settings=self._settings)
        self._split_tab = SplitTab(self, settings=self._settings)
        self._pages_tab = PagesTab(self, settings=self._settings)
        self._convert_tab = ConvertTab(self, settings=self._settings)
        self._security_tab = SecurityTab(self, settings=self._settings)
        self._watermark_tab = WatermarkTab(self, settings=self._settings)

        self._compress_tab.running_changed.connect(self._on_tab_running_changed)
        self._merge_tab.running_changed.connect(self._on_tab_running_changed)
        self._split_tab.running_changed.connect(self._on_tab_running_changed)
        self._pages_tab.running_changed.connect(self._on_tab_running_changed)
        self._convert_tab.running_changed.connect(self._on_tab_running_changed)
        self._security_tab.running_changed.connect(self._on_tab_running_changed)
        self._watermark_tab.running_changed.connect(self._on_tab_running_changed)

        # Right-hand tool stack
        self._content_stack = QStackedWidget(self)
        self._content_stack.addWidget(self._compress_tab)
        self._content_stack.addWidget(self._merge_tab)
        self._content_stack.addWidget(self._split_tab)
        self._content_stack.addWidget(self._pages_tab)
        self._content_stack.addWidget(self._convert_tab)
        self._content_stack.addWidget(self._security_tab)
        self._content_stack.addWidget(self._watermark_tab)

        # Left navigation sidebar
        self._sidebar = QFrame(self)
        self._sidebar.setObjectName("sidebar")
        self._sidebar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._sidebar.setFixedWidth(_SIDEBAR_WIDTH)

        sidebar_layout = QVBoxLayout(self._sidebar)
        sidebar_layout.setContentsMargins(10, 12, 10, 12)
        sidebar_layout.setSpacing(8)

        self._nav_list = QListWidget(self._sidebar)
        self._nav_list.setObjectName("sidebarNav")
        self._nav_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._nav_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._nav_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for idx, label_key in enumerate(
            (
                "tab_compress",
                "tab_merge",
                "tab_split",
                "tab_pages",
                "tab_convert",
                "tab_security",
                "tab_watermark",
            )
        ):
            item = QListWidgetItem(strings.get(label_key))
            item.setToolTip(f"{strings.get(label_key)} (Ctrl+{idx + 1})")
            self._nav_list.addItem(item)
        self._nav_list.setCurrentRow(0)
        self._nav_list.currentRowChanged.connect(self._on_nav_row_changed)
        self._nav_list.itemSelectionChanged.connect(self._ensure_nav_selection)
        sidebar_layout.addWidget(self._nav_list, 1)

        divider = QFrame(self._sidebar)
        divider.setObjectName("sidebarDivider")
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setFixedHeight(1)
        sidebar_layout.addWidget(divider)

        self._language_label = QLabel(strings.get("language_label"), self._sidebar)
        self._language_label.setObjectName("sidebarLanguageLabel")
        sidebar_layout.addWidget(self._language_label)

        self._language_combo = QComboBox(self._sidebar)
        self._language_combo.setObjectName("languageCombo")
        self._language_combo.addItem(strings.get("language_system"), LanguageMode.SYSTEM.value)
        self._language_combo.addItem(strings.get("language_en"), LanguageMode.EN.value)
        self._language_combo.addItem(strings.get("language_tr"), LanguageMode.TR.value)
        initial_lang_index = self._language_combo.findData(initial_language_mode.value)
        if initial_lang_index >= 0:
            self._language_combo.setCurrentIndex(initial_lang_index)
        self._language_combo.currentIndexChanged.connect(self._on_language_combo_changed)
        sidebar_layout.addWidget(self._language_combo)

        self._theme_label = QLabel(strings.get("theme_label"), self._sidebar)
        self._theme_label.setObjectName("sidebarThemeLabel")
        sidebar_layout.addWidget(self._theme_label)

        self._theme_combo = QComboBox(self._sidebar)
        self._theme_combo.setObjectName("themeCombo")
        self._theme_combo.addItem(strings.get("theme_system"), ThemeMode.SYSTEM.value)
        self._theme_combo.addItem(strings.get("theme_light"), ThemeMode.LIGHT.value)
        self._theme_combo.addItem(strings.get("theme_dark"), ThemeMode.DARK.value)

        initial_mode = load_theme_mode(self._settings)
        initial_index = self._theme_combo.findData(initial_mode.value)
        if initial_index >= 0:
            self._theme_combo.setCurrentIndex(initial_index)
        if self._settings is not None:
            app = QApplication.instance()
            if isinstance(app, QApplication):
                apply_theme(app, initial_mode)
        self._theme_combo.currentIndexChanged.connect(self._on_theme_combo_changed)
        sidebar_layout.addWidget(self._theme_combo)

        content_wrapper = QWidget(self)
        content_layout = QVBoxLayout(content_wrapper)
        content_layout.setContentsMargins(8, 8, 12, 8)
        content_layout.setSpacing(0)
        content_layout.addWidget(self._content_stack)

        container = QWidget(self)
        root_layout = QHBoxLayout(container)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        root_layout.addWidget(self._sidebar)
        root_layout.addWidget(content_wrapper, 1)
        self.setCentralWidget(container)
        self._register_shortcuts()

    # --- Sidebar, stack, and theme accessors ------------------------------------

    @property
    def sidebar(self) -> QFrame:
        """Left sidebar panel hosting tool navigation and theme selector."""
        return self._sidebar

    @property
    def nav_list(self) -> QListWidget:
        """Sidebar ``QListWidget`` containing the four tool navigation items."""
        return self._nav_list

    @property
    def content_stack(self) -> QStackedWidget:
        """Primary ``QStackedWidget`` hosting Compress, Merge, Split, and Pages panels."""
        return self._content_stack

    @property
    def theme_combo(self) -> QComboBox:
        """Sidebar ``QComboBox`` controlling System / Light / Dark theme mode."""
        return self._theme_combo

    @property
    def language_combo(self) -> QComboBox:
        """Sidebar ``QComboBox`` controlling System / English / Türkçe language mode."""
        return self._language_combo

    def current_tool_index(self) -> int:
        """Return the 0-based index of the currently active tool page."""
        return self._content_stack.currentIndex()

    def set_current_tool_index(self, index: int) -> None:
        """Switch to tool ``index`` unless navigation is locked by a running worker."""
        if self.is_running() and index != self._content_stack.currentIndex():
            return
        if 0 <= index < self._content_stack.count():
            self._nav_list.setCurrentRow(index)
            self._content_stack.setCurrentIndex(index)

    def tool_title(self, index: int) -> str:
        """Return the localized sidebar label for tool ``index``."""
        item = self._nav_list.item(index)
        return item.text() if item is not None else ""

    def is_tool_enabled(self, index: int) -> bool:
        """Return ``True`` when sidebar navigation allows selecting tool ``index``."""
        item = self._nav_list.item(index)
        if item is None or not self._nav_list.isEnabled():
            return False
        return bool(item.flags() & Qt.ItemFlag.ItemIsEnabled)

    def theme_mode(self) -> ThemeMode:
        """Return the currently selected ``ThemeMode``."""
        data = self._theme_combo.currentData()
        if isinstance(data, ThemeMode):
            return data
        if isinstance(data, str):
            try:
                return ThemeMode(data)
            except ValueError:
                return ThemeMode.SYSTEM
        return ThemeMode.SYSTEM

    def set_theme_mode(self, mode: ThemeMode) -> None:
        """Select ``mode`` in the sidebar theme combo box, applying and persisting it."""
        idx = self._theme_combo.findData(mode.value)
        if idx < 0:
            return
        if self._theme_combo.currentIndex() == idx:
            self._apply_and_persist_theme(mode)
        else:
            self._theme_combo.setCurrentIndex(idx)

    def language_mode(self) -> LanguageMode:
        """Return the currently selected ``LanguageMode``."""
        data = self._language_combo.currentData()
        if isinstance(data, LanguageMode):
            return data
        if isinstance(data, str):
            try:
                return LanguageMode(data)
            except ValueError:
                return LanguageMode.SYSTEM
        return LanguageMode.SYSTEM

    def set_language_mode(self, mode: LanguageMode) -> None:
        """Select ``mode`` in the sidebar language combo box, applying and persisting it."""
        idx = self._language_combo.findData(mode.value)
        if idx < 0:
            return
        if self._language_combo.currentIndex() == idx:
            self._apply_and_persist_language(mode)
        else:
            self._language_combo.setCurrentIndex(idx)

    def retranslate_ui(self) -> None:
        """Update all visible window, sidebar, and tool texts for the active language."""
        self.setWindowTitle(strings.get("app_title"))
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setApplicationName(strings.get("app_title"))

        for idx, key in enumerate(
            (
                "tab_compress",
                "tab_merge",
                "tab_split",
                "tab_pages",
                "tab_convert",
                "tab_security",
                "tab_watermark",
            )
        ):
            item = self._nav_list.item(idx)
            if item is not None:
                title = strings.get(key)
                item.setText(title)
                item.setToolTip(f"{title} (Ctrl+{idx + 1})")

        self._language_label.setText(strings.get("language_label"))
        with QSignalBlocker(self._language_combo):
            for idx, key in enumerate(("language_system", "language_en", "language_tr")):
                if idx < self._language_combo.count():
                    self._language_combo.setItemText(idx, strings.get(key))

        self._theme_label.setText(strings.get("theme_label"))
        with QSignalBlocker(self._theme_combo):
            for idx, key in enumerate(("theme_system", "theme_light", "theme_dark")):
                if idx < self._theme_combo.count():
                    self._theme_combo.setItemText(idx, strings.get(key))

        self._compress_tab.retranslate_ui()
        self._merge_tab.retranslate_ui()
        self._split_tab.retranslate_ui()
        self._pages_tab.retranslate_ui()
        self._convert_tab.retranslate_ui()
        self._security_tab.retranslate_ui()
        self._watermark_tab.retranslate_ui()

    @property
    def compress_tab(self) -> CompressTab:
        """Single-PDF, target-size, and batch compression tool widget."""
        return self._compress_tab

    @property
    def merge_tab(self) -> MergeTab:
        """Multi-PDF merge tool widget."""
        return self._merge_tab

    @property
    def split_tab(self) -> SplitTab:
        """Single-PDF split tool widget."""
        return self._split_tab

    @property
    def pages_tab(self) -> PagesTab:
        """Interactive page preview, rotate, reorder, and delete tool widget."""
        return self._pages_tab

    @property
    def convert_tab(self) -> ConvertTab:
        """Images <-> PDF conversion tool widget."""
        return self._convert_tab

    @property
    def security_tab(self) -> SecurityTab:
        """PDF encryption, unlocking, and metadata cleanup tool widget."""
        return self._security_tab

    @property
    def watermark_tab(self) -> WatermarkTab:
        """Text/image watermarking and page numbering tool widget."""
        return self._watermark_tab

    def is_running(self) -> bool:
        """Return ``True`` while any tool is running a background write worker."""
        return (
            self._compress_tab.is_running()
            or self._merge_tab.is_running()
            or self._split_tab.is_running()
            or self._pages_tab.is_running()
            or self._convert_tab.is_running()
            or self._security_tab.is_running()
            or self._watermark_tab.is_running()
        )

    def _on_nav_row_changed(self, row: int) -> None:
        if 0 <= row < self._content_stack.count():
            self._content_stack.setCurrentIndex(row)

    def _ensure_nav_selection(self) -> None:
        row = self._nav_list.currentRow()
        if not self._nav_list.selectedItems() and 0 <= row < self._nav_list.count():
            item = self._nav_list.item(row)
            if item is not None:
                item.setSelected(True)

    def _on_theme_combo_changed(self, _index: int) -> None:
        self._apply_and_persist_theme(self.theme_mode())

    def _apply_and_persist_theme(self, mode: ThemeMode) -> None:
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme(app, mode)
        save_theme_mode(mode, self._settings)

    def _on_language_combo_changed(self, _index: int) -> None:
        self._apply_and_persist_language(self.language_mode())

    def _apply_and_persist_language(self, mode: LanguageMode) -> None:
        apply_language(mode)
        save_language_mode(mode, self._settings)
        self.retranslate_ui()

    def _on_tab_running_changed(self, _tab_running: bool) -> None:
        running = self.is_running()
        active_index = self._content_stack.currentIndex()
        for idx in range(self._nav_list.count()):
            item = self._nav_list.item(idx)
            if item is None:
                continue
            flags = item.flags()
            if not running or idx == active_index:
                item.setFlags(flags | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            else:
                item.setFlags(flags & ~(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable))
        self._nav_list.setEnabled(not running)
        self._language_combo.setEnabled(not running)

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
        if self._watermark_tab._thread is not None:
            return self._watermark_tab._thread
        if self._security_tab._thread is not None:
            return self._security_tab._thread
        if self._convert_tab._thread is not None:
            return self._convert_tab._thread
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

    def open_startup_files(self, paths: Sequence[Path]) -> bool:
        """Route OS "Open With" / startup PDF paths to the appropriate tool panel.

        Ignores missing paths, directories, and non-PDF files. Returns ``False``
        without disrupting state if a worker is currently running or no valid PDF
        is provided.
        """
        if self.is_running():
            return False

        valid_pdfs: list[Path] = []
        for raw_path in paths:
            candidate = Path(raw_path)
            if candidate.is_file() and candidate.suffix.lower() == ".pdf":
                valid_pdfs.append(candidate)

        if not valid_pdfs:
            return False

        if len(valid_pdfs) == 1:
            target = valid_pdfs[0]
            try:
                get_pdf_info(target)
            except EncryptedPdfError:
                self.set_current_tool_index(5)
                self._security_tab.load_pdf(target)
                return True
            except Exception:
                pass
            self.set_current_tool_index(0)
            self._compress_tab.load_pdf(target)
            return True

        self.set_current_tool_index(0)
        self._compress_tab.add_pdfs(valid_pdfs)
        return True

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

    def _register_shortcuts(self) -> None:
        self._shortcuts: list[QShortcut] = []
        for idx in range(self._content_stack.count()):
            shortcut = QShortcut(QKeySequence(f"Ctrl+{idx + 1}"), self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(lambda i=idx: self.set_current_tool_index(i))
            self._shortcuts.append(shortcut)

        open_shortcut = QShortcut(QKeySequence("Ctrl+O"), self)
        open_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        open_shortcut.activated.connect(self.open_active_file_dialog)
        self._shortcuts.append(open_shortcut)

        cancel_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        cancel_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        cancel_shortcut.activated.connect(self.cancel_active_operation)
        self._shortcuts.append(cancel_shortcut)

    def open_active_file_dialog(self) -> None:
        """Open the file picker for the active tool unless a worker is running."""
        if self.is_running():
            return
        active = self._content_stack.currentWidget()
        if hasattr(active, "open_file_dialog"):
            active.open_file_dialog()

    def _cancel_running_tabs(self) -> None:
        if self._compress_tab.is_running():
            self._compress_tab.cancel_compression()
        if self._merge_tab.is_running():
            self._merge_tab.cancel_merge()
        if self._split_tab.is_running():
            self._split_tab.cancel_split()
        if self._pages_tab.is_running():
            self._pages_tab.cancel_save()
        if self._convert_tab.is_running():
            self._convert_tab.cancel_active_work()
        if self._security_tab.is_running():
            self._security_tab.cancel_active_work()
        if self._watermark_tab.is_running():
            self._watermark_tab.cancel_active_work()

    def cancel_active_operation(self) -> None:
        """Cooperatively cancel any running worker without closing the window."""
        if not self.is_running():
            return
        self._cancel_running_tabs()

    # --- Window close handling --------------------------------------------------

    def closeEvent(self, event: QCloseEvent) -> None:
        """Cancel any active thumbnail or write worker cooperatively before closing."""
        self._pages_tab.stop_thumbnail_worker()
        if self.is_running():
            self._close_after_stop = True
            self._cancel_running_tabs()
            event.ignore()
            return
        super().closeEvent(event)

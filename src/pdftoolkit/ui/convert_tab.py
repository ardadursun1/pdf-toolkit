"""Convert tab widget supporting Images -> PDF and PDF -> Images workflows."""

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
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pdftoolkit import strings
from pdftoolkit.core import (
    SUPPORTED_IMAGE_EXTENSIONS,
    ImageFormat,
    ImagesToPdfResult,
    InvalidImageError,
    InvalidPageRangeError,
    PageSizePreset,
    PdfInfo,
    PdfNotFoundError,
    PdfToImagesResult,
    PdfToolkitError,
    get_pdf_info,
    parse_page_ranges,
)
from pdftoolkit.core.convert import MAX_EXPORT_DPI, MIN_EXPORT_DPI
from pdftoolkit.core.paths import (
    default_images_pdf_output_path,
    default_pdf_image_output_path,
)
from pdftoolkit.ui._shared import format_file_size, format_toolkit_error
from pdftoolkit.ui.drop_area import DropArea
from pdftoolkit.ui.theme import load_last_output_dir, save_last_output_dir
from pdftoolkit.ui.worker import ImagesToPdfWorker, PdfToImagesWorker

logger = logging.getLogger(__name__)

_ActiveConvertWorker = ImagesToPdfWorker | PdfToImagesWorker


@dataclass(frozen=True, slots=True)
class _QueuedImage:
    path: Path
    file_size: int


class ConvertTab(QWidget):
    """Tool panel converting between raster images and PDF documents."""

    running_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None, *, settings: QSettings | None = None) -> None:
        super().__init__(parent)

        self._settings = settings
        # Images -> PDF state
        self._images: list[_QueuedImage] = []
        self._pdf_output_dir: Path | None = None
        self._last_images_result: ImagesToPdfResult | None = None

        # PDF -> Images state
        self._current_pdf: PdfInfo | None = None
        self._images_output_dir: Path | None = None
        self._last_pdf_result: PdfToImagesResult | None = None

        # Shared worker lifecycle
        self._thread: QThread | None = None
        self._worker: _ActiveConvertWorker | None = None
        self._running: bool = False

        # Mode selector
        self._mode_group = QGroupBox(strings.get("convert_mode_group_title"))
        mode_row = QHBoxLayout(self._mode_group)
        mode_row.setContentsMargins(10, 6, 10, 6)
        mode_row.setSpacing(18)
        self._radio_images_to_pdf = QRadioButton(strings.get("convert_mode_images_to_pdf"))
        self._radio_pdf_to_images = QRadioButton(strings.get("convert_mode_pdf_to_images"))
        self._radio_images_to_pdf.setChecked(True)
        self._mode_buttons = QButtonGroup(self)
        self._mode_buttons.addButton(self._radio_images_to_pdf, 0)
        self._mode_buttons.addButton(self._radio_pdf_to_images, 1)
        self._mode_buttons.idToggled.connect(self._on_mode_toggled)
        mode_row.addWidget(self._radio_images_to_pdf)
        mode_row.addWidget(self._radio_pdf_to_images)
        mode_row.addStretch()

        # Inner mode stack
        self._mode_stack = QStackedWidget(self)
        self._mode_stack.addWidget(self._build_images_to_pdf_page())
        self._mode_stack.addWidget(self._build_pdf_to_images_page())

        # Shared unexpected error details panel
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
        layout.setSpacing(8)
        layout.addWidget(self._mode_group)
        layout.addWidget(self._mode_stack)
        layout.addWidget(self._error_group)
        layout.addStretch()

        self._update_controls_state()

    def _build_images_to_pdf_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self._image_drop_area = DropArea(
            multiple=True,
            min_height=92,
            compact=True,
            allowed_extensions=SUPPORTED_IMAGE_EXTENSIONS,
            file_filter_key="convert_images_dialog_filter",
            dialog_title_key="convert_images_dialog_title",
            hint_key="convert_images_drop_hint",
            button_key="convert_images_add_button",
            settings=self._settings,
        )
        self._image_drop_area.files_selected.connect(self.add_images)
        self._image_drop_area.invalid_file.connect(self._on_invalid_image_drop)

        self._images_group = QGroupBox(strings.get("convert_images_group_title"))
        images_layout = QVBoxLayout(self._images_group)
        images_layout.setContentsMargins(10, 6, 10, 8)
        images_layout.setSpacing(6)

        self._images_summary_label = QLabel(strings.get("convert_images_list_empty"))
        self._images_summary_label.setWordWrap(True)

        list_row = QHBoxLayout()
        self._image_list = QListWidget()
        self._image_list.setObjectName("convertImageList")
        self._image_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._image_list.setMinimumHeight(115)
        self._image_list.setMaximumHeight(175)
        self._image_list.currentRowChanged.connect(self._on_image_selection_changed)

        btns_col = QVBoxLayout()
        btns_col.setSpacing(5)
        self._move_up_button = QPushButton(strings.get("move_up_button"))
        self._move_up_button.clicked.connect(self.move_selected_image_up)
        self._move_down_button = QPushButton(strings.get("move_down_button"))
        self._move_down_button.clicked.connect(self.move_selected_image_down)
        self._remove_selected_button = QPushButton(strings.get("remove_selected_button"))
        self._remove_selected_button.clicked.connect(self.remove_selected_image)
        self._clear_images_button = QPushButton(strings.get("clear_list_button"))
        self._clear_images_button.clicked.connect(self.clear_images)
        btns_col.addWidget(self._move_up_button)
        btns_col.addWidget(self._move_down_button)
        btns_col.addWidget(self._remove_selected_button)
        btns_col.addWidget(self._clear_images_button)
        btns_col.addStretch()

        list_row.addWidget(self._image_list, stretch=1)
        list_row.addLayout(btns_col)

        page_size_row = QHBoxLayout()
        self._page_size_label = QLabel(strings.get("convert_page_size_label"))
        self._page_size_combo = QComboBox()
        self._page_size_combo.addItem(
            strings.get("convert_page_size_fit"), PageSizePreset.FIT_IMAGE.value
        )
        self._page_size_combo.addItem(strings.get("convert_page_size_a4"), PageSizePreset.A4.value)
        self._page_size_combo.addItem(
            strings.get("convert_page_size_letter"), PageSizePreset.LETTER.value
        )
        page_size_row.addWidget(self._page_size_label)
        page_size_row.addWidget(self._page_size_combo)
        page_size_row.addStretch()

        images_layout.addWidget(self._images_summary_label)
        images_layout.addLayout(list_row)
        images_layout.addLayout(page_size_row)

        self._pdf_output_group = QGroupBox(strings.get("output_group_title"))
        pdf_out_layout = QHBoxLayout(self._pdf_output_group)
        pdf_out_layout.setContentsMargins(10, 5, 10, 6)
        self._pdf_output_path_label = QLabel(strings.get("convert_images_output_placeholder"))
        self._pdf_output_path_label.setWordWrap(True)
        self._pdf_output_path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._change_pdf_folder_button = QPushButton(strings.get("change_folder_button"))
        self._change_pdf_folder_button.setEnabled(False)
        self._change_pdf_folder_button.clicked.connect(self._choose_pdf_output_folder)
        pdf_out_layout.addWidget(self._pdf_output_path_label, stretch=1)
        pdf_out_layout.addWidget(self._change_pdf_folder_button)

        action_row = QHBoxLayout()
        self._create_pdf_button = QPushButton(strings.get("convert_create_pdf_button"))
        self._create_pdf_button.setEnabled(False)
        self._create_pdf_button.setMinimumHeight(32)
        self._create_pdf_button.clicked.connect(self.start_images_to_pdf)
        self._images_progress_bar = QProgressBar()
        self._images_progress_bar.setVisible(False)
        self._images_progress_bar.setTextVisible(True)
        self._images_cancel_button = QPushButton(strings.get("cancel_button"))
        self._images_cancel_button.setVisible(False)
        self._images_cancel_button.setMinimumHeight(32)
        self._images_cancel_button.clicked.connect(self.cancel_active_work)
        action_row.addWidget(self._create_pdf_button)
        action_row.addWidget(self._images_progress_bar, stretch=1)
        action_row.addWidget(self._images_cancel_button)

        self._images_status_label = QLabel()
        self._images_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._images_status_label.setVisible(False)

        self._images_result_group = QGroupBox(strings.get("result_group_title"))
        self._images_result_group.setVisible(False)
        res_layout = QVBoxLayout(self._images_result_group)
        res_layout.setContentsMargins(10, 5, 10, 6)
        res_layout.setSpacing(4)
        self._images_result_headline = QLabel()
        self._images_result_headline.setObjectName("resultHeadlineLabel")
        self._images_result_headline.setWordWrap(True)
        self._images_result_headline.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._images_result_file_label = QLabel()
        self._images_result_file_label.setWordWrap(True)
        self._images_result_file_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        res_btn_row = QHBoxLayout()
        res_btn_row.addStretch()
        self._show_pdf_in_folder_button = QPushButton(strings.get("show_in_folder_button"))
        self._show_pdf_in_folder_button.clicked.connect(self._open_pdf_output_folder)
        res_btn_row.addWidget(self._show_pdf_in_folder_button)
        res_layout.addWidget(self._images_result_headline)
        res_layout.addWidget(self._images_result_file_label)
        res_layout.addLayout(res_btn_row)

        layout.addWidget(self._image_drop_area)
        layout.addWidget(self._images_group)
        layout.addWidget(self._pdf_output_group)
        layout.addLayout(action_row)
        layout.addWidget(self._images_status_label)
        layout.addWidget(self._images_result_group)
        layout.addStretch()
        return page

    def _build_pdf_to_images_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self._pdf_drop_area = DropArea(
            multiple=False, min_height=92, compact=True, settings=self._settings
        )
        self._pdf_drop_area.file_selected.connect(self.load_pdf)
        self._pdf_drop_area.invalid_file.connect(self._on_invalid_pdf_drop)
        self._pdf_drop_area.multiple_files_dropped.connect(self._on_multiple_pdfs_dropped)

        self._pdf_options_group = QGroupBox(strings.get("convert_pdf_options_group_title"))
        opts_layout = QVBoxLayout(self._pdf_options_group)
        opts_layout.setContentsMargins(10, 6, 10, 8)
        opts_layout.setSpacing(6)

        fmt_dpi_row = QHBoxLayout()
        fmt_dpi_row.setSpacing(10)
        self._format_label = QLabel(strings.get("convert_format_label"))
        self._format_combo = QComboBox()
        self._format_combo.addItem(strings.get("convert_format_png"), ImageFormat.PNG.value)
        self._format_combo.addItem(strings.get("convert_format_jpeg"), ImageFormat.JPEG.value)
        self._format_combo.currentIndexChanged.connect(self._on_export_params_changed)

        self._dpi_label = QLabel(strings.get("convert_dpi_label"))
        self._dpi_spinbox = QSpinBox()
        self._dpi_spinbox.setRange(MIN_EXPORT_DPI, MAX_EXPORT_DPI)
        self._dpi_spinbox.setValue(150)
        self._dpi_spinbox.valueChanged.connect(self._on_export_params_changed)

        fmt_dpi_row.addWidget(self._format_label)
        fmt_dpi_row.addWidget(self._format_combo)
        fmt_dpi_row.addSpacing(12)
        fmt_dpi_row.addWidget(self._dpi_label)
        fmt_dpi_row.addWidget(self._dpi_spinbox)
        fmt_dpi_row.addStretch()

        ranges_row = QHBoxLayout()
        self._ranges_label = QLabel(strings.get("convert_ranges_label"))
        self._ranges_input = QLineEdit()
        self._ranges_input.setPlaceholderText(strings.get("convert_ranges_placeholder"))
        self._ranges_input.textChanged.connect(self._on_export_params_changed)
        ranges_row.addWidget(self._ranges_label)
        ranges_row.addWidget(self._ranges_input, stretch=1)

        opts_layout.addLayout(fmt_dpi_row)
        opts_layout.addLayout(ranges_row)

        self._images_output_group = QGroupBox(strings.get("output_group_title"))
        img_out_layout = QHBoxLayout(self._images_output_group)
        img_out_layout.setContentsMargins(10, 5, 10, 6)
        self._images_output_path_label = QLabel(strings.get("split_output_placeholder"))
        self._images_output_path_label.setWordWrap(True)
        self._images_output_path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._change_images_folder_button = QPushButton(strings.get("change_folder_button"))
        self._change_images_folder_button.setEnabled(False)
        self._change_images_folder_button.clicked.connect(self._choose_images_output_folder)
        img_out_layout.addWidget(self._images_output_path_label, stretch=1)
        img_out_layout.addWidget(self._change_images_folder_button)

        action_row = QHBoxLayout()
        self._export_images_button = QPushButton(strings.get("convert_export_images_button"))
        self._export_images_button.setEnabled(False)
        self._export_images_button.setMinimumHeight(32)
        self._export_images_button.clicked.connect(self.start_pdf_to_images)
        self._pdf_progress_bar = QProgressBar()
        self._pdf_progress_bar.setVisible(False)
        self._pdf_progress_bar.setTextVisible(True)
        self._pdf_cancel_button = QPushButton(strings.get("cancel_button"))
        self._pdf_cancel_button.setVisible(False)
        self._pdf_cancel_button.setMinimumHeight(32)
        self._pdf_cancel_button.clicked.connect(self.cancel_active_work)
        action_row.addWidget(self._export_images_button)
        action_row.addWidget(self._pdf_progress_bar, stretch=1)
        action_row.addWidget(self._pdf_cancel_button)

        self._pdf_status_label = QLabel()
        self._pdf_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._pdf_status_label.setVisible(False)

        self._pdf_result_group = QGroupBox(strings.get("result_group_title"))
        self._pdf_result_group.setVisible(False)
        pdf_res_layout = QVBoxLayout(self._pdf_result_group)
        pdf_res_layout.setContentsMargins(10, 5, 10, 6)
        pdf_res_layout.setSpacing(4)
        self._pdf_result_headline = QLabel()
        self._pdf_result_headline.setObjectName("resultHeadlineLabel")
        self._pdf_result_headline.setWordWrap(True)
        self._pdf_result_headline.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._pdf_result_folder_label = QLabel()
        self._pdf_result_folder_label.setWordWrap(True)
        self._pdf_result_folder_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._exported_files_title_label = QLabel(strings.get("convert_exported_files_title"))
        files_font = self._exported_files_title_label.font()
        files_font.setBold(True)
        self._exported_files_title_label.setFont(files_font)

        self._exported_files_text = QPlainTextEdit()
        self._exported_files_text.setObjectName("convertFilesText")
        self._exported_files_text.setReadOnly(True)
        self._exported_files_text.setMaximumHeight(78)

        res_btn_row = QHBoxLayout()
        res_btn_row.addStretch()
        self._show_images_in_folder_button = QPushButton(strings.get("show_in_folder_button"))
        self._show_images_in_folder_button.clicked.connect(self._open_images_output_folder)
        res_btn_row.addWidget(self._show_images_in_folder_button)

        pdf_res_layout.addWidget(self._pdf_result_headline)
        pdf_res_layout.addWidget(self._pdf_result_folder_label)
        pdf_res_layout.addWidget(self._exported_files_title_label)
        pdf_res_layout.addWidget(self._exported_files_text)
        pdf_res_layout.addLayout(res_btn_row)

        layout.addWidget(self._pdf_drop_area)
        layout.addWidget(self._pdf_options_group)
        layout.addWidget(self._images_output_group)
        layout.addLayout(action_row)
        layout.addWidget(self._pdf_status_label)
        layout.addWidget(self._pdf_result_group)
        layout.addStretch()
        return page

    # --- Public properties & helpers --------------------------------------------

    @property
    def radio_images_to_pdf(self) -> QRadioButton:
        """Radio button selecting Images -> PDF mode."""
        return self._radio_images_to_pdf

    @property
    def radio_pdf_to_images(self) -> QRadioButton:
        """Radio button selecting PDF -> Images mode."""
        return self._radio_pdf_to_images

    @property
    def mode_stack(self) -> QStackedWidget:
        """Inner ``QStackedWidget`` hosting the two conversion mode pages."""
        return self._mode_stack

    @property
    def image_drop_area(self) -> DropArea:
        """Multi-image drag-and-drop area widget."""
        return self._image_drop_area

    @property
    def image_list(self) -> QListWidget:
        """Ordered ``QListWidget`` of queued image files."""
        return self._image_list

    @property
    def image_paths(self) -> tuple[Path, ...]:
        """Ordered tuple of queued image paths."""
        return tuple(item.path for item in self._images)

    @property
    def move_up_button(self) -> QPushButton:
        """Button moving the selected image one row up."""
        return self._move_up_button

    @property
    def move_down_button(self) -> QPushButton:
        """Button moving the selected image one row down."""
        return self._move_down_button

    @property
    def remove_selected_button(self) -> QPushButton:
        """Button removing the selected image from the queue."""
        return self._remove_selected_button

    @property
    def clear_images_button(self) -> QPushButton:
        """Button clearing all queued images."""
        return self._clear_images_button

    @property
    def page_size_combo(self) -> QComboBox:
        """Combo box selecting output PDF page sizing preset."""
        return self._page_size_combo

    @property
    def create_pdf_button(self) -> QPushButton:
        """Button starting ``ImagesToPdfWorker``."""
        return self._create_pdf_button

    @property
    def images_result_group(self) -> QGroupBox:
        """Result group box for Images -> PDF."""
        return self._images_result_group

    @property
    def pdf_drop_area(self) -> DropArea:
        """Single-PDF drag-and-drop area widget."""
        return self._pdf_drop_area

    @property
    def current_pdf(self) -> PdfInfo | None:
        """Currently loaded PDF metadata for PDF -> Images mode."""
        return self._current_pdf

    @property
    def format_combo(self) -> QComboBox:
        """Combo box selecting PNG or JPEG export format."""
        return self._format_combo

    @property
    def dpi_spinbox(self) -> QSpinBox:
        """Spin box selecting export DPI (72..300)."""
        return self._dpi_spinbox

    @property
    def ranges_input(self) -> QLineEdit:
        """Optional page range text field for PDF -> Images export."""
        return self._ranges_input

    @property
    def export_images_button(self) -> QPushButton:
        """Button starting ``PdfToImagesWorker``."""
        return self._export_images_button

    @property
    def exported_files_text(self) -> QPlainTextEdit:
        """Scrollable read-only box listing exported image filenames."""
        return self._exported_files_text

    @property
    def pdf_result_group(self) -> QGroupBox:
        """Result group box for PDF -> Images."""
        return self._pdf_result_group

    @property
    def error_group(self) -> QGroupBox:
        """Group box displaying copyable unexpected error details."""
        return self._error_group

    def is_running(self) -> bool:
        """Return ``True`` while either conversion worker is active."""
        return self._running or (self._thread is not None and self._thread.isRunning())

    def selected_page_size(self) -> PageSizePreset:
        """Return the currently selected ``PageSizePreset``."""
        data = self._page_size_combo.currentData()
        if isinstance(data, PageSizePreset):
            return data
        if isinstance(data, str):
            try:
                return PageSizePreset(data)
            except ValueError:
                return PageSizePreset.FIT_IMAGE
        return PageSizePreset.FIT_IMAGE

    def set_page_size(self, preset: PageSizePreset) -> None:
        """Select ``preset`` in the page-size combo box."""
        idx = self._page_size_combo.findData(preset.value)
        if idx >= 0:
            self._page_size_combo.setCurrentIndex(idx)

    def selected_image_format(self) -> ImageFormat:
        """Return the currently selected ``ImageFormat``."""
        data = self._format_combo.currentData()
        if isinstance(data, ImageFormat):
            return data
        if isinstance(data, str):
            try:
                return ImageFormat(data)
            except ValueError:
                return ImageFormat.PNG
        return ImageFormat.PNG

    def set_image_format(self, fmt: ImageFormat) -> None:
        """Select ``fmt`` in the export format combo box."""
        idx = self._format_combo.findData(fmt.value)
        if idx >= 0:
            self._format_combo.setCurrentIndex(idx)

    def desired_pdf_output_path(self) -> Path | None:
        """Return the previewed PDF path for Images -> PDF, or ``None``."""
        if not self._images:
            return None
        return default_images_pdf_output_path(self._images[0].path, self._pdf_output_dir)

    def set_pdf_output_directory(self, folder: Path) -> None:
        """Set a custom output directory for Images -> PDF."""
        self._pdf_output_dir = Path(folder)
        self._update_pdf_output_label()

    def desired_images_output_dir(self) -> Path | None:
        """Return the target directory for PDF -> Images, or ``None``."""
        if self._current_pdf is None:
            return None
        return self._images_output_dir or self._current_pdf.path.parent

    def set_images_output_directory(self, folder: Path) -> None:
        """Set a custom output directory for PDF -> Images."""
        self._images_output_dir = Path(folder)
        self._update_images_output_label()

    # --- Retranslation (state-preserving) ---------------------------------------

    def retranslate_ui(self) -> None:
        """Update all visible texts without clearing queued images, PDF, or settings."""
        self._mode_group.setTitle(strings.get("convert_mode_group_title"))
        self._radio_images_to_pdf.setText(strings.get("convert_mode_images_to_pdf"))
        self._radio_pdf_to_images.setText(strings.get("convert_mode_pdf_to_images"))

        # Images -> PDF
        self._image_drop_area.retranslate_ui()
        self._images_group.setTitle(strings.get("convert_images_group_title"))
        self._move_up_button.setText(strings.get("move_up_button"))
        self._move_down_button.setText(strings.get("move_down_button"))
        self._remove_selected_button.setText(strings.get("remove_selected_button"))
        self._clear_images_button.setText(strings.get("clear_list_button"))
        self._page_size_label.setText(strings.get("convert_page_size_label"))
        with QSignalBlocker(self._page_size_combo):
            for idx, key in enumerate(
                ("convert_page_size_fit", "convert_page_size_a4", "convert_page_size_letter")
            ):
                if idx < self._page_size_combo.count():
                    self._page_size_combo.setItemText(idx, strings.get(key))
        self._pdf_output_group.setTitle(strings.get("output_group_title"))
        self._change_pdf_folder_button.setText(strings.get("change_folder_button"))
        self._create_pdf_button.setText(strings.get("convert_create_pdf_button"))
        self._images_cancel_button.setText(strings.get("cancel_button"))
        self._images_result_group.setTitle(strings.get("result_group_title"))
        self._show_pdf_in_folder_button.setText(strings.get("show_in_folder_button"))
        self._refresh_image_list(select_row=self._image_list.currentRow())
        self._update_pdf_output_label()
        if self._last_images_result is not None and self._images_result_group.isVisible():
            self._populate_images_result_panel(self._last_images_result)

        # PDF -> Images
        self._pdf_drop_area.retranslate_ui()
        self._pdf_options_group.setTitle(strings.get("convert_pdf_options_group_title"))
        self._format_label.setText(strings.get("convert_format_label"))
        with QSignalBlocker(self._format_combo):
            for idx, key in enumerate(("convert_format_png", "convert_format_jpeg")):
                if idx < self._format_combo.count():
                    self._format_combo.setItemText(idx, strings.get(key))
        self._dpi_label.setText(strings.get("convert_dpi_label"))
        self._ranges_label.setText(strings.get("convert_ranges_label"))
        self._ranges_input.setPlaceholderText(strings.get("convert_ranges_placeholder"))
        self._images_output_group.setTitle(strings.get("output_group_title"))
        self._change_images_folder_button.setText(strings.get("change_folder_button"))
        self._export_images_button.setText(strings.get("convert_export_images_button"))
        self._pdf_cancel_button.setText(strings.get("cancel_button"))
        self._pdf_result_group.setTitle(strings.get("result_group_title"))
        self._exported_files_title_label.setText(strings.get("convert_exported_files_title"))
        self._show_images_in_folder_button.setText(strings.get("show_in_folder_button"))
        if self._current_pdf is not None and not self._pdf_drop_area.is_error_status():
            self._show_loaded_pdf_summary()
        self._update_images_output_label()
        if self._last_pdf_result is not None and self._pdf_result_group.isVisible():
            self._populate_pdf_result_panel(self._last_pdf_result)

        # Shared error panel
        self._error_group.setTitle(strings.get("error_details_title"))
        self._copy_error_button.setText(strings.get("copy_error_button"))

    # --- Images -> PDF queue actions --------------------------------------------

    def add_images(self, paths: Sequence[Path]) -> int:
        """Validate and append supported image paths; return count added."""
        if self.is_running():
            return 0

        self._clear_error_panel()
        self._images_result_group.setVisible(False)
        self._last_images_result = None

        first_new = len(self._images)
        added = 0
        rejected = 0
        last_error = ""

        for raw in paths:
            img_path = Path(raw)
            if img_path.is_dir():
                rejected += 1
                last_error = strings.get("error_invalid_image", name=img_path.name)
                continue
            if not img_path.exists() or not img_path.is_file():
                rejected += 1
                last_error = format_toolkit_error(PdfNotFoundError(img_path))
                continue
            if img_path.suffix.lower() not in SUPPORTED_IMAGE_EXTENSIONS:
                rejected += 1
                last_error = format_toolkit_error(InvalidImageError(img_path))
                continue
            try:
                size = img_path.stat().st_size
            except OSError:
                rejected += 1
                last_error = format_toolkit_error(InvalidImageError(img_path))
                continue
            self._images.append(_QueuedImage(path=img_path, file_size=size))
            added += 1

        if added > 0:
            row = self._image_list.currentRow()
            self._refresh_image_list(select_row=row if row >= 0 else first_new)

        if added > 0 and rejected == 0:
            self._image_drop_area.show_status(
                strings.get("convert_images_added_status", count=added),
                is_error=False,
            )
        elif added == 0 and rejected > 0:
            self._image_drop_area.show_status(last_error, is_error=True)
        elif added > 0 and rejected > 0:
            self._image_drop_area.show_status(
                strings.get(
                    "convert_images_partial_rejected",
                    added=added,
                    rejected=rejected,
                    last_error=last_error,
                ),
                is_error=True,
            )

        self._update_pdf_output_label()
        self._update_controls_state()
        return added

    def move_selected_image_up(self) -> None:
        """Move selected image one position earlier."""
        if self.is_running():
            return
        row = self._image_list.currentRow()
        if row <= 0 or row >= len(self._images):
            return
        self._images[row - 1], self._images[row] = self._images[row], self._images[row - 1]
        self._refresh_image_list(select_row=row - 1)
        self._update_pdf_output_label()
        self._update_controls_state()

    def move_selected_image_down(self) -> None:
        """Move selected image one position later."""
        if self.is_running():
            return
        row = self._image_list.currentRow()
        if row < 0 or row >= len(self._images) - 1:
            return
        self._images[row + 1], self._images[row] = self._images[row], self._images[row + 1]
        self._refresh_image_list(select_row=row + 1)
        self._update_pdf_output_label()
        self._update_controls_state()

    def remove_selected_image(self) -> None:
        """Remove selected image from the queue."""
        if self.is_running():
            return
        row = self._image_list.currentRow()
        if row < 0 or row >= len(self._images):
            return
        self._images.pop(row)
        if not self._images:
            self._pdf_output_dir = None
            self._image_drop_area.show_status("", is_error=False)
        self._refresh_image_list(select_row=min(row, len(self._images) - 1))
        self._update_pdf_output_label()
        self._update_controls_state()

    def clear_images(self) -> None:
        """Clear all queued images."""
        if self.is_running():
            return
        self._images.clear()
        self._pdf_output_dir = None
        self._last_images_result = None
        self._images_result_group.setVisible(False)
        self._image_drop_area.show_status("", is_error=False)
        self._refresh_image_list(select_row=-1)
        self._update_pdf_output_label()
        self._update_controls_state()

    def _on_invalid_image_drop(self) -> None:
        if self.is_running():
            return
        self._image_drop_area.show_status(
            strings.get("error_invalid_image", name=""), is_error=True
        )

    def _on_image_selection_changed(self, _row: int) -> None:
        self._update_controls_state()

    def _refresh_image_list(self, *, select_row: int) -> None:
        self._image_list.blockSignals(True)
        try:
            self._image_list.clear()
            for idx, item in enumerate(self._images, start=1):
                self._image_list.addItem(
                    strings.get(
                        "convert_image_item_label",
                        index=idx,
                        name=item.path.name,
                        size=format_file_size(item.file_size),
                    )
                )
            if 0 <= select_row < len(self._images):
                self._image_list.setCurrentRow(select_row)
        finally:
            self._image_list.blockSignals(False)

        if self._images:
            total_size = sum(item.file_size for item in self._images)
            self._images_summary_label.setText(
                strings.get(
                    "convert_images_list_summary",
                    count=len(self._images),
                    size=format_file_size(total_size),
                )
            )
        else:
            self._images_summary_label.setText(strings.get("convert_images_list_empty"))

    def _update_pdf_output_label(self) -> None:
        desired = self.desired_pdf_output_path()
        if desired is None:
            self._pdf_output_path_label.setText(strings.get("convert_images_output_placeholder"))
        else:
            self._pdf_output_path_label.setText(strings.get("output_path_label", path=str(desired)))

    def open_file_dialog(self) -> None:
        """Open the active mode's chooser dialog unless a worker is running."""
        if self.is_running():
            return
        if self._mode_stack.currentIndex() == 0:
            self._image_drop_area.open_file_dialog()
        else:
            self._pdf_drop_area.open_file_dialog()

    def _choose_pdf_output_folder(self) -> None:
        if not self._images or self.is_running():
            return
        start_dir = (
            str(self._pdf_output_dir)
            if self._pdf_output_dir is not None
            else (load_last_output_dir(self._settings) or str(self._images[0].path.parent))
        )
        chosen = QFileDialog.getExistingDirectory(
            self,
            strings.get("output_folder_dialog_title"),
            start_dir,
        )
        if chosen:
            save_last_output_dir(Path(chosen), self._settings)
            self.set_pdf_output_directory(Path(chosen))

    # --- PDF -> Images loading actions ------------------------------------------

    def load_pdf(self, path: Path) -> None:
        """Validate ``path`` via ``get_pdf_info`` for PDF -> Images export."""
        if self.is_running():
            return

        pdf_path = Path(path)
        self._clear_error_panel()
        self._pdf_result_group.setVisible(False)
        self._last_pdf_result = None

        if pdf_path.is_dir() or pdf_path.suffix.lower() != ".pdf":
            self._reset_loaded_pdf()
            self._pdf_drop_area.show_status(strings.get("error_not_pdf"), is_error=True)
            return

        try:
            info = get_pdf_info(pdf_path)
        except PdfToolkitError as exc:
            logger.warning("Could not read PDF for export: %s", exc)
            self._reset_loaded_pdf()
            self._pdf_drop_area.show_status(
                format_toolkit_error(exc, fallback_name=pdf_path.name),
                is_error=True,
            )
            return
        except Exception as exc:
            logger.exception("Unexpected error reading PDF %s", pdf_path)
            self._reset_loaded_pdf()
            self._show_unexpected_error(exc, target_drop=self._pdf_drop_area)
            return

        self._current_pdf = info
        self._images_output_dir = info.path.parent
        self._show_loaded_pdf_summary()
        self._update_images_output_label()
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
        self._pdf_drop_area.show_status(summary, is_error=False)

    def _on_invalid_pdf_drop(self) -> None:
        if self.is_running():
            return
        self._reset_loaded_pdf()
        self._pdf_drop_area.show_status(strings.get("error_not_pdf"), is_error=True)

    def _on_multiple_pdfs_dropped(self) -> None:
        current = self._pdf_drop_area.status_text()
        notice = strings.get("single_file_notice")
        if current:
            self._pdf_drop_area.show_status(
                f"{current}\n{notice}",
                is_error=self._pdf_drop_area.is_error_status(),
            )
        else:
            self._pdf_drop_area.show_status(notice, is_error=False)

    def _reset_loaded_pdf(self) -> None:
        self._current_pdf = None
        self._images_output_dir = None
        self._update_images_output_label()
        self._update_controls_state()

    def _on_export_params_changed(self) -> None:
        self._update_images_output_label()

    def _compute_export_preview(self) -> tuple[int, str, str] | None:
        if self._current_pdf is None:
            return None
        total = self._current_pdf.page_count
        raw_ranges = self._ranges_input.text().strip()
        if raw_ranges:
            try:
                parsed = parse_page_ranges(raw_ranges, total)
            except InvalidPageRangeError:
                return None
            count = sum(end - start + 1 for start, end in parsed)
            first_page = parsed[0][0]
        else:
            count = total
            first_page = 1

        fmt = self.selected_image_format()
        ext = "png" if fmt is ImageFormat.PNG else "jpg"
        fmt_label = "PNG" if fmt is ImageFormat.PNG else "JPEG"
        example = default_pdf_image_output_path(
            self._current_pdf.path, first_page, total, ext, self.desired_images_output_dir()
        ).name
        return count, fmt_label, example

    def _update_images_output_label(self) -> None:
        folder = self.desired_images_output_dir()
        if folder is None:
            self._images_output_path_label.setText(strings.get("split_output_placeholder"))
            return
        folder_line = strings.get("split_output_folder_label", path=str(folder))
        preview = self._compute_export_preview()
        if preview is None:
            self._images_output_path_label.setText(folder_line)
        else:
            count, fmt_label, example = preview
            preview_line = strings.get(
                "convert_export_preview", count=count, fmt=fmt_label, example=example
            )
            self._images_output_path_label.setText(f"{folder_line}\n{preview_line}")

    def _choose_images_output_folder(self) -> None:
        if self._current_pdf is None or self.is_running():
            return
        start_dir = load_last_output_dir(self._settings) or str(
            self._images_output_dir or self._current_pdf.path.parent
        )
        chosen = QFileDialog.getExistingDirectory(
            self,
            strings.get("output_folder_dialog_title"),
            start_dir,
        )
        if chosen:
            save_last_output_dir(Path(chosen), self._settings)
            self.set_images_output_directory(Path(chosen))

    # --- Mode toggle & worker execution -----------------------------------------

    def _on_mode_toggled(self, mode_id: int, checked: bool) -> None:
        if checked:
            self._mode_stack.setCurrentIndex(mode_id)
            self._clear_error_panel()

    def start_images_to_pdf(self) -> None:
        """Start ``ImagesToPdfWorker`` on a background ``QThread``."""
        if not self._images or self.is_running():
            return
        self._clear_error_panel()
        self._images_result_group.setVisible(False)
        self._last_images_result = None

        self._set_running_state(True)
        self._images_progress_bar.setRange(0, 0)
        self._images_status_label.setText(strings.get("status_preparing"))
        self._images_status_label.setVisible(True)

        thread = QThread(self)
        worker = ImagesToPdfWorker(
            sources=[item.path for item in self._images],
            output=self.desired_pdf_output_path(),
            page_size=self.selected_page_size(),
        )
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.progress.connect(self._on_images_progress)
        worker.finished.connect(self._on_images_finished)
        worker.cancelled.connect(self._on_images_cancelled)
        worker.failed.connect(self._on_images_failed)
        worker.finished.connect(thread.quit)
        worker.cancelled.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._on_thread_finished)

        self._thread = thread
        self._worker = worker
        thread.start()

    def start_pdf_to_images(self) -> None:
        """Validate ranges and start ``PdfToImagesWorker`` on a background ``QThread``."""
        if self._current_pdf is None or self.is_running():
            return
        self._clear_error_panel()
        self._pdf_result_group.setVisible(False)
        self._last_pdf_result = None

        raw_ranges = self._ranges_input.text().strip()
        page_ranges: str | None = None
        if raw_ranges:
            try:
                parse_page_ranges(raw_ranges, self._current_pdf.page_count)
            except InvalidPageRangeError:
                self._pdf_drop_area.show_status(
                    strings.get(
                        "error_invalid_page_range_with_max",
                        max_page=self._current_pdf.page_count,
                    ),
                    is_error=True,
                )
                return
            page_ranges = raw_ranges

        if self._pdf_drop_area.is_error_status():
            self._show_loaded_pdf_summary()

        self._set_running_state(True)
        self._pdf_progress_bar.setRange(0, 0)
        self._pdf_status_label.setText(strings.get("status_preparing"))
        self._pdf_status_label.setVisible(True)

        thread = QThread(self)
        worker = PdfToImagesWorker(
            source=self._current_pdf.path,
            output_dir=self.desired_images_output_dir(),
            image_format=self.selected_image_format(),
            dpi=self._dpi_spinbox.value(),
            page_ranges=page_ranges,
        )
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.progress.connect(self._on_pdf_progress)
        worker.finished.connect(self._on_pdf_finished)
        worker.cancelled.connect(self._on_pdf_cancelled)
        worker.failed.connect(self._on_pdf_failed)
        worker.finished.connect(thread.quit)
        worker.cancelled.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._on_thread_finished)

        self._thread = thread
        self._worker = worker
        thread.start()

    def cancel_active_work(self) -> None:
        """Request cooperative cancellation of whichever conversion worker is active."""
        if self._worker is not None and self.is_running():
            self._images_cancel_button.setEnabled(False)
            self._pdf_cancel_button.setEnabled(False)
            status = strings.get("status_cancelling")
            if isinstance(self._worker, ImagesToPdfWorker):
                self._images_status_label.setText(status)
                self._images_status_label.setVisible(True)
            else:
                self._pdf_status_label.setText(status)
                self._pdf_status_label.setVisible(True)
            self._worker.cancel()

    def _on_images_progress(self, done: int, total: int) -> None:
        if total > 0:
            self._images_progress_bar.setRange(0, total)
            self._images_progress_bar.setValue(done)
            self._images_status_label.setText(
                strings.get("status_creating_pdf", done=done, total=total)
            )
        else:
            self._images_progress_bar.setRange(0, 0)
            self._images_status_label.setText(strings.get("status_preparing"))
        self._images_status_label.setVisible(True)

    def _on_pdf_progress(self, done: int, total: int) -> None:
        if total > 0:
            self._pdf_progress_bar.setRange(0, total)
            self._pdf_progress_bar.setValue(done)
            self._pdf_status_label.setText(
                strings.get("status_exporting_images", done=done, total=total)
            )
        else:
            self._pdf_progress_bar.setRange(0, 0)
            self._pdf_status_label.setText(strings.get("status_preparing"))
        self._pdf_status_label.setVisible(True)

    def _on_images_finished(self, result: ImagesToPdfResult) -> None:
        self._last_images_result = result
        self._images_status_label.setVisible(False)
        self._populate_images_result_panel(result)

    def _on_pdf_finished(self, result: PdfToImagesResult) -> None:
        self._last_pdf_result = result
        self._pdf_status_label.setVisible(False)
        self._populate_pdf_result_panel(result)

    def _on_images_cancelled(self) -> None:
        self._images_status_label.setText(strings.get("status_cancelled"))
        self._images_status_label.setVisible(True)

    def _on_pdf_cancelled(self) -> None:
        self._pdf_status_label.setText(strings.get("status_cancelled"))
        self._pdf_status_label.setVisible(True)

    def _on_images_failed(self, exc: Exception) -> None:
        self._images_status_label.setVisible(False)
        if isinstance(exc, PdfToolkitError):
            logger.warning("Images-to-PDF failed: %s", exc)
            self._image_drop_area.show_status(format_toolkit_error(exc), is_error=True)
        else:
            logger.exception("Images-to-PDF failed unexpectedly: %s", exc)
            self._show_unexpected_error(exc, target_drop=self._image_drop_area)

    def _on_pdf_failed(self, exc: Exception) -> None:
        self._pdf_status_label.setVisible(False)
        if isinstance(exc, PdfToolkitError):
            logger.warning("PDF-to-images failed: %s", exc)
            self._pdf_drop_area.show_status(format_toolkit_error(exc), is_error=True)
        else:
            logger.exception("PDF-to-images failed unexpectedly: %s", exc)
            self._show_unexpected_error(exc, target_drop=self._pdf_drop_area)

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
        img_count = len(self._images)
        img_row = self._image_list.currentRow()
        has_img_sel = 0 <= img_row < img_count
        has_pdf = self._current_pdf is not None

        self._mode_group.setEnabled(not running)

        # Images -> PDF controls
        self._image_drop_area.setEnabled(not running)
        self._image_list.setEnabled(not running)
        self._move_up_button.setEnabled(not running and has_img_sel and img_row > 0)
        self._move_down_button.setEnabled(not running and has_img_sel and img_row < img_count - 1)
        self._remove_selected_button.setEnabled(not running and has_img_sel)
        self._clear_images_button.setEnabled(not running and img_count > 0)
        self._page_size_combo.setEnabled(not running)
        self._change_pdf_folder_button.setEnabled(not running and img_count > 0)
        self._create_pdf_button.setEnabled(not running and img_count > 0)
        running_images = running and isinstance(self._worker, ImagesToPdfWorker)
        self._images_progress_bar.setVisible(running_images)
        self._images_cancel_button.setVisible(running_images)
        self._images_cancel_button.setEnabled(running_images)

        # PDF -> Images controls
        self._pdf_drop_area.setEnabled(not running)
        self._pdf_options_group.setEnabled(not running)
        self._change_images_folder_button.setEnabled(not running and has_pdf)
        self._export_images_button.setEnabled(not running and has_pdf)
        running_pdf = running and isinstance(self._worker, PdfToImagesWorker)
        self._pdf_progress_bar.setVisible(running_pdf)
        self._pdf_cancel_button.setVisible(running_pdf)
        self._pdf_cancel_button.setEnabled(running_pdf)

    # --- Result & error panels --------------------------------------------------

    def _populate_images_result_panel(self, result: ImagesToPdfResult) -> None:
        self._images_result_headline.setText(
            strings.get(
                "convert_images_result_summary",
                pages=result.total_pages,
                size=format_file_size(result.output_size),
            )
        )
        self._images_result_file_label.setText(
            strings.get("result_output_file", name=result.output_path.name)
        )
        self._images_result_group.setVisible(True)

    def _populate_pdf_result_panel(self, result: PdfToImagesResult) -> None:
        self._pdf_result_headline.setText(
            strings.get(
                "convert_pdf_result_summary",
                count=result.exported_pages,
                size=format_file_size(result.total_output_size),
            )
        )
        self._pdf_result_folder_label.setText(
            strings.get("split_result_folder", path=str(result.output_dir))
        )
        self._exported_files_text.setPlainText("\n".join(p.name for p in result.output_paths))
        self._pdf_result_group.setVisible(True)

    def _clear_error_panel(self) -> None:
        self._error_group.setVisible(False)
        self._error_details_text.clear()
        self._copy_error_button.setText(strings.get("copy_error_button"))

    def _show_unexpected_error(self, exc: Exception, *, target_drop: DropArea) -> None:
        target_drop.show_status(strings.get("error_unexpected_general"), is_error=True)
        self._error_details_text.setPlainText(f"{type(exc).__name__}: {exc}")
        self._copy_error_button.setText(strings.get("copy_error_button"))
        self._error_group.setVisible(True)

    def _copy_error_details(self) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._error_details_text.toPlainText())
            self._copy_error_button.setText(strings.get("copied_error_button"))

    def _open_pdf_output_folder(self) -> None:
        if self._last_images_result is not None:
            folder = self._last_images_result.output_path.parent
        elif self._images:
            folder = self._pdf_output_dir or self._images[0].path.parent
        else:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve())))

    def _open_images_output_folder(self) -> None:
        if self._last_pdf_result is not None:
            folder = self._last_pdf_result.output_dir
        elif self._current_pdf is not None:
            folder = self._images_output_dir or self._current_pdf.path.parent
        else:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve())))

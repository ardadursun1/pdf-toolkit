"""Watermark & Page Numbers tab widget: text watermark, image watermark, and page numbers."""

import logging
from pathlib import Path

from PySide6.QtCore import QSettings, QSignalBlocker, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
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
    InvalidPageRangeError,
    PageNumberFormat,
    PageNumberPosition,
    PageNumberResult,
    PdfInfo,
    PdfToolkitError,
    WatermarkPosition,
    WatermarkResult,
    get_pdf_info,
    parse_page_ranges,
)
from pdftoolkit.core.convert import SUPPORTED_IMAGE_EXTENSIONS
from pdftoolkit.core.paths import (
    default_numbered_output_path,
    default_watermarked_output_path,
)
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
from pdftoolkit.ui.worker import ImageWatermarkWorker, PageNumberWorker, TextWatermarkWorker

logger = logging.getLogger(__name__)

_ActiveWatermarkWorker = TextWatermarkWorker | ImageWatermarkWorker | PageNumberWorker

_MODE_TEXT = 0
_MODE_IMAGE = 1
_MODE_NUMBERS = 2

_COLOR_PRESETS: tuple[tuple[str, str, tuple[int, int, int]], ...] = (
    ("gray", "color_gray", (128, 128, 128)),
    ("black", "color_black", (30, 30, 30)),
    ("red", "color_red", (185, 28, 28)),
    ("blue", "color_blue", (29, 78, 216)),
    ("green", "color_green", (21, 128, 61)),
)
_COLOR_MAP: dict[str, tuple[int, int, int]] = {key: rgb for key, _, rgb in _COLOR_PRESETS}

_WATERMARK_POSITIONS: tuple[tuple[WatermarkPosition, str], ...] = (
    (WatermarkPosition.CENTER, "pos_center"),
    (WatermarkPosition.TOP_LEFT, "pos_top_left"),
    (WatermarkPosition.TOP_RIGHT, "pos_top_right"),
    (WatermarkPosition.BOTTOM_LEFT, "pos_bottom_left"),
    (WatermarkPosition.BOTTOM_RIGHT, "pos_bottom_right"),
)

_PAGE_NUMBER_POSITIONS: tuple[tuple[PageNumberPosition, str], ...] = (
    (PageNumberPosition.BOTTOM_CENTER, "pos_bottom_center"),
    (PageNumberPosition.BOTTOM_RIGHT, "pos_bottom_right"),
    (PageNumberPosition.BOTTOM_LEFT, "pos_bottom_left"),
    (PageNumberPosition.TOP_CENTER, "pos_top_center"),
    (PageNumberPosition.TOP_RIGHT, "pos_top_right"),
    (PageNumberPosition.TOP_LEFT, "pos_top_left"),
)

_PAGE_NUMBER_FORMATS: tuple[tuple[PageNumberFormat, str], ...] = (
    (PageNumberFormat.NUMBER_ONLY, "page_num_fmt_number_only"),
    (PageNumberFormat.PAGE_OF_TOTAL, "page_num_fmt_page_of_total"),
    (PageNumberFormat.DASHED, "page_num_fmt_dashed"),
)


class WatermarkTab(QWidget):
    """Tool panel for text watermarks, image watermarks, and page numbering."""

    running_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None, *, settings: QSettings | None = None) -> None:
        super().__init__(parent)

        self._settings = settings
        self._source_path: Path | None = None
        self._current_pdf: PdfInfo | None = None
        self._watermark_image_path: Path | None = None
        self._output_dir: Path | None = None

        self._last_watermark_result: WatermarkResult | None = None
        self._last_number_result: PageNumberResult | None = None
        self._last_result_mode: int | None = None
        self._last_status_key: str | None = None
        self._last_progress: tuple[int, int] = (0, 0)

        self._thread: QThread | None = None
        self._worker: _ActiveWatermarkWorker | None = None
        self._running: bool = False

        self._drop_area = DropArea(
            multiple=False, min_height=82, compact=True, settings=self._settings
        )
        self._drop_area.file_selected.connect(self.load_pdf)
        self._drop_area.invalid_file.connect(self._on_invalid_file)
        self._drop_area.multiple_files_dropped.connect(self._on_multiple_files_dropped)

        # Mode selector
        self._mode_group = QGroupBox(strings.get("watermark_mode_group_title"))
        mode_row = QHBoxLayout(self._mode_group)
        mode_row.setContentsMargins(10, 5, 10, 5)
        mode_row.setSpacing(16)
        self._radio_text = QRadioButton(strings.get("watermark_mode_text"))
        self._radio_image = QRadioButton(strings.get("watermark_mode_image"))
        self._radio_page_numbers = QRadioButton(strings.get("watermark_mode_page_numbers"))
        self._radio_text.setChecked(True)
        self._mode_buttons = QButtonGroup(self)
        self._mode_buttons.addButton(self._radio_text, _MODE_TEXT)
        self._mode_buttons.addButton(self._radio_image, _MODE_IMAGE)
        self._mode_buttons.addButton(self._radio_page_numbers, _MODE_NUMBERS)
        self._mode_buttons.idToggled.connect(self._on_mode_toggled)
        mode_row.addWidget(self._radio_text)
        mode_row.addWidget(self._radio_image)
        mode_row.addWidget(self._radio_page_numbers)
        mode_row.addStretch()

        self._mode_stack = QStackedWidget(self)
        self._mode_stack.addWidget(self._build_text_page())
        self._mode_stack.addWidget(self._build_image_page())
        self._mode_stack.addWidget(self._build_numbers_page())

        # Shared page range & output settings
        self._output_group = QGroupBox(strings.get("output_group_title"))
        out_layout = QVBoxLayout(self._output_group)
        out_layout.setContentsMargins(10, 5, 10, 6)
        out_layout.setSpacing(6)

        ranges_row = QHBoxLayout()
        ranges_row.setSpacing(8)
        self._page_ranges_label = QLabel(strings.get("watermark_page_ranges_label"))
        self._page_ranges_input = QLineEdit()
        self._page_ranges_input.setPlaceholderText(strings.get("watermark_page_ranges_placeholder"))
        ranges_row.addWidget(self._page_ranges_label)
        ranges_row.addWidget(self._page_ranges_input, stretch=1)

        folder_row = QHBoxLayout()
        folder_row.setSpacing(8)
        self._output_path_label = QLabel(strings.get("output_path_placeholder"))
        self._output_path_label.setWordWrap(True)
        self._output_path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._change_folder_button = QPushButton(strings.get("change_folder_button"))
        self._change_folder_button.setEnabled(False)
        self._change_folder_button.clicked.connect(self._choose_output_folder)
        folder_row.addWidget(self._output_path_label, stretch=1)
        folder_row.addWidget(self._change_folder_button)

        out_layout.addLayout(ranges_row)
        out_layout.addLayout(folder_row)

        # Shared action / progress row
        action_row = QHBoxLayout()
        self._run_button = QPushButton(strings.get("watermark_run_text_button"))
        self._run_button.setMinimumHeight(32)
        self._run_button.clicked.connect(self.start_operation)

        self._progress_bar = QProgressBar()
        self._progress_bar.setVisible(False)
        self._progress_bar.setTextVisible(True)

        self._cancel_button = QPushButton(strings.get("cancel_button"))
        self._cancel_button.setVisible(False)
        self._cancel_button.setMinimumHeight(32)
        self._cancel_button.clicked.connect(self.cancel_active_work)

        action_row.addWidget(self._run_button)
        action_row.addWidget(self._progress_bar, stretch=1)
        action_row.addWidget(self._cancel_button)

        self._progress_status_label = QLabel()
        self._progress_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._progress_status_label.setVisible(False)

        # Shared result panel
        self._result_group = QGroupBox(strings.get("result_group_title"))
        self._result_group.setVisible(False)
        res_layout = QVBoxLayout(self._result_group)
        res_layout.setContentsMargins(10, 5, 10, 6)
        res_layout.setSpacing(4)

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
        wf = self._warnings_title_label.font()
        wf.setBold(True)
        self._warnings_title_label.setFont(wf)
        self._warnings_title_label.setVisible(False)

        self._warnings_label = QLabel()
        self._warnings_label.setObjectName("warningsBox")
        self._warnings_label.setWordWrap(True)
        self._warnings_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._warnings_label.setVisible(False)

        res_btn_row = QHBoxLayout()
        res_btn_row.addStretch()
        self._show_in_folder_button = QPushButton(strings.get("show_in_folder_button"))
        self._show_in_folder_button.clicked.connect(self._open_output_folder)
        res_btn_row.addWidget(self._show_in_folder_button)

        res_layout.addWidget(self._result_headline_label)
        res_layout.addWidget(self._result_output_label)
        res_layout.addWidget(self._warnings_title_label)
        res_layout.addWidget(self._warnings_label)
        res_layout.addLayout(res_btn_row)

        # Shared unexpected error panel
        self._error_group = QGroupBox(strings.get("error_details_title"))
        self._error_group.setVisible(False)
        err_layout = QVBoxLayout(self._error_group)
        self._error_details_text = QPlainTextEdit()
        self._error_details_text.setObjectName("errorDetailsText")
        self._error_details_text.setReadOnly(True)
        self._error_details_text.setMaximumHeight(80)
        err_btn_row = QHBoxLayout()
        err_btn_row.addStretch()
        self._copy_error_button = QPushButton(strings.get("copy_error_button"))
        self._copy_error_button.clicked.connect(self._copy_error_details)
        err_btn_row.addWidget(self._copy_error_button)
        err_layout.addWidget(self._error_details_text)
        err_layout.addLayout(err_btn_row)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(6)
        layout.addWidget(self._drop_area)
        layout.addWidget(self._mode_group)
        layout.addWidget(self._mode_stack)
        layout.addWidget(self._output_group)
        layout.addLayout(action_row)
        layout.addWidget(self._progress_status_label)
        layout.addWidget(self._result_group)
        layout.addWidget(self._error_group)
        layout.addStretch()

        self._update_controls_state()

    def _build_text_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)

        self._text_group = QGroupBox(strings.get("watermark_mode_text"))
        grid = QGridLayout(self._text_group)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)

        self._text_label = QLabel(strings.get("watermark_text_label"))
        self._text_input = QLineEdit()
        self._text_input.setPlaceholderText(strings.get("watermark_text_placeholder"))

        self._text_position_label = QLabel(strings.get("watermark_position_label"))
        self._text_position_combo = QComboBox()
        for pos, key in _WATERMARK_POSITIONS:
            self._text_position_combo.addItem(strings.get(key), pos.value)

        self._text_font_size_label = QLabel(strings.get("watermark_font_size_label"))
        self._text_font_size_spin = QSpinBox()
        self._text_font_size_spin.setRange(8, 200)
        self._text_font_size_spin.setValue(48)
        self._text_font_size_spin.setSuffix(" pt")

        self._text_opacity_label = QLabel(strings.get("watermark_opacity_label"))
        self._text_opacity_spin = QSpinBox()
        self._text_opacity_spin.setRange(5, 100)
        self._text_opacity_spin.setValue(30)
        self._text_opacity_spin.setSuffix("%")

        self._text_angle_label = QLabel(strings.get("watermark_angle_label"))
        self._text_angle_spin = QSpinBox()
        self._text_angle_spin.setRange(-360, 360)
        self._text_angle_spin.setValue(45)
        self._text_angle_spin.setSuffix("°")

        self._text_color_label = QLabel(strings.get("watermark_color_label"))
        self._text_color_combo = QComboBox()
        for key, label_key, _rgb in _COLOR_PRESETS:
            self._text_color_combo.addItem(strings.get(label_key), key)

        grid.addWidget(self._text_label, 0, 0)
        grid.addWidget(self._text_input, 0, 1, 1, 3)
        grid.addWidget(self._text_position_label, 1, 0)
        grid.addWidget(self._text_position_combo, 1, 1)
        grid.addWidget(self._text_color_label, 1, 2)
        grid.addWidget(self._text_color_combo, 1, 3)
        grid.addWidget(self._text_font_size_label, 2, 0)
        grid.addWidget(self._text_font_size_spin, 2, 1)
        grid.addWidget(self._text_opacity_label, 2, 2)
        grid.addWidget(self._text_opacity_spin, 2, 3)
        grid.addWidget(self._text_angle_label, 3, 0)
        grid.addWidget(self._text_angle_spin, 3, 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        layout.addWidget(self._text_group)
        return page

    def _build_image_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)

        self._image_group = QGroupBox(strings.get("watermark_mode_image"))
        grid = QGridLayout(self._image_group)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)

        self._image_label = QLabel(strings.get("watermark_image_label"))
        picker_row = QHBoxLayout()
        picker_row.setSpacing(8)
        self._image_path_label = QLabel(strings.get("watermark_no_image_selected"))
        self._image_path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._choose_image_button = QPushButton(strings.get("watermark_choose_image_button"))
        self._choose_image_button.clicked.connect(self._choose_watermark_image)
        picker_row.addWidget(self._image_path_label, stretch=1)
        picker_row.addWidget(self._choose_image_button)

        self._image_position_label = QLabel(strings.get("watermark_position_label"))
        self._image_position_combo = QComboBox()
        for pos, key in _WATERMARK_POSITIONS:
            self._image_position_combo.addItem(strings.get(key), pos.value)

        self._image_scale_label = QLabel(strings.get("watermark_scale_label"))
        self._image_scale_spin = QSpinBox()
        self._image_scale_spin.setRange(5, 100)
        self._image_scale_spin.setValue(30)
        self._image_scale_spin.setSuffix("%")

        self._image_opacity_label = QLabel(strings.get("watermark_opacity_label"))
        self._image_opacity_spin = QSpinBox()
        self._image_opacity_spin.setRange(5, 100)
        self._image_opacity_spin.setValue(30)
        self._image_opacity_spin.setSuffix("%")

        self._image_angle_label = QLabel(strings.get("watermark_angle_label"))
        self._image_angle_spin = QSpinBox()
        self._image_angle_spin.setRange(-360, 360)
        self._image_angle_spin.setValue(0)
        self._image_angle_spin.setSuffix("°")

        grid.addWidget(self._image_label, 0, 0)
        grid.addLayout(picker_row, 0, 1, 1, 3)
        grid.addWidget(self._image_position_label, 1, 0)
        grid.addWidget(self._image_position_combo, 1, 1)
        grid.addWidget(self._image_scale_label, 1, 2)
        grid.addWidget(self._image_scale_spin, 1, 3)
        grid.addWidget(self._image_opacity_label, 2, 0)
        grid.addWidget(self._image_opacity_spin, 2, 1)
        grid.addWidget(self._image_angle_label, 2, 2)
        grid.addWidget(self._image_angle_spin, 2, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        layout.addWidget(self._image_group)
        return page

    def _build_numbers_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)

        self._numbers_group = QGroupBox(strings.get("watermark_mode_page_numbers"))
        grid = QGridLayout(self._numbers_group)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)

        self._number_position_label = QLabel(strings.get("watermark_position_label"))
        self._number_position_combo = QComboBox()
        for pos, key in _PAGE_NUMBER_POSITIONS:
            self._number_position_combo.addItem(strings.get(key), pos.value)

        self._number_format_label = QLabel(strings.get("watermark_format_label"))
        self._number_format_combo = QComboBox()
        for fmt, key in _PAGE_NUMBER_FORMATS:
            self._number_format_combo.addItem(strings.get(key), fmt.value)
        default_fmt_idx = self._number_format_combo.findData(PageNumberFormat.PAGE_OF_TOTAL.value)
        if default_fmt_idx >= 0:
            self._number_format_combo.setCurrentIndex(default_fmt_idx)

        self._number_start_label = QLabel(strings.get("watermark_start_number_label"))
        self._number_start_spin = QSpinBox()
        self._number_start_spin.setRange(1, 9999)
        self._number_start_spin.setValue(1)

        self._number_font_size_label = QLabel(strings.get("watermark_font_size_label"))
        self._number_font_size_spin = QSpinBox()
        self._number_font_size_spin.setRange(6, 72)
        self._number_font_size_spin.setValue(12)
        self._number_font_size_spin.setSuffix(" pt")

        self._number_margin_label = QLabel(strings.get("watermark_margin_label"))
        self._number_margin_spin = QSpinBox()
        self._number_margin_spin.setRange(4, 144)
        self._number_margin_spin.setValue(24)
        self._number_margin_spin.setSuffix(" pt")

        self._number_color_label = QLabel(strings.get("watermark_color_label"))
        self._number_color_combo = QComboBox()
        for key, label_key, _rgb in _COLOR_PRESETS:
            self._number_color_combo.addItem(strings.get(label_key), key)
        black_idx = self._number_color_combo.findData("black")
        if black_idx >= 0:
            self._number_color_combo.setCurrentIndex(black_idx)

        grid.addWidget(self._number_position_label, 0, 0)
        grid.addWidget(self._number_position_combo, 0, 1)
        grid.addWidget(self._number_format_label, 0, 2)
        grid.addWidget(self._number_format_combo, 0, 3)
        grid.addWidget(self._number_start_label, 1, 0)
        grid.addWidget(self._number_start_spin, 1, 1)
        grid.addWidget(self._number_font_size_label, 1, 2)
        grid.addWidget(self._number_font_size_spin, 1, 3)
        grid.addWidget(self._number_margin_label, 2, 0)
        grid.addWidget(self._number_margin_spin, 2, 1)
        grid.addWidget(self._number_color_label, 2, 2)
        grid.addWidget(self._number_color_combo, 2, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        layout.addWidget(self._numbers_group)
        return page

    # --- Properties for inspection & testing ------------------------------------

    @property
    def drop_area(self) -> DropArea:
        return self._drop_area

    @property
    def source_path(self) -> Path | None:
        return self._source_path

    @property
    def current_pdf(self) -> PdfInfo | None:
        return self._current_pdf

    @property
    def watermark_image_path(self) -> Path | None:
        return self._watermark_image_path

    @property
    def radio_text(self) -> QRadioButton:
        return self._radio_text

    @property
    def radio_image(self) -> QRadioButton:
        return self._radio_image

    @property
    def radio_page_numbers(self) -> QRadioButton:
        return self._radio_page_numbers

    @property
    def mode_stack(self) -> QStackedWidget:
        return self._mode_stack

    @property
    def text_input(self) -> QLineEdit:
        return self._text_input

    @property
    def text_position_combo(self) -> QComboBox:
        return self._text_position_combo

    @property
    def text_font_size_spin(self) -> QSpinBox:
        return self._text_font_size_spin

    @property
    def text_opacity_spin(self) -> QSpinBox:
        return self._text_opacity_spin

    @property
    def text_angle_spin(self) -> QSpinBox:
        return self._text_angle_spin

    @property
    def text_color_combo(self) -> QComboBox:
        return self._text_color_combo

    @property
    def image_path_label(self) -> QLabel:
        return self._image_path_label

    @property
    def choose_image_button(self) -> QPushButton:
        return self._choose_image_button

    @property
    def image_position_combo(self) -> QComboBox:
        return self._image_position_combo

    @property
    def image_scale_spin(self) -> QSpinBox:
        return self._image_scale_spin

    @property
    def image_opacity_spin(self) -> QSpinBox:
        return self._image_opacity_spin

    @property
    def image_angle_spin(self) -> QSpinBox:
        return self._image_angle_spin

    @property
    def number_position_combo(self) -> QComboBox:
        return self._number_position_combo

    @property
    def number_format_combo(self) -> QComboBox:
        return self._number_format_combo

    @property
    def number_start_spin(self) -> QSpinBox:
        return self._number_start_spin

    @property
    def number_font_size_spin(self) -> QSpinBox:
        return self._number_font_size_spin

    @property
    def number_margin_spin(self) -> QSpinBox:
        return self._number_margin_spin

    @property
    def number_color_combo(self) -> QComboBox:
        return self._number_color_combo

    @property
    def page_ranges_input(self) -> QLineEdit:
        return self._page_ranges_input

    @property
    def output_path_label(self) -> QLabel:
        return self._output_path_label

    @property
    def run_button(self) -> QPushButton:
        return self._run_button

    @property
    def cancel_button(self) -> QPushButton:
        return self._cancel_button

    @property
    def progress_bar(self) -> QProgressBar:
        return self._progress_bar

    @property
    def result_group(self) -> QGroupBox:
        return self._result_group

    @property
    def result_headline_label(self) -> QLabel:
        return self._result_headline_label

    @property
    def warnings_label(self) -> QLabel:
        return self._warnings_label

    @property
    def error_group(self) -> QGroupBox:
        return self._error_group

    def is_running(self) -> bool:
        return self._running or (self._thread is not None and self._thread.isRunning())

    def current_mode(self) -> int:
        return self._mode_stack.currentIndex()

    def desired_output_path(self) -> Path | None:
        if self._source_path is None:
            return None
        if self.current_mode() == _MODE_NUMBERS:
            return default_numbered_output_path(self._source_path, self._output_dir)
        return default_watermarked_output_path(self._source_path, self._output_dir)

    def set_output_directory(self, folder: Path) -> None:
        self._output_dir = Path(folder)
        self._update_output_label()

    # --- Retranslation (state-preserving) ---------------------------------------

    def _retranslate_combo_by_data(
        self,
        combo: QComboBox,
        mapping: tuple[tuple[str, str], ...],
    ) -> None:
        current_data = combo.currentData()
        with QSignalBlocker(combo):
            for idx in range(combo.count()):
                data = combo.itemData(idx)
                for key, label_key in mapping:
                    if data == key:
                        combo.setItemText(idx, strings.get(label_key))
                        break
            if current_data is not None:
                found = combo.findData(current_data)
                if found >= 0:
                    combo.setCurrentIndex(found)

    def retranslate_ui(self) -> None:
        """Update all visible texts without resetting loaded files, mode, or user inputs."""
        self._drop_area.retranslate_ui()
        self._mode_group.setTitle(strings.get("watermark_mode_group_title"))
        self._radio_text.setText(strings.get("watermark_mode_text"))
        self._radio_image.setText(strings.get("watermark_mode_image"))
        self._radio_page_numbers.setText(strings.get("watermark_mode_page_numbers"))

        # Text watermark page
        self._text_group.setTitle(strings.get("watermark_mode_text"))
        self._text_label.setText(strings.get("watermark_text_label"))
        self._text_input.setPlaceholderText(strings.get("watermark_text_placeholder"))
        self._text_position_label.setText(strings.get("watermark_position_label"))
        self._text_font_size_label.setText(strings.get("watermark_font_size_label"))
        self._text_opacity_label.setText(strings.get("watermark_opacity_label"))
        self._text_angle_label.setText(strings.get("watermark_angle_label"))
        self._text_color_label.setText(strings.get("watermark_color_label"))

        wm_pos_map = tuple((pos.value, key) for pos, key in _WATERMARK_POSITIONS)
        color_map = tuple((key, label_key) for key, label_key, _rgb in _COLOR_PRESETS)
        self._retranslate_combo_by_data(self._text_position_combo, wm_pos_map)
        self._retranslate_combo_by_data(self._text_color_combo, color_map)

        # Image watermark page
        self._image_group.setTitle(strings.get("watermark_mode_image"))
        self._image_label.setText(strings.get("watermark_image_label"))
        self._choose_image_button.setText(strings.get("watermark_choose_image_button"))
        self._image_position_label.setText(strings.get("watermark_position_label"))
        self._image_scale_label.setText(strings.get("watermark_scale_label"))
        self._image_opacity_label.setText(strings.get("watermark_opacity_label"))
        self._image_angle_label.setText(strings.get("watermark_angle_label"))
        self._retranslate_combo_by_data(self._image_position_combo, wm_pos_map)
        if self._watermark_image_path is None:
            self._image_path_label.setText(strings.get("watermark_no_image_selected"))

        # Page numbers page
        self._numbers_group.setTitle(strings.get("watermark_mode_page_numbers"))
        self._number_position_label.setText(strings.get("watermark_position_label"))
        self._number_format_label.setText(strings.get("watermark_format_label"))
        self._number_start_label.setText(strings.get("watermark_start_number_label"))
        self._number_font_size_label.setText(strings.get("watermark_font_size_label"))
        self._number_margin_label.setText(strings.get("watermark_margin_label"))
        self._number_color_label.setText(strings.get("watermark_color_label"))

        pn_pos_map = tuple((pos.value, key) for pos, key in _PAGE_NUMBER_POSITIONS)
        pn_fmt_map = tuple((fmt.value, key) for fmt, key in _PAGE_NUMBER_FORMATS)
        self._retranslate_combo_by_data(self._number_position_combo, pn_pos_map)
        self._retranslate_combo_by_data(self._number_format_combo, pn_fmt_map)
        self._retranslate_combo_by_data(self._number_color_combo, color_map)

        # Shared controls
        self._output_group.setTitle(strings.get("output_group_title"))
        self._page_ranges_label.setText(strings.get("watermark_page_ranges_label"))
        self._page_ranges_input.setPlaceholderText(strings.get("watermark_page_ranges_placeholder"))
        self._change_folder_button.setText(strings.get("change_folder_button"))
        self._cancel_button.setText(strings.get("cancel_button"))
        self._result_group.setTitle(strings.get("result_group_title"))
        self._warnings_title_label.setText(strings.get("warnings_title"))
        self._show_in_folder_button.setText(strings.get("show_in_folder_button"))
        self._error_group.setTitle(strings.get("error_details_title"))
        self._copy_error_button.setText(strings.get("copy_error_button"))
        self._update_run_button_text()

        if self._current_pdf is not None and not self._drop_area.is_error_status():
            self._show_loaded_file_summary()
        self._update_output_label()

        if self._progress_status_label.isVisible() and self._last_status_key is not None:
            done, total = self._last_progress
            if self._last_status_key in {
                "watermark_working_text",
                "watermark_working_image",
                "watermark_working_numbers",
            }:
                self._progress_status_label.setText(
                    strings.get(self._last_status_key, done=done, total=total)
                )
            else:
                self._progress_status_label.setText(strings.get(self._last_status_key))

        if self._result_group.isVisible():
            if self._last_number_result is not None:
                self._populate_number_result_panel(self._last_number_result)
            elif self._last_watermark_result is not None and self._last_result_mode is not None:
                self._populate_watermark_result_panel(
                    self._last_watermark_result, self._last_result_mode
                )

    # --- File & image loading ---------------------------------------------------

    def load_pdf(self, path: Path) -> None:
        """Validate and load a single source PDF file."""
        if self.is_running():
            return

        pdf_path = Path(path)
        self._clear_feedback_panels()

        if pdf_path.is_dir() or pdf_path.suffix.lower() != ".pdf":
            self._reset_loaded_file()
            self._drop_area.show_status(strings.get("error_not_pdf"), is_error=True)
            return

        try:
            info = get_pdf_info(pdf_path)
        except PdfToolkitError as exc:
            logger.warning("Could not read PDF in WatermarkTab: %s", exc)
            self._reset_loaded_file()
            self._drop_area.show_status(
                format_toolkit_error(exc, fallback_name=pdf_path.name),
                is_error=True,
            )
            return
        except Exception as exc:
            logger.exception("Unexpected error reading PDF %s", pdf_path)
            self._reset_loaded_file()
            self._show_unexpected_error(exc)
            return

        self._source_path = info.path
        self._current_pdf = info
        self._output_dir = info.path.parent
        self._show_loaded_file_summary()
        self._update_output_label()
        self._update_controls_state()

    def set_watermark_image(self, path: Path) -> bool:
        """Validate and store the watermark image file path."""
        img_path = Path(path)
        if (
            not img_path.exists()
            or img_path.is_dir()
            or img_path.suffix.lower() not in SUPPORTED_IMAGE_EXTENSIONS
        ):
            self._drop_area.show_status(strings.get("watermark_no_image_error"), is_error=True)
            return False
        self._watermark_image_path = img_path
        self._image_path_label.setText(img_path.name)
        if self._current_pdf is not None and self._drop_area.is_error_status():
            self._show_loaded_file_summary()
        return True

    def open_file_dialog(self) -> None:
        """Open the PDF chooser dialog for this tab unless a worker is running."""
        if self.is_running():
            return
        self._drop_area.open_file_dialog()

    def _choose_watermark_image(self) -> None:
        if self.is_running():
            return
        last_input = load_last_input_dir(self._settings)
        start_dir = (
            str(self._watermark_image_path.parent)
            if self._watermark_image_path is not None
            else (
                last_input
                or (str(self._source_path.parent) if self._source_path is not None else "")
            )
        )
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            strings.get("watermark_image_dialog_title"),
            start_dir,
            strings.get("watermark_image_dialog_filter"),
        )
        if chosen:
            save_last_input_dir(Path(chosen).parent, self._settings)
            self.set_watermark_image(Path(chosen))

    def _show_loaded_file_summary(self) -> None:
        if self._current_pdf is None:
            return
        summary = strings.get(
            "file_info_summary",
            name=self._current_pdf.path.name,
            pages=self._current_pdf.page_count,
            size=format_file_size(self._current_pdf.file_size),
        )
        self._drop_area.show_status(summary, is_error=False)

    def _reset_loaded_file(self) -> None:
        self._source_path = None
        self._current_pdf = None
        self._output_dir = None
        self._update_output_label()
        self._update_controls_state()

    def _on_invalid_file(self) -> None:
        if self.is_running():
            return
        self._clear_feedback_panels()
        self._reset_loaded_file()
        self._drop_area.show_status(strings.get("error_not_pdf"), is_error=True)

    def _on_multiple_files_dropped(self) -> None:
        current = self._drop_area.status_text()
        notice = strings.get("single_file_notice")
        self._drop_area.show_status(
            f"{current}\n{notice}" if current else notice,
            is_error=self._drop_area.is_error_status(),
        )

    def _on_mode_toggled(self, mode_id: int, checked: bool) -> None:
        if checked:
            self._mode_stack.setCurrentIndex(mode_id)
            self._clear_feedback_panels()
            self._update_output_label()
            self._update_run_button_text()
            self._update_controls_state()

    def _update_run_button_text(self) -> None:
        mode = self.current_mode()
        if mode == _MODE_TEXT:
            self._run_button.setText(strings.get("watermark_run_text_button"))
        elif mode == _MODE_IMAGE:
            self._run_button.setText(strings.get("watermark_run_image_button"))
        else:
            self._run_button.setText(strings.get("watermark_run_numbers_button"))

    def _update_output_label(self) -> None:
        desired = self.desired_output_path()
        if desired is None:
            self._output_path_label.setText(strings.get("output_path_placeholder"))
        else:
            self._output_path_label.setText(strings.get("output_path_label", path=str(desired)))

    def _choose_output_folder(self) -> None:
        if self._source_path is None or self.is_running():
            return
        start_dir = load_last_output_dir(self._settings) or str(
            self._output_dir or self._source_path.parent
        )
        chosen = QFileDialog.getExistingDirectory(
            self,
            strings.get("output_folder_dialog_title"),
            start_dir,
        )
        if chosen:
            save_last_output_dir(Path(chosen), self._settings)
            self.set_output_directory(Path(chosen))

    # --- Combo data helpers -----------------------------------------------------

    def _selected_watermark_position(self, combo: QComboBox) -> WatermarkPosition:
        data = combo.currentData()
        if isinstance(data, str):
            try:
                return WatermarkPosition(data)
            except ValueError:
                pass
        return WatermarkPosition.CENTER

    def _selected_number_position(self) -> PageNumberPosition:
        data = self._number_position_combo.currentData()
        if isinstance(data, str):
            try:
                return PageNumberPosition(data)
            except ValueError:
                pass
        return PageNumberPosition.BOTTOM_CENTER

    def _selected_number_format(self) -> PageNumberFormat:
        data = self._number_format_combo.currentData()
        if isinstance(data, str):
            try:
                return PageNumberFormat(data)
            except ValueError:
                pass
        return PageNumberFormat.PAGE_OF_TOTAL

    def _selected_color(self, combo: QComboBox, fallback: str) -> tuple[int, int, int]:
        data = combo.currentData()
        if isinstance(data, str) and data in _COLOR_MAP:
            return _COLOR_MAP[data]
        return _COLOR_MAP[fallback]

    # --- Worker execution -------------------------------------------------------

    def start_operation(self) -> None:
        """Validate inputs and launch the active mode's background worker."""
        if self._source_path is None or self._current_pdf is None or self.is_running():
            return

        raw_ranges = self._page_ranges_input.text().strip()
        page_ranges: str | None = None
        if raw_ranges:
            try:
                parse_page_ranges(raw_ranges, self._current_pdf.page_count)
            except InvalidPageRangeError as exc:
                self._drop_area.show_status(
                    format_toolkit_error(exc, fallback_name=self._source_path.name),
                    is_error=True,
                )
                return
            page_ranges = raw_ranges

        mode = self.current_mode()
        if mode == _MODE_TEXT:
            text = self._text_input.text().strip()
            if not text:
                self._drop_area.show_status(
                    strings.get("watermark_empty_text_error"),
                    is_error=True,
                )
                return
            worker: _ActiveWatermarkWorker = TextWatermarkWorker(
                self._source_path,
                text,
                opacity=self._text_opacity_spin.value() / 100.0,
                angle=float(self._text_angle_spin.value()),
                font_size=self._text_font_size_spin.value(),
                color=self._selected_color(self._text_color_combo, "gray"),
                position=self._selected_watermark_position(self._text_position_combo),
                page_ranges=page_ranges,
                output=self.desired_output_path(),
            )
            self._launch_worker(worker, mode=_MODE_TEXT, status_key="watermark_working_text")
            return

        if mode == _MODE_IMAGE:
            if (
                self._watermark_image_path is None
                or not self._watermark_image_path.exists()
                or self._watermark_image_path.is_dir()
                or self._watermark_image_path.suffix.lower() not in SUPPORTED_IMAGE_EXTENSIONS
            ):
                self._drop_area.show_status(
                    strings.get("watermark_no_image_error"),
                    is_error=True,
                )
                return
            worker = ImageWatermarkWorker(
                self._source_path,
                self._watermark_image_path,
                opacity=self._image_opacity_spin.value() / 100.0,
                scale=self._image_scale_spin.value() / 100.0,
                angle=float(self._image_angle_spin.value()),
                position=self._selected_watermark_position(self._image_position_combo),
                page_ranges=page_ranges,
                output=self.desired_output_path(),
            )
            self._launch_worker(worker, mode=_MODE_IMAGE, status_key="watermark_working_image")
            return

        worker = PageNumberWorker(
            self._source_path,
            position=self._selected_number_position(),
            number_format=self._selected_number_format(),
            start_number=self._number_start_spin.value(),
            font_size=self._number_font_size_spin.value(),
            margin_pt=float(self._number_margin_spin.value()),
            color=self._selected_color(self._number_color_combo, "black"),
            page_ranges=page_ranges,
            output=self.desired_output_path(),
        )
        self._launch_worker(worker, mode=_MODE_NUMBERS, status_key="watermark_working_numbers")

    def _launch_worker(self, worker: _ActiveWatermarkWorker, *, mode: int, status_key: str) -> None:
        self._clear_feedback_panels()
        if self._drop_area.is_error_status():
            self._show_loaded_file_summary()

        self._last_result_mode = mode
        self._last_status_key = status_key
        total = self._current_pdf.page_count if self._current_pdf is not None else 0
        self._last_progress = (0, total)

        self._set_running_state(True)
        self._progress_bar.setRange(0, max(total, 1) if total > 0 else 0)
        self._progress_bar.setValue(0)
        self._progress_status_label.setText(strings.get(status_key, done=0, total=total))
        self._progress_status_label.setVisible(True)

        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_worker_progress)
        if mode == _MODE_NUMBERS:
            worker.finished.connect(self._on_number_finished)
        else:
            worker.finished.connect(self._on_watermark_finished)
        worker.cancelled.connect(self._on_worker_cancelled)
        worker.failed.connect(self._on_worker_failed)
        worker.finished.connect(thread.quit)
        worker.cancelled.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._on_thread_finished)

        self._thread = thread
        self._worker = worker
        thread.start()

    def cancel_active_work(self) -> None:
        if self._worker is not None and self.is_running():
            self._cancel_button.setEnabled(False)
            self._last_status_key = "status_cancelling"
            self._progress_status_label.setText(strings.get("status_cancelling"))
            self._progress_status_label.setVisible(True)
            self._worker.cancel()

    def _on_worker_progress(self, done: int, total: int) -> None:
        self._last_progress = (done, total)
        if total > 0:
            self._progress_bar.setRange(0, total)
            self._progress_bar.setValue(done)
        if self._last_status_key in {
            "watermark_working_text",
            "watermark_working_image",
            "watermark_working_numbers",
        }:
            self._progress_status_label.setText(
                strings.get(self._last_status_key, done=done, total=total)
            )

    def _on_watermark_finished(self, result: WatermarkResult) -> None:
        self._last_watermark_result = result
        self._last_number_result = None
        self._last_status_key = None
        self._progress_status_label.setVisible(False)
        self._populate_watermark_result_panel(result, self._last_result_mode or _MODE_TEXT)

    def _on_number_finished(self, result: PageNumberResult) -> None:
        self._last_number_result = result
        self._last_watermark_result = None
        self._last_status_key = None
        self._progress_status_label.setVisible(False)
        self._populate_number_result_panel(result)

    def _on_worker_cancelled(self) -> None:
        self._last_status_key = "status_cancelled"
        self._progress_status_label.setText(strings.get("status_cancelled"))
        self._progress_status_label.setVisible(True)

    def _on_worker_failed(self, exc: Exception) -> None:
        self._last_status_key = None
        self._progress_status_label.setVisible(False)
        if isinstance(exc, PdfToolkitError):
            logger.warning("Watermark operation failed: %s", type(exc).__name__)
            self._drop_area.show_status(format_toolkit_error(exc), is_error=True)
        else:
            logger.exception("Watermark operation failed unexpectedly")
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
        has_file = self._source_path is not None

        self._drop_area.setEnabled(not running)
        self._mode_group.setEnabled(not running)
        self._mode_stack.setEnabled(not running)
        self._page_ranges_input.setEnabled(not running)
        self._change_folder_button.setEnabled(not running and has_file)
        self._run_button.setEnabled(not running and has_file)
        self._progress_bar.setVisible(running)
        self._cancel_button.setVisible(running)
        self._cancel_button.setEnabled(running)

    # --- Result & error panels --------------------------------------------------

    def _clear_feedback_panels(self) -> None:
        self._last_watermark_result = None
        self._last_number_result = None
        self._last_status_key = None
        self._result_group.setVisible(False)
        self._warnings_title_label.setVisible(False)
        self._warnings_label.setVisible(False)
        self._warnings_label.clear()
        self._error_group.setVisible(False)
        self._error_details_text.clear()
        self._copy_error_button.setText(strings.get("copy_error_button"))
        self._progress_status_label.setVisible(False)
        self._progress_status_label.clear()

    def _apply_warnings(
        self,
        *,
        has_digital_signature: bool,
        encryption_removed: bool,
        is_pdfa: bool,
    ) -> None:
        lines = build_integrity_warning_lines(
            has_digital_signature=has_digital_signature,
            encryption_removed=encryption_removed,
            is_pdfa=is_pdfa,
        )
        if lines:
            self._warnings_label.setText("\n".join(lines))
            self._warnings_title_label.setVisible(True)
            self._warnings_label.setVisible(True)
        else:
            self._warnings_title_label.setVisible(False)
            self._warnings_label.setVisible(False)

    def _populate_watermark_result_panel(self, result: WatermarkResult, mode: int) -> None:
        key = "watermark_result_text" if mode == _MODE_TEXT else "watermark_result_image"
        self._result_headline_label.setText(
            strings.get(
                key,
                modified=result.modified_pages,
                total=result.total_pages,
                size=format_file_size(result.output_size),
            )
        )
        self._result_output_label.setText(
            strings.get("result_output_file", name=result.output_path.name)
        )
        self._result_output_label.setVisible(True)
        self._show_in_folder_button.setVisible(True)
        self._apply_warnings(
            has_digital_signature=result.has_digital_signature,
            encryption_removed=result.encryption_removed,
            is_pdfa=result.is_pdfa,
        )
        self._result_group.setVisible(True)

    def _populate_number_result_panel(self, result: PageNumberResult) -> None:
        self._result_headline_label.setText(
            strings.get(
                "watermark_result_numbers",
                numbered=result.numbered_pages,
                total=result.total_pages,
                size=format_file_size(result.output_size),
            )
        )
        self._result_output_label.setText(
            strings.get("result_output_file", name=result.output_path.name)
        )
        self._result_output_label.setVisible(True)
        self._show_in_folder_button.setVisible(True)
        self._apply_warnings(
            has_digital_signature=result.has_digital_signature,
            encryption_removed=result.encryption_removed,
            is_pdfa=result.is_pdfa,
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
        if self._last_number_result is not None:
            folder = self._last_number_result.output_path.parent
        elif self._last_watermark_result is not None:
            folder = self._last_watermark_result.output_path.parent
        elif self._source_path is not None:
            folder = self._output_dir or self._source_path.parent
        if folder is None:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve())))

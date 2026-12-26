"""Security & Metadata tab widget: AES-256 encrypt, unlock, and metadata cleanup."""

import logging
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pdftoolkit import strings
from pdftoolkit.core import (
    EncryptedPdfError,
    EncryptionPermissions,
    FlattenResult,
    MetadataCleanResult,
    PdfInfo,
    PdfMetadata,
    PdfToolkitError,
    SecurityResult,
    get_pdf_info,
    read_pdf_metadata,
)
from pdftoolkit.core.paths import (
    default_cleaned_output_path,
    default_flattened_output_path,
    default_protected_output_path,
    default_unlocked_output_path,
)
from pdftoolkit.ui._shared import (
    build_integrity_warning_lines,
    format_file_size,
    format_toolkit_error,
)
from pdftoolkit.ui.drop_area import DropArea
from pdftoolkit.ui.theme import load_last_output_dir, save_last_output_dir
from pdftoolkit.ui.worker import (
    CleanMetadataWorker,
    DecryptPdfWorker,
    EncryptPdfWorker,
    FlattenPdfWorker,
)

logger = logging.getLogger(__name__)

_ActiveSecurityWorker = EncryptPdfWorker | DecryptPdfWorker | CleanMetadataWorker | FlattenPdfWorker

_MODE_PROTECT = 0
_MODE_UNLOCK = 1
_MODE_METADATA = 2
_MODE_FLATTEN = 3


class SecurityTab(QWidget):
    """Tool panel for PDF password protection, unlocking, and metadata cleaning."""

    running_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None, *, settings: QSettings | None = None) -> None:
        super().__init__(parent)

        self._settings = settings
        self._source_path: Path | None = None
        self._source_size: int = 0
        self._current_pdf: PdfInfo | None = None
        self._is_password_protected: bool = False
        self._output_dir: Path | None = None
        self._last_metadata: PdfMetadata | None = None
        self._last_metadata_locked: bool = False

        self._last_security_result: SecurityResult | None = None
        self._last_clean_result: MetadataCleanResult | None = None
        self._last_flatten_result: FlattenResult | None = None
        self._last_result_mode: int | None = None

        self._thread: QThread | None = None
        self._worker: _ActiveSecurityWorker | None = None
        self._running: bool = False

        self._drop_area = DropArea(
            multiple=False, min_height=88, compact=True, settings=self._settings
        )
        self._drop_area.file_selected.connect(self.load_pdf)
        self._drop_area.invalid_file.connect(self._on_invalid_file)
        self._drop_area.multiple_files_dropped.connect(self._on_multiple_files_dropped)

        # Mode selector
        self._mode_group = QGroupBox(strings.get("security_mode_group_title"))
        mode_row = QHBoxLayout(self._mode_group)
        mode_row.setContentsMargins(10, 5, 10, 5)
        mode_row.setSpacing(12)
        self._radio_protect = QRadioButton(strings.get("security_mode_protect"))
        self._radio_unlock = QRadioButton(strings.get("security_mode_unlock"))
        self._radio_metadata = QRadioButton(strings.get("security_mode_metadata"))
        self._radio_flatten = QRadioButton(strings.get("security_mode_flatten"))
        self._radio_protect.setChecked(True)
        self._mode_buttons = QButtonGroup(self)
        self._mode_buttons.addButton(self._radio_protect, _MODE_PROTECT)
        self._mode_buttons.addButton(self._radio_unlock, _MODE_UNLOCK)
        self._mode_buttons.addButton(self._radio_metadata, _MODE_METADATA)
        self._mode_buttons.addButton(self._radio_flatten, _MODE_FLATTEN)
        self._mode_buttons.idToggled.connect(self._on_mode_toggled)
        mode_row.addWidget(self._radio_protect)
        mode_row.addWidget(self._radio_unlock)
        mode_row.addWidget(self._radio_metadata)
        mode_row.addWidget(self._radio_flatten)
        mode_row.addStretch()

        self._mode_stack = QStackedWidget(self)
        self._mode_stack.addWidget(self._build_protect_page())
        self._mode_stack.addWidget(self._build_unlock_page())
        self._mode_stack.addWidget(self._build_metadata_page())
        self._mode_stack.addWidget(self._build_flatten_page())

        # Shared output folder group
        self._output_group = QGroupBox(strings.get("output_group_title"))
        out_layout = QHBoxLayout(self._output_group)
        out_layout.setContentsMargins(10, 4, 10, 6)
        self._output_path_label = QLabel(strings.get("output_path_placeholder"))
        self._output_path_label.setWordWrap(True)
        self._output_path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._change_folder_button = QPushButton(strings.get("change_folder_button"))
        self._change_folder_button.setEnabled(False)
        self._change_folder_button.clicked.connect(self._choose_output_folder)
        out_layout.addWidget(self._output_path_label, stretch=1)
        out_layout.addWidget(self._change_folder_button)

        # Shared action / progress row
        action_row = QHBoxLayout()
        self._protect_button = QPushButton(strings.get("security_protect_button"))
        self._protect_button.setMinimumHeight(32)
        self._protect_button.clicked.connect(self.start_protect)

        self._unlock_button = QPushButton(strings.get("security_unlock_button"))
        self._unlock_button.setMinimumHeight(32)
        self._unlock_button.clicked.connect(self.start_unlock)

        self._clean_metadata_button = QPushButton(strings.get("security_clean_metadata_button"))
        self._clean_metadata_button.setMinimumHeight(32)
        self._clean_metadata_button.clicked.connect(self.start_clean_metadata)

        self._flatten_button = QPushButton(strings.get("security_flatten_button"))
        self._flatten_button.setMinimumHeight(32)
        self._flatten_button.clicked.connect(self.start_flatten)

        self._progress_bar = QProgressBar()
        self._progress_bar.setVisible(False)
        self._progress_bar.setTextVisible(True)

        self._cancel_button = QPushButton(strings.get("cancel_button"))
        self._cancel_button.setVisible(False)
        self._cancel_button.setMinimumHeight(32)
        self._cancel_button.clicked.connect(self.cancel_active_work)

        action_row.addWidget(self._protect_button)
        action_row.addWidget(self._unlock_button)
        action_row.addWidget(self._clean_metadata_button)
        action_row.addWidget(self._flatten_button)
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

        # Shared error details panel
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

    def _build_protect_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._protect_group = QGroupBox(strings.get("security_mode_protect"))
        form_wrap = QVBoxLayout(self._protect_group)
        form_wrap.setContentsMargins(10, 6, 10, 8)
        form_wrap.setSpacing(6)

        self._protect_form = QFormLayout()
        self._protect_form.setSpacing(6)

        self._source_password_label = QLabel(strings.get("security_source_password_label"))
        self._source_password_input = QLineEdit()
        self._source_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._source_password_input.setPlaceholderText(
            strings.get("security_source_password_placeholder")
        )
        self._protect_form.addRow(self._source_password_label, self._source_password_input)

        self._user_password_label = QLabel(strings.get("security_user_password_label"))
        self._user_password_input = QLineEdit()
        self._user_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._user_password_input.setPlaceholderText(
            strings.get("security_user_password_placeholder")
        )
        self._protect_form.addRow(self._user_password_label, self._user_password_input)

        self._owner_password_label = QLabel(strings.get("security_owner_password_label"))
        self._owner_password_input = QLineEdit()
        self._owner_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._owner_password_input.setPlaceholderText(
            strings.get("security_owner_password_placeholder")
        )
        self._protect_form.addRow(self._owner_password_label, self._owner_password_input)

        self._show_protect_passwords_cb = QCheckBox(strings.get("security_show_passwords"))
        self._show_protect_passwords_cb.toggled.connect(self._on_show_protect_toggled)

        perms_row = QHBoxLayout()
        perms_row.setSpacing(12)
        self._permissions_label = QLabel(strings.get("security_permissions_label"))
        self._allow_print_cb = QCheckBox(strings.get("security_perm_print"))
        self._allow_print_cb.setChecked(True)
        self._allow_copy_cb = QCheckBox(strings.get("security_perm_copy"))
        self._allow_copy_cb.setChecked(True)
        self._allow_modify_cb = QCheckBox(strings.get("security_perm_modify"))
        self._allow_modify_cb.setChecked(False)
        perms_row.addWidget(self._permissions_label)
        perms_row.addWidget(self._allow_print_cb)
        perms_row.addWidget(self._allow_copy_cb)
        perms_row.addWidget(self._allow_modify_cb)
        perms_row.addStretch()

        form_wrap.addLayout(self._protect_form)
        form_wrap.addWidget(self._show_protect_passwords_cb)
        form_wrap.addLayout(perms_row)
        layout.addWidget(self._protect_group)
        return page

    def _build_unlock_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._unlock_group = QGroupBox(strings.get("security_mode_unlock"))
        wrap = QVBoxLayout(self._unlock_group)
        wrap.setContentsMargins(10, 6, 10, 8)
        wrap.setSpacing(6)

        form = QFormLayout()
        self._unlock_password_label = QLabel(strings.get("security_unlock_password_label"))
        self._unlock_password_input = QLineEdit()
        self._unlock_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._unlock_password_input.setPlaceholderText(
            strings.get("security_unlock_password_placeholder")
        )
        form.addRow(self._unlock_password_label, self._unlock_password_input)

        self._show_unlock_password_cb = QCheckBox(strings.get("security_show_passwords"))
        self._show_unlock_password_cb.toggled.connect(self._on_show_unlock_toggled)

        self._unlock_hint_label = QLabel(strings.get("security_unlock_unencrypted_hint"))
        self._unlock_hint_label.setWordWrap(True)
        self._unlock_hint_label.setVisible(False)

        wrap.addLayout(form)
        wrap.addWidget(self._show_unlock_password_cb)
        wrap.addWidget(self._unlock_hint_label)
        layout.addWidget(self._unlock_group)
        return page

    def _build_metadata_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._metadata_group = QGroupBox(strings.get("security_mode_metadata"))
        wrap = QVBoxLayout(self._metadata_group)
        wrap.setContentsMargins(10, 6, 10, 8)
        wrap.setSpacing(6)

        pw_row = QHBoxLayout()
        self._metadata_password_label = QLabel(strings.get("security_metadata_password_label"))
        self._metadata_password_input = QLineEdit()
        self._metadata_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._metadata_password_input.setPlaceholderText(
            strings.get("security_unlock_password_placeholder")
        )
        self._read_metadata_button = QPushButton(strings.get("security_read_metadata_button"))
        self._read_metadata_button.clicked.connect(self.refresh_metadata_preview)
        pw_row.addWidget(self._metadata_password_label)
        pw_row.addWidget(self._metadata_password_input, stretch=1)
        pw_row.addWidget(self._read_metadata_button)

        self._metadata_preview_text = QPlainTextEdit()
        self._metadata_preview_text.setObjectName("metadataPreviewText")
        self._metadata_preview_text.setReadOnly(True)
        self._metadata_preview_text.setFixedHeight(105)

        wrap.addLayout(pw_row)
        wrap.addWidget(self._metadata_preview_text)
        layout.addWidget(self._metadata_group)
        return page

    def _build_flatten_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._flatten_group = QGroupBox(strings.get("security_mode_flatten"))
        wrap = QVBoxLayout(self._flatten_group)
        wrap.setContentsMargins(10, 6, 10, 8)
        wrap.setSpacing(6)

        self._flatten_form = QFormLayout()
        self._flatten_form.setSpacing(6)
        self._flatten_password_label = QLabel(strings.get("security_flatten_password_label"))
        self._flatten_password_input = QLineEdit()
        self._flatten_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._flatten_password_input.setPlaceholderText(
            strings.get("security_unlock_password_placeholder")
        )
        self._flatten_form.addRow(self._flatten_password_label, self._flatten_password_input)

        self._flatten_forms_cb = QCheckBox(strings.get("security_flatten_forms_cb"))
        self._flatten_forms_cb.setChecked(True)
        self._flatten_forms_cb.toggled.connect(self._update_controls_state)

        self._flatten_annotations_cb = QCheckBox(strings.get("security_flatten_annotations_cb"))
        self._flatten_annotations_cb.setChecked(True)
        self._flatten_annotations_cb.toggled.connect(self._update_controls_state)

        self._flatten_hint_label = QLabel(strings.get("security_flatten_select_one_hint"))
        self._flatten_hint_label.setWordWrap(True)
        self._flatten_hint_label.setVisible(False)

        wrap.addLayout(self._flatten_form)
        wrap.addWidget(self._flatten_forms_cb)
        wrap.addWidget(self._flatten_annotations_cb)
        wrap.addWidget(self._flatten_hint_label)
        layout.addWidget(self._flatten_group)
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
    def is_password_protected(self) -> bool:
        return self._is_password_protected

    @property
    def radio_protect(self) -> QRadioButton:
        return self._radio_protect

    @property
    def radio_unlock(self) -> QRadioButton:
        return self._radio_unlock

    @property
    def radio_metadata(self) -> QRadioButton:
        return self._radio_metadata

    @property
    def radio_flatten(self) -> QRadioButton:
        return self._radio_flatten

    @property
    def flatten_forms_checkbox(self) -> QCheckBox:
        return self._flatten_forms_cb

    @property
    def flatten_annotations_checkbox(self) -> QCheckBox:
        return self._flatten_annotations_cb

    @property
    def flatten_password_input(self) -> QLineEdit:
        return self._flatten_password_input

    @property
    def flatten_button(self) -> QPushButton:
        return self._flatten_button

    @property
    def mode_stack(self) -> QStackedWidget:
        return self._mode_stack

    @property
    def user_password_input(self) -> QLineEdit:
        return self._user_password_input

    @property
    def owner_password_input(self) -> QLineEdit:
        return self._owner_password_input

    @property
    def source_password_input(self) -> QLineEdit:
        return self._source_password_input

    @property
    def unlock_password_input(self) -> QLineEdit:
        return self._unlock_password_input

    @property
    def metadata_password_input(self) -> QLineEdit:
        return self._metadata_password_input

    @property
    def read_metadata_button(self) -> QPushButton:
        return self._read_metadata_button

    @property
    def metadata_preview_text(self) -> QPlainTextEdit:
        return self._metadata_preview_text

    @property
    def allow_print_checkbox(self) -> QCheckBox:
        return self._allow_print_cb

    @property
    def allow_copy_checkbox(self) -> QCheckBox:
        return self._allow_copy_cb

    @property
    def allow_modify_checkbox(self) -> QCheckBox:
        return self._allow_modify_cb

    @property
    def protect_button(self) -> QPushButton:
        return self._protect_button

    @property
    def unlock_button(self) -> QPushButton:
        return self._unlock_button

    @property
    def clean_metadata_button(self) -> QPushButton:
        return self._clean_metadata_button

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
        mode = self.current_mode()
        if mode == _MODE_PROTECT:
            return default_protected_output_path(self._source_path, self._output_dir)
        if mode == _MODE_UNLOCK:
            return default_unlocked_output_path(self._source_path, self._output_dir)
        if mode == _MODE_METADATA:
            return default_cleaned_output_path(self._source_path, self._output_dir)
        return default_flattened_output_path(self._source_path, self._output_dir)

    def set_output_directory(self, folder: Path) -> None:
        self._output_dir = Path(folder)
        self._update_output_label()

    # --- Retranslation (state-preserving) ---------------------------------------

    def retranslate_ui(self) -> None:
        """Update all visible texts without clearing loaded PDF, passwords, or metadata."""
        self._drop_area.retranslate_ui()
        self._mode_group.setTitle(strings.get("security_mode_group_title"))
        self._radio_protect.setText(strings.get("security_mode_protect"))
        self._radio_unlock.setText(strings.get("security_mode_unlock"))
        self._radio_metadata.setText(strings.get("security_mode_metadata"))
        self._radio_flatten.setText(strings.get("security_mode_flatten"))

        self._protect_group.setTitle(strings.get("security_mode_protect"))
        self._source_password_label.setText(strings.get("security_source_password_label"))
        self._source_password_input.setPlaceholderText(
            strings.get("security_source_password_placeholder")
        )
        self._user_password_label.setText(strings.get("security_user_password_label"))
        self._user_password_input.setPlaceholderText(
            strings.get("security_user_password_placeholder")
        )
        self._owner_password_label.setText(strings.get("security_owner_password_label"))
        self._owner_password_input.setPlaceholderText(
            strings.get("security_owner_password_placeholder")
        )
        self._show_protect_passwords_cb.setText(strings.get("security_show_passwords"))
        self._permissions_label.setText(strings.get("security_permissions_label"))
        self._allow_print_cb.setText(strings.get("security_perm_print"))
        self._allow_copy_cb.setText(strings.get("security_perm_copy"))
        self._allow_modify_cb.setText(strings.get("security_perm_modify"))

        self._unlock_group.setTitle(strings.get("security_mode_unlock"))
        self._unlock_password_label.setText(strings.get("security_unlock_password_label"))
        self._unlock_password_input.setPlaceholderText(
            strings.get("security_unlock_password_placeholder")
        )
        self._show_unlock_password_cb.setText(strings.get("security_show_passwords"))
        self._unlock_hint_label.setText(strings.get("security_unlock_unencrypted_hint"))

        self._metadata_group.setTitle(strings.get("security_mode_metadata"))
        self._metadata_password_label.setText(strings.get("security_metadata_password_label"))
        self._metadata_password_input.setPlaceholderText(
            strings.get("security_unlock_password_placeholder")
        )
        self._read_metadata_button.setText(strings.get("security_read_metadata_button"))

        self._flatten_group.setTitle(strings.get("security_mode_flatten"))
        self._flatten_password_label.setText(strings.get("security_flatten_password_label"))
        self._flatten_password_input.setPlaceholderText(
            strings.get("security_unlock_password_placeholder")
        )
        self._flatten_forms_cb.setText(strings.get("security_flatten_forms_cb"))
        self._flatten_annotations_cb.setText(strings.get("security_flatten_annotations_cb"))
        self._flatten_hint_label.setText(strings.get("security_flatten_select_one_hint"))

        self._output_group.setTitle(strings.get("output_group_title"))
        self._change_folder_button.setText(strings.get("change_folder_button"))
        self._protect_button.setText(strings.get("security_protect_button"))
        self._unlock_button.setText(strings.get("security_unlock_button"))
        self._clean_metadata_button.setText(strings.get("security_clean_metadata_button"))
        self._flatten_button.setText(strings.get("security_flatten_button"))
        self._cancel_button.setText(strings.get("cancel_button"))
        self._result_group.setTitle(strings.get("result_group_title"))
        self._warnings_title_label.setText(strings.get("warnings_title"))
        self._show_in_folder_button.setText(strings.get("show_in_folder_button"))
        self._error_group.setTitle(strings.get("error_details_title"))
        self._copy_error_button.setText(strings.get("copy_error_button"))

        if self._source_path is not None and not self._drop_area.is_error_status():
            self._show_loaded_file_summary()
        self._render_metadata_preview()
        self._update_output_label()

        if self._result_group.isVisible():
            if self._last_flatten_result is not None:
                self._populate_flatten_result_panel(self._last_flatten_result)
            elif self._last_clean_result is not None:
                self._populate_clean_result_panel(self._last_clean_result)
            elif self._last_security_result is not None and self._last_result_mode is not None:
                self._populate_security_result_panel(
                    self._last_security_result, self._last_result_mode
                )

    # --- File loading & metadata preview ----------------------------------------

    def load_pdf(self, path: Path) -> None:
        """Load ``path``; accepts user-password-protected PDFs for unlock/re-encrypt."""
        if self.is_running():
            return

        pdf_path = Path(path)
        self._clear_feedback_panels()
        self._clear_password_fields()

        if pdf_path.is_dir() or pdf_path.suffix.lower() != ".pdf":
            self._reset_loaded_file()
            self._drop_area.show_status(strings.get("error_not_pdf"), is_error=True)
            return

        try:
            info = get_pdf_info(pdf_path)
        except EncryptedPdfError:
            # Accept encrypted PDFs so users can unlock, inspect metadata, or re-encrypt.
            try:
                size = pdf_path.stat().st_size
            except OSError:
                size = 0
            self._source_path = pdf_path
            self._source_size = size
            self._current_pdf = None
            self._is_password_protected = True
            self._output_dir = pdf_path.parent
            self._last_metadata = None
            self._last_metadata_locked = True
            self._show_loaded_file_summary()
            self._render_metadata_preview()
            self._update_output_label()
            self._update_controls_state()
            return
        except PdfToolkitError as exc:
            logger.warning("Could not read PDF in SecurityTab: %s", exc)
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
        self._source_size = info.file_size
        self._current_pdf = info
        self._is_password_protected = False
        self._output_dir = info.path.parent
        self._last_metadata_locked = False
        self._show_loaded_file_summary()
        self.refresh_metadata_preview()
        self._update_output_label()
        self._update_controls_state()

    def refresh_metadata_preview(self) -> None:
        """Read metadata for the loaded PDF using the entered metadata password."""
        if self._source_path is None:
            self._last_metadata = None
            self._last_metadata_locked = False
            self._render_metadata_preview()
            return

        pw = self._metadata_password_input.text()
        try:
            self._last_metadata = read_pdf_metadata(self._source_path, password=pw)
            self._last_metadata_locked = False
            if self._drop_area.is_error_status():
                self._show_loaded_file_summary()
        except EncryptedPdfError:
            self._last_metadata = None
            self._last_metadata_locked = True
        except PdfToolkitError as exc:
            self._last_metadata = None
            self._last_metadata_locked = self._is_password_protected
            self._drop_area.show_status(
                format_toolkit_error(exc, fallback_name=self._source_path.name),
                is_error=True,
            )
        self._render_metadata_preview()

    def _render_metadata_preview(self) -> None:
        if self._source_path is None:
            self._metadata_preview_text.setPlainText("")
            return
        if self._last_metadata_locked:
            self._metadata_preview_text.setPlainText(strings.get("security_metadata_locked_hint"))
            return
        meta = self._last_metadata
        if meta is None or meta.total_fields == 0:
            self._metadata_preview_text.setPlainText(strings.get("security_metadata_empty"))
            return

        lines: list[str] = []
        field_pairs = (
            ("meta_title", meta.title),
            ("meta_author", meta.author),
            ("meta_subject", meta.subject),
            ("meta_keywords", meta.keywords),
            ("meta_creator", meta.creator),
            ("meta_producer", meta.producer),
            ("meta_creation_date", meta.creation_date),
            ("meta_mod_date", meta.mod_date),
        )
        for key, value in field_pairs:
            if value:
                lines.append(f"{strings.get(key)}: {value}")
        for extra_key, extra_val in meta.extra_fields:
            lines.append(f"{extra_key}: {extra_val}")
        xmp_state = strings.get(
            "security_metadata_xmp_present" if meta.has_xmp else "security_metadata_xmp_absent"
        )
        lines.append(f"{strings.get('meta_xmp')}: {xmp_state}")
        self._metadata_preview_text.setPlainText("\n".join(lines))

    def _clear_password_fields(self) -> None:
        self._source_password_input.clear()
        self._user_password_input.clear()
        self._owner_password_input.clear()
        self._unlock_password_input.clear()
        self._metadata_password_input.clear()
        self._flatten_password_input.clear()

    def _show_loaded_file_summary(self) -> None:
        if self._source_path is None:
            return
        if self._is_password_protected:
            summary = strings.get(
                "security_encrypted_file_summary",
                name=self._source_path.name,
                size=format_file_size(self._source_size),
            )
        elif self._current_pdf is not None:
            summary = strings.get(
                "file_info_summary",
                name=self._current_pdf.path.name,
                pages=self._current_pdf.page_count,
                size=format_file_size(self._current_pdf.file_size),
            )
        else:
            return
        self._drop_area.show_status(summary, is_error=False)

    def _reset_loaded_file(self) -> None:
        self._source_path = None
        self._source_size = 0
        self._current_pdf = None
        self._is_password_protected = False
        self._output_dir = None
        self._last_metadata = None
        self._last_metadata_locked = False
        self._render_metadata_preview()
        self._update_output_label()
        self._update_controls_state()

    def _on_invalid_file(self) -> None:
        if self.is_running():
            return
        self._clear_feedback_panels()
        self._clear_password_fields()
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
            self._clear_password_fields()
            self._show_protect_passwords_cb.setChecked(False)
            self._show_unlock_password_cb.setChecked(False)
            self._mode_stack.setCurrentIndex(mode_id)
            self._clear_feedback_panels()
            self._update_output_label()
            self._update_controls_state()

    def _on_show_protect_toggled(self, checked: bool) -> None:
        echo = QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        self._source_password_input.setEchoMode(echo)
        self._user_password_input.setEchoMode(echo)
        self._owner_password_input.setEchoMode(echo)

    def _on_show_unlock_toggled(self, checked: bool) -> None:
        echo = QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        self._unlock_password_input.setEchoMode(echo)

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

    # --- Worker execution -------------------------------------------------------

    def start_protect(self) -> None:
        """Start ``EncryptPdfWorker`` on a background ``QThread``."""
        if self._source_path is None or self.is_running():
            return
        user_pw = self._user_password_input.text()
        owner_pw = self._owner_password_input.text()
        if not user_pw and not owner_pw:
            self._drop_area.show_status(
                strings.get("error_invalid_password", name=self._source_path.name),
                is_error=True,
            )
            return

        perms = EncryptionPermissions(
            allow_print=self._allow_print_cb.isChecked(),
            allow_copy=self._allow_copy_cb.isChecked(),
            allow_modify=self._allow_modify_cb.isChecked(),
        )
        worker = EncryptPdfWorker(
            self._source_path,
            user_password=user_pw,
            owner_password=owner_pw,
            source_password=self._source_password_input.text(),
            permissions=perms,
            output=self.desired_output_path(),
        )
        self._launch_worker(worker, mode=_MODE_PROTECT, status_key="status_protecting")

    def start_unlock(self) -> None:
        """Start ``DecryptPdfWorker`` on a background ``QThread``."""
        if self._source_path is None or self.is_running():
            return
        worker = DecryptPdfWorker(
            self._source_path,
            password=self._unlock_password_input.text(),
            output=self.desired_output_path(),
        )
        self._launch_worker(worker, mode=_MODE_UNLOCK, status_key="status_unlocking")

    def start_clean_metadata(self) -> None:
        """Start ``CleanMetadataWorker`` on a background ``QThread``."""
        if self._source_path is None or self.is_running():
            return
        worker = CleanMetadataWorker(
            self._source_path,
            password=self._metadata_password_input.text(),
            output=self.desired_output_path(),
        )
        self._launch_worker(worker, mode=_MODE_METADATA, status_key="status_cleaning_metadata")

    def start_flatten(self) -> None:
        """Start ``FlattenPdfWorker`` on a background ``QThread``."""
        if self._source_path is None or self.is_running():
            return
        forms = self._flatten_forms_cb.isChecked()
        annots = self._flatten_annotations_cb.isChecked()
        if not forms and not annots:
            self._drop_area.show_status(
                strings.get("security_flatten_select_one_hint"),
                is_error=True,
            )
            return
        worker = FlattenPdfWorker(
            self._source_path,
            flatten_forms=forms,
            flatten_annotations=annots,
            password=self._flatten_password_input.text(),
            output=self.desired_output_path(),
        )
        self._launch_worker(worker, mode=_MODE_FLATTEN, status_key="status_flattening")

    def _launch_worker(self, worker: _ActiveSecurityWorker, *, mode: int, status_key: str) -> None:
        self._clear_feedback_panels()
        if self._drop_area.is_error_status():
            self._show_loaded_file_summary()

        self._last_result_mode = mode
        self._set_running_state(True)
        self._progress_bar.setRange(0, 0)
        self._progress_status_label.setText(strings.get(status_key))
        self._progress_status_label.setVisible(True)

        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        if mode == _MODE_METADATA:
            worker.finished.connect(self._on_clean_finished)
        elif mode == _MODE_FLATTEN:
            worker.finished.connect(self._on_flatten_finished)
        else:
            worker.finished.connect(self._on_security_finished)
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
            self._progress_status_label.setText(strings.get("status_cancelling"))
            self._progress_status_label.setVisible(True)
            self._worker.cancel()

    def _on_security_finished(self, result: SecurityResult) -> None:
        self._last_security_result = result
        self._last_clean_result = None
        self._progress_status_label.setVisible(False)
        self._populate_security_result_panel(result, self._last_result_mode or _MODE_PROTECT)

    def _on_clean_finished(self, result: MetadataCleanResult) -> None:
        self._last_clean_result = result
        self._last_security_result = None
        self._last_flatten_result = None
        self._progress_status_label.setVisible(False)
        self._populate_clean_result_panel(result)

    def _on_flatten_finished(self, result: FlattenResult) -> None:
        self._last_flatten_result = result
        self._last_security_result = None
        self._last_clean_result = None
        self._progress_status_label.setVisible(False)
        self._populate_flatten_result_panel(result)

    def _on_worker_cancelled(self) -> None:
        self._progress_status_label.setText(strings.get("status_cancelled"))
        self._progress_status_label.setVisible(True)

    def _on_worker_failed(self, exc: Exception) -> None:
        self._progress_status_label.setVisible(False)
        if isinstance(exc, PdfToolkitError):
            logger.warning("Security operation failed: %s", type(exc).__name__)
            self._drop_area.show_status(format_toolkit_error(exc), is_error=True)
        else:
            logger.exception("Security operation failed unexpectedly")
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
        mode = self.current_mode()

        self._drop_area.setEnabled(not running)
        self._mode_group.setEnabled(not running)
        self._mode_stack.setEnabled(not running)
        self._protect_form.setRowVisible(0, self._is_password_protected)
        self._flatten_form.setRowVisible(0, self._is_password_protected)
        flatten_selected = (
            self._flatten_forms_cb.isChecked() or self._flatten_annotations_cb.isChecked()
        )
        self._flatten_hint_label.setVisible(not flatten_selected)
        self._unlock_hint_label.setVisible(has_file and not self._is_password_protected)
        self._read_metadata_button.setEnabled(not running and has_file)
        self._change_folder_button.setEnabled(not running and has_file)

        self._protect_button.setVisible(mode == _MODE_PROTECT)
        self._protect_button.setEnabled(not running and has_file)
        self._unlock_button.setVisible(mode == _MODE_UNLOCK)
        self._unlock_button.setEnabled(not running and has_file)
        self._clean_metadata_button.setVisible(mode == _MODE_METADATA)
        self._clean_metadata_button.setEnabled(not running and has_file)
        self._flatten_button.setVisible(mode == _MODE_FLATTEN)
        self._flatten_button.setEnabled(not running and has_file and flatten_selected)

        self._progress_bar.setVisible(running)
        self._cancel_button.setVisible(running)
        self._cancel_button.setEnabled(running)

    # --- Result & error panels --------------------------------------------------

    def _clear_feedback_panels(self) -> None:
        self._last_security_result = None
        self._last_clean_result = None
        self._last_flatten_result = None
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

    def _populate_security_result_panel(self, result: SecurityResult, mode: int) -> None:
        if result.skipped:
            self._result_headline_label.setText(strings.get("security_unlock_skipped"))
            self._result_output_label.setVisible(False)
            self._show_in_folder_button.setVisible(False)
            self._apply_warnings(
                has_digital_signature=False,
                encryption_removed=False,
                is_pdfa=False,
            )
            self._result_group.setVisible(True)
            return

        size_str = format_file_size(result.output_size)
        key = (
            "security_protect_result_summary"
            if mode == _MODE_PROTECT
            else "security_unlock_result_summary"
        )
        self._result_headline_label.setText(strings.get(key, size=size_str))
        output_name = result.output_path.name if result.output_path is not None else ""
        self._result_output_label.setText(strings.get("result_output_file", name=output_name))
        self._result_output_label.setVisible(True)
        self._show_in_folder_button.setVisible(result.output_path is not None)
        self._apply_warnings(
            has_digital_signature=result.has_digital_signature,
            encryption_removed=result.encryption_removed,
            is_pdfa=result.is_pdfa,
        )
        self._result_group.setVisible(True)

    def _populate_clean_result_panel(self, result: MetadataCleanResult) -> None:
        xmp_text = strings.get("security_yes" if result.xmp_removed else "security_no")
        self._result_headline_label.setText(
            strings.get(
                "security_clean_result_summary",
                size=format_file_size(result.output_size),
                removed=result.removed_fields,
                xmp=xmp_text,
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

    def _populate_flatten_result_panel(self, result: FlattenResult) -> None:
        if result.skipped:
            self._result_headline_label.setText(strings.get("security_flatten_skipped"))
            self._result_output_label.setVisible(False)
            self._show_in_folder_button.setVisible(False)
            self._apply_warnings(
                has_digital_signature=False,
                encryption_removed=False,
                is_pdfa=False,
            )
            self._result_group.setVisible(True)
            return

        self._result_headline_label.setText(
            strings.get(
                "security_flatten_result_summary",
                pages=result.flattened_pages,
                size=format_file_size(result.output_size),
                forms=result.flattened_forms,
                annotations=result.flattened_annotations,
            )
        )
        output_name = result.output_path.name if result.output_path is not None else ""
        self._result_output_label.setText(strings.get("result_output_file", name=output_name))
        self._result_output_label.setVisible(True)
        self._show_in_folder_button.setVisible(result.output_path is not None)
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
        if self._last_flatten_result is not None and self._last_flatten_result.output_path:
            folder = self._last_flatten_result.output_path.parent
        elif self._last_clean_result is not None:
            folder = self._last_clean_result.output_path.parent
        elif self._last_security_result is not None and self._last_security_result.output_path:
            folder = self._last_security_result.output_path.parent
        elif self._source_path is not None:
            folder = self._output_dir or self._source_path.parent
        if folder is None:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve())))

"""Shared formatting and error-localization helpers for PySide6 UI tabs."""

from pdftoolkit import strings
from pdftoolkit.core import (
    CorruptedPdfError,
    EncryptedPdfError,
    InsufficientFilesError,
    InvalidImageError,
    InvalidPageEditError,
    InvalidPageRangeError,
    InvalidPasswordError,
    InvalidTargetSizeError,
    InvalidWatermarkError,
    PdfAccessError,
    PdfNotFoundError,
    PdfToolkitError,
    PdfWriteError,
)

ERROR_KEYS: dict[type[PdfToolkitError], str] = {
    PdfNotFoundError: "error_not_found",
    PdfAccessError: "error_access",
    EncryptedPdfError: "error_encrypted",
    CorruptedPdfError: "error_corrupted",
    PdfWriteError: "error_write",
    InsufficientFilesError: "error_insufficient_files",
    InvalidImageError: "error_invalid_image",
    InvalidPageRangeError: "error_invalid_page_range",
    InvalidPageEditError: "error_invalid_page_edit",
    InvalidPasswordError: "error_invalid_password",
    InvalidTargetSizeError: "error_invalid_target_size",
    InvalidWatermarkError: "error_invalid_watermark",
}

_SIZE_UNITS = ("B", "KB", "MB", "GB", "TB")
_BYTES_PER_UNIT = 1024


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


def format_toolkit_error(exc: PdfToolkitError, fallback_name: str = "") -> str:
    """Return a localized user-facing message for ``exc``."""
    key = ERROR_KEYS.get(type(exc), "error_unexpected")
    name = exc.path.name or fallback_name
    return strings.get(key, name=name)


def build_integrity_warning_lines(
    *,
    has_digital_signature: bool,
    encryption_removed: bool,
    is_pdfa: bool,
) -> list[str]:
    """Build localized warning lines for document integrity flags."""
    warning_lines: list[str] = []
    if has_digital_signature:
        warning_lines.append(
            strings.get("warning_item", warning=strings.get("warning_digital_signature"))
        )
    if encryption_removed:
        warning_lines.append(
            strings.get("warning_item", warning=strings.get("warning_encryption_removed"))
        )
    if is_pdfa:
        warning_lines.append(strings.get("warning_item", warning=strings.get("warning_pdfa")))
    return warning_lines

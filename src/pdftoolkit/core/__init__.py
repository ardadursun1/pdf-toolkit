"""Pure business logic. Must never import PySide6 or any UI code."""

from pdftoolkit.core.compress import CompressionPreset, CompressionResult, compress_pdf
from pdftoolkit.core.errors import (
    CancelledError,
    CorruptedPdfError,
    EncryptedPdfError,
    PdfAccessError,
    PdfNotFoundError,
    PdfToolkitError,
    PdfWriteError,
)
from pdftoolkit.core.info import PdfInfo, get_pdf_info

__all__ = [
    "CancelledError",
    "CompressionPreset",
    "CompressionResult",
    "CorruptedPdfError",
    "EncryptedPdfError",
    "PdfAccessError",
    "PdfInfo",
    "PdfNotFoundError",
    "PdfToolkitError",
    "PdfWriteError",
    "compress_pdf",
    "get_pdf_info",
]

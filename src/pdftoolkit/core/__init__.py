"""Pure business logic. Must never import PySide6 or any UI code."""

from pdftoolkit.core.errors import (
    CorruptedPdfError,
    EncryptedPdfError,
    PdfAccessError,
    PdfNotFoundError,
    PdfToolkitError,
)
from pdftoolkit.core.info import PdfInfo, get_pdf_info

__all__ = [
    "CorruptedPdfError",
    "EncryptedPdfError",
    "PdfAccessError",
    "PdfInfo",
    "PdfNotFoundError",
    "PdfToolkitError",
    "get_pdf_info",
]

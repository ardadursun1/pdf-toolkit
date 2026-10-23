"""Basic PDF metadata extraction."""

from dataclasses import dataclass
from pathlib import Path

import pikepdf

from pdftoolkit.core.errors import (
    CorruptedPdfError,
    EncryptedPdfError,
    PdfAccessError,
    PdfNotFoundError,
)


@dataclass(frozen=True, slots=True)
class PdfInfo:
    """Summary information about a PDF file."""

    path: Path
    page_count: int
    file_size: int  # bytes


def get_pdf_info(path: Path | str) -> PdfInfo:
    """Return the page count and file size of a PDF.

    The file is opened read-only and is never modified.

    Args:
        path: Path to the PDF file.

    Returns:
        A ``PdfInfo`` with the page count and size in bytes.

    Raises:
        PdfNotFoundError: The path does not exist or is not a regular file.
        PdfAccessError: The file cannot be read (permissions, locks, I/O).
        EncryptedPdfError: The PDF requires a password to open.
        CorruptedPdfError: The file is not a valid PDF or cannot be repaired.
    """
    pdf_path = Path(path)
    if not pdf_path.is_file():
        raise PdfNotFoundError(pdf_path)

    try:
        file_size = pdf_path.stat().st_size
        with pikepdf.open(pdf_path) as pdf:
            page_count = len(pdf.pages)
    except pikepdf.PasswordError as exc:
        raise EncryptedPdfError(pdf_path) from exc
    except pikepdf.PdfError as exc:
        raise CorruptedPdfError(pdf_path) from exc
    except FileNotFoundError as exc:
        raise PdfNotFoundError(pdf_path) from exc
    except OSError as exc:
        raise PdfAccessError(pdf_path) from exc

    return PdfInfo(path=pdf_path, page_count=page_count, file_size=file_size)

"""Opening PDFs with consistent error mapping, shared by all core modules."""

from pathlib import Path

import pikepdf

from pdftoolkit.core.errors import (
    CorruptedPdfError,
    EncryptedPdfError,
    PdfAccessError,
    PdfNotFoundError,
)


def open_pdf(path: Path) -> pikepdf.Pdf:
    """Open ``path`` read-only with pikepdf. Use the result as a context manager.

    Raises:
        PdfNotFoundError: The path does not exist or is not a regular file.
        PdfAccessError: The file cannot be read (permissions, locks, I/O).
        EncryptedPdfError: The PDF requires a password to open.
        CorruptedPdfError: The file is not a valid PDF or cannot be repaired.
    """
    if not path.is_file():
        raise PdfNotFoundError(path)
    try:
        return pikepdf.open(path)
    except pikepdf.PasswordError as exc:
        raise EncryptedPdfError(path) from exc
    except pikepdf.PdfError as exc:
        raise CorruptedPdfError(path) from exc
    except FileNotFoundError as exc:
        raise PdfNotFoundError(path) from exc
    except OSError as exc:
        raise PdfAccessError(path) from exc

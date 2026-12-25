"""Exception hierarchy shared by all core modules.

Messages are technical (English). The UI maps exception types to
localized, user-facing texts via the ``strings`` module.
"""

from pathlib import Path


class PdfToolkitError(Exception):
    """Base class for all expected, user-reportable core errors."""

    def __init__(self, path: Path, message: str) -> None:
        super().__init__(f"{message}: {path}")
        self.path = path


class PdfNotFoundError(PdfToolkitError):
    """The given path does not exist or is not a regular file."""

    def __init__(self, path: Path) -> None:
        super().__init__(path, "File not found or not a regular file")


class PdfAccessError(PdfToolkitError):
    """The file exists but cannot be read (permissions, locks, I/O errors)."""

    def __init__(self, path: Path) -> None:
        super().__init__(path, "File cannot be read")


class EncryptedPdfError(PdfToolkitError):
    """The PDF is password protected and cannot be opened without a password."""

    def __init__(self, path: Path) -> None:
        super().__init__(path, "PDF is password protected")


class CorruptedPdfError(PdfToolkitError):
    """The file is not a valid PDF or is too damaged to be repaired."""

    def __init__(self, path: Path) -> None:
        super().__init__(path, "File is not a valid PDF or is corrupted")


class PdfWriteError(PdfToolkitError):
    """The output file cannot be written (permissions, disk full, missing folder)."""

    def __init__(self, path: Path) -> None:
        super().__init__(path, "Output file cannot be written")


class CancelledError(PdfToolkitError):
    """The operation was cancelled by the user; no output was produced."""

    def __init__(self, path: Path) -> None:
        super().__init__(path, "Operation cancelled")


class InsufficientFilesError(PdfToolkitError):
    """Fewer input files were provided than the operation requires (e.g. merge needs >= 2)."""

    def __init__(self, path: Path = Path(), min_files: int = 2) -> None:
        super().__init__(path, f"At least {min_files} PDF files are required")
        self.min_files = min_files


class InvalidPageRangeError(PdfToolkitError):
    """A page range specification or page-chunk size is invalid or out of bounds."""

    def __init__(
        self,
        message: str = "Invalid page range specification",
        *,
        path: Path = Path(),
    ) -> None:
        super().__init__(path, message)
        self.reason = message


class InvalidPageEditError(PdfToolkitError):
    """A page edit specification (empty list, bad/duplicate index, or invalid rotation)."""

    def __init__(
        self,
        message: str = "Invalid page edit specification",
        *,
        path: Path = Path(),
    ) -> None:
        super().__init__(path, message)
        self.reason = message


class InvalidTargetSizeError(PdfToolkitError):
    """A target byte size for compression is invalid (non-integer, bool, or <= 0)."""

    def __init__(
        self,
        message: str = "Target size must be a positive integer number of bytes",
        *,
        path: Path = Path(),
    ) -> None:
        super().__init__(path, message)
        self.reason = message


class InvalidImageError(PdfToolkitError):
    """The image file has an unsupported format, is corrupted, or exceeds safety limits."""

    def __init__(self, path: Path, reason: str = "Invalid or unsupported image file") -> None:
        super().__init__(path, reason)
        self.reason = reason


class InvalidPasswordError(PdfToolkitError):
    """The supplied password is empty when required or does not match the PDF."""

    def __init__(self, path: Path = Path(), reason: str = "Invalid password") -> None:
        super().__init__(path, reason)
        self.reason = reason


class InvalidWatermarkError(PdfToolkitError):
    """Watermark or page-numbering parameters are invalid."""

    def __init__(
        self,
        message: str = "Invalid watermark or page-number settings",
        *,
        path: Path = Path(),
    ) -> None:
        super().__init__(path, message)
        self.reason = message

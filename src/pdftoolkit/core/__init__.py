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
from pdftoolkit.core.placement import (
    ImagePlacement,
    collect_image_placements,
    compute_ref_dpi,
    ctm_actual_dpi,
    ctm_placed_size_points,
    multiply_ctm,
)

__all__ = [
    "CancelledError",
    "CompressionPreset",
    "CompressionResult",
    "CorruptedPdfError",
    "EncryptedPdfError",
    "ImagePlacement",
    "PdfAccessError",
    "PdfInfo",
    "PdfNotFoundError",
    "PdfToolkitError",
    "PdfWriteError",
    "collect_image_placements",
    "compress_pdf",
    "compute_ref_dpi",
    "ctm_actual_dpi",
    "ctm_placed_size_points",
    "get_pdf_info",
    "multiply_ctm",
]

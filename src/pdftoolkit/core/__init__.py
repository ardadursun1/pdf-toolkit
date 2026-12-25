"""Pure business logic. Must never import PySide6 or any UI code."""

from pdftoolkit.core.batch import (
    BatchCompressionResult,
    BatchItemResult,
    compress_batch,
)
from pdftoolkit.core.compress import (
    CompressionPreset,
    CompressionResult,
    TargetSizeResult,
    compress_pdf,
    compress_to_target_size,
)
from pdftoolkit.core.convert import (
    SUPPORTED_IMAGE_EXTENSIONS,
    ImageFormat,
    ImagesToPdfResult,
    PageSizePreset,
    PdfToImagesResult,
    images_to_pdf,
    pdf_to_images,
)
from pdftoolkit.core.errors import (
    CancelledError,
    CorruptedPdfError,
    EncryptedPdfError,
    InsufficientFilesError,
    InvalidImageError,
    InvalidPageEditError,
    InvalidPageRangeError,
    InvalidTargetSizeError,
    PdfAccessError,
    PdfNotFoundError,
    PdfToolkitError,
    PdfWriteError,
)
from pdftoolkit.core.info import PdfInfo, get_pdf_info
from pdftoolkit.core.merge import MergeResult, merge_pdfs
from pdftoolkit.core.pages import PageEditResult, PageSpec, edit_pdf_pages
from pdftoolkit.core.placement import (
    ImagePlacement,
    collect_image_placements,
    compute_ref_dpi,
    ctm_actual_dpi,
    ctm_placed_size_points,
    multiply_ctm,
)
from pdftoolkit.core.split import SplitMode, SplitResult, parse_page_ranges, split_pdf

__all__ = [
    "BatchCompressionResult",
    "BatchItemResult",
    "CancelledError",
    "CompressionPreset",
    "CompressionResult",
    "CorruptedPdfError",
    "EncryptedPdfError",
    "ImageFormat",
    "ImagePlacement",
    "ImagesToPdfResult",
    "InsufficientFilesError",
    "InvalidImageError",
    "InvalidPageEditError",
    "InvalidPageRangeError",
    "InvalidTargetSizeError",
    "MergeResult",
    "PageEditResult",
    "PageSizePreset",
    "PageSpec",
    "PdfAccessError",
    "PdfInfo",
    "PdfNotFoundError",
    "PdfToImagesResult",
    "PdfToolkitError",
    "PdfWriteError",
    "SUPPORTED_IMAGE_EXTENSIONS",
    "SplitMode",
    "SplitResult",
    "TargetSizeResult",
    "collect_image_placements",
    "compress_batch",
    "compress_pdf",
    "compress_to_target_size",
    "compute_ref_dpi",
    "ctm_actual_dpi",
    "ctm_placed_size_points",
    "edit_pdf_pages",
    "get_pdf_info",
    "images_to_pdf",
    "merge_pdfs",
    "multiply_ctm",
    "parse_page_ranges",
    "pdf_to_images",
    "split_pdf",
]

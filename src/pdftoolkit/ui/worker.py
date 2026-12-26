"""Background Qt workers for PDF compression, merging, splitting, page editing, and previews."""

import logging
import threading
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from types import ModuleType

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtGui import QImage

from pdftoolkit.core import (
    BatchCompressionResult,
    CancelledError,
    CompressionPreset,
    CompressionResult,
    EncryptionPermissions,
    FlattenResult,
    ImageFormat,
    ImagesToPdfResult,
    MergeResult,
    MetadataCleanResult,
    PageEditResult,
    PageNumberFormat,
    PageNumberPosition,
    PageNumberResult,
    PageSizePreset,
    PageSpec,
    PdfToImagesResult,
    SecurityResult,
    SplitMode,
    SplitResult,
    TargetSizeResult,
    WatermarkPosition,
    WatermarkResult,
    add_image_watermark,
    add_page_numbers,
    add_text_watermark,
    clean_pdf_metadata,
    compress_batch,
    compress_pdf,
    compress_to_target_size,
    decrypt_pdf,
    edit_pdf_pages,
    encrypt_pdf,
    flatten_pdf,
    images_to_pdf,
    merge_pdfs,
    pdf_to_images,
    split_pdf,
)
from pdftoolkit.core._pdfium import PDFIUM_LOCK as _PDFIUM_LOCK

logger = logging.getLogger(__name__)

# PDFium's C library is not re-entrant across threads; serialize all PDFium calls.
DEFAULT_THUMBNAIL_MAX_EDGE = 160


def _import_pdfium() -> ModuleType:
    """Import ``pypdfium2`` lazily so missing native binaries never crash startup."""
    import pypdfium2 as pdfium

    return pdfium


class CompressionWorker(QObject):
    """Runs ``compress_pdf`` on a worker ``QThread`` and reports progress via Qt signals."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        source: Path,
        preset: CompressionPreset = CompressionPreset.MEDIUM,
        output: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = Path(source)
        self._preset = preset
        self._output = Path(output) if output is not None else None
        self._cancel_event = threading.Event()

    @property
    def source(self) -> Path:
        """Source PDF path."""
        return self._source

    @property
    def preset(self) -> CompressionPreset:
        """Selected compression preset."""
        return self._preset

    @property
    def output(self) -> Path | None:
        """Desired output PDF path."""
        return self._output

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation of the running compression job."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``compress_pdf`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: CompressionResult = compress_pdf(
                self._source,
                preset=self._preset,
                output=self._output,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class TargetSizeWorker(QObject):
    """Runs ``compress_to_target_size`` on a worker ``QThread`` via Qt signals."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        source: Path,
        target_bytes: int,
        *,
        output: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = Path(source)
        self._target_bytes = target_bytes
        self._output = Path(output) if output is not None else None
        self._cancel_event = threading.Event()

    @property
    def source(self) -> Path:
        """Source PDF path."""
        return self._source

    @property
    def target_bytes(self) -> int:
        """Requested target byte ceiling."""
        return self._target_bytes

    @property
    def output(self) -> Path | None:
        """Desired output PDF path."""
        return self._output

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation of the running target-size job."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``compress_to_target_size`` and emit completion/error signals."""
        try:
            result: TargetSizeResult = compress_to_target_size(
                self._source,
                self._target_bytes,
                output=self._output,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class BatchCompressionWorker(QObject):
    """Runs ``compress_batch`` on a worker ``QThread`` via Qt signals."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        sources: Sequence[Path],
        *,
        preset: CompressionPreset = CompressionPreset.MEDIUM,
        target_bytes: int | None = None,
        output_dir: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._sources: tuple[Path, ...] = tuple(Path(s) for s in sources)
        self._preset = preset
        self._target_bytes = target_bytes
        self._output_dir = Path(output_dir) if output_dir is not None else None
        self._cancel_event = threading.Event()

    @property
    def sources(self) -> tuple[Path, ...]:
        """Queued input PDF paths."""
        return self._sources

    @property
    def preset(self) -> CompressionPreset:
        """Selected compression preset when ``target_bytes`` is ``None``."""
        return self._preset

    @property
    def target_bytes(self) -> int | None:
        """Optional target byte ceiling applied to each file in the batch."""
        return self._target_bytes

    @property
    def output_dir(self) -> Path | None:
        """Custom destination folder, or ``None`` for per-source parent folders."""
        return self._output_dir

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation of the running batch compression job."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``compress_batch`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: BatchCompressionResult = compress_batch(
                self._sources,
                preset=self._preset,
                target_bytes=self._target_bytes,
                output_dir=self._output_dir,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class MergeWorker(QObject):
    """Runs ``merge_pdfs`` on a worker ``QThread`` and reports progress via Qt signals."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        sources: Sequence[Path],
        output: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._sources: tuple[Path, ...] = tuple(Path(s) for s in sources)
        self._output = Path(output) if output is not None else None
        self._cancel_event = threading.Event()

    @property
    def sources(self) -> tuple[Path, ...]:
        """Ordered source PDF paths."""
        return self._sources

    @property
    def output(self) -> Path | None:
        """Desired output PDF path."""
        return self._output

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation of the running merge job."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``merge_pdfs`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: MergeResult = merge_pdfs(
                self._sources,
                output=self._output,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class SplitWorker(QObject):
    """Runs ``split_pdf`` on a worker ``QThread`` and reports progress via Qt signals."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        source: Path,
        mode: SplitMode,
        *,
        output_dir: Path | None = None,
        page_ranges: str | None = None,
        every_n: int | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = Path(source)
        self._mode = mode
        self._output_dir = Path(output_dir) if output_dir is not None else None
        self._page_ranges = page_ranges
        self._every_n = every_n
        self._cancel_event = threading.Event()

    @property
    def source(self) -> Path:
        """Source PDF path."""
        return self._source

    @property
    def mode(self) -> SplitMode:
        """Selected split mode."""
        return self._mode

    @property
    def output_dir(self) -> Path | None:
        """Target output folder, or ``None`` for ``source.parent``."""
        return self._output_dir

    @property
    def page_ranges(self) -> str | None:
        """Page range string for ``SplitMode.RANGES``."""
        return self._page_ranges

    @property
    def every_n(self) -> int | None:
        """Chunk size for ``SplitMode.EVERY_N_PAGES``."""
        return self._every_n

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation of the running split job."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``split_pdf`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: SplitResult = split_pdf(
                self._source,
                self._mode,
                output_dir=self._output_dir,
                page_ranges=self._page_ranges,
                every_n=self._every_n,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class PageEditWorker(QObject):
    """Runs ``edit_pdf_pages`` on a worker ``QThread`` and reports progress via Qt signals."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        source: Path,
        pages: Sequence[PageSpec],
        *,
        output: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = Path(source)
        self._pages: tuple[PageSpec, ...] = tuple(pages)
        self._output = Path(output) if output is not None else None
        self._cancel_event = threading.Event()

    @property
    def source(self) -> Path:
        """Source PDF path."""
        return self._source

    @property
    def pages(self) -> tuple[PageSpec, ...]:
        """Ordered 0-based ``PageSpec`` instructions."""
        return self._pages

    @property
    def output(self) -> Path | None:
        """Desired output PDF path."""
        return self._output

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation of the running page edit job."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``edit_pdf_pages`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: PageEditResult = edit_pdf_pages(
                self._source,
                self._pages,
                output=self._output,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class ImagesToPdfWorker(QObject):
    """Runs ``images_to_pdf`` on a worker ``QThread`` and reports progress via Qt signals."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        sources: Sequence[Path],
        *,
        output: Path | None = None,
        page_size: PageSizePreset = PageSizePreset.FIT_IMAGE,
        jpeg_quality: int = 85,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._sources: tuple[Path, ...] = tuple(Path(s) for s in sources)
        self._output = Path(output) if output is not None else None
        self._page_size = page_size
        self._jpeg_quality = jpeg_quality
        self._cancel_event = threading.Event()

    @property
    def sources(self) -> tuple[Path, ...]:
        """Ordered input image paths."""
        return self._sources

    @property
    def output(self) -> Path | None:
        """Desired output PDF path."""
        return self._output

    @property
    def page_size(self) -> PageSizePreset:
        """Selected page sizing preset."""
        return self._page_size

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation of the running image-to-PDF job."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``images_to_pdf`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: ImagesToPdfResult = images_to_pdf(
                self._sources,
                output=self._output,
                page_size=self._page_size,
                jpeg_quality=self._jpeg_quality,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class PdfToImagesWorker(QObject):
    """Runs ``pdf_to_images`` on a worker ``QThread`` and reports progress via Qt signals."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        source: Path,
        *,
        output_dir: Path | None = None,
        image_format: ImageFormat = ImageFormat.PNG,
        dpi: int = 150,
        jpeg_quality: int = 90,
        page_ranges: str | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = Path(source)
        self._output_dir = Path(output_dir) if output_dir is not None else None
        self._image_format = image_format
        self._dpi = dpi
        self._jpeg_quality = jpeg_quality
        self._page_ranges = page_ranges
        self._cancel_event = threading.Event()

    @property
    def source(self) -> Path:
        """Source PDF path."""
        return self._source

    @property
    def output_dir(self) -> Path | None:
        """Destination folder for exported images."""
        return self._output_dir

    @property
    def image_format(self) -> ImageFormat:
        """Selected output image format."""
        return self._image_format

    @property
    def dpi(self) -> int:
        """Render DPI."""
        return self._dpi

    @property
    def page_ranges(self) -> str | None:
        """Optional 1-based page range specification."""
        return self._page_ranges

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation of the running PDF-to-images job."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``pdf_to_images`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: PdfToImagesResult = pdf_to_images(
                self._source,
                output_dir=self._output_dir,
                image_format=self._image_format,
                dpi=self._dpi,
                jpeg_quality=self._jpeg_quality,
                page_ranges=self._page_ranges,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class EncryptPdfWorker(QObject):
    """Runs ``encrypt_pdf`` on a worker ``QThread`` without logging passwords."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        source: Path,
        *,
        user_password: str = "",
        owner_password: str = "",
        source_password: str = "",
        permissions: EncryptionPermissions | None = None,
        output: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = Path(source)
        self._user_password = user_password
        self._owner_password = owner_password
        self._source_password = source_password
        self._permissions = permissions
        self._output = Path(output) if output is not None else None
        self._cancel_event = threading.Event()

    @property
    def source(self) -> Path:
        """Source PDF path."""
        return self._source

    @property
    def output(self) -> Path | None:
        """Desired output PDF path."""
        return self._output

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``encrypt_pdf`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: SecurityResult = encrypt_pdf(
                self._source,
                user_password=self._user_password,
                owner_password=self._owner_password,
                source_password=self._source_password,
                permissions=self._permissions,
                output=self._output,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class DecryptPdfWorker(QObject):
    """Runs ``decrypt_pdf`` on a worker ``QThread`` without logging passwords."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        source: Path,
        *,
        password: str = "",
        output: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = Path(source)
        self._password = password
        self._output = Path(output) if output is not None else None
        self._cancel_event = threading.Event()

    @property
    def source(self) -> Path:
        """Source PDF path."""
        return self._source

    @property
    def output(self) -> Path | None:
        """Desired output PDF path."""
        return self._output

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``decrypt_pdf`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: SecurityResult = decrypt_pdf(
                self._source,
                password=self._password,
                output=self._output,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class CleanMetadataWorker(QObject):
    """Runs ``clean_pdf_metadata`` on a worker ``QThread`` without logging passwords."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        source: Path,
        *,
        password: str = "",
        output: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = Path(source)
        self._password = password
        self._output = Path(output) if output is not None else None
        self._cancel_event = threading.Event()

    @property
    def source(self) -> Path:
        """Source PDF path."""
        return self._source

    @property
    def output(self) -> Path | None:
        """Desired output PDF path."""
        return self._output

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``clean_pdf_metadata`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: MetadataCleanResult = clean_pdf_metadata(
                self._source,
                password=self._password,
                output=self._output,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class FlattenPdfWorker(QObject):
    """Runs ``flatten_pdf`` on a worker ``QThread`` without logging passwords."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        source: Path,
        *,
        flatten_forms: bool = True,
        flatten_annotations: bool = True,
        password: str = "",
        output: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = Path(source)
        self._flatten_forms = flatten_forms
        self._flatten_annotations = flatten_annotations
        self._password = password
        self._output = Path(output) if output is not None else None
        self._cancel_event = threading.Event()

    @property
    def source(self) -> Path:
        """Source PDF path."""
        return self._source

    @property
    def output(self) -> Path | None:
        """Desired output PDF path."""
        return self._output

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``flatten_pdf`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: FlattenResult = flatten_pdf(
                self._source,
                flatten_forms=self._flatten_forms,
                flatten_annotations=self._flatten_annotations,
                password=self._password,
                output=self._output,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class TextWatermarkWorker(QObject):
    """Runs ``add_text_watermark`` on a worker ``QThread`` with cooperative cancellation."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        source: Path,
        text: str,
        *,
        opacity: float = 0.3,
        angle: float = 45.0,
        font_size: int = 48,
        color: tuple[int, int, int] = (128, 128, 128),
        position: WatermarkPosition = WatermarkPosition.CENTER,
        page_ranges: str | None = None,
        output: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = Path(source)
        self._text = text
        self._opacity = opacity
        self._angle = angle
        self._font_size = font_size
        self._color = color
        self._position = position
        self._page_ranges = page_ranges
        self._output = Path(output) if output is not None else None
        self._cancel_event = threading.Event()

    @property
    def source(self) -> Path:
        """Source PDF path."""
        return self._source

    @property
    def output(self) -> Path | None:
        """Desired output PDF path."""
        return self._output

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``add_text_watermark`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: WatermarkResult = add_text_watermark(
                self._source,
                self._text,
                opacity=self._opacity,
                angle=self._angle,
                font_size=self._font_size,
                color=self._color,
                position=self._position,
                page_ranges=self._page_ranges,
                output=self._output,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class ImageWatermarkWorker(QObject):
    """Runs ``add_image_watermark`` on a worker ``QThread`` with cooperative cancellation."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        source: Path,
        image_path: Path,
        *,
        opacity: float = 0.3,
        scale: float = 0.3,
        angle: float = 0.0,
        position: WatermarkPosition = WatermarkPosition.CENTER,
        page_ranges: str | None = None,
        output: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = Path(source)
        self._image_path = Path(image_path)
        self._opacity = opacity
        self._scale = scale
        self._angle = angle
        self._position = position
        self._page_ranges = page_ranges
        self._output = Path(output) if output is not None else None
        self._cancel_event = threading.Event()

    @property
    def source(self) -> Path:
        """Source PDF path."""
        return self._source

    @property
    def output(self) -> Path | None:
        """Desired output PDF path."""
        return self._output

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``add_image_watermark`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: WatermarkResult = add_image_watermark(
                self._source,
                self._image_path,
                opacity=self._opacity,
                scale=self._scale,
                angle=self._angle,
                position=self._position,
                page_ranges=self._page_ranges,
                output=self._output,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class PageNumberWorker(QObject):
    """Runs ``add_page_numbers`` on a worker ``QThread`` with cooperative cancellation."""

    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        source: Path,
        *,
        position: PageNumberPosition = PageNumberPosition.BOTTOM_CENTER,
        number_format: PageNumberFormat = PageNumberFormat.PAGE_OF_TOTAL,
        start_number: int = 1,
        font_size: int = 12,
        margin_pt: float = 24.0,
        color: tuple[int, int, int] = (30, 30, 30),
        page_ranges: str | None = None,
        output: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = Path(source)
        self._position = position
        self._number_format = number_format
        self._start_number = start_number
        self._font_size = font_size
        self._margin_pt = margin_pt
        self._color = color
        self._page_ranges = page_ranges
        self._output = Path(output) if output is not None else None
        self._cancel_event = threading.Event()

    @property
    def source(self) -> Path:
        """Source PDF path."""
        return self._source

    @property
    def output(self) -> Path | None:
        """Desired output PDF path."""
        return self._output

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.emit(done, total)

    @Slot()
    def run(self) -> None:
        """Execute ``add_page_numbers`` and emit ``finished``, ``cancelled``, or ``failed``."""
        try:
            result: PageNumberResult = add_page_numbers(
                self._source,
                position=self._position,
                number_format=self._number_format,
                start_number=self._start_number,
                font_size=self._font_size,
                margin_pt=self._margin_pt,
                color=self._color,
                page_ranges=self._page_ranges,
                output=self._output,
                progress=self._on_progress,
                is_cancelled=self.is_cancelled,
            )
        except CancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:
            self.failed.emit(exc)
            return

        self.finished.emit(result)


class ThumbnailWorker(QObject):
    """Renders low-resolution ``QImage`` page thumbnails via ``pypdfium2`` in the background.

    Emits detached ``QImage`` objects (never ``QPixmap``) keyed by 0-based
    ``source_index``. Serializes all PDFium calls through ``_PDFIUM_LOCK`` and
    always closes native handles in ``finally`` blocks.
    """

    thumbnail_ready = Signal(int, QImage)
    page_failed = Signal(int)
    preview_unavailable = Signal(str)
    finished = Signal()
    cancelled = Signal()

    def __init__(
        self,
        source: Path,
        *,
        max_edge_px: int = DEFAULT_THUMBNAIL_MAX_EDGE,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = Path(source)
        self._max_edge_px = max(32, int(max_edge_px))
        self._cancel_event = threading.Event()

    @property
    def source(self) -> Path:
        """Source PDF path being rendered."""
        return self._source

    @property
    def max_edge_px(self) -> int:
        """Target pixel size for the longest edge of each thumbnail."""
        return self._max_edge_px

    @Slot()
    def cancel(self) -> None:
        """Request cooperative cancellation before the next page render."""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._cancel_event.is_set()

    def _render_single_page(self, doc: object, page_index: int) -> QImage | None:
        """Render ``doc[page_index]`` into a detached ``QImage``, or ``None`` on error."""
        page = None
        bitmap = None
        try:
            with _PDFIUM_LOCK:
                page = doc[page_index]  # type: ignore[index]
                width_pt, height_pt = page.get_size()
                longest_pt = max(float(width_pt), float(height_pt), 1.0)
                scale = self._max_edge_px / longest_pt
                min_scale = max(
                    1.0 / max(float(width_pt), 1.0),
                    1.0 / max(float(height_pt), 1.0),
                )
                scale = max(scale, min_scale)
                bitmap = page.render(scale=scale, rev_byteorder=True)
                raw_bytes = bytes(bitmap.buffer)
                bmp_w = int(bitmap.width)
                bmp_h = int(bitmap.height)
                stride = int(bitmap.stride)
                channels = int(bitmap.n_channels)
        except Exception as exc:
            logger.warning("Thumbnail render failed on page %d: %s", page_index + 1, exc)
            return None
        finally:
            with _PDFIUM_LOCK:
                if bitmap is not None:
                    with suppress(Exception):
                        bitmap.close()
                if page is not None:
                    with suppress(Exception):
                        page.close()

        if bmp_w <= 0 or bmp_h <= 0:
            return None
        if channels == 4:
            fmt = QImage.Format.Format_RGBA8888
        elif channels == 3:
            fmt = QImage.Format.Format_RGB888
        elif channels == 1:
            fmt = QImage.Format.Format_Grayscale8
        else:
            return None

        image = QImage(raw_bytes, bmp_w, bmp_h, stride, fmt).copy()
        return None if image.isNull() else image

    @Slot()
    def run(self) -> None:
        """Open ``source`` via ``pypdfium2`` and emit per-page ``QImage`` thumbnails."""
        if self.is_cancelled():
            self.cancelled.emit()
            return

        try:
            pdfium = _import_pdfium()
        except Exception as exc:
            logger.warning("pypdfium2 could not be imported for previews: %s", exc)
            self.preview_unavailable.emit(str(exc))
            return

        doc = None
        try:
            with _PDFIUM_LOCK:
                if self.is_cancelled():
                    self.cancelled.emit()
                    return
                doc = pdfium.PdfDocument(str(self._source))
                total_pages = len(doc)

            for page_index in range(total_pages):
                if self.is_cancelled():
                    self.cancelled.emit()
                    return
                image = self._render_single_page(doc, page_index)
                if self.is_cancelled():
                    self.cancelled.emit()
                    return
                if image is None:
                    self.page_failed.emit(page_index)
                else:
                    self.thumbnail_ready.emit(page_index, image)
        except Exception as exc:
            logger.warning("Could not open PDF for thumbnails (%s): %s", self._source, exc)
            self.preview_unavailable.emit(str(exc))
            return
        finally:
            if doc is not None:
                with _PDFIUM_LOCK, suppress(Exception):
                    doc.close()

        self.finished.emit()

"""Background Qt workers for PDF compression, merging, and splitting."""

import threading
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from pdftoolkit.core import (
    CancelledError,
    CompressionPreset,
    CompressionResult,
    MergeResult,
    SplitMode,
    SplitResult,
    compress_pdf,
    merge_pdfs,
    split_pdf,
)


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

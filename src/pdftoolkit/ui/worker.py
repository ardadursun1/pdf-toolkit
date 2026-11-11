"""Background Qt worker for PDF compression."""

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from pdftoolkit.core import (
    CancelledError,
    CompressionPreset,
    CompressionResult,
    compress_pdf,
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

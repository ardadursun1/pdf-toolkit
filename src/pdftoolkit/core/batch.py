"""Batch PDF compression with per-file error isolation and collision-safe outputs."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pdftoolkit.core._io import create_temp_file, remove_file
from pdftoolkit.core.compress import (
    OUTPUT_TAG,
    CancelCheck,
    CompressionPreset,
    CompressionResult,
    ProgressCallback,
    TargetSizeResult,
    compress_pdf,
    compress_to_target_size,
    validate_target_bytes,
)
from pdftoolkit.core.errors import (
    CancelledError,
    InsufficientFilesError,
    PdfToolkitError,
    PdfWriteError,
)
from pdftoolkit.core.paths import default_output_path, has_reserved_windows_component

PROGRESS_UNITS_PER_FILE = 100


@dataclass(frozen=True, slots=True)
class BatchItemResult:
    """Outcome for a single input PDF processed by ``compress_batch``.

    Attributes:
        source_path: Input file path.
        result: ``CompressionResult`` when the file finished without error, else ``None``.
        target_result: ``TargetSizeResult`` when ``target_bytes`` mode ran without error.
        error: Caught ``PdfToolkitError`` when this file failed, else ``None``.
        error_message: Human-readable technical description when ``error`` is set.
    """

    source_path: Path
    result: CompressionResult | None = None
    target_result: TargetSizeResult | None = None
    error: PdfToolkitError | None = None
    error_message: str | None = None

    @property
    def failed(self) -> bool:
        """``True`` when processing this file raised a ``PdfToolkitError``."""
        return self.error is not None

    @property
    def skipped(self) -> bool:
        """``True`` when no error occurred and no output file was needed/written."""
        return self.error is None and self.result is not None and self.result.already_optimized

    @property
    def succeeded(self) -> bool:
        """``True`` when a compressed output PDF file was written without error."""
        return (
            self.error is None
            and self.result is not None
            and not self.result.already_optimized
            and self.result.output_path is not None
        )

    @property
    def status(self) -> str:
        """Explicit item state: ``"succeeded"``, ``"skipped"``, or ``"failed"``."""
        if self.failed:
            return "failed"
        if self.skipped:
            return "skipped"
        return "succeeded"


@dataclass(frozen=True, slots=True)
class BatchCompressionResult:
    """Aggregated outcome of ``compress_batch`` across all queued PDFs.

    Attributes:
        items: Per-file outcomes in the exact input order.
        total_files: Total number of queued files.
        succeeded_count: Files that produced a smaller compressed output file.
        skipped_count: Files left unwritten (already optimized or already under target).
        failed_count: Files that failed with an isolated ``PdfToolkitError``.
        total_original_size: Sum of ``original_size`` across all non-failed items.
        total_compressed_size: Sum of ``compressed_size`` across all non-failed items.
    """

    items: tuple[BatchItemResult, ...]
    total_files: int
    succeeded_count: int
    skipped_count: int
    failed_count: int
    total_original_size: int
    total_compressed_size: int

    @property
    def savings_percent(self) -> float:
        """Aggregate size reduction in percent across non-failed items."""
        if self.total_original_size <= 0 or self.total_compressed_size >= self.total_original_size:
            return 0.0
        return round((1 - self.total_compressed_size / self.total_original_size) * 100, 1)


def _validate_batch_output_dir(output_dir: Path) -> None:
    """Verify ``output_dir`` exists, is a directory, and is writable before batch starts."""
    if has_reserved_windows_component(output_dir):
        raise PdfWriteError(output_dir)
    if not output_dir.exists() or not output_dir.is_dir():
        raise PdfWriteError(output_dir)
    probe = create_temp_file(output_dir / "batch_write_probe.pdf")
    remove_file(probe)


def compress_batch(
    sources: Sequence[Path | str],
    *,
    preset: CompressionPreset = CompressionPreset.MEDIUM,
    level: CompressionPreset | None = None,
    target_bytes: int | None = None,
    output_dir: Path | str | None = None,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> BatchCompressionResult:
    """Compress one or more PDFs sequentially with per-file error isolation.

    Each input file is compressed into ``default_output_path(src, output_dir=...)``
    using atomic reservation (``reserve_output_path``) so duplicate filenames from
    different directories never overwrite each other (producing ``_compressed (1).pdf``).

    If an individual file is missing, encrypted, corrupted, or fails to write, its
    error is captured in ``BatchItemResult`` and processing continues with the
    remaining files. Cooperative cancellation cleans up the in-flight file's
    temporary data, preserves all previously completed outputs, and raises
    ``CancelledError``.

    Args:
        sources: Sequence of 1 or more input PDF paths.
        preset: Compression preset used when ``target_bytes`` is ``None``.
        level: Optional alias for ``preset``.
        target_bytes: Optional positive byte ceiling; when set, runs
            ``compress_to_target_size`` for each file instead of preset mode.
        output_dir: Optional destination directory for all outputs; defaults to
            each source file's own parent folder.
        progress: Optional ``progress(done, total)`` callback (monotonically non-decreasing).
        is_cancelled: Optional cooperative cancellation check.

    Returns:
        A ``BatchCompressionResult`` with per-file outcomes and aggregate statistics.

    Raises:
        InsufficientFilesError: ``sources`` is empty.
        InvalidTargetSizeError: ``target_bytes`` is provided and invalid.
        PdfWriteError: ``output_dir`` is provided and missing, not a folder, or unwritable.
        CancelledError: ``is_cancelled`` returned ``True``.
    """
    source_paths = [Path(src) for src in sources]
    if not source_paths:
        raise InsufficientFilesError(min_files=1)

    validated_target: int | None = None
    if target_bytes is not None:
        validated_target = validate_target_bytes(target_bytes, path=source_paths[0])

    resolved_output_dir: Path | None = None
    if output_dir is not None:
        resolved_output_dir = Path(output_dir)
        _validate_batch_output_dir(resolved_output_dir)

    effective_preset = level if level is not None else preset
    total_files = len(source_paths)
    batch_total = total_files * PROGRESS_UNITS_PER_FILE
    last_reported = -1

    def emit_progress(done: int) -> None:
        nonlocal last_reported
        clamped = max(0, min(batch_total, done))
        if clamped > last_reported:
            last_reported = clamped
            if progress is not None:
                progress(clamped, batch_total)

    if is_cancelled is not None and is_cancelled():
        raise CancelledError(source_paths[0])

    emit_progress(0)

    items: list[BatchItemResult] = []
    succeeded_count = 0
    skipped_count = 0
    failed_count = 0
    total_original_size = 0
    total_compressed_size = 0

    for idx, src_path in enumerate(source_paths):
        if is_cancelled is not None and is_cancelled():
            raise CancelledError(src_path)

        base_units = idx * PROGRESS_UNITS_PER_FILE

        def on_item_progress(
            item_done: int,
            item_total: int,
            _base: int = base_units,
        ) -> None:
            if item_total > 0:
                frac = min(1.0, max(0.0, item_done / item_total))
                emit_progress(_base + int(round(frac * PROGRESS_UNITS_PER_FILE)))

        desired_output = default_output_path(
            src_path,
            OUTPUT_TAG,
            output_dir=resolved_output_dir,
        )

        try:
            if validated_target is not None:
                t_res = compress_to_target_size(
                    src_path,
                    validated_target,
                    output=desired_output,
                    progress=on_item_progress,
                    is_cancelled=is_cancelled,
                )
                item = BatchItemResult(
                    source_path=src_path,
                    result=t_res.result,
                    target_result=t_res,
                )
            else:
                c_res = compress_pdf(
                    src_path,
                    preset=effective_preset,
                    output=desired_output,
                    progress=on_item_progress,
                    is_cancelled=is_cancelled,
                )
                item = BatchItemResult(
                    source_path=src_path,
                    result=c_res,
                )
        except CancelledError:
            raise
        except PdfToolkitError as exc:
            item = BatchItemResult(
                source_path=src_path,
                error=exc,
                error_message=str(exc),
            )

        items.append(item)
        if item.failed:
            failed_count += 1
        elif item.skipped:
            skipped_count += 1
            assert item.result is not None
            total_original_size += item.result.original_size
            total_compressed_size += item.result.compressed_size
        else:
            succeeded_count += 1
            assert item.result is not None
            total_original_size += item.result.original_size
            total_compressed_size += item.result.compressed_size

        emit_progress((idx + 1) * PROGRESS_UNITS_PER_FILE)

    return BatchCompressionResult(
        items=tuple(items),
        total_files=total_files,
        succeeded_count=succeeded_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        total_original_size=total_original_size,
        total_compressed_size=total_compressed_size,
    )

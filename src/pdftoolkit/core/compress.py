"""PDF compression by downsampling and re-encoding raster images.

Only image XObjects are touched; text and vector content streams are copied
unchanged. Structural optimization (unused resources, object streams, stream
compression) is applied when saving.

Effective image DPI is determined from the actual on-page placements parsed
from page and Form XObject content streams (CTM). For each unique image XObject,
``ref_dpi`` is the minimum DPI across all placements and both axes so that no
placement drops below the preset's target DPI. Images whose placement cannot
be determined from content streams are skipped (``placement_unknown``), as are
images also used by annotations, patterns, Type 3 glyphs or soft-mask groups
(``non_page_usage``).

Supports ``DeviceRGB``, ``DeviceGray``, and ``ICCBased`` (``N=1`` or ``N=3``,
preserving the original ``/ColorSpace`` entry), as well as soft-masked
(``/SMask``) images using premultiplied-alpha resampling to prevent
dark/bright halos along transparency edges. Low-color (``<= 256`` unique colors)
lossless raster streams (such as diagrams, charts, and UI screenshots) are
resampled losslessly into ``/FlateDecode`` rather than lossy JPEG to avoid
ringing artifacts and size inflation.

Unused resources are deliberately NOT pruned: images are rewritten in place, and
pruning can delete XObjects that Type 3 glyphs inherit from page resources.
"""

import io
import logging
import os
import re
import tempfile
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Protocol

import pikepdf
from PIL import Image

from pdftoolkit.core._io import read_bounded_xmp_bytes
from pdftoolkit.core.errors import (
    CancelledError,
    CorruptedPdfError,
    InvalidTargetSizeError,
    PdfAccessError,
    PdfWriteError,
)
from pdftoolkit.core.paths import (
    default_output_path,
    is_reserved_windows_name,
    reserve_output_path,
)
from pdftoolkit.core.placement import (
    MAX_FORM_DEPTH,
    ImagePlacement,
    collect_image_placements,
    collect_non_page_image_objgens,
    compute_ref_dpi,
    inherited_page_value,
)
from pdftoolkit.core.reader import open_pdf

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int], None]
CancelCheck = Callable[[], bool]

OUTPUT_TAG = "compressed"
SUPPORTED_BITS_PER_COMPONENT = 8
SCALE_PASSTHROUGH_THRESHOLD = 0.9
# Direct PDF color space names -> Pillow mode. ICCBased (N=1,3) is also supported.
SUPPORTED_COLOR_SPACES: dict[str, str] = {"/DeviceRGB": "RGB", "/DeviceGray": "L"}
UNSUPPORTED_FILTERS = frozenset({"/JBIG2Decode", "/CCITTFaxDecode", "/JPXDecode"})
LOSSLESS_IMAGE_FILTERS = frozenset(
    {
        "/FlateDecode",
        "/LZWDecode",
        "/RunLengthDecode",
        "/ASCIIHexDecode",
        "/ASCII85Decode",
    }
)
LOW_COLOR_MAX_UNIQUE = 256
FLATE_COMPRESS_LEVEL = 9
MIN_FLATE_DOWNSAMPLE_SAVINGS_BYTES = 256
# Pillow's default decompression-bomb threshold; guards memory against hostile PDFs.
MAX_IMAGE_PIXELS = 89_478_485
# Allowed decoded size of a Flate image stream relative to its declared pixel data
# (headroom covers PNG predictor bytes and harmless trailing garbage).
FLATE_EXPANSION_FACTOR = 2
FLATE_SLACK_BYTES = 1_048_576
FLATE_MIN_LIMIT_BYTES = 4 * 1024 * 1024
FLATE_CHUNK_BYTES = 1_048_576
MODE_COMPONENTS: dict[str, int] = {"RGB": 3, "L": 1}
# 5 attempts total (4 sleeps: 50ms, 100ms, 200ms, 400ms) for transient Windows file locks.
PERMISSION_RETRY_DELAYS_SEC = (0.05, 0.1, 0.2, 0.4)
MAX_SIGNATURE_TREE_DEPTH = 32
MAX_XMP_SCAN_BYTES = 1_048_576
_PDFA_PART_RE = re.compile(
    rb"""(?:<pdfaid:part\b[^>]*>\s*(\d+)\s*</pdfaid:part>|\bpdfaid:part\s*=\s*["']\s*(\d+)\s*["'])""",
    re.IGNORECASE,
)

# Ordered from highest quality to safe quality floor (never drops below 72 DPI / JPEG Q45).
MIN_TARGET_DPI = 72
MIN_TARGET_JPEG_QUALITY = 45
TARGET_SIZE_CANDIDATES: tuple[tuple[int, int], ...] = (
    (200, 85),
    (180, 80),
    (150, 75),
    (130, 70),
    (110, 65),
    (100, 60),
    (85, 52),
    (MIN_TARGET_DPI, MIN_TARGET_JPEG_QUALITY),
)
MAX_TARGET_SIZE_ATTEMPTS = 5


class _QualitySettings(Protocol):
    """Protocol shared by ``CompressionPreset`` and custom ``(target_dpi, jpeg_quality)`` pairs."""

    @property
    def target_dpi(self) -> int: ...

    @property
    def jpeg_quality(self) -> int: ...


@dataclass(frozen=True, slots=True)
class _CustomQuality:
    """Custom ``(target_dpi, jpeg_quality)`` pair for target-size search steps."""

    target_dpi: int
    jpeg_quality: int


class CompressionPreset(Enum):
    """Compression level: target DPI and JPEG quality for downsampled images."""

    LOW = (200, 85)  # high quality, modest size reduction
    MEDIUM = (150, 75)
    HIGH = (100, 60)  # smallest size

    def __init__(self, target_dpi: int, jpeg_quality: int) -> None:
        self.target_dpi = target_dpi
        self.jpeg_quality = jpeg_quality


@dataclass(frozen=True, slots=True)
class CompressionResult:
    """Outcome of ``compress_pdf``.

    Attributes:
        source_path: The input file (never modified).
        output_path: The written file, or ``None`` if ``already_optimized``.
        original_size: Input size in bytes.
        compressed_size: Output size in bytes; equals ``original_size`` when
            ``already_optimized`` (no file was written).
        images_processed: Images downsampled and re-encoded.
        images_skipped: Unsupported images left untouched (matte/shared/unsupported
            SMask, explicit/color-key masks, 1-bit, JBIG2/CCITT/JPX, Indexed,
            CMYK, unknown color spaces, decode arrays, unknown placement, ...).
        images_unchanged: Supported images kept as-is because they were already
            at or below the target DPI or re-encoding would not make them smaller.
        already_optimized: The result would not be smaller than the input, so no
            output file was produced.
        skip_reasons: Counts of skipped images keyed by reason (e.g.
            ``"smask_matte"``, ``"smask_in_data"``, ``"smask_unsupported"``,
            ``"smask_shared"``, ``"mask"``, ``"imagemask"``, ``"1bit"``,
            ``"jbig2"``, ``"ccitt"``, ``"indexed"``, ``"cmyk"``,
            ``"unknown_colorspace"``, ``"decode_array"``, ``"placement_unknown"``,
            ``"non_page_usage"``, ``"invalid_dimensions"``, ``"decode_error"``).
        unchanged_reasons: Counts of unchanged images keyed by reason
            (``"dpi_below_target"``, ``"not_smaller"``).
        has_digital_signature: ``True`` if the source PDF contains a digital signature.
        encryption_removed: ``True`` if the source PDF had owner-password encryption
            (empty user password) that is not preserved in the output copy.
        is_pdfa: ``True`` if XMP metadata declares a PDF/A conformance part.
    """

    source_path: Path
    output_path: Path | None
    original_size: int
    compressed_size: int
    images_processed: int
    images_skipped: int
    images_unchanged: int
    already_optimized: bool
    skip_reasons: dict[str, int] = field(default_factory=dict)
    unchanged_reasons: dict[str, int] = field(default_factory=dict)
    has_digital_signature: bool = False
    encryption_removed: bool = False
    is_pdfa: bool = False

    @property
    def skipped(self) -> bool:
        """Alias for ``already_optimized`` (``True`` when no output file was written)."""
        return self.already_optimized

    @property
    def savings_percent(self) -> float:
        """Size reduction in percent (0.0 when nothing was saved)."""
        if self.already_optimized or self.original_size <= 0:
            return 0.0
        return round((1 - self.compressed_size / self.original_size) * 100, 1)


@dataclass(frozen=True, slots=True)
class TargetSizeResult:
    """Outcome of ``compress_to_target_size``.

    Attributes:
        result: Underlying ``CompressionResult`` for the winning or skipped run.
        target_bytes: Requested maximum output size in bytes.
        target_met: ``True`` if the source was already ``<= target_bytes`` or the
            written output achieved ``compressed_size <= target_bytes``.
        already_under_target: ``True`` when ``original_size <= target_bytes`` (no file
            was written and ``attempts == 0``).
        attempts: Number of candidate compression passes executed (``0..5``).
        chosen_dpi: Winning target DPI if an output file was written, else ``None``.
        chosen_quality: Winning JPEG quality if an output file was written, else ``None``.
    """

    result: CompressionResult
    target_bytes: int
    target_met: bool
    already_under_target: bool
    attempts: int
    chosen_dpi: int | None
    chosen_quality: int | None


class _Outcome(Enum):
    PROCESSED = auto()
    SKIPPED = auto()
    UNCHANGED = auto()


@dataclass
class _ImageTarget:
    """A unique image XObject and all of its on-page placements."""

    stream: pikepdf.Stream
    placements: list[ImagePlacement] = field(default_factory=list)
    smask_shared: bool = False
    non_page_usage: bool = False


@dataclass
class _Counters:
    processed: int = 0
    skipped: int = 0
    unchanged: int = 0
    skip_reasons: dict[str, int] = field(default_factory=dict)
    unchanged_reasons: dict[str, int] = field(default_factory=dict)

    def add(self, outcome: _Outcome, reason: str | None = None) -> None:
        if outcome is _Outcome.PROCESSED:
            self.processed += 1
        elif outcome is _Outcome.SKIPPED:
            self.skipped += 1
            if reason:
                self.skip_reasons[reason] = self.skip_reasons.get(reason, 0) + 1
        else:
            self.unchanged += 1
            if reason:
                self.unchanged_reasons[reason] = self.unchanged_reasons.get(reason, 0) + 1


def _resolve_desired_output(source_path: Path, output: Path | str | None) -> Path:
    """Return desired output path, or ``<stem>_compressed.pdf`` when ``src == output``."""
    if output is None:
        return default_output_path(source_path, OUTPUT_TAG)
    candidate = Path(output)
    try:
        if candidate.exists() and os.path.samefile(source_path, candidate):
            return default_output_path(source_path, OUTPUT_TAG)
    except OSError:
        pass
    try:
        if candidate.resolve() == source_path.resolve():
            return default_output_path(source_path, OUTPUT_TAG)
    except OSError:
        pass
    return candidate


@dataclass
class _StagedCompression:
    """Staged temporary file and metadata produced by a single compression pass."""

    temp_path: Path
    original_size: int
    compressed_size: int
    counters: _Counters
    has_digital_signature: bool
    encryption_removed: bool
    is_pdfa: bool
    total_steps: int


def validate_target_bytes(target_bytes: object, *, path: Path = Path()) -> int:
    """Validate that ``target_bytes`` is a positive ``int`` (excluding ``bool``)."""
    if isinstance(target_bytes, bool) or not isinstance(target_bytes, int) or target_bytes <= 0:
        raise InvalidTargetSizeError(
            f"Target size must be a positive integer number of bytes, got {target_bytes!r}",
            path=path,
        )
    return target_bytes


def _compress_to_staged_temp(
    source_path: Path,
    desired_output: Path,
    settings: _QualitySettings,
    *,
    report: Callable[[int, int], None],
    check_cancelled: Callable[[], None],
) -> _StagedCompression:
    """Run one compression pass into a temporary file next to ``desired_output``."""
    temp_path: Path | None = None
    try:
        with open_pdf(source_path) as pdf:
            original_size = _file_size(source_path)
            check_cancelled()
            # Create and verify writable temp file BEFORE processing any images.
            temp_path = _create_temp_file(desired_output)
            try:
                encryption_removed = bool(pdf.is_encrypted)
                has_digital_signature = _has_digital_signature(pdf)
                pdfa_part = _detect_pdfa_part(pdf)
                is_pdfa = pdfa_part is not None

                targets = _collect_images(pdf, check_cancelled=check_cancelled)
                total_steps = len(targets) + 1  # +1 for saving
                report(0, total_steps)

                counters = _Counters()
                target: _ImageTarget | None = None
                for done, target in enumerate(targets, start=1):
                    check_cancelled()
                    outcome, reason = _process_image(target, settings)
                    counters.add(outcome, reason)
                    report(done, total_steps)

                # Release local pikepdf Stream/Object references before closing the PDF.
                target = None
                del targets

                check_cancelled()
                _save(
                    pdf,
                    temp_path,
                    desired_output,
                    preserve_object_streams=(pdfa_part == 1),
                )
            except pikepdf.PdfError as exc:
                raise CorruptedPdfError(source_path) from exc

        compressed_size = _file_size(temp_path, desired_output)
        staged = _StagedCompression(
            temp_path=temp_path,
            original_size=original_size,
            compressed_size=compressed_size,
            counters=counters,
            has_digital_signature=has_digital_signature,
            encryption_removed=encryption_removed,
            is_pdfa=is_pdfa,
            total_steps=total_steps,
        )
        temp_path = None
        return staged
    finally:
        if temp_path is not None:
            _remove_file(temp_path)


def _build_compression_result(
    source_path: Path,
    staged: _StagedCompression,
    *,
    output_path: Path | None,
) -> CompressionResult:
    already_optimized = output_path is None
    return CompressionResult(
        source_path=source_path,
        output_path=output_path,
        original_size=staged.original_size,
        compressed_size=staged.original_size if already_optimized else staged.compressed_size,
        images_processed=staged.counters.processed,
        images_skipped=staged.counters.skipped,
        images_unchanged=staged.counters.unchanged,
        already_optimized=already_optimized,
        skip_reasons=dict(staged.counters.skip_reasons),
        unchanged_reasons=dict(staged.counters.unchanged_reasons),
        has_digital_signature=staged.has_digital_signature,
        encryption_removed=staged.encryption_removed,
        is_pdfa=staged.is_pdfa,
    )


def compress_pdf(
    source: Path | str,
    preset: CompressionPreset = CompressionPreset.MEDIUM,
    output: Path | str | None = None,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> CompressionResult:
    """Compress a PDF into a new file by downsampling oversized images.

    The source file is never modified. The output is first written to a
    temporary file in the target folder and then moved into place; an existing
    file is never overwritten (a ``" (N)"`` suffix is added instead).

    Effective image DPI is computed from the actual on-page CTM placements.
    For each unique image XObject, ``ref_dpi`` is the minimum DPI across all
    placements and both axes. If ``preset.target_dpi / ref_dpi > 0.9``, the
    image is left untouched (``dpi_below_target``). Images without any known
    placement are skipped with ``placement_unknown``.

    Args:
        source: The PDF to compress.
        preset: Target DPI / JPEG quality.
        output: Desired output path. Defaults to ``<stem>_compressed.pdf`` next
            to ``source``. If taken, a numbered variant is used.
        progress: Called as ``progress(done, total)``; ``done == total`` at the end.
        is_cancelled: Polled between steps; returning ``True`` aborts the operation.

    Returns:
        A ``CompressionResult``. If the result would not be smaller than the
        source, no file is written and ``already_optimized`` is ``True``.

    Raises:
        PdfNotFoundError, PdfAccessError: The source cannot be read.
        EncryptedPdfError: The source is password protected.
        CorruptedPdfError: The source is invalid or damaged.
        PdfWriteError: The output cannot be written (permissions, disk full, ...).
        CancelledError: ``is_cancelled`` returned ``True``; no output was produced.
    """
    source_path = Path(source)
    desired_output = _resolve_desired_output(source_path, output)

    def report(done: int, total: int) -> None:
        if progress is not None:
            progress(done, total)

    def check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            raise CancelledError(source_path)

    staged = _compress_to_staged_temp(
        source_path,
        desired_output,
        preset,
        report=report,
        check_cancelled=check_cancelled,
    )
    temp_path: Path | None = staged.temp_path
    try:
        if staged.compressed_size >= staged.original_size:
            report(staged.total_steps, staged.total_steps)
            return _build_compression_result(source_path, staged, output_path=None)

        check_cancelled()
        final_path = _move_into_place(temp_path, desired_output)
        temp_path = None
        report(staged.total_steps, staged.total_steps)
        return _build_compression_result(source_path, staged, output_path=final_path)
    finally:
        if temp_path is not None:
            _remove_file(temp_path)


def compress_to_target_size(
    source: Path | str,
    target_bytes: int,
    *,
    output: Path | str | None = None,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> TargetSizeResult:
    """Compress ``source`` to fit within ``target_bytes`` at the highest possible quality.

    Uses bounded binary search (at most ``MAX_TARGET_SIZE_ATTEMPTS`` passes) over
    ``TARGET_SIZE_CANDIDATES`` down to the ``72 DPI / JPEG Q45`` quality floor.
    Intermediate candidates are written to temporary staging files and cleaned up
    automatically; the final destination path is reserved and written atomically
    only once the winning candidate is determined.

    Args:
        source: Source PDF path (never modified).
        target_bytes: Positive integer byte ceiling.
        output: Optional desired output path; defaults to ``<stem>_compressed.pdf``.
        progress: Optional ``progress(done, total)`` callback (monotonically non-decreasing).
        is_cancelled: Optional cooperative cancellation check.

    Returns:
        A ``TargetSizeResult`` describing whether ``target_bytes`` was met, how many
        attempts ran, the chosen ``(dpi, quality)``, and the ``CompressionResult``.

    Raises:
        InvalidTargetSizeError: ``target_bytes`` is not a positive ``int`` (or is ``bool``).
        PdfNotFoundError, PdfAccessError: The source cannot be read.
        EncryptedPdfError: The source requires a user password.
        CorruptedPdfError: The source is not a valid PDF.
        PdfWriteError: The target folder or output path cannot be written.
        CancelledError: ``is_cancelled`` returned ``True``; all staged files were removed.
    """
    source_path = Path(source)
    validated_target = validate_target_bytes(target_bytes, path=source_path)
    desired_output = _resolve_desired_output(source_path, output)

    if is_reserved_windows_name(desired_output):
        raise PdfWriteError(desired_output)

    progress_total = 100
    last_progress = -1

    def emit_progress(done: int) -> None:
        nonlocal last_progress
        clamped = max(0, min(progress_total, done))
        if clamped > last_progress:
            last_progress = clamped
            if progress is not None:
                progress(clamped, progress_total)

    def check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            raise CancelledError(source_path)

    check_cancelled()
    with open_pdf(source_path) as pdf:
        original_size = _file_size(source_path)
        encryption_removed = bool(pdf.is_encrypted)
        has_digital_signature = _has_digital_signature(pdf)
        is_pdfa = _detect_pdfa_part(pdf) is not None

    if original_size <= validated_target:
        emit_progress(0)
        emit_progress(progress_total)
        skipped_result = CompressionResult(
            source_path=source_path,
            output_path=None,
            original_size=original_size,
            compressed_size=original_size,
            images_processed=0,
            images_skipped=0,
            images_unchanged=0,
            already_optimized=True,
            has_digital_signature=has_digital_signature,
            encryption_removed=encryption_removed,
            is_pdfa=is_pdfa,
        )
        return TargetSizeResult(
            result=skipped_result,
            target_bytes=validated_target,
            target_met=True,
            already_under_target=True,
            attempts=0,
            chosen_dpi=None,
            chosen_quality=None,
        )

    emit_progress(0)
    candidates = TARGET_SIZE_CANDIDATES
    lo = 0
    hi = len(candidates) - 1
    attempts = 0

    # Track staged temporary files by candidate index so ``finally`` always cleans them up.
    staged_by_idx: dict[int, _StagedCompression] = {}
    best_meeting_idx: int | None = None
    smallest_idx: int | None = None

    def prune_dominated_staged() -> None:
        keep = {idx for idx in (best_meeting_idx, smallest_idx) if idx is not None}
        for idx in list(staged_by_idx):
            if idx not in keep:
                old = staged_by_idx.pop(idx)
                _remove_file(old.temp_path)

    try:
        while lo <= hi and attempts < MAX_TARGET_SIZE_ATTEMPTS:
            check_cancelled()
            mid = (lo + hi) // 2
            dpi, quality = candidates[mid]
            attempt_index = attempts
            attempts += 1

            band_start = (attempt_index * 95) // MAX_TARGET_SIZE_ATTEMPTS
            band_end = ((attempt_index + 1) * 95) // MAX_TARGET_SIZE_ATTEMPTS

            def on_step_progress(
                step_done: int,
                step_total: int,
                _start: int = band_start,
                _span: int = band_end - band_start,
            ) -> None:
                if step_total > 0:
                    frac = min(1.0, max(0.0, step_done / step_total))
                    emit_progress(_start + int(round(frac * _span)))

            staged = _compress_to_staged_temp(
                source_path,
                desired_output,
                _CustomQuality(target_dpi=dpi, jpeg_quality=quality),
                report=on_step_progress,
                check_cancelled=check_cancelled,
            )
            staged_by_idx[mid] = staged

            if smallest_idx is None:
                smallest_idx = mid
            else:
                prev_smallest = staged_by_idx[smallest_idx]
                if (staged.compressed_size, mid) < (prev_smallest.compressed_size, smallest_idx):
                    smallest_idx = mid

            if staged.compressed_size <= validated_target:
                if best_meeting_idx is None or mid < best_meeting_idx:
                    best_meeting_idx = mid
                hi = mid - 1  # search higher quality (lower index)
            else:
                lo = mid + 1  # search stronger compression (higher index)

            prune_dominated_staged()

        check_cancelled()

        if best_meeting_idx is not None:
            winner = staged_by_idx[best_meeting_idx]
            chosen_dpi, chosen_quality = candidates[best_meeting_idx]
            final_path = _move_into_place(winner.temp_path, desired_output)
            del staged_by_idx[best_meeting_idx]
            emit_progress(progress_total)
            return TargetSizeResult(
                result=_build_compression_result(source_path, winner, output_path=final_path),
                target_bytes=validated_target,
                target_met=True,
                already_under_target=False,
                attempts=attempts,
                chosen_dpi=chosen_dpi,
                chosen_quality=chosen_quality,
            )

        assert smallest_idx is not None
        best_effort = staged_by_idx[smallest_idx]
        if best_effort.compressed_size < best_effort.original_size:
            chosen_dpi, chosen_quality = candidates[smallest_idx]
            final_path = _move_into_place(best_effort.temp_path, desired_output)
            del staged_by_idx[smallest_idx]
            emit_progress(progress_total)
            return TargetSizeResult(
                result=_build_compression_result(source_path, best_effort, output_path=final_path),
                target_bytes=validated_target,
                target_met=False,
                already_under_target=False,
                attempts=attempts,
                chosen_dpi=chosen_dpi,
                chosen_quality=chosen_quality,
            )

        emit_progress(progress_total)
        return TargetSizeResult(
            result=_build_compression_result(source_path, best_effort, output_path=None),
            target_bytes=validated_target,
            target_met=False,
            already_under_target=False,
            attempts=attempts,
            chosen_dpi=None,
            chosen_quality=None,
        )
    finally:
        for leftover in staged_by_idx.values():
            _remove_file(leftover.temp_path)


# --- document integrity inspection -----------------------------------------------


def _is_signature_dict(obj: pikepdf.Object | None) -> bool:
    if not isinstance(obj, pikepdf.Dictionary):
        return False
    if (
        obj.get("/FT") == pikepdf.Name.Sig
        or obj.get("/Type") == pikepdf.Name.Sig
        or "/ByteRange" in obj
    ):
        return True
    val = obj.get("/V")
    return isinstance(val, pikepdf.Dictionary) and (
        val.get("/Type") == pikepdf.Name.Sig or "/ByteRange" in val
    )


def _scan_signature_nodes(
    nodes: pikepdf.Object | None,
    visited: set[tuple[int, int]],
    depth: int = 0,
) -> bool:
    if depth > MAX_SIGNATURE_TREE_DEPTH or not isinstance(nodes, pikepdf.Array):
        return False
    for node in nodes:
        if not isinstance(node, pikepdf.Dictionary):
            continue
        key = node.objgen
        if key != (0, 0):
            if key in visited:
                continue
            visited.add(key)
        if _is_signature_dict(node):
            return True
        if _scan_signature_nodes(node.get("/Kids"), visited, depth + 1):
            return True
    return False


def _has_digital_signature(pdf: pikepdf.Pdf) -> bool:
    """Return ``True`` if AcroForm fields or page annotations contain a digital signature."""
    visited: set[tuple[int, int]] = set()
    root = pdf.Root
    if isinstance(root, pikepdf.Dictionary):
        acroform = root.get("/AcroForm")
        if isinstance(acroform, pikepdf.Dictionary) and _scan_signature_nodes(
            acroform.get("/Fields"), visited
        ):
            return True
        perms = root.get("/Perms")
        if isinstance(perms, pikepdf.Dictionary) and any(
            _is_signature_dict(perm_entry) for _, perm_entry in perms.items()
        ):
            return True
    return any(_scan_signature_nodes(page.obj.get("/Annots"), visited) for page in pdf.pages)


def _detect_pdfa_part(pdf: pikepdf.Pdf) -> int | None:
    """Return the declared ``pdfaid:part`` integer from ``/Root /Metadata``, or ``None``."""
    root = pdf.Root
    if not isinstance(root, pikepdf.Dictionary):
        return None
    metadata = root.get("/Metadata")
    if not isinstance(metadata, pikepdf.Stream):
        return None
    raw_xmp = read_bounded_xmp_bytes(metadata)
    if raw_xmp is None:
        return None
    match = _PDFA_PART_RE.search(raw_xmp)
    if match is None:
        return None
    part_bytes = match.group(1) or match.group(2)
    try:
        return int(part_bytes)
    except (TypeError, ValueError):
        return None


# --- image discovery -------------------------------------------------------------


def _collect_images(
    pdf: pikepdf.Pdf,
    check_cancelled: Callable[[], None] | None = None,
) -> list[_ImageTarget]:
    """Return each unique image XObject once, paired with all of its CTM placements."""
    if check_cancelled is not None:
        check_cancelled()
    placements_by_objgen = collect_image_placements(pdf)
    targets: dict[tuple[int, int], _ImageTarget] = {}
    for page in pdf.pages:
        if check_cancelled is not None:
            check_cancelled()
        resources = inherited_page_value(page.obj, "/Resources")
        _collect_from_resources(resources, placements_by_objgen, targets, visited_forms=set())

    if check_cancelled is not None:
        check_cancelled()

    # Detect SMask objects referenced by more than one image XObject.
    smask_ref_counts: dict[tuple[int, int], int] = {}
    for target in targets.values():
        smask = target.stream.get("/SMask")
        if isinstance(smask, pikepdf.Stream):
            sm_key = smask.objgen
            smask_ref_counts[sm_key] = smask_ref_counts.get(sm_key, 0) + 1

    for target in targets.values():
        smask = target.stream.get("/SMask")
        if isinstance(smask, pikepdf.Stream) and smask_ref_counts.get(smask.objgen, 0) > 1:
            target.smask_shared = True

    non_page_objgens = collect_non_page_image_objgens(pdf)
    if check_cancelled is not None:
        check_cancelled()
    for key, target in targets.items():
        target.non_page_usage = key in non_page_objgens

    return list(targets.values())


def _collect_from_resources(
    resources: pikepdf.Object | None,
    placements_by_objgen: dict[tuple[int, int], list[ImagePlacement]],
    targets: dict[tuple[int, int], _ImageTarget],
    visited_forms: set[tuple[int, int]],
    depth: int = 0,
) -> None:
    if depth > MAX_FORM_DEPTH or not isinstance(resources, pikepdf.Dictionary):
        return
    xobjects = resources.get("/XObject")
    if not isinstance(xobjects, pikepdf.Dictionary):
        return
    for _, xobject in xobjects.items():
        if not isinstance(xobject, pikepdf.Stream):
            continue
        key = xobject.objgen
        subtype = xobject.get("/Subtype")
        if subtype == pikepdf.Name.Image:
            if key not in targets:
                targets[key] = _ImageTarget(
                    stream=xobject,
                    placements=list(placements_by_objgen.get(key, ())),
                )
        elif subtype == pikepdf.Name.Form and key not in visited_forms:
            if key != (0, 0):
                visited_forms.add(key)  # guards against self-referencing forms
            _collect_from_resources(
                xobject.get("/Resources"),
                placements_by_objgen,
                targets,
                visited_forms,
                depth=depth + 1,
            )


# --- color space & skip reason analysis ---------------------------------------------


def _resolve_color_mode(color_space: pikepdf.Object | None) -> tuple[str | None, str | None]:
    """Return ``(pil_mode, skip_reason)`` for a PDF ``/ColorSpace`` entry.

    Supported:
        - ``/DeviceRGB`` -> ``("RGB", None)``
        - ``/DeviceGray`` -> ``("L", None)``
        - ``[/ICCBased, stream]`` with ``/N == 1`` -> ``("L", None)``
        - ``[/ICCBased, stream]`` with ``/N == 3`` -> ``("RGB", None)``
    Unsupported:
        - ``/DeviceCMYK``, ``[/DeviceCMYK ...]``, or ``ICCBased`` with ``/N == 4`` -> ``"cmyk"``
        - ``/Indexed`` or ``[/Indexed ...]`` -> ``"indexed"``
        - Anything else -> ``"unknown_colorspace"``
    """
    if isinstance(color_space, pikepdf.Name):
        cs_name = str(color_space)
        if cs_name in SUPPORTED_COLOR_SPACES:
            return SUPPORTED_COLOR_SPACES[cs_name], None
        if cs_name == "/DeviceCMYK":
            return None, "cmyk"
        if cs_name == "/Indexed":
            return None, "indexed"
        return None, "unknown_colorspace"

    if isinstance(color_space, pikepdf.Array) and len(color_space) > 0:
        first = str(color_space[0])
        if first == "/ICCBased" and len(color_space) >= 2:
            profile = color_space[1]
            if isinstance(profile, (pikepdf.Stream, pikepdf.Dictionary)):
                try:
                    n_components = int(profile.get("/N", 0))
                except (TypeError, ValueError):
                    n_components = 0
                if n_components == 1:
                    return "L", None
                if n_components == 3:
                    return "RGB", None
                if n_components == 4:
                    return None, "cmyk"
            return None, "unknown_colorspace"
        if first == "/Indexed":
            return None, "indexed"
        if first == "/DeviceCMYK":
            return None, "cmyk"

    return None, "unknown_colorspace"


def _check_smask_skip_reason(smask_obj: pikepdf.Object, smask_shared: bool) -> str | None:
    """Validate an ``/SMask`` object; return a skip reason or ``None`` if processable."""
    if not isinstance(smask_obj, pikepdf.Stream):
        return "smask_unsupported"
    if "/Matte" in smask_obj:
        return "smask_matte"
    if smask_shared:
        return "smask_shared"
    if (
        "/SMask" in smask_obj
        or "/Mask" in smask_obj
        or "/SMaskInData" in smask_obj
        or bool(smask_obj.get("/ImageMask", False))
        or "/Decode" in smask_obj
    ):
        return "smask_unsupported"
    smask_filters = _filter_names(smask_obj)
    if any(name in UNSUPPORTED_FILTERS for name in smask_filters):
        return "smask_unsupported"
    try:
        bits = int(smask_obj.get("/BitsPerComponent", 0))
        width, height = int(smask_obj.Width), int(smask_obj.Height)
    except (AttributeError, TypeError, ValueError):
        return "smask_unsupported"
    if bits != SUPPORTED_BITS_PER_COMPONENT:
        return "smask_unsupported"
    if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
        return "smask_unsupported"
    smask_mode, _ = _resolve_color_mode(smask_obj.get("/ColorSpace"))
    if smask_mode != "L":
        return "smask_unsupported"
    return None


def _skip_reason(stream: pikepdf.Stream, smask_shared: bool = False) -> str | None:
    """Return why an image must not be touched, or ``None`` if it is supported."""
    if bool(stream.get("/ImageMask", False)):
        return "imagemask"
    if "/SMaskInData" in stream:
        return "smask_in_data"
    if "/Mask" in stream:
        return "mask"
    filters = _filter_names(stream)
    if "/JBIG2Decode" in filters:
        return "jbig2"
    if "/CCITTFaxDecode" in filters:
        return "ccitt"
    if any(name in UNSUPPORTED_FILTERS for name in filters):
        return "unsupported_filter"
    try:
        bits = int(stream.get("/BitsPerComponent", 0))
    except (TypeError, ValueError):
        bits = 0
    if bits == 1:
        return "1bit"
    _, cs_skip = _resolve_color_mode(stream.get("/ColorSpace"))
    if cs_skip is not None:
        return cs_skip
    if "/Decode" in stream:
        return "decode_array"
    try:
        width, height = int(stream.Width), int(stream.Height)
    except (AttributeError, TypeError, ValueError):
        return "invalid_image"
    if bits != SUPPORTED_BITS_PER_COMPONENT:
        return "unsupported_bit_depth"
    if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
        return "invalid_dimensions"
    if "/SMask" in stream:
        return _check_smask_skip_reason(stream["/SMask"], smask_shared)
    return None


def _filter_names(stream: pikepdf.Stream) -> list[str]:
    filters = stream.get("/Filter")
    if filters is None:
        return []
    if isinstance(filters, pikepdf.Array):
        return [str(name) for name in filters]
    return [str(filters)]


def _is_lossless_stream(stream: pikepdf.Stream) -> bool:
    """Return ``True`` if ``stream`` is unfiltered or uses only lossless filters."""
    filters = _filter_names(stream)
    return not filters or all(name in LOSSLESS_IMAGE_FILTERS for name in filters)


def _is_low_color_image(image: Image.Image) -> bool:
    """Return ``True`` if ``image`` has at most ``LOW_COLOR_MAX_UNIQUE`` distinct colors."""
    return image.getcolors(maxcolors=LOW_COLOR_MAX_UNIQUE) is not None


def _lossless_downsample_saves_enough(
    stream: pikepdf.Stream,
    orig_bytes: int,
    new_bytes: int,
) -> bool:
    """Guard against churning already-tiny Flate streams or growing low-color streams."""
    if new_bytes >= orig_bytes:
        return False
    if "/FlateDecode" in _filter_names(stream):
        return (orig_bytes - new_bytes) >= MIN_FLATE_DOWNSAMPLE_SAVINGS_BYTES
    return True


# --- per-image processing -----------------------------------------------------------


def _process_image(target: _ImageTarget, preset: _QualitySettings) -> tuple[_Outcome, str | None]:
    stream = target.stream
    reason = _skip_reason(stream, smask_shared=target.smask_shared)
    if reason is not None:
        logger.debug("Skipping image %s: %s", stream.objgen, reason)
        return _Outcome.SKIPPED, reason

    if target.non_page_usage:
        logger.debug("Skipping image %s: non_page_usage", stream.objgen)
        return _Outcome.SKIPPED, "non_page_usage"

    ref_dpi = compute_ref_dpi(target.placements)
    if ref_dpi is None or ref_dpi <= 0:
        logger.debug("Skipping image %s: placement_unknown", stream.objgen)
        return _Outcome.SKIPPED, "placement_unknown"

    width, height = int(stream.Width), int(stream.Height)
    mode, _ = _resolve_color_mode(stream.get("/ColorSpace"))
    assert mode is not None
    lossless_source = _is_lossless_stream(stream)

    scale = preset.target_dpi / ref_dpi
    if scale > SCALE_PASSTHROUGH_THRESHOLD:
        if not lossless_source:
            return _Outcome.UNCHANGED, "dpi_below_target"
        if "/SMask" in stream:
            smask = stream["/SMask"]
            assert isinstance(smask, pikepdf.Stream)
            return _recompress_low_dpi_smask_if_smaller(stream, smask, mode, (width, height))
        return _recompress_low_dpi_flate_if_smaller(stream, mode, (width, height))

    new_size = (max(1, round(width * scale)), max(1, round(height * scale)))

    if "/SMask" in stream:
        smask = stream["/SMask"]
        assert isinstance(smask, pikepdf.Stream)
        return _process_smask_image(
            stream,
            smask,
            mode,
            (width, height),
            new_size,
            preset,
            lossless_source=lossless_source,
        )

    if _flate_payload_too_large(stream, width * height * MODE_COMPONENTS[mode]):
        logger.debug("Skipping image %s: Flate payload too large", stream.objgen)
        return _Outcome.SKIPPED, "decode_error"

    try:
        image = pikepdf.PdfImage(stream).as_pil_image(apply_mask=False)
        if _actual_dimensions_invalid(image, (width, height)):
            logger.debug("Skipping image %s: decoded size %s", stream.objgen, image.size)
            return _Outcome.SKIPPED, "invalid_dimensions"
        if image.mode != mode:
            image = image.convert(mode)
        use_lossless_flate = lossless_source and _is_low_color_image(image)
        if use_lossless_flate:
            encoded = _encode_flate(image.resize(new_size, Image.Resampling.BOX))
        else:
            encoded = _encode_jpeg(image.resize(new_size, Image.Resampling.LANCZOS), preset)
    except _DECODE_ERRORS as exc:
        logger.debug("Skipping image %s: cannot decode (%s)", stream.objgen, exc)
        return _Outcome.SKIPPED, "decode_error"

    orig_len = len(stream.read_raw_bytes())
    if use_lossless_flate:
        if not _lossless_downsample_saves_enough(stream, orig_len, len(encoded)):
            return _Outcome.UNCHANGED, "not_smaller"
        _replace_flate_image_data(stream, encoded, new_size)
        return _Outcome.PROCESSED, None

    if len(encoded) >= orig_len:
        return _Outcome.UNCHANGED, "not_smaller"  # per-image rule: keep original if not smaller

    _replace_image_data(stream, encoded, new_size)
    return _Outcome.PROCESSED, None


def _recompress_low_dpi_flate_if_smaller(
    stream: pikepdf.Stream,
    mode: str,
    orig_size: tuple[int, int],
) -> tuple[_Outcome, str | None]:
    """Losslessly recompress an at/below-target-DPI low-color stream without resizing."""
    width, height = orig_size
    if _flate_payload_too_large(stream, width * height * MODE_COMPONENTS[mode]):
        logger.debug("Skipping image %s: Flate payload too large", stream.objgen)
        return _Outcome.SKIPPED, "decode_error"

    try:
        image = pikepdf.PdfImage(stream).as_pil_image(apply_mask=False)
        if _actual_dimensions_invalid(image, orig_size):
            logger.debug("Skipping image %s: decoded size %s", stream.objgen, image.size)
            return _Outcome.SKIPPED, "invalid_dimensions"
        if image.mode != mode:
            image = image.convert(mode)
        if not _is_low_color_image(image):
            return _Outcome.UNCHANGED, "dpi_below_target"
        encoded = _encode_flate(image)
    except _DECODE_ERRORS as exc:
        logger.debug("Skipping image %s: cannot decode (%s)", stream.objgen, exc)
        return _Outcome.SKIPPED, "decode_error"

    if len(encoded) >= len(stream.read_raw_bytes()):
        return _Outcome.UNCHANGED, "dpi_below_target"

    _replace_flate_image_data(stream, encoded, orig_size)
    return _Outcome.PROCESSED, None


def _recompress_low_dpi_smask_if_smaller(
    stream: pikepdf.Stream,
    smask: pikepdf.Stream,
    mode: str,
    orig_size: tuple[int, int],
) -> tuple[_Outcome, str | None]:
    """Losslessly recompress an at/below-target-DPI low-color SMask image without resizing."""
    mask_size = (int(smask.Width), int(smask.Height))
    if _flate_payload_too_large(
        stream, orig_size[0] * orig_size[1] * MODE_COMPONENTS[mode]
    ) or _flate_payload_too_large(smask, mask_size[0] * mask_size[1]):
        logger.debug("Skipping SMask image %s: Flate payload too large", stream.objgen)
        return _Outcome.SKIPPED, "decode_error"

    try:
        main_img = pikepdf.PdfImage(stream).as_pil_image(apply_mask=False)
        if _actual_dimensions_invalid(main_img, orig_size):
            logger.debug("Skipping SMask image %s: decoded size %s", stream.objgen, main_img.size)
            return _Outcome.SKIPPED, "invalid_dimensions"
        mask_img = pikepdf.PdfImage(smask).as_pil_image(apply_mask=False)
        if _actual_dimensions_invalid(mask_img, mask_size):
            logger.debug("Skipping SMask image %s: mask size %s", stream.objgen, mask_img.size)
            return _Outcome.SKIPPED, "invalid_dimensions"
        if main_img.mode != mode:
            main_img = main_img.convert(mode)
        if mask_img.mode != "L":
            mask_img = mask_img.convert("L")
        if not _is_low_color_image(main_img):
            return _Outcome.UNCHANGED, "dpi_below_target"
        encoded_main = _encode_flate(main_img)
        encoded_mask = _encode_flate(mask_img)
    except _DECODE_ERRORS as exc:
        logger.debug("Skipping SMask image %s: cannot decode (%s)", stream.objgen, exc)
        return _Outcome.SKIPPED, "decode_error"

    orig_total = len(stream.read_raw_bytes()) + len(smask.read_raw_bytes())
    if len(encoded_main) + len(encoded_mask) >= orig_total:
        return _Outcome.UNCHANGED, "dpi_below_target"

    _replace_flate_image_data(stream, encoded_main, orig_size)
    _replace_smask_data(smask, encoded_mask, mask_size)
    return _Outcome.PROCESSED, None


def _process_smask_image(
    stream: pikepdf.Stream,
    smask: pikepdf.Stream,
    mode: str,
    orig_size: tuple[int, int],
    new_size: tuple[int, int],
    preset: _QualitySettings,
    *,
    lossless_source: bool = False,
) -> tuple[_Outcome, str | None]:
    """Downsample a base image and its soft mask together in premultiplied alpha space."""
    mask_size = (int(smask.Width), int(smask.Height))
    if _flate_payload_too_large(
        stream, orig_size[0] * orig_size[1] * MODE_COMPONENTS[mode]
    ) or _flate_payload_too_large(smask, mask_size[0] * mask_size[1]):
        logger.debug("Skipping SMask image %s: Flate payload too large", stream.objgen)
        return _Outcome.SKIPPED, "decode_error"

    try:
        main_img = pikepdf.PdfImage(stream).as_pil_image(apply_mask=False)
        if _actual_dimensions_invalid(main_img, orig_size):
            logger.debug("Skipping SMask image %s: decoded size %s", stream.objgen, main_img.size)
            return _Outcome.SKIPPED, "invalid_dimensions"
        mask_img = pikepdf.PdfImage(smask).as_pil_image(apply_mask=False)
        if _actual_dimensions_invalid(mask_img, mask_size):
            logger.debug("Skipping SMask image %s: mask size %s", stream.objgen, mask_img.size)
            return _Outcome.SKIPPED, "invalid_dimensions"
        if main_img.mode != mode:
            main_img = main_img.convert(mode)
        if mask_img.mode != "L":
            mask_img = mask_img.convert("L")
        if mask_img.size != orig_size:
            mask_img = mask_img.resize(orig_size, Image.Resampling.BILINEAR)

        use_lossless_flate = lossless_source and _is_low_color_image(main_img)
        resample = Image.Resampling.BOX if use_lossless_flate else Image.Resampling.LANCZOS
        color_out, alpha_out = _resize_premultiplied(
            main_img, mask_img, mode, new_size, resample=resample
        )
        encoded_main = (
            _encode_flate(color_out) if use_lossless_flate else _encode_jpeg(color_out, preset)
        )
        encoded_mask = _encode_flate(alpha_out)
    except _DECODE_ERRORS as exc:
        logger.debug("Skipping SMask image %s: cannot decode (%s)", stream.objgen, exc)
        return _Outcome.SKIPPED, "decode_error"

    orig_total = len(stream.read_raw_bytes()) + len(smask.read_raw_bytes())
    new_total = len(encoded_main) + len(encoded_mask)
    if use_lossless_flate:
        if not _lossless_downsample_saves_enough(stream, orig_total, new_total):
            return _Outcome.UNCHANGED, "not_smaller"
        _replace_flate_image_data(stream, encoded_main, new_size)
        _replace_smask_data(smask, encoded_mask, new_size)
        return _Outcome.PROCESSED, None

    if new_total >= orig_total:
        return _Outcome.UNCHANGED, "not_smaller"

    _replace_image_data(stream, encoded_main, new_size)
    _replace_smask_data(smask, encoded_mask, new_size)
    return _Outcome.PROCESSED, None


_DECODE_ERRORS = (
    pikepdf.PikepdfError,
    OSError,
    ValueError,
    Image.DecompressionBombError,
    MemoryError,
)


def _flate_payload_too_large(stream: pikepdf.Stream, expected_bytes: int) -> bool:
    """Return ``True`` if a Flate-only stream inflates far beyond its declared pixel data.

    Decompression is streamed in bounded chunks that are discarded, so a hostile
    stream cannot exhaust memory here. Corrupt zlib data also returns ``True``
    (the image is skipped, not guessed).
    """
    if _filter_names(stream) != ["/FlateDecode"]:
        return False
    limit = max(expected_bytes * FLATE_EXPANSION_FACTOR + FLATE_SLACK_BYTES, FLATE_MIN_LIMIT_BYTES)
    decompressor = zlib.decompressobj()
    pending = stream.read_raw_bytes()
    total = 0
    try:
        while True:
            total += len(decompressor.decompress(pending, FLATE_CHUNK_BYTES))
            if total > limit:
                return True
            pending = decompressor.unconsumed_tail
            if not pending:
                break
        total += len(decompressor.flush())
    except zlib.error:
        return True
    return total > limit


def _actual_dimensions_invalid(image: Image.Image, declared_size: tuple[int, int]) -> bool:
    """Check real decoded dimensions before any pixel data is loaded or resampled."""
    return image.width * image.height > MAX_IMAGE_PIXELS or image.size != declared_size


def _resize_premultiplied(
    main_img: Image.Image,
    mask_img: Image.Image,
    mode: str,
    new_size: tuple[int, int],
    *,
    resample: Image.Resampling = Image.Resampling.LANCZOS,
) -> tuple[Image.Image, Image.Image]:
    """Resize color + alpha in premultiplied space (``RGBa`` / ``La``) to prevent edge halos."""
    if mode == "RGB":
        r, g, b = main_img.split()
        combined = Image.merge("RGBA", (r, g, b, mask_img))
        resized = combined.convert("RGBa").resize(new_size, resample).convert("RGBA")
        r2, g2, b2, alpha_out = resized.split()
        return Image.merge("RGB", (r2, g2, b2)), alpha_out

    combined_la = Image.merge("LA", (main_img, mask_img))
    resized_la = combined_la.convert("La").resize(new_size, resample).convert("LA")
    color_out, alpha_out = resized_la.split()
    return color_out, alpha_out


def _encode_flate(image: Image.Image) -> bytes:
    return zlib.compress(image.tobytes(), level=FLATE_COMPRESS_LEVEL)


def _encode_jpeg(image: Image.Image, preset: _QualitySettings) -> bytes:
    buffer = io.BytesIO()
    # Explicitly strip any attached ICC profile from the JPEG stream; the PDF's
    # /ColorSpace entry (including [/ICCBased ...]) is preserved on the XObject.
    image.save(
        buffer,
        format="JPEG",
        quality=preset.jpeg_quality,
        optimize=True,
        icc_profile=None,
    )
    return buffer.getvalue()


def _replace_image_data(stream: pikepdf.Stream, jpeg_data: bytes, size: tuple[int, int]) -> None:
    """Replace the stream data in place, keeping its existing ``/ColorSpace`` untouched."""
    stream.write(jpeg_data, filter=pikepdf.Name.DCTDecode)
    if "/DecodeParms" in stream:
        del stream["/DecodeParms"]
    stream.Width, stream.Height = size
    stream.BitsPerComponent = SUPPORTED_BITS_PER_COMPONENT


def _replace_flate_image_data(
    stream: pikepdf.Stream,
    flate_data: bytes,
    size: tuple[int, int],
) -> None:
    """Replace the stream data in place with lossless FlateDecode data, keeping ``/ColorSpace``."""
    stream.write(flate_data, filter=pikepdf.Name.FlateDecode)
    if "/DecodeParms" in stream:
        del stream["/DecodeParms"]
    stream.Width, stream.Height = size
    stream.BitsPerComponent = SUPPORTED_BITS_PER_COMPONENT


def _replace_smask_data(smask: pikepdf.Stream, flate_data: bytes, size: tuple[int, int]) -> None:
    """Replace the soft-mask stream with 8-bit DeviceGray FlateDecode data."""
    smask.write(flate_data, filter=pikepdf.Name.FlateDecode)
    if "/DecodeParms" in smask:
        del smask["/DecodeParms"]
    smask.Width, smask.Height = size
    smask.BitsPerComponent = SUPPORTED_BITS_PER_COMPONENT
    smask.ColorSpace = pikepdf.Name.DeviceGray


# --- file handling ------------------------------------------------------------------


def _retry_on_permission_error(action: Callable[[], None]) -> None:
    """Run ``action()``, retrying up to 5 times total on ``PermissionError`` only."""
    for delay in PERMISSION_RETRY_DELAYS_SEC:
        try:
            action()
            return
        except PermissionError:
            time.sleep(delay)
    action()


def _file_size(path: Path, report_as: Path | None = None) -> int:
    try:
        return path.stat().st_size
    except OSError as exc:
        if report_as is not None:
            raise PdfWriteError(report_as) from exc
        raise PdfAccessError(path) from exc


def _create_temp_file(desired_output: Path) -> Path:
    """Create a temp file next to the output so the final move is atomic (same volume)."""
    if is_reserved_windows_name(desired_output):
        raise PdfWriteError(desired_output)
    try:
        handle, name = tempfile.mkstemp(
            prefix=f".{desired_output.stem}.", suffix=".tmp", dir=desired_output.parent
        )
        os.close(handle)
    except OSError as exc:
        raise PdfWriteError(desired_output) from exc
    return Path(name)


def _save(
    pdf: pikepdf.Pdf,
    temp_path: Path,
    desired_output: Path,
    *,
    preserve_object_streams: bool = False,
) -> None:
    object_stream_mode = (
        pikepdf.ObjectStreamMode.preserve
        if preserve_object_streams
        else pikepdf.ObjectStreamMode.generate
    )
    try:
        pdf.save(
            temp_path,
            compress_streams=True,
            object_stream_mode=object_stream_mode,
        )
    except OSError as exc:
        raise PdfWriteError(desired_output) from exc


def _replace_file(src: Path, dst: Path) -> None:
    src.replace(dst)


def _unlink_file(path: Path) -> None:
    path.unlink(missing_ok=True)


def _move_into_place(temp_path: Path, desired_output: Path) -> Path:
    """Move the temp file to a reserved, never-overwriting output path."""
    try:
        final_path = reserve_output_path(desired_output)
    except OSError as exc:
        raise PdfWriteError(desired_output) from exc
    try:
        _retry_on_permission_error(lambda: _replace_file(temp_path, final_path))
    except OSError as exc:
        _remove_file(final_path)  # our own empty placeholder
        raise PdfWriteError(final_path) from exc
    return final_path


def _remove_file(path: Path) -> None:
    try:
        _retry_on_permission_error(lambda: _unlink_file(path))
    except OSError as exc:
        logger.warning("Could not remove temporary file %s: %s", path, exc)

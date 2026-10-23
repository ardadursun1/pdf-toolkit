"""PDF compression by downsampling and re-encoding raster images.

Only image XObjects are touched; text and vector content streams are copied
unchanged. Structural optimization (unused resources, object streams, stream
compression) is applied when saving.

Effective image DPI is determined from the actual on-page placements parsed
from page and Form XObject content streams (CTM). For each unique image XObject,
``ref_dpi`` is the minimum DPI across all placements and both axes so that no
placement drops below the preset's target DPI. Images whose placement cannot
be determined from content streams are skipped (``placement_unknown``).
"""

import io
import logging
import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path

import pikepdf
from PIL import Image

from pdftoolkit.core.errors import (
    CancelledError,
    CorruptedPdfError,
    PdfAccessError,
    PdfWriteError,
)
from pdftoolkit.core.paths import default_output_path, reserve_output_path
from pdftoolkit.core.placement import (
    ImagePlacement,
    collect_image_placements,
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
# PDF color space -> Pillow mode. Everything else (CMYK, Indexed, ICCBased, ...) is skipped.
SUPPORTED_COLOR_SPACES: dict[str, str] = {"/DeviceRGB": "RGB", "/DeviceGray": "L"}
UNSUPPORTED_FILTERS = frozenset({"/JBIG2Decode", "/CCITTFaxDecode", "/JPXDecode"})
TRANSPARENCY_KEYS = ("/SMask", "/Mask", "/SMaskInData")
# Pillow's default decompression-bomb threshold; guards memory against hostile PDFs.
MAX_IMAGE_PIXELS = 89_478_485
# 5 attempts total (4 sleeps: 50ms, 100ms, 200ms, 400ms) for transient Windows file locks.
PERMISSION_RETRY_DELAYS_SEC = (0.05, 0.1, 0.2, 0.4)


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
        images_skipped: Unsupported images left untouched (transparency, masks,
            1-bit, JBIG2/CCITT/JPX, Indexed, CMYK, other color spaces,
            unknown placement, ...).
        images_unchanged: Supported images kept as-is because they were already
            at or below the target DPI or re-encoding would not make them smaller.
        already_optimized: The result would not be smaller than the input, so no
            output file was produced.
        skip_reasons: Counts of skipped images keyed by reason (e.g. ``"smask"``,
            ``"mask"``, ``"imagemask"``, ``"1bit"``, ``"jbig2"``, ``"ccitt"``,
            ``"indexed"``, ``"cmyk"``, ``"unknown_colorspace"``,
            ``"placement_unknown"``).
        unchanged_reasons: Counts of unchanged images keyed by reason
            (``"dpi_below_target"``, ``"not_smaller"``).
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

    @property
    def savings_percent(self) -> float:
        """Size reduction in percent (0.0 when nothing was saved)."""
        if self.already_optimized or self.original_size <= 0:
            return 0.0
        return round((1 - self.compressed_size / self.original_size) * 100, 1)


class _Outcome(Enum):
    PROCESSED = auto()
    SKIPPED = auto()
    UNCHANGED = auto()


@dataclass
class _ImageTarget:
    """A unique image XObject and all of its on-page placements."""

    stream: pikepdf.Stream
    placements: list[ImagePlacement] = field(default_factory=list)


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
        if candidate.resolve() == source_path.resolve():
            return default_output_path(source_path, OUTPUT_TAG)
    except OSError:
        pass
    return candidate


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

    temp_path: Path | None = None
    try:
        with open_pdf(source_path) as pdf:
            original_size = _file_size(source_path)
            check_cancelled()
            # Create and verify writable temp file BEFORE processing any images.
            temp_path = _create_temp_file(desired_output)
            try:
                targets = _collect_images(pdf)
                total_steps = len(targets) + 1  # +1 for saving
                report(0, total_steps)

                counters = _Counters()
                target: _ImageTarget | None = None
                for done, target in enumerate(targets, start=1):
                    check_cancelled()
                    outcome, reason = _process_image(target, preset)
                    counters.add(outcome, reason)
                    report(done, total_steps)

                # Release local pikepdf Stream/Object references before closing the PDF.
                target = None
                del targets

                check_cancelled()
                pdf.remove_unreferenced_resources()
                _save(pdf, temp_path, desired_output)
            except pikepdf.PdfError as exc:
                raise CorruptedPdfError(source_path) from exc

        compressed_size = _file_size(temp_path, desired_output)
        if compressed_size >= original_size:
            report(total_steps, total_steps)
            return CompressionResult(
                source_path=source_path,
                output_path=None,
                original_size=original_size,
                compressed_size=original_size,
                images_processed=counters.processed,
                images_skipped=counters.skipped,
                images_unchanged=counters.unchanged,
                already_optimized=True,
                skip_reasons=dict(counters.skip_reasons),
                unchanged_reasons=dict(counters.unchanged_reasons),
            )

        check_cancelled()
        final_path = _move_into_place(temp_path, desired_output)
        temp_path = None
        report(total_steps, total_steps)
        return CompressionResult(
            source_path=source_path,
            output_path=final_path,
            original_size=original_size,
            compressed_size=compressed_size,
            images_processed=counters.processed,
            images_skipped=counters.skipped,
            images_unchanged=counters.unchanged,
            already_optimized=False,
            skip_reasons=dict(counters.skip_reasons),
            unchanged_reasons=dict(counters.unchanged_reasons),
        )
    finally:
        if temp_path is not None:
            _remove_file(temp_path)


# --- image discovery -------------------------------------------------------------


def _collect_images(pdf: pikepdf.Pdf) -> list[_ImageTarget]:
    """Return each unique image XObject once, paired with all of its CTM placements."""
    placements_by_objgen = collect_image_placements(pdf)
    targets: dict[tuple[int, int], _ImageTarget] = {}
    for page in pdf.pages:
        resources = inherited_page_value(page.obj, "/Resources")
        _collect_from_resources(resources, placements_by_objgen, targets, visited_forms=set())
    return list(targets.values())


def _collect_from_resources(
    resources: pikepdf.Object | None,
    placements_by_objgen: dict[tuple[int, int], list[ImagePlacement]],
    targets: dict[tuple[int, int], _ImageTarget],
    visited_forms: set[tuple[int, int]],
) -> None:
    if not isinstance(resources, pikepdf.Dictionary):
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
            visited_forms.add(key)  # guards against self-referencing forms
            _collect_from_resources(
                xobject.get("/Resources"), placements_by_objgen, targets, visited_forms
            )


# --- per-image processing -----------------------------------------------------------


def _classify_color_space_skip(color_space: pikepdf.Object | None) -> str | None:
    """Return ``None`` if supported, else one of ``indexed``, ``cmyk``, ``unknown_colorspace``."""
    if isinstance(color_space, pikepdf.Name):
        cs_name = str(color_space)
        if cs_name in SUPPORTED_COLOR_SPACES:
            return None
        if cs_name == "/DeviceCMYK":
            return "cmyk"
        if cs_name == "/Indexed":
            return "indexed"
        return "unknown_colorspace"
    if isinstance(color_space, pikepdf.Array) and len(color_space) > 0:
        first = str(color_space[0])
        if first == "/Indexed":
            return "indexed"
        if first == "/DeviceCMYK":
            return "cmyk"
    return "unknown_colorspace"


def _skip_reason(stream: pikepdf.Stream) -> str | None:
    """Return why an image must not be touched, or ``None`` if it is supported."""
    if bool(stream.get("/ImageMask", False)):
        return "imagemask"
    if "/SMask" in stream or "/SMaskInData" in stream:
        return "smask"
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
    cs_skip = _classify_color_space_skip(stream.get("/ColorSpace"))
    if cs_skip is not None:
        return cs_skip
    if "/Decode" in stream:
        return "custom_decode"
    try:
        width, height = int(stream.Width), int(stream.Height)
    except (AttributeError, TypeError, ValueError):
        return "invalid_image"
    if bits != SUPPORTED_BITS_PER_COMPONENT:
        return "unsupported_bit_depth"
    if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
        return "invalid_dimensions"
    return None


def _filter_names(stream: pikepdf.Stream) -> list[str]:
    filters = stream.get("/Filter")
    if filters is None:
        return []
    if isinstance(filters, pikepdf.Array):
        return [str(name) for name in filters]
    return [str(filters)]


def _process_image(target: _ImageTarget, preset: CompressionPreset) -> tuple[_Outcome, str | None]:
    stream = target.stream
    reason = _skip_reason(stream)
    if reason is not None:
        logger.debug("Skipping image %s: %s", stream.objgen, reason)
        return _Outcome.SKIPPED, reason

    ref_dpi = compute_ref_dpi(target.placements)
    if ref_dpi is None or ref_dpi <= 0:
        logger.debug("Skipping image %s: placement_unknown", stream.objgen)
        return _Outcome.SKIPPED, "placement_unknown"

    scale = preset.target_dpi / ref_dpi
    if scale > SCALE_PASSTHROUGH_THRESHOLD:
        return _Outcome.UNCHANGED, "dpi_below_target"  # never upscale or marginally resize

    width, height = int(stream.Width), int(stream.Height)
    new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
    mode = SUPPORTED_COLOR_SPACES[str(stream.ColorSpace)]
    try:
        image = pikepdf.PdfImage(stream).as_pil_image()
        if image.mode != mode:
            image = image.convert(mode)
        encoded = _encode_jpeg(image.resize(new_size, Image.Resampling.LANCZOS), preset)
    except (pikepdf.PikepdfError, OSError, ValueError, Image.DecompressionBombError) as exc:
        logger.debug("Skipping image %s: cannot decode (%s)", stream.objgen, exc)
        return _Outcome.SKIPPED, "decode_error"

    if len(encoded) >= len(stream.read_raw_bytes()):
        return _Outcome.UNCHANGED, "not_smaller"  # per-image rule: keep original if not smaller

    _replace_image_data(stream, encoded, new_size, mode)
    return _Outcome.PROCESSED, None


def _encode_jpeg(image: Image.Image, preset: CompressionPreset) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=preset.jpeg_quality, optimize=True)
    return buffer.getvalue()


def _replace_image_data(
    stream: pikepdf.Stream, jpeg_data: bytes, size: tuple[int, int], mode: str
) -> None:
    """Replace the stream data in place so every reference to it stays valid."""
    stream.write(jpeg_data, filter=pikepdf.Name.DCTDecode)
    if "/DecodeParms" in stream:
        del stream["/DecodeParms"]
    stream.Width, stream.Height = size
    stream.BitsPerComponent = SUPPORTED_BITS_PER_COMPONENT
    stream.ColorSpace = pikepdf.Name.DeviceRGB if mode == "RGB" else pikepdf.Name.DeviceGray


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
    try:
        handle, name = tempfile.mkstemp(
            prefix=f".{desired_output.stem}.", suffix=".tmp", dir=desired_output.parent
        )
        os.close(handle)
    except OSError as exc:
        raise PdfWriteError(desired_output) from exc
    return Path(name)


def _save(pdf: pikepdf.Pdf, temp_path: Path, desired_output: Path) -> None:
    try:
        pdf.save(
            temp_path,
            compress_streams=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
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

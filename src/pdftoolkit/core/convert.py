"""Pure-Python Image <-> PDF conversion helpers (images_to_pdf and pdf_to_images)."""

import io
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import pikepdf
from PIL import Image, ImageOps, UnidentifiedImageError

from pdftoolkit.core._io import (
    create_temp_file,
    file_size,
    move_temp_into_place,
    paths_refer_to_same_file,
    remove_file,
    save_pdf_to_temp,
)
from pdftoolkit.core._pdfium import PDFIUM_LOCK
from pdftoolkit.core.errors import (
    CancelledError,
    CorruptedPdfError,
    EncryptedPdfError,
    InsufficientFilesError,
    InvalidImageError,
    PdfNotFoundError,
    PdfWriteError,
)
from pdftoolkit.core.paths import (
    default_images_pdf_output_path,
    default_pdf_image_output_path,
    has_reserved_windows_component,
)
from pdftoolkit.core.reader import open_pdf
from pdftoolkit.core.split import parse_page_ranges

SUPPORTED_IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
)
MIN_EXPORT_DPI = 72
MAX_EXPORT_DPI = 300
MIN_JPEG_QUALITY = 1
MAX_JPEG_QUALITY = 100
MAX_IMAGE_PIXELS = 50_000_000

_A4_PORTRAIT = (595.0, 842.0)
_LETTER_PORTRAIT = (612.0, 792.0)
_EXIF_ORIENTATION_TAG = 274
_ORIENTATION_SWAPS_AXES = frozenset({5, 6, 7, 8})

ProgressCallback = Callable[[int, int], None]
CancelCheck = Callable[[], bool]


class PageSizePreset(StrEnum):
    """Page sizing modes for ``images_to_pdf``."""

    FIT_IMAGE = "fit_image"
    A4 = "a4"
    LETTER = "letter"


class ImageFormat(StrEnum):
    """Output raster formats for ``pdf_to_images``."""

    PNG = "png"
    JPEG = "jpeg"


@dataclass(frozen=True, slots=True)
class ImagesToPdfResult:
    """Summary returned by ``images_to_pdf``."""

    source_paths: tuple[Path, ...]
    output_path: Path
    input_count: int
    total_pages: int
    output_size: int


@dataclass(frozen=True, slots=True)
class PdfToImagesResult:
    """Summary returned by ``pdf_to_images``."""

    source_path: Path
    output_paths: tuple[Path, ...]
    output_dir: Path
    image_format: ImageFormat
    dpi: int
    source_pages: int
    exported_pages: int
    total_output_size: int


def _check_cancelled(is_cancelled: CancelCheck | None, path: Path) -> None:
    if is_cancelled is not None and is_cancelled():
        raise CancelledError(path)


def _validate_jpeg_quality(jpeg_quality: int) -> None:
    if (
        isinstance(jpeg_quality, bool)
        or not isinstance(jpeg_quality, int)
        or not (MIN_JPEG_QUALITY <= jpeg_quality <= MAX_JPEG_QUALITY)
    ):
        raise ValueError(
            f"jpeg_quality must be an integer between {MIN_JPEG_QUALITY} and {MAX_JPEG_QUALITY}"
        )


def _validate_dpi(dpi: int) -> None:
    if (
        isinstance(dpi, bool)
        or not isinstance(dpi, int)
        or not (MIN_EXPORT_DPI <= dpi <= MAX_EXPORT_DPI)
    ):
        raise ValueError(f"dpi must be an integer between {MIN_EXPORT_DPI} and {MAX_EXPORT_DPI}")


def _extract_image_dpi(raw_img: Image.Image) -> tuple[float, float]:
    raw_dpi = raw_img.info.get("dpi")
    if isinstance(raw_dpi, tuple) and len(raw_dpi) == 2:
        try:
            dpi_x = float(raw_dpi[0])
            dpi_y = float(raw_dpi[1])
            if dpi_x > 0 and dpi_y > 0:
                return dpi_x, dpi_y
        except (TypeError, ValueError):
            pass
    return 72.0, 72.0


def _exif_swaps_axes(raw_img: Image.Image) -> bool:
    try:
        exif = raw_img.getexif()
        orientation = exif.get(_EXIF_ORIENTATION_TAG)
        return orientation in _ORIENTATION_SWAPS_AXES
    except Exception:
        return False


def _normalize_image_mode(img: Image.Image) -> tuple[Image.Image, pikepdf.Name]:
    """Normalize image to ``L`` (DeviceGray) or white-backed ``RGB`` (DeviceRGB)."""
    if img.mode == "L":
        return img, pikepdf.Name.DeviceGray

    has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
    if has_alpha:
        rgba = img.convert("RGBA")
        try:
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel("A"))
            return background, pikepdf.Name.DeviceRGB
        finally:
            rgba.close()

    if img.mode != "RGB":
        return img.convert("RGB"), pikepdf.Name.DeviceRGB
    return img, pikepdf.Name.DeviceRGB


def _compute_page_geometry(
    width_px: int,
    height_px: int,
    dpi_x: float,
    dpi_y: float,
    page_size: PageSizePreset,
) -> tuple[float, float, float, float, float, float]:
    """Return ``(page_w, page_h, draw_x, draw_y, draw_w, draw_h)`` in PDF points."""
    if page_size is PageSizePreset.FIT_IMAGE:
        page_w = width_px * 72.0 / dpi_x
        page_h = height_px * 72.0 / dpi_y
        return page_w, page_h, 0.0, 0.0, page_w, page_h

    base_w, base_h = _A4_PORTRAIT if page_size is PageSizePreset.A4 else _LETTER_PORTRAIT
    if width_px > height_px:
        page_w, page_h = base_h, base_w
    else:
        page_w, page_h = base_w, base_h

    scale = min(page_w / width_px, page_h / height_px)
    draw_w = width_px * scale
    draw_h = height_px * scale
    draw_x = (page_w - draw_w) / 2.0
    draw_y = (page_h - draw_h) / 2.0
    return page_w, page_h, draw_x, draw_y, draw_w, draw_h


def _encode_image_to_jpeg(img: Image.Image, jpeg_quality: int) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
    return buf.getvalue()


def _flatten_to_rgb(img: Image.Image) -> Image.Image:
    if "A" in img.mode or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        try:
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel("A"))
            return background
        finally:
            rgba.close()
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def images_to_pdf(
    sources: Sequence[Path],
    output: Path | None = None,
    *,
    page_size: PageSizePreset = PageSizePreset.FIT_IMAGE,
    jpeg_quality: int = 85,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> ImagesToPdfResult:
    """Convert one or more raster images into a single PDF document.

    Images are processed sequentially so only one decoded image is kept in memory
    at a time. EXIF orientation is applied automatically, and alpha transparency is
    composited onto a white background.

    Args:
        sources: Ordered sequence of image file paths.
        output: Optional destination PDF path. Defaults to ``<first>_images.pdf``.
            If it points to any input file, it is redirected to avoid overwriting.
        page_size: Page sizing preset (``FIT_IMAGE``, ``A4``, or ``LETTER``).
        jpeg_quality: JPEG compression quality in ``[1, 100]``.
        progress: Optional callback invoked as ``progress(done, total)``.
        is_cancelled: Optional callable returning ``True`` to abort cooperatively.

    Returns:
        An ``ImagesToPdfResult`` describing the generated PDF.

    Raises:
        InsufficientFilesError: ``sources`` is empty.
        ValueError: Invalid ``page_size`` or ``jpeg_quality``.
        PdfNotFoundError: An input image does not exist.
        InvalidImageError: An input file has an unsupported extension, is corrupted,
            or exceeds the safety pixel limit.
        PdfWriteError: Output path uses a reserved Windows name or cannot be written.
        CancelledError: ``is_cancelled()`` returned ``True``.
    """
    source_paths = tuple(Path(p) for p in sources)
    if not source_paths:
        raise InsufficientFilesError(min_files=1)
    if not isinstance(page_size, PageSizePreset):
        raise ValueError(f"Unsupported page_size: {page_size!r}")
    _validate_jpeg_quality(jpeg_quality)

    desired_output = (
        Path(output) if output is not None else default_images_pdf_output_path(source_paths[0])
    )
    if any(paths_refer_to_same_file(src, desired_output) for src in source_paths):
        desired_output = default_images_pdf_output_path(desired_output)

    if has_reserved_windows_component(desired_output) or not desired_output.parent.is_dir():
        raise PdfWriteError(desired_output)

    total = len(source_paths)
    temp_path = create_temp_file(desired_output)
    committed = False

    try:
        _check_cancelled(is_cancelled, source_paths[0])

        with pikepdf.Pdf.new() as dst_pdf:
            for idx, src in enumerate(source_paths, start=1):
                _check_cancelled(is_cancelled, src)

                if not src.exists() or not src.is_file():
                    raise PdfNotFoundError(src)
                if src.suffix.lower() not in SUPPORTED_IMAGE_EXTENSIONS:
                    raise InvalidImageError(src, f"Unsupported image extension: {src.suffix}")

                try:
                    with Image.open(src) as raw_img:
                        if (
                            raw_img.width <= 0
                            or raw_img.height <= 0
                            or raw_img.width * raw_img.height > MAX_IMAGE_PIXELS
                        ):
                            raise InvalidImageError(src, "Image dimensions exceed safety limit")

                        dpi_x, dpi_y = _extract_image_dpi(raw_img)
                        if _exif_swaps_axes(raw_img):
                            dpi_x, dpi_y = dpi_y, dpi_x

                        transposed = ImageOps.exif_transpose(raw_img)
                        normalized: Image.Image | None = None
                        try:
                            normalized, colorspace = _normalize_image_mode(transposed)
                            width_px, height_px = normalized.size
                            jpeg_bytes = _encode_image_to_jpeg(normalized, jpeg_quality)
                        finally:
                            if normalized is not None and normalized is not transposed:
                                normalized.close()
                            if transposed is not raw_img:
                                transposed.close()
                except InvalidImageError:
                    raise
                except (
                    Image.DecompressionBombError,
                    UnidentifiedImageError,
                    SyntaxError,
                    ValueError,
                    OSError,
                ) as exc:
                    raise InvalidImageError(src, str(exc)) from exc

                page_w, page_h, draw_x, draw_y, draw_w, draw_h = _compute_page_geometry(
                    width_px, height_px, dpi_x, dpi_y, page_size
                )
                image_stream = pikepdf.Stream(
                    dst_pdf,
                    jpeg_bytes,
                    Type=pikepdf.Name.XObject,
                    Subtype=pikepdf.Name.Image,
                    Width=width_px,
                    Height=height_px,
                    ColorSpace=colorspace,
                    BitsPerComponent=8,
                    Filter=pikepdf.Name.DCTDecode,
                )
                page = dst_pdf.add_blank_page(page_size=(page_w, page_h))
                page.obj.Resources = pikepdf.Dictionary(
                    XObject=pikepdf.Dictionary(Im0=image_stream)
                )
                commands = (
                    f"q {draw_w:.4f} 0 0 {draw_h:.4f} {draw_x:.4f} {draw_y:.4f} cm /Im0 Do Q\n"
                ).encode("ascii")
                page.obj.Contents = pikepdf.Stream(dst_pdf, commands)

                if progress is not None:
                    progress(idx, total)

            _check_cancelled(is_cancelled, source_paths[0])
            save_pdf_to_temp(dst_pdf, temp_path, desired_output)

        final_path = move_temp_into_place(temp_path, desired_output)
        committed = True
        return ImagesToPdfResult(
            source_paths=source_paths,
            output_path=final_path,
            input_count=total,
            total_pages=total,
            output_size=file_size(final_path, report_as=final_path),
        )
    finally:
        if not committed:
            remove_file(temp_path)


def _expand_page_numbers(page_ranges: str | None, total_pages: int) -> list[int]:
    if page_ranges is None:
        return list(range(1, total_pages + 1))
    parsed = parse_page_ranges(page_ranges, total_pages)
    numbers: list[int] = []
    for start, end in parsed:
        numbers.extend(range(start, end + 1))
    return numbers


def pdf_to_images(
    source: Path,
    *,
    output_dir: Path | None = None,
    image_format: ImageFormat = ImageFormat.PNG,
    dpi: int = 150,
    jpeg_quality: int = 90,
    page_ranges: str | None = None,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> PdfToImagesResult:
    """Export selected or all pages of a PDF to PNG or JPEG image files.

    Uses ``pypdfium2`` serialized behind ``PDFIUM_LOCK`` and cleans up all newly
    created files if cancelled or interrupted mid-export.

    Args:
        source: Source PDF file path.
        output_dir: Optional output directory; defaults to ``source.parent``.
        image_format: ``ImageFormat.PNG`` or ``ImageFormat.JPEG``.
        dpi: Render resolution in ``[72, 300]``.
        jpeg_quality: JPEG compression quality in ``[1, 100]`` (used for JPEG only).
        page_ranges: Optional 1-based range specification (e.g. ``"1-3, 5"``).
        progress: Optional callback invoked as ``progress(done, total)``.
        is_cancelled: Optional callable returning ``True`` to abort cooperatively.

    Returns:
        A ``PdfToImagesResult`` listing all exported files and sizes.

    Raises:
        ValueError: Invalid ``image_format``, ``dpi``, or ``jpeg_quality``.
        PdfNotFoundError / EncryptedPdfError / CorruptedPdfError: Source PDF error.
        InvalidPageRangeError: Invalid ``page_ranges`` specification.
        PdfWriteError: Output folder is missing, reserved, or not writable.
        CancelledError: ``is_cancelled()`` returned ``True``.
    """
    import pypdfium2

    src_path = Path(source)
    if not isinstance(image_format, ImageFormat):
        raise ValueError(f"Unsupported image_format: {image_format!r}")
    _validate_dpi(dpi)
    _validate_jpeg_quality(jpeg_quality)

    with open_pdf(src_path) as pdf:
        source_pages = len(pdf.pages)

    page_numbers = _expand_page_numbers(page_ranges, source_pages)

    target_dir = Path(output_dir) if output_dir is not None else src_path.parent
    if has_reserved_windows_component(target_dir) or not target_dir.is_dir():
        raise PdfWriteError(target_dir)

    probe_path = create_temp_file(target_dir / f"{src_path.stem}_probe.tmp")
    remove_file(probe_path)

    ext = "png" if image_format is ImageFormat.PNG else "jpg"
    scale = dpi / 72.0
    total_to_export = len(page_numbers)

    created_outputs: list[Path] = []
    current_temp: Path | None = None

    try:
        _check_cancelled(is_cancelled, src_path)

        with PDFIUM_LOCK:
            try:
                doc = pypdfium2.PdfDocument(str(src_path))
            except pypdfium2.PdfiumError as exc:
                if "password" in str(exc).lower():
                    raise EncryptedPdfError(src_path) from exc
                raise CorruptedPdfError(src_path) from exc
            try:
                for step_idx, page_num in enumerate(page_numbers, start=1):
                    _check_cancelled(is_cancelled, src_path)

                    page = None
                    bitmap = None
                    pil_img: Image.Image | None = None
                    export_img: Image.Image | None = None
                    try:
                        page = doc[page_num - 1]
                        bitmap = page.render(scale=scale)
                        pil_img = bitmap.to_pil().copy()
                    except pypdfium2.PdfiumError as exc:
                        raise CorruptedPdfError(src_path) from exc
                    finally:
                        if bitmap is not None:
                            bitmap.close()
                        if page is not None:
                            page.close()

                    desired = default_pdf_image_output_path(
                        src_path, page_num, source_pages, ext, target_dir
                    )
                    current_temp = create_temp_file(desired)
                    try:
                        if image_format is ImageFormat.JPEG:
                            export_img = _flatten_to_rgb(pil_img)
                            export_img.save(
                                current_temp,
                                format="JPEG",
                                quality=jpeg_quality,
                                optimize=True,
                            )
                        else:
                            export_img = pil_img
                            export_img.save(current_temp, format="PNG")
                    except OSError as exc:
                        raise PdfWriteError(desired) from exc
                    finally:
                        if export_img is not None and export_img is not pil_img:
                            export_img.close()
                        if pil_img is not None:
                            pil_img.close()

                    _check_cancelled(is_cancelled, src_path)
                    final_path = move_temp_into_place(current_temp, desired)
                    current_temp = None
                    created_outputs.append(final_path)

                    if progress is not None:
                        progress(step_idx, total_to_export)
            finally:
                doc.close()

        total_size = sum(file_size(path, report_as=path) for path in created_outputs)
        return PdfToImagesResult(
            source_path=src_path,
            output_paths=tuple(created_outputs),
            output_dir=target_dir,
            image_format=image_format,
            dpi=dpi,
            source_pages=source_pages,
            exported_pages=len(created_outputs),
            total_output_size=total_size,
        )
    except BaseException:
        if current_temp is not None:
            remove_file(current_temp)
        for path in created_outputs:
            remove_file(path)
        raise

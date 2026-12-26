"""Pure-Python text/image watermarking and page numbering using Pillow + pikepdf."""

import math
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import pikepdf
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from pdftoolkit.core._io import (
    create_temp_file,
    detect_pdfa_part,
    file_size,
    has_digital_signature,
    move_temp_into_place,
    paths_refer_to_same_file,
    remove_file,
    save_pdf_to_temp,
)
from pdftoolkit.core.convert import MAX_IMAGE_PIXELS, SUPPORTED_IMAGE_EXTENSIONS
from pdftoolkit.core.errors import (
    CancelledError,
    CorruptedPdfError,
    InvalidImageError,
    InvalidWatermarkError,
    PdfNotFoundError,
    PdfWriteError,
)
from pdftoolkit.core.paths import (
    default_numbered_output_path,
    default_watermarked_output_path,
    has_reserved_windows_component,
)
from pdftoolkit.core.reader import open_pdf
from pdftoolkit.core.split import parse_page_ranges

ProgressCallback = Callable[[int, int], None]
CancelCheck = Callable[[], bool]

_WATERMARK_MARGIN_PT = 24.0
_RENDER_SCALE = 3
_FONT_CANDIDATES = (
    "arial.ttf",
    "segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
)


class WatermarkPosition(StrEnum):
    """Placement presets for text and image watermarks."""

    CENTER = "center"
    TOP_LEFT = "top_left"
    TOP_RIGHT = "top_right"
    BOTTOM_LEFT = "bottom_left"
    BOTTOM_RIGHT = "bottom_right"


class PageNumberPosition(StrEnum):
    """Placement presets for page numbers."""

    BOTTOM_CENTER = "bottom_center"
    BOTTOM_RIGHT = "bottom_right"
    BOTTOM_LEFT = "bottom_left"
    TOP_CENTER = "top_center"
    TOP_RIGHT = "top_right"
    TOP_LEFT = "top_left"


class PageNumberFormat(StrEnum):
    """Formatting presets for page numbers."""

    NUMBER_ONLY = "number_only"
    PAGE_OF_TOTAL = "page_of_total"
    DASHED = "dashed"


@dataclass(frozen=True, slots=True)
class WatermarkResult:
    """Summary returned by ``add_text_watermark`` and ``add_image_watermark``."""

    source_path: Path
    output_path: Path
    total_pages: int
    modified_pages: int
    output_size: int
    has_digital_signature: bool = False
    encryption_removed: bool = False
    is_pdfa: bool = False


@dataclass(frozen=True, slots=True)
class PageNumberResult:
    """Summary returned by ``add_page_numbers``."""

    source_path: Path
    output_path: Path
    total_pages: int
    numbered_pages: int
    output_size: int
    has_digital_signature: bool = False
    encryption_removed: bool = False
    is_pdfa: bool = False


def _check_cancelled(is_cancelled: CancelCheck | None, path: Path) -> None:
    if is_cancelled is not None and is_cancelled():
        raise CancelledError(path)


def _is_real_number(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float))


def _validate_rgb(color: tuple[int, int, int]) -> tuple[int, int, int]:
    if not isinstance(color, tuple) or len(color) != 3:
        raise InvalidWatermarkError("Color must be an (R, G, B) tuple of 3 integers")
    for ch in color:
        if isinstance(ch, bool) or not isinstance(ch, int) or not (0 <= ch <= 255):
            raise InvalidWatermarkError("Color channels must be integers in 0..255")
    return color


def _validate_opacity(opacity: float) -> None:
    if not _is_real_number(opacity) or not (0.05 <= float(opacity) <= 1.0):
        raise InvalidWatermarkError("Opacity must be between 0.05 and 1.0")


def _validate_angle(angle: float) -> None:
    if not _is_real_number(angle) or not (-360.0 <= float(angle) <= 360.0):
        raise InvalidWatermarkError("Angle must be between -360 and 360 degrees")


def _load_unicode_font(pixel_size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    size = max(8, int(pixel_size))
    for candidate in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _render_text_rgba(
    text: str,
    *,
    font_size_pt: int,
    color: tuple[int, int, int],
    opacity: float,
    angle: float,
) -> tuple[Image.Image, float, float]:
    """Render crisp supersampled RGBA text and return ``(image, width_pt, height_pt)``."""
    font = _load_unicode_font(font_size_pt * _RENDER_SCALE)
    probe = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
    draw = ImageDraw.Draw(probe)
    bbox = draw.textbbox((0, 0), text, font=font)
    probe.close()

    pad = max(6, _RENDER_SCALE * 2)
    text_w = max(1, bbox[2] - bbox[0])
    text_h = max(1, bbox[3] - bbox[1])
    canvas = Image.new("RGBA", (text_w + pad * 2, text_h + pad * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    alpha = max(1, min(255, int(round(255.0 * opacity))))
    draw.text(
        (pad - bbox[0], pad - bbox[1]),
        text,
        font=font,
        fill=(color[0], color[1], color[2], alpha),
    )

    non_empty = canvas.getbbox()
    if non_empty is not None:
        left = max(0, non_empty[0] - 2)
        top = max(0, non_empty[1] - 2)
        right = min(canvas.width, non_empty[2] + 2)
        bottom = min(canvas.height, non_empty[3] + 2)
        cropped = canvas.crop((left, top, right, bottom))
        canvas.close()
        canvas = cropped

    if angle % 360.0 != 0.0:
        rotated = canvas.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
        canvas.close()
        canvas = rotated

    return canvas, canvas.width / _RENDER_SCALE, canvas.height / _RENDER_SCALE


def _embed_rgba_xobject(pdf: pikepdf.Pdf, rgba_img: Image.Image) -> pikepdf.Stream:
    """Embed an RGBA Pillow image as a lossless FlateDecode RGB XObject + Gray ``/SMask``."""
    rgb_img = rgba_img.convert("RGB")
    alpha_img = rgba_img.getchannel("A")
    try:
        width, height = rgba_img.size
        rgb_bytes = zlib.compress(rgb_img.tobytes())
        alpha_bytes = zlib.compress(alpha_img.tobytes())
    finally:
        rgb_img.close()
        alpha_img.close()

    smask = pdf.make_indirect(
        pikepdf.Stream(
            pdf,
            alpha_bytes,
            Type=pikepdf.Name.XObject,
            Subtype=pikepdf.Name.Image,
            Width=width,
            Height=height,
            ColorSpace=pikepdf.Name.DeviceGray,
            BitsPerComponent=8,
            Filter=pikepdf.Name.FlateDecode,
        )
    )
    return pdf.make_indirect(
        pikepdf.Stream(
            pdf,
            rgb_bytes,
            Type=pikepdf.Name.XObject,
            Subtype=pikepdf.Name.Image,
            Width=width,
            Height=height,
            ColorSpace=pikepdf.Name.DeviceRGB,
            BitsPerComponent=8,
            Filter=pikepdf.Name.FlateDecode,
            SMask=smask,
        )
    )


def _get_page_rotation(page: pikepdf.Page) -> int:
    node: pikepdf.Object | None = page.obj
    seen: set[tuple[int, int]] = set()
    while isinstance(node, pikepdf.Dictionary):
        key = node.objgen
        if key != (0, 0):
            if key in seen:
                break
            seen.add(key)
        if "/Rotate" in node:
            try:
                return int(node["/Rotate"]) % 360
            except (TypeError, ValueError):
                return 0
        node = node.get("/Parent")
    return 0


def _parse_box(raw_box: pikepdf.Object | None) -> tuple[float, float, float, float] | None:
    if not isinstance(raw_box, pikepdf.Array) or len(raw_box) < 4:
        return None
    try:
        x0, y0, x1, y1 = (
            float(raw_box[0]),
            float(raw_box[1]),
            float(raw_box[2]),
            float(raw_box[3]),
        )
    except (TypeError, ValueError, IndexError):
        return None
    if not all(math.isfinite(val) for val in (x0, y0, x1, y1)):
        return None
    llx, urx = min(x0, x1), max(x0, x1)
    lly, ury = min(y0, y1), max(y0, y1)
    if urx <= llx or ury <= lly:
        return None
    return llx, lly, urx, ury


def _get_visible_box(
    page: pikepdf.Page,
    *,
    source_path: Path = Path(),
) -> tuple[float, float, float, float]:
    try:
        if "/CropBox" in page.obj:
            parsed = _parse_box(page.obj.get("/CropBox"))
            if parsed is not None:
                return parsed
        parsed = _parse_box(page.mediabox)
        if parsed is not None:
            return parsed
    except (TypeError, ValueError, IndexError, KeyError, pikepdf.PdfError) as exc:
        raise CorruptedPdfError(source_path) from exc
    raise CorruptedPdfError(source_path)


def _viewer_size(box: tuple[float, float, float, float], rotation: int) -> tuple[float, float]:
    llx, lly, urx, ury = box
    raw_w = urx - llx
    raw_h = ury - lly
    if rotation in (90, 270):
        return raw_h, raw_w
    return raw_w, raw_h


def _compute_overlay_cm(
    box: tuple[float, float, float, float],
    rotation: int,
    vx: float,
    vy: float,
    vw: float,
    vh: float,
) -> tuple[float, float, float, float, float, float]:
    """Map upright viewer rect ``(vx, vy, vw, vh)`` into raw page coordinates."""
    llx, lly, urx, ury = box
    if rotation == 90:
        return (0.0, vw, -vh, 0.0, urx - vy, lly + vx)
    if rotation == 180:
        return (-vw, 0.0, 0.0, -vh, urx - vx, ury - vy)
    if rotation == 270:
        return (0.0, -vw, vh, 0.0, llx + vy, ury - vx)
    return (vw, 0.0, 0.0, vh, llx + vx, lly + vy)


def _compute_watermark_origin(
    vis_w: float,
    vis_h: float,
    draw_w: float,
    draw_h: float,
    position: WatermarkPosition,
    margin_pt: float = _WATERMARK_MARGIN_PT,
) -> tuple[float, float]:
    if position is WatermarkPosition.CENTER:
        return (vis_w - draw_w) / 2.0, (vis_h - draw_h) / 2.0
    if position is WatermarkPosition.TOP_LEFT:
        return margin_pt, vis_h - draw_h - margin_pt
    if position is WatermarkPosition.TOP_RIGHT:
        return vis_w - draw_w - margin_pt, vis_h - draw_h - margin_pt
    if position is WatermarkPosition.BOTTOM_LEFT:
        return margin_pt, margin_pt
    return vis_w - draw_w - margin_pt, margin_pt


def _compute_page_number_origin(
    vis_w: float,
    vis_h: float,
    draw_w: float,
    draw_h: float,
    position: PageNumberPosition,
    margin_pt: float,
) -> tuple[float, float]:
    if position in (
        PageNumberPosition.TOP_LEFT,
        PageNumberPosition.TOP_CENTER,
        PageNumberPosition.TOP_RIGHT,
    ):
        vy = vis_h - draw_h - margin_pt
    else:
        vy = margin_pt

    if position in (PageNumberPosition.TOP_LEFT, PageNumberPosition.BOTTOM_LEFT):
        vx = margin_pt
    elif position in (PageNumberPosition.TOP_RIGHT, PageNumberPosition.BOTTOM_RIGHT):
        vx = vis_w - draw_w - margin_pt
    else:
        vx = (vis_w - draw_w) / 2.0
    return vx, vy


def _stamp_xobject_on_page(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    image_stream: pikepdf.Stream,
    cm: tuple[float, float, float, float, float, float],
) -> None:
    """Stamp ``image_stream`` onto ``page`` isolated from any unbalanced graphics state."""
    resources = page.obj.get("/Resources")
    if not isinstance(resources, pikepdf.Dictionary):
        resources = pikepdf.Dictionary()
        page.obj.Resources = resources
    xobjects = resources.get("/XObject")
    if not isinstance(xobjects, pikepdf.Dictionary):
        xobjects = pikepdf.Dictionary()
        resources["/XObject"] = xobjects

    idx = 0
    while f"/PdftkWm{idx}" in xobjects:
        idx += 1
    res_name = f"PdftkWm{idx}"
    xobjects[f"/{res_name}"] = image_stream

    a, b, c, d, e, f = cm
    overlay_cmd = (
        f"\nQ\nq {a:.4f} {b:.4f} {c:.4f} {d:.4f} {e:.4f} {f:.4f} cm /{res_name} Do Q\n"
    ).encode("ascii")

    existing = page.obj.get("/Contents")
    prefix = pdf.make_stream(b"q\n")
    suffix = pdf.make_stream(overlay_cmd)
    if existing is None:
        page.obj.Contents = pdf.make_stream(
            f"q {a:.4f} {b:.4f} {c:.4f} {d:.4f} {e:.4f} {f:.4f} cm /{res_name} Do Q\n".encode(
                "ascii"
            )
        )
    elif isinstance(existing, pikepdf.Array):
        page.obj.Contents = pikepdf.Array([prefix, *existing, suffix])
    else:
        page.obj.Contents = pikepdf.Array([prefix, existing, suffix])


def _expand_selected_indices(page_ranges: str | None, total_pages: int) -> list[int]:
    if page_ranges is None:
        return list(range(total_pages))
    parsed = parse_page_ranges(page_ranges, total_pages)
    indices: list[int] = []
    for start, end in parsed:
        indices.extend(range(start - 1, end))
    return indices


def _resolve_output(
    src_path: Path,
    output: Path | None,
    default_fn: Callable[[Path], Path],
) -> Path:
    desired = Path(output) if output is not None else default_fn(src_path)
    if paths_refer_to_same_file(src_path, desired):
        desired = default_fn(desired)
    if has_reserved_windows_component(desired) or not desired.parent.is_dir():
        raise PdfWriteError(desired)
    return desired


def _format_page_number_text(number: int, end_number: int, fmt: PageNumberFormat) -> str:
    if fmt is PageNumberFormat.NUMBER_ONLY:
        return str(number)
    if fmt is PageNumberFormat.DASHED:
        return f"- {number} -"
    return f"{number} / {end_number}"


def add_text_watermark(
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
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> WatermarkResult:
    """Stamp a transparent Unicode text watermark onto selected pages of a PDF."""
    src_path = Path(source)
    if not isinstance(text, str) or not text.strip():
        raise InvalidWatermarkError("Watermark text cannot be empty", path=src_path)
    _validate_opacity(opacity)
    _validate_angle(angle)
    if isinstance(font_size, bool) or not isinstance(font_size, int) or not (8 <= font_size <= 200):
        raise InvalidWatermarkError("font_size must be an integer between 8 and 200", path=src_path)
    rgb = _validate_rgb(color)
    if not isinstance(position, WatermarkPosition):
        raise InvalidWatermarkError("Unsupported watermark position", path=src_path)

    desired_output = _resolve_output(src_path, output, default_watermarked_output_path)

    with open_pdf(src_path) as pdf:
        total_pages = len(pdf.pages)
        selected = _expand_selected_indices(page_ranges, total_pages)
        sig = has_digital_signature(pdf)
        was_encrypted = pdf.is_encrypted
        pdfa_part = detect_pdfa_part(pdf)

        temp_path = create_temp_file(desired_output)
        committed = False
        try:
            _check_cancelled(is_cancelled, src_path)
            wm_img, base_w_pt, base_h_pt = _render_text_rgba(
                text.strip(),
                font_size_pt=font_size,
                color=rgb,
                opacity=float(opacity),
                angle=float(angle),
            )
            try:
                xobject = _embed_rgba_xobject(pdf, wm_img)
            finally:
                wm_img.close()

            total_selected = len(selected)
            for step, page_idx in enumerate(selected, start=1):
                _check_cancelled(is_cancelled, src_path)
                page = pdf.pages[page_idx]
                box = _get_visible_box(page, source_path=src_path)
                rot = _get_page_rotation(page)
                vis_w, vis_h = _viewer_size(box, rot)

                fit_scale = min(
                    1.0,
                    (vis_w * 0.9) / max(base_w_pt, 1.0),
                    (vis_h * 0.9) / max(base_h_pt, 1.0),
                )
                draw_w = base_w_pt * fit_scale
                draw_h = base_h_pt * fit_scale
                vx, vy = _compute_watermark_origin(vis_w, vis_h, draw_w, draw_h, position)
                cm = _compute_overlay_cm(box, rot, vx, vy, draw_w, draw_h)
                _stamp_xobject_on_page(pdf, page, xobject, cm)

                if progress is not None:
                    progress(step, total_selected)

            _check_cancelled(is_cancelled, src_path)
            save_pdf_to_temp(
                pdf,
                temp_path,
                desired_output,
                preserve_object_streams=(pdfa_part == 1),
            )
        except BaseException:
            if not committed:
                remove_file(temp_path)
            raise

    try:
        final_path = move_temp_into_place(temp_path, desired_output)
        committed = True
    finally:
        if not committed:
            remove_file(temp_path)
    return WatermarkResult(
        source_path=src_path,
        output_path=final_path,
        total_pages=total_pages,
        modified_pages=len(selected),
        output_size=file_size(final_path, report_as=final_path),
        has_digital_signature=sig,
        encryption_removed=was_encrypted,
        is_pdfa=pdfa_part is not None,
    )


def add_image_watermark(
    source: Path,
    watermark_image: Path,
    *,
    opacity: float = 0.3,
    scale: float = 0.3,
    angle: float = 0.0,
    position: WatermarkPosition = WatermarkPosition.CENTER,
    page_ranges: str | None = None,
    output: Path | None = None,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> WatermarkResult:
    """Stamp a transparent image watermark (logo/stamp) onto selected pages of a PDF."""
    src_path = Path(source)
    img_path = Path(watermark_image)
    _validate_opacity(opacity)
    if not _is_real_number(scale) or not (0.05 <= float(scale) <= 1.0):
        raise InvalidWatermarkError("scale must be between 0.05 and 1.0", path=src_path)
    _validate_angle(angle)
    if not isinstance(position, WatermarkPosition):
        raise InvalidWatermarkError("Unsupported watermark position", path=src_path)

    if not img_path.exists() or not img_path.is_file():
        raise PdfNotFoundError(img_path)
    if img_path.suffix.lower() not in SUPPORTED_IMAGE_EXTENSIONS:
        raise InvalidImageError(img_path, f"Unsupported image extension: {img_path.suffix}")

    desired_output = _resolve_output(src_path, output, default_watermarked_output_path)

    with open_pdf(src_path) as pdf:
        total_pages = len(pdf.pages)
        selected = _expand_selected_indices(page_ranges, total_pages)
        sig = has_digital_signature(pdf)
        was_encrypted = pdf.is_encrypted
        pdfa_part = detect_pdfa_part(pdf)

        temp_path = create_temp_file(desired_output)
        committed = False
        try:
            _check_cancelled(is_cancelled, src_path)
            try:
                with Image.open(img_path) as raw_img:
                    if (
                        raw_img.width <= 0
                        or raw_img.height <= 0
                        or raw_img.width * raw_img.height > MAX_IMAGE_PIXELS
                    ):
                        raise InvalidImageError(img_path, "Image dimensions exceed safety limit")
                    transposed = ImageOps.exif_transpose(raw_img)
                    rgba = transposed.convert("RGBA")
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
                raise InvalidImageError(img_path, str(exc)) from exc

            try:
                alpha = rgba.getchannel("A")
                scaled_alpha = alpha.point(lambda p: int(round(p * float(opacity))))
                rgba.putalpha(scaled_alpha)
                alpha.close()
                scaled_alpha.close()
                if angle % 360.0 != 0.0:
                    rotated = rgba.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
                    rgba.close()
                    rgba = rotated
                img_aspect = rgba.height / max(rgba.width, 1)
                xobject = _embed_rgba_xobject(pdf, rgba)
            finally:
                rgba.close()

            total_selected = len(selected)
            for step, page_idx in enumerate(selected, start=1):
                _check_cancelled(is_cancelled, src_path)
                page = pdf.pages[page_idx]
                box = _get_visible_box(page, source_path=src_path)
                rot = _get_page_rotation(page)
                vis_w, vis_h = _viewer_size(box, rot)

                draw_w = vis_w * float(scale)
                draw_h = draw_w * img_aspect
                if draw_h > vis_h * 0.95:
                    clamp = (vis_h * 0.95) / draw_h
                    draw_w *= clamp
                    draw_h *= clamp

                vx, vy = _compute_watermark_origin(vis_w, vis_h, draw_w, draw_h, position)
                cm = _compute_overlay_cm(box, rot, vx, vy, draw_w, draw_h)
                _stamp_xobject_on_page(pdf, page, xobject, cm)

                if progress is not None:
                    progress(step, total_selected)

            _check_cancelled(is_cancelled, src_path)
            save_pdf_to_temp(
                pdf,
                temp_path,
                desired_output,
                preserve_object_streams=(pdfa_part == 1),
            )
        except BaseException:
            if not committed:
                remove_file(temp_path)
            raise

    try:
        final_path = move_temp_into_place(temp_path, desired_output)
        committed = True
    finally:
        if not committed:
            remove_file(temp_path)
    return WatermarkResult(
        source_path=src_path,
        output_path=final_path,
        total_pages=total_pages,
        modified_pages=len(selected),
        output_size=file_size(final_path, report_as=final_path),
        has_digital_signature=sig,
        encryption_removed=was_encrypted,
        is_pdfa=pdfa_part is not None,
    )


def add_page_numbers(
    source: Path,
    *,
    position: PageNumberPosition = PageNumberPosition.BOTTOM_CENTER,
    number_format: PageNumberFormat = PageNumberFormat.PAGE_OF_TOTAL,
    start_number: int = 1,
    font_size: int = 12,
    margin_pt: float = 24.0,
    color: tuple[int, int, int] = (60, 60, 60),
    page_ranges: str | None = None,
    output: Path | None = None,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> PageNumberResult:
    """Add page numbers onto selected pages, respecting page ``/Rotate``.

    Numbering increments from ``start_number`` across the selected pages; for
    ``PAGE_OF_TOTAL``, the total displayed is ``start_number + len(selected) - 1``.
    """
    src_path = Path(source)
    if isinstance(start_number, bool) or not isinstance(start_number, int) or start_number < 1:
        raise InvalidWatermarkError("start_number must be an integer >= 1", path=src_path)
    if isinstance(font_size, bool) or not isinstance(font_size, int) or not (6 <= font_size <= 72):
        raise InvalidWatermarkError("font_size must be an integer between 6 and 72", path=src_path)
    if not _is_real_number(margin_pt) or not (4.0 <= float(margin_pt) <= 144.0):
        raise InvalidWatermarkError("margin_pt must be between 4 and 144", path=src_path)
    rgb = _validate_rgb(color)
    if not isinstance(position, PageNumberPosition):
        raise InvalidWatermarkError("Unsupported page number position", path=src_path)
    if not isinstance(number_format, PageNumberFormat):
        raise InvalidWatermarkError("Unsupported page number format", path=src_path)

    desired_output = _resolve_output(src_path, output, default_numbered_output_path)

    with open_pdf(src_path) as pdf:
        total_pages = len(pdf.pages)
        selected = _expand_selected_indices(page_ranges, total_pages)
        sig = has_digital_signature(pdf)
        was_encrypted = pdf.is_encrypted
        pdfa_part = detect_pdfa_part(pdf)

        temp_path = create_temp_file(desired_output)
        committed = False
        try:
            total_selected = len(selected)
            end_number = start_number + total_selected - 1

            for step, page_idx in enumerate(selected, start=1):
                _check_cancelled(is_cancelled, src_path)
                number = start_number + step - 1
                label = _format_page_number_text(number, end_number, number_format)
                num_img, draw_w, draw_h = _render_text_rgba(
                    label,
                    font_size_pt=font_size,
                    color=rgb,
                    opacity=1.0,
                    angle=0.0,
                )
                try:
                    xobject = _embed_rgba_xobject(pdf, num_img)
                finally:
                    num_img.close()

                page = pdf.pages[page_idx]
                box = _get_visible_box(page, source_path=src_path)
                rot = _get_page_rotation(page)
                vis_w, vis_h = _viewer_size(box, rot)
                vx, vy = _compute_page_number_origin(
                    vis_w, vis_h, draw_w, draw_h, position, float(margin_pt)
                )
                cm = _compute_overlay_cm(box, rot, vx, vy, draw_w, draw_h)
                _stamp_xobject_on_page(pdf, page, xobject, cm)

                if progress is not None:
                    progress(step, total_selected)

            _check_cancelled(is_cancelled, src_path)
            save_pdf_to_temp(
                pdf,
                temp_path,
                desired_output,
                preserve_object_streams=(pdfa_part == 1),
            )
        except BaseException:
            if not committed:
                remove_file(temp_path)
            raise

    try:
        final_path = move_temp_into_place(temp_path, desired_output)
        committed = True
    finally:
        if not committed:
            remove_file(temp_path)
    return PageNumberResult(
        source_path=src_path,
        output_path=final_path,
        total_pages=total_pages,
        numbered_pages=len(selected),
        output_size=file_size(final_path, report_as=final_path),
        has_digital_signature=sig,
        encryption_removed=was_encrypted,
        is_pdfa=pdfa_part is not None,
    )

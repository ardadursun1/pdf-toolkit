"""Unit tests for pure-Python images_to_pdf and pdf_to_images conversion core."""

from pathlib import Path

import pikepdf
import pytest
from PIL import Image

from pdftoolkit.core import (
    CancelledError,
    CorruptedPdfError,
    EncryptedPdfError,
    ImageFormat,
    InsufficientFilesError,
    InvalidImageError,
    InvalidPageRangeError,
    PageSizePreset,
    PdfNotFoundError,
    PdfWriteError,
    images_to_pdf,
    pdf_to_images,
)


def _page_size_pt(page: pikepdf.Page) -> tuple[float, float]:
    box = [float(v) for v in page.mediabox]
    return box[2] - box[0], box[3] - box[1]


def test_images_to_pdf_multi_format_alpha_and_grayscale(tmp_path: Path) -> None:
    jpg = tmp_path / "photo.jpg"
    Image.new("RGB", (200, 100), (220, 40, 40)).save(jpg, format="JPEG", dpi=(100, 100))

    png_rgba = tmp_path / "transparent.png"
    rgba_img = Image.new("RGBA", (120, 120), (0, 0, 255, 0))
    rgba_img.save(png_rgba, format="PNG")

    webp = tmp_path / "graphic.webp"
    Image.new("RGB", (150, 90), (40, 180, 90)).save(webp, format="WEBP")

    gray = tmp_path / "mono.png"
    Image.new("L", (80, 120), 128).save(gray, format="PNG")

    out_pdf = tmp_path / "combined.pdf"
    progress_calls: list[tuple[int, int]] = []
    result = images_to_pdf(
        [jpg, png_rgba, webp, gray],
        output=out_pdf,
        page_size=PageSizePreset.FIT_IMAGE,
        jpeg_quality=85,
        progress=lambda done, total: progress_calls.append((done, total)),
    )

    assert result.output_path == out_pdf
    assert result.input_count == 4
    assert result.total_pages == 4
    assert result.output_size == out_pdf.stat().st_size > 0
    assert progress_calls == [(1, 4), (2, 4), (3, 4), (4, 4)]

    with pikepdf.open(out_pdf) as pdf:
        assert len(pdf.pages) == 4
        # Grayscale page stays DeviceGray
        gray_im = pdf.pages[3].obj.Resources.XObject.Im0
        assert gray_im.ColorSpace == pikepdf.Name.DeviceGray

    # Verify fully transparent RGBA page was composited onto white background
    verify_dir = tmp_path / "verify_alpha"
    verify_dir.mkdir()
    exported_alpha = pdf_to_images(
        out_pdf,
        output_dir=verify_dir,
        page_ranges="2",
        dpi=72,
    )
    with Image.open(exported_alpha.output_paths[0]) as rendered:
        r, g, b = rendered.convert("RGB").getpixel((rendered.width // 2, rendered.height // 2))
        assert min(r, g, b) > 245


def test_images_to_pdf_applies_exif_rotation_90(tmp_path: Path) -> None:
    # Stored as landscape 240x120 with EXIF Orientation=6 (Rotate 90 CW -> upright 120x240)
    src = tmp_path / "rotated.jpg"
    img = Image.new("RGB", (240, 120), (30, 100, 200))
    exif = img.getexif()
    exif[274] = 6
    img.save(src, format="JPEG", exif=exif.tobytes())

    result = images_to_pdf([src], page_size=PageSizePreset.FIT_IMAGE)
    with pikepdf.open(result.output_path) as pdf:
        w, h = _page_size_pt(pdf.pages[0])
        assert h > w
        assert abs(w - 120.0) < 0.5
        assert abs(h - 240.0) < 0.5


def test_images_to_pdf_a4_and_letter_auto_orientation(tmp_path: Path) -> None:
    portrait = tmp_path / "portrait.png"
    landscape = tmp_path / "landscape.png"
    Image.new("RGB", (100, 200), (10, 20, 30)).save(portrait)
    Image.new("RGB", (200, 100), (30, 20, 10)).save(landscape)

    a4_res = images_to_pdf(
        [portrait, landscape], output=tmp_path / "a4.pdf", page_size=PageSizePreset.A4
    )
    with pikepdf.open(a4_res.output_path) as pdf:
        pw, ph = _page_size_pt(pdf.pages[0])
        lw, lh = _page_size_pt(pdf.pages[1])
        assert (pw, ph) == pytest.approx((595.0, 842.0), abs=0.5)
        assert (lw, lh) == pytest.approx((842.0, 595.0), abs=0.5)

    letter_res = images_to_pdf(
        [portrait, landscape],
        output=tmp_path / "letter.pdf",
        page_size=PageSizePreset.LETTER,
    )
    with pikepdf.open(letter_res.output_path) as pdf:
        pw, ph = _page_size_pt(pdf.pages[0])
        lw, lh = _page_size_pt(pdf.pages[1])
        assert (pw, ph) == pytest.approx((612.0, 792.0), abs=0.5)
        assert (lw, lh) == pytest.approx((792.0, 612.0), abs=0.5)


def test_images_to_pdf_collision_numbering_and_source_protection(tmp_path: Path) -> None:
    src = tmp_path / "scan.png"
    Image.new("RGB", (60, 60), (100, 120, 140)).save(src)

    # First default output -> scan_images.pdf; second -> scan_images (1).pdf
    first = images_to_pdf([src])
    second = images_to_pdf([src])
    assert first.output_path == tmp_path / "scan_images.pdf"
    assert second.output_path == tmp_path / "scan_images (1).pdf"

    # Explicit output == source redirects instead of overwriting source image
    original_bytes = src.read_bytes()
    redirected = images_to_pdf([src], output=src)
    assert redirected.output_path != src
    assert src.read_bytes() == original_bytes


def test_images_to_pdf_errors_and_cancellation_cleanup(tmp_path: Path) -> None:
    valid = tmp_path / "ok.png"
    Image.new("RGB", (50, 50), (0, 0, 0)).save(valid)
    bad_ext = tmp_path / "doc.txt"
    bad_ext.write_text("not an image", encoding="utf-8")
    corrupt = tmp_path / "broken.png"
    corrupt.write_bytes(b"not-a-valid-png")

    with pytest.raises(InsufficientFilesError):
        images_to_pdf([])
    with pytest.raises(PdfNotFoundError):
        images_to_pdf([tmp_path / "missing.png"])
    with pytest.raises(InvalidImageError):
        images_to_pdf([bad_ext])
    with pytest.raises(InvalidImageError):
        images_to_pdf([corrupt])
    for bad_q in (0, 101, True, False):
        with pytest.raises(ValueError):
            images_to_pdf([valid], jpeg_quality=bad_q)
    with pytest.raises(PdfWriteError):
        images_to_pdf([valid], output=tmp_path / "CON.pdf")

    # Cancellation leaves no output file and no .tmp files
    out_dir = tmp_path / "cancel_out"
    out_dir.mkdir()
    target = out_dir / "aborted.pdf"
    with pytest.raises(CancelledError):
        images_to_pdf([valid, valid], output=target, is_cancelled=lambda: True)
    assert not target.exists()
    assert not list(out_dir.glob(".*.tmp"))


def test_pdf_to_images_png_jpeg_ranges_and_dpi_scaling(fixtures_dir: Path, tmp_path: Path) -> None:
    src = fixtures_dir / "text_3_pages.pdf"

    png_dir = tmp_path / "png_all"
    png_dir.mkdir()
    png_res = pdf_to_images(src, output_dir=png_dir, image_format=ImageFormat.PNG, dpi=72)
    assert png_res.source_pages == 3
    assert png_res.exported_pages == 3
    assert [p.name for p in png_res.output_paths] == [
        "text_3_pages_page_01.png",
        "text_3_pages_page_02.png",
        "text_3_pages_page_03.png",
    ]
    with Image.open(png_res.output_paths[0]) as img72:
        w72, h72 = img72.size

    jpg_dir = tmp_path / "jpg_subset"
    jpg_dir.mkdir()
    jpg_res = pdf_to_images(
        src,
        output_dir=jpg_dir,
        image_format=ImageFormat.JPEG,
        dpi=150,
        jpeg_quality=85,
        page_ranges="1, 3",
    )
    assert jpg_res.exported_pages == 2
    assert [p.name for p in jpg_res.output_paths] == [
        "text_3_pages_page_01.jpg",
        "text_3_pages_page_03.jpg",
    ]
    with Image.open(jpg_res.output_paths[0]) as img150:
        w150, h150 = img150.size
        assert img150.mode == "RGB"
        assert abs((w150 / w72) - (150.0 / 72.0)) < 0.05
        assert abs((h150 / h72) - (150.0 / 72.0)) < 0.05


def test_pdf_to_images_collision_errors_and_cancel_rollback(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    src = fixtures_dir / "text_3_pages.pdf"
    out_dir = tmp_path / "collision"
    out_dir.mkdir()

    existing = out_dir / "text_3_pages_page_01.png"
    existing.write_bytes(b"keep-me")

    first = pdf_to_images(src, output_dir=out_dir, page_ranges="1", dpi=72)
    assert first.output_paths[0].name == "text_3_pages_page_01 (1).png"
    assert existing.read_bytes() == b"keep-me"

    # Validation errors
    with pytest.raises(InvalidPageRangeError):
        pdf_to_images(src, output_dir=out_dir, page_ranges="1-99")
    for bad_dpi in (50, 400, True, False):
        with pytest.raises(ValueError):
            pdf_to_images(src, output_dir=out_dir, dpi=bad_dpi)
    with pytest.raises(ValueError):
        pdf_to_images(src, output_dir=out_dir, jpeg_quality=0)
    with pytest.raises(EncryptedPdfError):
        pdf_to_images(fixtures_dir / "encrypted.pdf", output_dir=out_dir)
    with pytest.raises(CorruptedPdfError):
        pdf_to_images(fixtures_dir / "corrupted.pdf", output_dir=out_dir)
    with pytest.raises(PdfWriteError):
        pdf_to_images(src, output_dir=tmp_path / "does_not_exist")

    # Mid-export cancellation removes newly created files and leaves pre-existing files untouched
    cancel_dir = tmp_path / "rollback"
    cancel_dir.mkdir()
    preexisting = cancel_dir / "already_here.png"
    preexisting.write_bytes(b"stay-safe")

    state = {"calls": 0}

    def cancel_after_first() -> bool:
        state["calls"] += 1
        return state["calls"] >= 4

    with pytest.raises(CancelledError):
        pdf_to_images(src, output_dir=cancel_dir, dpi=72, is_cancelled=cancel_after_first)

    assert sorted(p.name for p in cancel_dir.iterdir()) == ["already_here.png"]
    assert preexisting.read_bytes() == b"stay-safe"

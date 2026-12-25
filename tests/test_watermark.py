"""Unit and visual render tests for text/image watermarks and page numbering."""

from pathlib import Path

import pikepdf
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageChops

from pdftoolkit.core import (
    CancelledError,
    CorruptedPdfError,
    EncryptedPdfError,
    InvalidImageError,
    InvalidWatermarkError,
    PageNumberFormat,
    PageNumberPosition,
    PdfNotFoundError,
    WatermarkPosition,
    add_image_watermark,
    add_page_numbers,
    add_text_watermark,
)


def _render_page_rgb(pdf_path: Path, page_index: int = 0, scale: float = 1.0) -> Image.Image:
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        page = doc[page_index]
        bitmap = None
        try:
            bitmap = page.render(scale=scale)
            return bitmap.to_pil().convert("RGB").copy()
        finally:
            if bitmap is not None:
                bitmap.close()
            page.close()
    finally:
        doc.close()


def _diff_pixel_count(img_a: Image.Image, img_b: Image.Image, threshold: int = 8) -> int:
    diff = ImageChops.difference(img_a, img_b)
    gray = diff.convert("L")
    data = gray.get_flattened_data() if hasattr(gray, "get_flattened_data") else gray.getdata()
    return sum(1 for px in data if px > threshold)


def _make_blank_pdf(path: Path, *, pages: int = 1, rotate: int = 0) -> Path:
    with pikepdf.Pdf.new() as pdf:
        for _ in range(pages):
            page = pdf.add_blank_page(page_size=(595, 842))
            if rotate:
                page.obj.Rotate = rotate
        pdf.save(path)
    return path


def _make_flagged_pdf(path: Path) -> Path:
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page(page_size=(595, 842))
        xmp = (
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
            b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            b'<rdf:Description rdf:about="" xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/" '
            b'pdfaid:part="1" pdfaid:conformance="B"/></rdf:RDF></x:xmpmeta>'
        )
        meta = pdf.make_stream(xmp)
        meta.Type = pikepdf.Name.Metadata
        meta.Subtype = pikepdf.Name.XML
        pdf.Root.Metadata = meta
        sig_val = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Sig,
                Filter=pikepdf.Name("/Adobe.PPKLite"),
                ByteRange=[0, 10, 20, 30],
            )
        )
        sig_field = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Widget,
                FT=pikepdf.Name.Sig,
                T="Sig1",
                V=sig_val,
                Rect=[0, 0, 0, 0],
            )
        )
        pdf.pages[0].obj.Annots = pikepdf.Array([sig_field])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([sig_field]), SigFlags=3)
        pdf.save(path, object_stream_mode=pikepdf.ObjectStreamMode.disable)
    return path


def test_add_text_watermark_turkish_and_page_ranges(fixtures_dir: Path, tmp_path: Path) -> None:
    src = fixtures_dir / "text_3_pages.pdf"
    out = tmp_path / "wm_text.pdf"
    progress_calls: list[tuple[int, int]] = []

    res = add_text_watermark(
        src,
        "GİZLİ ÖRNEK",
        opacity=0.45,
        angle=35.0,
        font_size=52,
        color=(200, 30, 30),
        position=WatermarkPosition.CENTER,
        page_ranges="1, 3",
        output=out,
        progress=lambda done, total: progress_calls.append((done, total)),
    )
    assert res.output_path == out
    assert res.total_pages == 3
    assert res.modified_pages == 2
    assert res.output_size == out.stat().st_size > 0
    assert progress_calls == [(1, 2), (2, 2)]

    # Pages 1 and 3 changed visually; page 2 stayed pixel-identical
    assert _diff_pixel_count(_render_page_rgb(src, 0), _render_page_rgb(out, 0)) > 200
    assert _diff_pixel_count(_render_page_rgb(src, 1), _render_page_rgb(out, 1)) == 0
    assert _diff_pixel_count(_render_page_rgb(src, 2), _render_page_rgb(out, 2)) > 200

    # Validation errors
    for bad_text in ("", "   "):
        with pytest.raises(InvalidWatermarkError):
            add_text_watermark(src, bad_text)
    for bad_opacity in (0.01, 1.5, True):
        with pytest.raises(InvalidWatermarkError):
            add_text_watermark(src, "TEST", opacity=bad_opacity)
    for bad_size in (4, 250, False):
        with pytest.raises(InvalidWatermarkError):
            add_text_watermark(src, "TEST", font_size=bad_size)
    with pytest.raises(InvalidWatermarkError):
        add_text_watermark(src, "TEST", angle=400.0)
    with pytest.raises(InvalidWatermarkError):
        add_text_watermark(src, "TEST", color=(300, 0, 0))


def test_add_image_watermark_alpha_and_validation(tmp_path: Path) -> None:
    src = _make_blank_pdf(tmp_path / "blank.pdf", pages=2)
    logo = tmp_path / "logo.png"
    img = Image.new("RGBA", (120, 60), (220, 20, 20, 255))
    img.save(logo, format="PNG")

    out = tmp_path / "wm_img.pdf"
    res = add_image_watermark(
        src,
        logo,
        opacity=0.5,
        scale=0.35,
        angle=0.0,
        position=WatermarkPosition.TOP_RIGHT,
        output=out,
    )
    assert res.modified_pages == 2
    rendered = _render_page_rgb(out, 0)
    base = _render_page_rgb(src, 0)
    assert _diff_pixel_count(base, rendered) > 500
    # Top-right quadrant should contain the watermark pixels, bottom-left should remain white
    top_right = rendered.crop((rendered.width // 2, 0, rendered.width, rendered.height // 2))
    bottom_left = rendered.crop((0, rendered.height // 2, rendered.width // 2, rendered.height))
    base_tr = base.crop((base.width // 2, 0, base.width, base.height // 2))
    base_bl = base.crop((0, base.height // 2, base.width // 2, base.height))
    assert _diff_pixel_count(base_tr, top_right) > 500
    assert _diff_pixel_count(base_bl, bottom_left) == 0

    # Errors
    with pytest.raises(PdfNotFoundError):
        add_image_watermark(src, tmp_path / "missing.png")
    bad_ext = tmp_path / "note.txt"
    bad_ext.write_text("nope", encoding="utf-8")
    with pytest.raises(InvalidImageError):
        add_image_watermark(src, bad_ext)
    corrupt = tmp_path / "bad.png"
    corrupt.write_bytes(b"not-a-png")
    with pytest.raises(InvalidImageError):
        add_image_watermark(src, corrupt)
    with pytest.raises(InvalidWatermarkError):
        add_image_watermark(src, logo, scale=0.01)
    with pytest.raises(InvalidWatermarkError):
        add_image_watermark(src, logo, opacity=0.0)


def test_add_page_numbers_formats_and_rotated_page(tmp_path: Path) -> None:
    src = _make_blank_pdf(tmp_path / "three.pdf", pages=3)

    for fmt in (
        PageNumberFormat.NUMBER_ONLY,
        PageNumberFormat.PAGE_OF_TOTAL,
        PageNumberFormat.DASHED,
    ):
        out = tmp_path / f"num_{fmt.value}.pdf"
        res = add_page_numbers(
            src,
            position=PageNumberPosition.BOTTOM_CENTER,
            number_format=fmt,
            start_number=5,
            font_size=14,
            margin_pt=24.0,
            output=out,
        )
        assert res.total_pages == 3
        assert res.numbered_pages == 3
        assert _diff_pixel_count(_render_page_rgb(src, 0), _render_page_rgb(out, 0)) > 20

    # Rotated /Rotate=90 page: viewer bottom-center band must contain the page number
    rot_src = _make_blank_pdf(tmp_path / "rot90.pdf", pages=1, rotate=90)
    rot_out = tmp_path / "rot90_num.pdf"
    add_page_numbers(
        rot_src,
        position=PageNumberPosition.BOTTOM_CENTER,
        number_format=PageNumberFormat.PAGE_OF_TOTAL,
        font_size=16,
        margin_pt=24.0,
        output=rot_out,
    )
    rot_base = _render_page_rgb(rot_src, 0)
    rot_img = _render_page_rgb(rot_out, 0)
    w, h = rot_img.size
    bottom_band_diff = _diff_pixel_count(
        rot_base.crop((w // 3, int(h * 0.8), (w * 2) // 3, h)),
        rot_img.crop((w // 3, int(h * 0.8), (w * 2) // 3, h)),
    )
    top_band_diff = _diff_pixel_count(
        rot_base.crop((0, 0, w, int(h * 0.5))),
        rot_img.crop((0, 0, w, int(h * 0.5))),
    )
    assert bottom_band_diff > 20
    assert top_band_diff == 0

    # Validation errors
    with pytest.raises(InvalidWatermarkError):
        add_page_numbers(src, start_number=0)
    with pytest.raises(InvalidWatermarkError):
        add_page_numbers(src, font_size=4)
    with pytest.raises(InvalidWatermarkError):
        add_page_numbers(src, margin_pt=2.0)


def test_watermark_shared_safety_integrity_and_cancel(fixtures_dir: Path, tmp_path: Path) -> None:
    src = _make_blank_pdf(tmp_path / "safe.pdf", pages=2)
    orig_bytes = src.read_bytes()

    # output == source redirects without overwriting
    redirected = add_text_watermark(src, "COPY", output=src)
    assert redirected.output_path != src
    assert src.read_bytes() == orig_bytes

    # Collision numbering (1)
    first = add_page_numbers(src)
    second = add_page_numbers(src)
    assert first.output_path == tmp_path / "safe_numbered.pdf"
    assert second.output_path == tmp_path / "safe_numbered (1).pdf"

    # Encrypted / corrupted errors
    with pytest.raises(EncryptedPdfError):
        add_text_watermark(fixtures_dir / "encrypted.pdf", "SECRET")
    with pytest.raises(CorruptedPdfError):
        add_page_numbers(fixtures_dir / "corrupted.pdf")

    # Integrity flags
    flagged = _make_flagged_pdf(tmp_path / "flagged.pdf")
    flagged_res = add_text_watermark(flagged, "STAMP", output=tmp_path / "flagged_out.pdf")
    assert flagged_res.has_digital_signature
    assert flagged_res.is_pdfa

    # Cancellation leaves no .tmp or output file
    cancel_dir = tmp_path / "cancel_wm"
    cancel_dir.mkdir()
    with pytest.raises(CancelledError):
        add_text_watermark(
            src,
            "ABORT",
            output=cancel_dir / "aborted.pdf",
            is_cancelled=lambda: True,
        )
    assert not list(cancel_dir.iterdir())

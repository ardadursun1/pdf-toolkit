import hashlib
import shutil
from pathlib import Path

import pikepdf
import pytest
from PIL import Image

from pdftoolkit.core import (
    CancelledError,
    CompressionPreset,
    CorruptedPdfError,
    EncryptedPdfError,
    PdfNotFoundError,
    PdfWriteError,
    compress_pdf,
    get_pdf_info,
)


def test_preset_values() -> None:
    assert (CompressionPreset.LOW.target_dpi, CompressionPreset.LOW.jpeg_quality) == (200, 85)
    assert (CompressionPreset.MEDIUM.target_dpi, CompressionPreset.MEDIUM.jpeg_quality) == (
        150,
        75,
    )
    assert (CompressionPreset.HIGH.target_dpi, CompressionPreset.HIGH.jpeg_quality) == (100, 60)


def test_compress_large_rgb_reduces_size_and_preserves_pages(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    src = tmp_path / "image_large_rgb.pdf"
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", src)
    before_hash = hashlib.sha256(src.read_bytes()).hexdigest()

    result = compress_pdf(src, preset=CompressionPreset.MEDIUM)

    assert not result.already_optimized
    assert result.output_path == tmp_path / "image_large_rgb_compressed.pdf"
    assert result.output_path is not None and result.output_path.is_file()
    assert result.compressed_size < result.original_size
    assert result.savings_percent > 0
    assert result.images_processed == 1
    assert result.images_skipped == 0
    # Original untouched
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before_hash
    # Output is valid and has same page count and preserved text
    info = get_pdf_info(result.output_path)
    assert info.page_count == 1
    with pikepdf.open(result.output_path) as pdf:
        raw_content = pdf.pages[0].Contents.read_bytes()
        assert b"Large RGB Image Page" in raw_content


def test_presets_order_sizes(fixtures_dir: Path, tmp_path: Path) -> None:
    src = fixtures_dir / "image_large_rgb.pdf"
    low = compress_pdf(src, preset=CompressionPreset.LOW, output=tmp_path / "low.pdf")
    med = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=tmp_path / "med.pdf")
    high = compress_pdf(src, preset=CompressionPreset.HIGH, output=tmp_path / "high.pdf")

    assert high.compressed_size < med.compressed_size < low.compressed_size < low.original_size


def test_alpha_image_is_skipped_and_preserved(fixtures_dir: Path, tmp_path: Path) -> None:
    src = fixtures_dir / "image_alpha.pdf"
    out = tmp_path / "alpha_out.pdf"

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=out)

    assert result.images_skipped >= 1
    assert result.images_processed == 0
    if result.output_path is not None:
        with pikepdf.open(result.output_path) as pdf:
            im = pdf.pages[0].Resources.XObject.Im0
            assert "/SMask" in im


def test_shared_image_processed_once_and_reference_preserved(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    src = fixtures_dir / "image_shared_2_pages.pdf"
    out = tmp_path / "shared_out.pdf"

    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert result.images_processed == 1
    assert result.output_path is not None
    with pikepdf.open(result.output_path) as pdf:
        assert len(pdf.pages) == 2
        im_p1 = pdf.pages[0].Resources.XObject.Im0
        im_p2 = pdf.pages[1].Resources.XObject.Im0
        assert im_p1.objgen == im_p2.objgen


def test_multipage_images_compressed(fixtures_dir: Path, tmp_path: Path) -> None:
    src = fixtures_dir / "image_multipage.pdf"
    out = tmp_path / "multi_out.pdf"

    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert not result.already_optimized
    assert result.images_processed == 3
    assert result.output_path is not None
    assert get_pdf_info(result.output_path).page_count == 3


def test_small_image_is_not_upscaled(tmp_path: Path) -> None:
    # 100x100 px on A4 (~12 DPI << 200 DPI) -> must stay unchanged
    src = tmp_path / "small.pdf"
    pdf = pikepdf.new()
    img = Image.new("RGB", (100, 100), color=(120, 40, 200))
    stream = pdf.make_stream(img.tobytes())
    stream.Type = pikepdf.Name.XObject
    stream.Subtype = pikepdf.Name.Image
    stream.Width, stream.Height = 100, 100
    stream.ColorSpace = pikepdf.Name.DeviceRGB
    stream.BitsPerComponent = 8
    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 595, 842],
            Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=stream)),
            Contents=pdf.make_stream(b"q 100 0 0 100 50 50 cm /Im0 Do Q"),
        )
    )
    pdf.pages.append(page)
    pdf.save(src)

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=tmp_path / "out.pdf")

    assert result.images_processed == 0
    assert result.images_unchanged == 1


def test_already_optimized_produces_no_output_file(fixtures_dir: Path, tmp_path: Path) -> None:
    # Pre-compress maximally, then compress again -> should be already_optimized
    first = tmp_path / "first.pdf"
    with pikepdf.open(fixtures_dir / "text_3_pages.pdf") as pdf:
        pdf.remove_unreferenced_resources()
        pdf.save(
            first,
            compress_streams=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
        )

    second_out = tmp_path / "second.pdf"
    result = compress_pdf(first, preset=CompressionPreset.LOW, output=second_out)

    assert result.already_optimized
    assert result.output_path is None
    assert result.savings_percent == 0.0
    assert not second_out.exists()


def test_does_not_overwrite_existing_output(fixtures_dir: Path, tmp_path: Path) -> None:
    src = tmp_path / "doc.pdf"
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", src)
    existing = tmp_path / "doc_compressed.pdf"
    existing.write_bytes(b"keep me")

    result = compress_pdf(src, preset=CompressionPreset.HIGH)

    assert result.output_path == tmp_path / "doc_compressed (1).pdf"
    assert existing.read_bytes() == b"keep me"


def test_progress_and_cancellation(fixtures_dir: Path, tmp_path: Path) -> None:
    src = fixtures_dir / "image_multipage.pdf"
    out = tmp_path / "cancelled.pdf"
    calls: list[tuple[int, int]] = []

    with pytest.raises(CancelledError):
        compress_pdf(
            src,
            output=out,
            progress=lambda done, total: calls.append((done, total)),
            is_cancelled=lambda: len(calls) >= 2,
        )

    assert not out.exists()
    # No leftover temporary files
    assert list(tmp_path.iterdir()) == []


def test_unsupported_color_spaces_and_1bit_are_skipped(tmp_path: Path) -> None:
    src = tmp_path / "cmyk_and_1bit.pdf"
    pdf = pikepdf.new()
    cmyk = pdf.make_stream(b"\x00" * (400 * 400 * 4))
    cmyk.Type = pikepdf.Name.XObject
    cmyk.Subtype = pikepdf.Name.Image
    cmyk.Width, cmyk.Height = 400, 400
    cmyk.ColorSpace = pikepdf.Name.DeviceCMYK
    cmyk.BitsPerComponent = 8

    mono = pdf.make_stream(b"\xff" * (400 * 50))
    mono.Type = pikepdf.Name.XObject
    mono.Subtype = pikepdf.Name.Image
    mono.Width, mono.Height = 400, 400
    mono.ColorSpace = pikepdf.Name.DeviceGray
    mono.BitsPerComponent = 1

    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 595, 842],
            Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=cmyk, Im1=mono)),
            Contents=pdf.make_stream(b"q 100 0 0 100 50 50 cm /Im0 Do /Im1 Do Q"),
        )
    )
    pdf.pages.append(page)
    pdf.save(src)

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=tmp_path / "out.pdf")

    assert result.images_skipped == 2
    assert result.images_processed == 0


def test_error_handling_on_invalid_inputs(fixtures_dir: Path, tmp_path: Path) -> None:
    with pytest.raises(EncryptedPdfError):
        compress_pdf(fixtures_dir / "encrypted.pdf", output=tmp_path / "a.pdf")

    with pytest.raises(CorruptedPdfError):
        compress_pdf(fixtures_dir / "corrupted.pdf", output=tmp_path / "b.pdf")

    with pytest.raises(PdfNotFoundError):
        compress_pdf(tmp_path / "missing.pdf", output=tmp_path / "c.pdf")

    with pytest.raises(PdfWriteError):
        compress_pdf(
            fixtures_dir / "image_large_rgb.pdf",
            output=tmp_path / "nonexistent_dir" / "out.pdf",
        )


def test_source_equals_output_does_not_overwrite_original(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    src = tmp_path / "same_name.pdf"
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", src)
    before_hash = hashlib.sha256(src.read_bytes()).hexdigest()

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=src)

    assert hashlib.sha256(src.read_bytes()).hexdigest() == before_hash
    assert result.output_path == tmp_path / "same_name (1).pdf"
    assert result.output_path is not None and result.output_path.is_file()


def test_turkish_characters_and_spaces_in_path(fixtures_dir: Path, tmp_path: Path) -> None:
    nested = tmp_path / "Türkçe Klasör şğıüöç ŞĞİÜÖÇ"
    nested.mkdir()
    src = nested / "örnek döküman şğı 2026.pdf"
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", src)

    result = compress_pdf(src, preset=CompressionPreset.MEDIUM)

    assert not result.already_optimized
    assert result.output_path == nested / "örnek döküman şğı 2026_compressed.pdf"
    assert result.output_path is not None and result.output_path.is_file()
    assert get_pdf_info(result.output_path).page_count == 1

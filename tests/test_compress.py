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
    # 300x200 px placed on 3x2 inches (216x144 pt -> 100 DPI <= 150 DPI target) -> unchanged
    src = tmp_path / "small.pdf"
    pdf = pikepdf.new()
    img = Image.new("RGB", (300, 200), color=(120, 40, 200))
    stream = pdf.make_stream(img.tobytes())
    stream.Type = pikepdf.Name.XObject
    stream.Subtype = pikepdf.Name.Image
    stream.Width, stream.Height = 300, 200
    stream.ColorSpace = pikepdf.Name.DeviceRGB
    stream.BitsPerComponent = 8
    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 595, 842],
            Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=stream)),
            Contents=pdf.make_stream(b"q 216 0 0 144 50 50 cm /Im0 Do Q"),
        )
    )
    pdf.pages.append(page)
    pdf.save(src)

    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=tmp_path / "out.pdf")

    assert result.images_processed == 0
    assert result.images_unchanged == 1
    assert result.unchanged_reasons == {"dpi_below_target": 1}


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
    assert result.output_path == tmp_path / "same_name_compressed.pdf"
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


def test_skip_reasons_breakdown_all_categories(tmp_path: Path) -> None:
    src = tmp_path / "all_skip_reasons.pdf"
    pdf = pikepdf.new()

    def make_base_stream(raw: bytes = b"\x00" * 64) -> pikepdf.Stream:
        s = pdf.make_stream(raw)
        s.Type = pikepdf.Name.XObject
        s.Subtype = pikepdf.Name.Image
        s.Width, s.Height = 8, 8
        s.BitsPerComponent = 8
        s.ColorSpace = pikepdf.Name.DeviceRGB
        return s

    im_smask = make_base_stream()
    im_smask.SMask = make_base_stream()

    im_mask = make_base_stream()
    im_mask.Mask = pikepdf.Array([0, 0])

    im_imagemask = make_base_stream()
    im_imagemask.ImageMask = True

    im_1bit = make_base_stream()
    im_1bit.BitsPerComponent = 1
    im_1bit.ColorSpace = pikepdf.Name.DeviceGray

    im_jbig2 = make_base_stream()
    im_jbig2.Filter = pikepdf.Name.JBIG2Decode

    im_ccitt = make_base_stream()
    im_ccitt.Filter = pikepdf.Name.CCITTFaxDecode

    im_indexed = make_base_stream()
    im_indexed.ColorSpace = pikepdf.Array(
        [pikepdf.Name.Indexed, pikepdf.Name.DeviceRGB, 1, b"\x00\x00\x00\xff\xff\xff"]
    )

    im_cmyk = make_base_stream()
    im_cmyk.ColorSpace = pikepdf.Name.DeviceCMYK

    im_unknown_cs = make_base_stream()
    im_unknown_cs.ColorSpace = pikepdf.Name("/CalRGB")

    xobjs = pikepdf.Dictionary(
        ImSmask=im_smask,
        ImMask=im_mask,
        ImImageMask=im_imagemask,
        Im1Bit=im_1bit,
        ImJbig2=im_jbig2,
        ImCcitt=im_ccitt,
        ImIndexed=im_indexed,
        ImCmyk=im_cmyk,
        ImUnknownCs=im_unknown_cs,
    )
    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 595, 842],
            Resources=pikepdf.Dictionary(XObject=xobjs),
            Contents=pdf.make_stream(b""),
        )
    )
    pdf.pages.append(page)
    pdf.save(src)

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=tmp_path / "out.pdf")

    assert result.images_processed == 0
    assert result.images_skipped == 9
    assert result.skip_reasons == {
        "smask": 1,
        "mask": 1,
        "imagemask": 1,
        "1bit": 1,
        "jbig2": 1,
        "ccitt": 1,
        "indexed": 1,
        "cmyk": 1,
        "unknown_colorspace": 1,
    }


def test_unchanged_reasons_dpi_below_target_and_not_smaller(tmp_path: Path) -> None:
    src = tmp_path / "unchanged_reasons.pdf"
    pdf = pikepdf.new()

    # 1) Low-DPI placement: 100x100 placed at 100x100 pt (~72 DPI <= 200 DPI) -> dpi_below_target
    small_img = Image.new("RGB", (100, 100), color=(10, 20, 30))
    im_small = pdf.make_stream(small_img.tobytes())
    im_small.Type = pikepdf.Name.XObject
    im_small.Subtype = pikepdf.Name.Image
    im_small.Width, im_small.Height = 100, 100
    im_small.ColorSpace = pikepdf.Name.DeviceRGB
    im_small.BitsPerComponent = 8

    # 2) Solid-color 300x300 px placed at 72x72 pt (300 DPI > 200 DPI),
    # Flate compresses solid zero bytes to ~300 B whereas JPEG at 200x200 is ~850 B -> not_smaller
    solid_img = Image.new("RGB", (300, 300), color=(0, 0, 0))
    im_not_smaller = pdf.make_stream(solid_img.tobytes())
    im_not_smaller.Type = pikepdf.Name.XObject
    im_not_smaller.Subtype = pikepdf.Name.Image
    im_not_smaller.Width, im_not_smaller.Height = 300, 300
    im_not_smaller.ColorSpace = pikepdf.Name.DeviceRGB
    im_not_smaller.BitsPerComponent = 8

    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 595, 842],
            Resources=pikepdf.Dictionary(
                XObject=pikepdf.Dictionary(ImSmall=im_small, ImSolid=im_not_smaller)
            ),
            Contents=pdf.make_stream(
                b"q 100 0 0 100 0 0 cm /ImSmall Do Q q 72 0 0 72 0 0 cm /ImSolid Do Q"
            ),
        )
    )
    pdf.pages.append(page)
    pdf.save(src)

    result = compress_pdf(src, preset=CompressionPreset.LOW, output=tmp_path / "out.pdf")

    assert result.images_processed == 0
    assert result.images_unchanged == 2
    assert result.unchanged_reasons == {
        "dpi_below_target": 1,
        "not_smaller": 1,
    }


def test_striped_pdf_all_strips_processed_and_render_matches(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    from scripts.try_compress import mean_absolute_pixel_diff, render_page_pil

    src = fixtures_dir / "image_striped.pdf"
    out = tmp_path / "striped_out.pdf"

    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert not result.already_optimized
    assert result.images_processed == 8
    assert result.images_skipped == 0
    assert result.images_unchanged == 0
    assert result.savings_percent > 50.0
    assert result.output_path is not None

    orig_render = render_page_pil(src, page_index=0, scale=1.0)
    comp_render = render_page_pil(result.output_path, page_index=0, scale=1.0)
    mad = mean_absolute_pixel_diff(orig_render, comp_render)
    assert mad < 12.0


def test_rotated_ctm_pdf_compressed_and_render_matches(fixtures_dir: Path, tmp_path: Path) -> None:
    from scripts.try_compress import mean_absolute_pixel_diff, render_page_pil

    src = fixtures_dir / "image_rotated_ctm.pdf"
    out = tmp_path / "rotated_out.pdf"

    # ref_dpi is 216 DPI (min of 288 and 216); HIGH preset target is 100 DPI -> processed
    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=out)

    assert not result.already_optimized
    assert result.images_processed == 1
    assert result.output_path is not None

    orig_render = render_page_pil(src, page_index=0, scale=1.0)
    comp_render = render_page_pil(result.output_path, page_index=0, scale=1.0)
    mad = mean_absolute_pixel_diff(orig_render, comp_render)
    assert mad < 12.0


def test_small_placed_large_pixel_image_resized_to_target_dpi_times_inches(
    tmp_path: Path,
) -> None:
    from tests.fixtures.make_fixtures import _make_image_stream, _make_sample_rgb_image

    # 3000 x 2000 px placed on 3 x 2 inches (216 x 144 pt) -> 1000 DPI in both axes.
    # At MEDIUM (150 DPI), output pixel dimensions must be ~ (150*3, 150*2) = (450, 300).
    src = tmp_path / "small_placed.pdf"
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(3000, 2000, seed=11)
    stream = _make_image_stream(pdf, img)
    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 595, 842],
            Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=stream)),
            Contents=pdf.make_stream(b"q 216 0 0 144 72 72 cm /Im0 Do Q"),
        )
    )
    pdf.pages.append(page)
    pdf.save(src)

    out = tmp_path / "small_placed_out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert result.images_processed == 1
    assert result.output_path is not None
    with pikepdf.open(result.output_path) as out_pdf:
        im_out = out_pdf.pages[0].Resources.XObject.Im0
        assert (int(im_out.Width), int(im_out.Height)) == (450, 300)


def test_shared_image_different_sizes_uses_lowest_dpi_placement(tmp_path: Path) -> None:
    from tests.fixtures.make_fixtures import _make_image_stream, _make_sample_rgb_image

    from pdftoolkit.core.placement import collect_image_placements, compute_ref_dpi

    # 1800 x 1200 px image:
    # Page 1: placed at 6 x 4 inches (432 x 288 pt) -> 300 DPI
    # Page 2: placed at 3 x 2 inches (216 x 144 pt) -> 600 DPI
    # ref_dpi = 300 DPI. At MEDIUM (150 DPI), scale = 0.5 -> new size 900 x 600 px,
    # so Page 1 becomes 150 DPI and Page 2 becomes 300 DPI (both >= 150 DPI).
    src = tmp_path / "shared_two_sizes.pdf"
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(1800, 1200, seed=19)
    shared = _make_image_stream(pdf, img)

    for content in (
        b"q 432 0 0 288 50 50 cm /Im0 Do Q",
        b"q 216 0 0 144 50 50 cm /Im0 Do Q",
    ):
        pdf.pages.append(
            pikepdf.Page(
                pikepdf.Dictionary(
                    Type=pikepdf.Name.Page,
                    MediaBox=[0, 0, 595, 842],
                    Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=shared)),
                    Contents=pdf.make_stream(content),
                )
            )
        )
    pdf.save(src)

    out = tmp_path / "shared_two_sizes_out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert result.images_processed == 1
    assert result.output_path is not None
    with pikepdf.open(result.output_path) as out_pdf:
        placements = collect_image_placements(out_pdf)
        assert len(placements) == 1
        only_list = next(iter(placements.values()))
        assert len(only_list) == 2
        assert compute_ref_dpi(only_list) == pytest.approx(150.0, rel=1e-2)
        for p in only_list:
            assert p.dpi_x >= 150.0 - 0.5
            assert p.dpi_y >= 150.0 - 0.5


def test_form_xobject_with_scale_and_90_degree_rotation(tmp_path: Path) -> None:
    from tests.fixtures.make_fixtures import _make_image_stream, _make_sample_rgb_image

    from pdftoolkit.core.placement import collect_image_placements, compute_ref_dpi

    # Form /Matrix scales by (2, 2); inside the Form, the image is rotated 90 deg with
    # size (108, 72) pt -> net placed size on page is (216, 144) pt = (3, 2) inches.
    # For a 900 x 600 px image, DPI is (900/3, 600/2) = (300, 300).
    src = tmp_path / "form_rotated.pdf"
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(900, 600, seed=23)
    im_stream = _make_image_stream(pdf, img)

    form_stream = pdf.make_stream(b"q 0 108 -72 0 100 100 cm /Im0 Do Q")
    form_stream.Type = pikepdf.Name.XObject
    form_stream.Subtype = pikepdf.Name.Form
    form_stream.BBox = [0, 0, 300, 300]
    form_stream.Matrix = [2, 0, 0, 2, 10, 20]
    form_stream.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=im_stream))

    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 595, 842],
            Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Fm0=form_stream)),
            Contents=pdf.make_stream(b"q /Fm0 Do Q"),
        )
    )
    pdf.pages.append(page)
    pdf.save(src)

    with pikepdf.open(src) as check_pdf:
        pl = collect_image_placements(check_pdf)
        only = next(iter(pl.values()))
        assert len(only) == 1
        assert only[0].width_pt == pytest.approx(216.0)
        assert only[0].height_pt == pytest.approx(144.0)
        assert compute_ref_dpi(only) == pytest.approx(300.0)

    out = tmp_path / "form_rotated_out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)
    assert result.images_processed == 1


def test_unplaced_image_skipped_with_placement_unknown(tmp_path: Path) -> None:
    from tests.fixtures.make_fixtures import _make_image_stream, _make_sample_rgb_image

    src = tmp_path / "unplaced.pdf"
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(1000, 1000, seed=31)
    stream = _make_image_stream(pdf, img)

    # Image is in page Resources/XObject, but content stream never invokes /Im0 Do
    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 595, 842],
            Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=stream)),
            Contents=pdf.make_stream(b"q Q"),
        )
    )
    pdf.pages.append(page)
    pdf.save(src)

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=tmp_path / "out.pdf")

    assert result.images_processed == 0
    assert result.images_skipped == 1
    assert result.skip_reasons == {"placement_unknown": 1}


def test_permission_error_retries_twice_then_succeeds(
    fixtures_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pdftoolkit.core.compress as compress_mod

    sleeps: list[float] = []
    monkeypatch.setattr(compress_mod.time, "sleep", lambda s: sleeps.append(s))

    orig_replace = compress_mod._replace_file
    replace_attempts = 0

    def flaky_replace(src: Path, dst: Path) -> None:
        nonlocal replace_attempts
        replace_attempts += 1
        if replace_attempts <= 2:
            raise PermissionError("transient lock")
        orig_replace(src, dst)

    orig_unlink = compress_mod._unlink_file
    unlink_attempts = 0

    def flaky_unlink(path: Path) -> None:
        nonlocal unlink_attempts
        unlink_attempts += 1
        if unlink_attempts <= 2:
            raise PermissionError("transient unlink lock")
        orig_unlink(path)

    monkeypatch.setattr(compress_mod, "_replace_file", flaky_replace)
    monkeypatch.setattr(compress_mod, "_unlink_file", flaky_unlink)

    out = tmp_path / "retry_ok.pdf"
    result = compress_pdf(
        fixtures_dir / "image_large_rgb.pdf", preset=CompressionPreset.HIGH, output=out
    )

    assert replace_attempts == 3
    assert sleeps[:2] == [0.05, 0.1]
    assert result.output_path == out
    assert out.is_file()
    assert [p for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []

    # Also verify _remove_file retries twice then succeeds on cleanup
    dummy_tmp = tmp_path / "cleanup.tmp"
    dummy_tmp.write_bytes(b"temp")
    compress_mod._remove_file(dummy_tmp)
    assert unlink_attempts == 3
    assert not dummy_tmp.exists()


def test_permission_error_exhausts_retries_raises_write_error_and_cleans_tmp(
    fixtures_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pdftoolkit.core.compress as compress_mod

    sleeps: list[float] = []
    monkeypatch.setattr(compress_mod.time, "sleep", lambda s: sleeps.append(s))

    replace_attempts = 0

    def always_locked_replace(src: Path, dst: Path) -> None:
        nonlocal replace_attempts
        replace_attempts += 1
        raise PermissionError("permanently locked")

    monkeypatch.setattr(compress_mod, "_replace_file", always_locked_replace)

    out = tmp_path / "never_written.pdf"
    with pytest.raises(PdfWriteError):
        compress_pdf(
            fixtures_dir / "image_large_rgb.pdf", preset=CompressionPreset.HIGH, output=out
        )

    assert replace_attempts == 5
    assert sleeps == [0.05, 0.1, 0.2, 0.4]
    assert not out.exists()
    assert list(tmp_path.iterdir()) == []


def test_unwritable_output_dir_fails_before_processing_any_image(
    fixtures_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pdftoolkit.core.compress as compress_mod

    process_calls = 0
    orig_process = compress_mod._process_image

    def spy_process(*args: object, **kwargs: object) -> object:
        nonlocal process_calls
        process_calls += 1
        return orig_process(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(compress_mod, "_process_image", spy_process)

    with pytest.raises(PdfWriteError):
        compress_pdf(
            fixtures_dir / "image_multipage.pdf",
            preset=CompressionPreset.MEDIUM,
            output=tmp_path / "missing_folder" / "out.pdf",
        )

    assert process_calls == 0


def test_keyboard_interrupt_cleans_up_temp_file(fixtures_dir: Path, tmp_path: Path) -> None:
    out = tmp_path / "interrupted.pdf"
    calls = 0

    def raise_kb_interrupt() -> bool:
        nonlocal calls
        calls += 1
        if calls >= 2:
            raise KeyboardInterrupt
        return False

    with pytest.raises(KeyboardInterrupt):
        compress_pdf(
            fixtures_dir / "image_multipage.pdf",
            preset=CompressionPreset.MEDIUM,
            output=out,
            is_cancelled=raise_kb_interrupt,
        )

    assert not out.exists()
    assert list(tmp_path.iterdir()) == []


def test_unexpected_error_during_processing_cleans_up_temp_file(
    fixtures_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pdftoolkit.core.compress as compress_mod

    def boom(*_args: object, **_kwargs: object) -> object:
        raise pikepdf.PdfError("simulated mid-stream corruption")

    monkeypatch.setattr(compress_mod, "_process_image", boom)

    out = tmp_path / "failed.pdf"
    with pytest.raises(CorruptedPdfError):
        compress_pdf(
            fixtures_dir / "image_large_rgb.pdf",
            preset=CompressionPreset.MEDIUM,
            output=out,
        )

    assert not out.exists()
    assert list(tmp_path.iterdir()) == []

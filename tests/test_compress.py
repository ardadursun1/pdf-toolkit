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


def test_alpha_smask_image_is_compressed_and_preserved(fixtures_dir: Path, tmp_path: Path) -> None:
    # Standard SMask is now compressed while preserving /SMask; /Matte SMask is skipped.
    src = fixtures_dir / "image_alpha.pdf"
    out = tmp_path / "alpha_out.pdf"

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=out)

    assert result.images_processed == 1
    assert result.images_skipped == 0
    assert result.output_path is not None
    with pikepdf.open(result.output_path) as pdf:
        im = pdf.pages[0].Resources.XObject.Im0
        assert "/SMask" in im
        smask = im.SMask
        assert (int(im.Width), int(im.Height)) == (int(smask.Width), int(smask.Height))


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

    im_smask_matte = make_base_stream()
    sm_matte = make_base_stream(b"\x00" * 64)
    sm_matte.ColorSpace = pikepdf.Name.DeviceGray
    sm_matte.Matte = [0, 0, 0]
    im_smask_matte.SMask = sm_matte

    im_smask_in_data = make_base_stream()
    im_smask_in_data.SMaskInData = 1

    im_smask_unsupported = make_base_stream()
    sm_bad = make_base_stream(b"\x00" * 64)
    sm_bad.ColorSpace = pikepdf.Name.DeviceGray
    sm_bad.Decode = [1, 0]
    im_smask_unsupported.SMask = sm_bad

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

    im_decode = make_base_stream()
    im_decode.Decode = [1, 0, 1, 0, 1, 0]

    xobjs = pikepdf.Dictionary(
        ImSmaskMatte=im_smask_matte,
        ImSmaskInData=im_smask_in_data,
        ImSmaskUnsupported=im_smask_unsupported,
        ImMask=im_mask,
        ImImageMask=im_imagemask,
        Im1Bit=im_1bit,
        ImJbig2=im_jbig2,
        ImCcitt=im_ccitt,
        ImIndexed=im_indexed,
        ImCmyk=im_cmyk,
        ImUnknownCs=im_unknown_cs,
        ImDecode=im_decode,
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
    assert result.images_skipped == 12
    assert result.skip_reasons == {
        "smask_matte": 1,
        "smask_in_data": 1,
        "smask_unsupported": 1,
        "mask": 1,
        "imagemask": 1,
        "1bit": 1,
        "jbig2": 1,
        "ccitt": 1,
        "indexed": 1,
        "cmyk": 1,
        "unknown_colorspace": 1,
        "decode_array": 1,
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
    from scripts.try_compress import render_page_pil
    from tests.helpers import assert_renders_match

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
    assert_renders_match(orig_render, comp_render)


def test_rotated_ctm_pdf_compressed_and_render_matches(fixtures_dir: Path, tmp_path: Path) -> None:
    from scripts.try_compress import render_page_pil
    from tests.helpers import assert_renders_match

    src = fixtures_dir / "image_rotated_ctm.pdf"
    out = tmp_path / "rotated_out.pdf"

    # ref_dpi is 216 DPI (min of 288 and 216); HIGH preset target is 100 DPI -> processed
    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=out)

    assert not result.already_optimized
    assert result.images_processed == 1
    assert result.output_path is not None

    orig_render = render_page_pil(src, page_index=0, scale=1.0)
    comp_render = render_page_pil(result.output_path, page_index=0, scale=1.0)
    assert_renders_match(orig_render, comp_render)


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


def test_smask_rgb_small_placement_compressed_and_dimensions_match(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    from scripts.try_compress import render_page_pil
    from tests.helpers import assert_renders_match

    # 1800x1200 px placed on 3x2 inches (216x144 pt -> 600 DPI).
    # At MEDIUM (150 DPI), output size must be (450, 300) for both main image and SMask.
    src = fixtures_dir / "image_smask_rgb.pdf"
    out = tmp_path / "smask_rgb_out.pdf"

    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert not result.already_optimized
    assert result.images_processed == 1
    assert result.images_skipped == 0
    assert result.output_path == out
    assert get_pdf_info(out).page_count == 1

    with pikepdf.open(out) as pdf:
        im = pdf.pages[0].Resources.XObject.Im0
        smask = im.SMask
        assert (int(im.Width), int(im.Height)) == (450, 300)
        assert (int(smask.Width), int(smask.Height)) == (450, 300)
        assert str(smask.Filter) == "/FlateDecode"
        assert str(smask.ColorSpace) == "/DeviceGray"
        assert int(smask.BitsPerComponent) == 8

    assert_renders_match(render_page_pil(src), render_page_pil(out))


def test_smask_icc_rgb_preserves_colorspace_and_renders(fixtures_dir: Path, tmp_path: Path) -> None:
    import io

    from scripts.try_compress import render_page_pil
    from tests.helpers import assert_renders_match

    src = fixtures_dir / "image_smask_icc_rgb.pdf"
    out = tmp_path / "smask_icc_rgb_out.pdf"

    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert not result.already_optimized
    assert result.images_processed == 1
    assert result.output_path == out
    assert get_pdf_info(out).page_count == 1

    with pikepdf.open(out) as pdf:
        im = pdf.pages[0].Resources.XObject.Im0
        cs = im.ColorSpace
        assert isinstance(cs, pikepdf.Array)
        assert str(cs[0]) == "/ICCBased"
        assert int(cs[1].N) == 3
        assert (int(im.Width), int(im.Height)) == (450, 300)
        assert (int(im.SMask.Width), int(im.SMask.Height)) == (450, 300)
        # Ensure no redundant ICC profile was embedded inside the JPEG stream itself
        jpeg_pil = Image.open(io.BytesIO(im.read_raw_bytes()))
        assert jpeg_pil.info.get("icc_profile") is None

    assert_renders_match(render_page_pil(src), render_page_pil(out))


def test_smask_icc_gray_n1_compressed_and_renders(fixtures_dir: Path, tmp_path: Path) -> None:
    from scripts.try_compress import render_page_pil
    from tests.helpers import assert_renders_match

    src = fixtures_dir / "image_smask_icc_gray.pdf"
    out = tmp_path / "smask_icc_gray_out.pdf"

    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert not result.already_optimized
    assert result.images_processed == 1
    assert result.output_path == out
    assert get_pdf_info(out).page_count == 1

    with pikepdf.open(out) as pdf:
        im = pdf.pages[0].Resources.XObject.Im0
        cs = im.ColorSpace
        assert isinstance(cs, pikepdf.Array)
        assert str(cs[0]) == "/ICCBased"
        assert int(cs[1].N) == 1
        assert (int(im.Width), int(im.Height)) == (450, 300)
        assert (int(im.SMask.Width), int(im.SMask.Height)) == (450, 300)

    assert_renders_match(render_page_pil(src), render_page_pil(out))


def test_smask_halo_prevention_on_feathered_edge(fixtures_dir: Path, tmp_path: Path) -> None:
    from scripts.try_compress import render_page_pil
    from tests.helpers import assert_renders_match

    # The fixture has a bright circle (RGB ~248) with a soft feathered edge against
    # completely transparent pixels whose raw RGB is BLACK (0, 0, 0).
    # When composited onto a white PDF page, premultiplied resampling prevents the
    # black transparent pixels from bleeding into the feathered edge.
    src = fixtures_dir / "image_smask_halo.pdf"
    out = tmp_path / "halo_out.pdf"

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=out)

    assert not result.already_optimized
    assert result.images_processed == 1
    assert result.output_path == out

    # Render at 144 DPI (scale=2.0) to inspect the feathered ring with high precision.
    orig_page = render_page_pil(src, page_index=0, scale=2.0).convert("L")
    comp_page = render_page_pil(out, page_index=0, scale=2.0).convert("L")

    assert_renders_match(
        render_page_pil(src, page_index=0, scale=1.0),
        render_page_pil(out, page_index=0, scale=1.0),
        max_roi_mad=2.0,
        max_block_mad=6.0,
    )

    # Image is placed at x=[72, 288] pt, y=[150, 366] pt on a 595x842 pt page.
    # In top-down pixel coordinates at scale=2.0 (1190x1684):
    # center_x = (72 + 108) * 2 = 360, center_y = (842 - (150 + 108)) * 2 = 1168
    # Feathered ring radius in 900x900 image is [250, 340] px -> in 432x432 rendered box:
    # r_inner = 250 * (432 / 900) = 120 px, r_outer = 340 * (432 / 900) = 163.2 px.
    cx, cy = 360.0, 1168.0
    orig_px = orig_page.load()
    comp_px = comp_page.load()
    assert orig_px is not None and comp_px is not None

    edge_diffs: list[float] = []
    edge_darkenings: list[float] = []
    for y in range(1168 - 170, 1168 + 171):
        for x in range(360 - 170, 360 + 171):
            r = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
            if 122.0 <= r <= 162.0:
                o_val = float(orig_px[x, y])  # type: ignore[arg-type]
                c_val = float(comp_px[x, y])  # type: ignore[arg-type]
                edge_diffs.append(abs(o_val - c_val))
                edge_darkenings.append(o_val - c_val)

    mean_edge_diff = sum(edge_diffs) / len(edge_diffs)
    mean_edge_darkening = sum(edge_darkenings) / len(edge_darkenings)
    # Justification of thresholds:
    # - Without premultiplied alpha, black (0,0,0) transparent pixels bleed into the
    #   feathered boundary during LANCZOS downsampling, darkening edge pixels.
    # - With premultiplied RGBa resampling, mean absolute diff on the feathered ring
    #   stays < 2.0 gray levels (out of 255) and mean darkening stays < 1.0 level.
    assert mean_edge_diff < 2.0
    assert mean_edge_darkening < 1.0


def test_smask_different_dimensions_from_main_image(fixtures_dir: Path, tmp_path: Path) -> None:
    from scripts.try_compress import render_page_pil
    from tests.helpers import assert_renders_match

    src = fixtures_dir / "image_smask_diff_size.pdf"
    out = tmp_path / "diff_size_out.pdf"

    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert not result.already_optimized
    assert result.images_processed == 1
    assert result.output_path == out
    assert get_pdf_info(out).page_count == 1

    with pikepdf.open(out) as pdf:
        im = pdf.pages[0].Resources.XObject.Im0
        smask = im.SMask
        assert (int(im.Width), int(im.Height)) == (600, 450)
        assert (int(smask.Width), int(smask.Height)) == (600, 450)

    assert_renders_match(render_page_pil(src), render_page_pil(out))


def test_shared_smask_between_two_images_skips_both(tmp_path: Path) -> None:
    from tests.fixtures.make_fixtures import _make_image_stream, _make_sample_rgb_image

    src = tmp_path / "shared_smask.pdf"
    pdf = pikepdf.new()
    im1 = _make_image_stream(pdf, _make_sample_rgb_image(1200, 1200, seed=1))
    im2 = _make_image_stream(pdf, _make_sample_rgb_image(1200, 1200, seed=2))
    shared_mask = _make_image_stream(pdf, Image.new("L", (1200, 1200), 200))
    im1.SMask = shared_mask
    im2.SMask = shared_mask

    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 595, 842],
            Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=im1, Im1=im2)),
            Contents=pdf.make_stream(
                b"q 200 0 0 200 50 50 cm /Im0 Do Q q 200 0 0 200 300 50 cm /Im1 Do Q"
            ),
        )
    )
    pdf.pages.append(page)
    pdf.save(src)

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=tmp_path / "out.pdf")

    assert result.images_processed == 0
    assert result.images_skipped == 2
    assert result.skip_reasons == {"smask_shared": 2}


def test_smask_combined_not_smaller_keeps_both_streams_byte_identical(
    tmp_path: Path,
) -> None:
    # Solid 300x300 RGB + solid 300x300 SMask placed at 72x72 pt (300 DPI > 200 DPI).
    # Raw Flate streams are tiny (~300 B + ~100 B), while 200x200 JPEG + Flate mask is larger.
    src = tmp_path / "smask_not_smaller.pdf"
    pdf = pikepdf.new()
    im = pdf.make_stream(Image.new("RGB", (300, 300), (0, 0, 0)).tobytes())
    im.Type = pikepdf.Name.XObject
    im.Subtype = pikepdf.Name.Image
    im.Width, im.Height = 300, 300
    im.ColorSpace = pikepdf.Name.DeviceRGB
    im.BitsPerComponent = 8

    sm = pdf.make_stream(Image.new("L", (300, 300), 255).tobytes())
    sm.Type = pikepdf.Name.XObject
    sm.Subtype = pikepdf.Name.Image
    sm.Width, sm.Height = 300, 300
    sm.ColorSpace = pikepdf.Name.DeviceGray
    sm.BitsPerComponent = 8
    im.SMask = sm

    # Add an extra large compressible image on the page so the overall PDF still shrinks
    # and writes an output file where we can verify ImSolid + its SMask stayed byte-identical.
    from tests.fixtures.make_fixtures import _make_image_stream, _make_sample_rgb_image

    im_big = _make_image_stream(pdf, _make_sample_rgb_image(1500, 1500, seed=9))

    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 595, 842],
            Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(ImSolid=im, ImBig=im_big)),
            Contents=pdf.make_stream(
                b"q 72 0 0 72 50 50 cm /ImSolid Do Q q 216 0 0 216 150 150 cm /ImBig Do Q"
            ),
        )
    )
    pdf.pages.append(page)
    pdf.save(src)

    with pikepdf.open(src) as orig_pdf:
        orig_im_raw = orig_pdf.pages[0].Resources.XObject.ImSolid.read_raw_bytes()
        orig_sm_raw = orig_pdf.pages[0].Resources.XObject.ImSolid.SMask.read_raw_bytes()

    out = tmp_path / "out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.LOW, output=out)

    assert result.images_processed == 1
    assert result.images_unchanged == 1
    assert result.unchanged_reasons == {"not_smaller": 1}
    assert result.output_path == out

    with pikepdf.open(out) as out_pdf:
        out_im = out_pdf.pages[0].Resources.XObject.ImSolid
        assert out_im.read_raw_bytes() == orig_im_raw
        assert out_im.SMask.read_raw_bytes() == orig_sm_raw


# --- Regression tests for independent review findings (B1, B2, B4, B5, B6) ---------


def _rgb_image_stream(pdf: pikepdf.Pdf, size: tuple[int, int], seed: int = 0) -> pikepdf.Stream:
    from tests.fixtures.make_fixtures import _make_image_stream, _make_sample_rgb_image

    return _make_image_stream(pdf, _make_sample_rgb_image(size[0], size[1], seed=seed))


def _jpeg_image_stream(
    pdf: pikepdf.Pdf, actual_size: tuple[int, int], declared_size: tuple[int, int]
) -> pikepdf.Stream:
    import io

    buffer = io.BytesIO()
    Image.new("RGB", actual_size, (120, 80, 40)).save(buffer, format="JPEG", quality=30)
    stream = pikepdf.Stream(pdf, buffer.getvalue())
    stream.Filter = pikepdf.Name.DCTDecode
    stream.Type = pikepdf.Name.XObject
    stream.Subtype = pikepdf.Name.Image
    stream.Width, stream.Height = declared_size
    stream.ColorSpace = pikepdf.Name.DeviceRGB
    stream.BitsPerComponent = 8
    return stream


def _single_page_pdf(
    pdf: pikepdf.Pdf, xobjects: pikepdf.Dictionary, content: bytes, **extra: object
) -> None:
    pdf.pages.append(
        pikepdf.Page(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Page,
                MediaBox=[0, 0, 595, 842],
                Resources=pikepdf.Dictionary(XObject=xobjects, **extra.pop("resources", {})),
                Contents=pdf.make_stream(content),
                **extra,
            )
        )
    )


def test_type3_glyph_image_inherited_from_page_resources_survives(tmp_path: Path) -> None:
    from scripts.try_compress import render_page_pil

    # B1: a Type 3 font WITHOUT /Resources draws a page-level XObject from its glyph.
    src = tmp_path / "type3_inherited.pdf"
    pdf = pikepdf.new()
    red = pdf.make_stream(Image.new("RGB", (100, 100), (220, 20, 20)).tobytes())
    red.Type, red.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
    red.Width, red.Height = 100, 100
    red.ColorSpace, red.BitsPerComponent = pikepdf.Name.DeviceRGB, 8

    glyph = pdf.make_stream(b"100 0 0 0 100 100 d0 q 100 0 0 100 0 0 cm /ImGlyph Do Q")
    type3_font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name("/Type3"),
            FontBBox=[0, 0, 100, 100],
            FontMatrix=[0.01, 0, 0, 0.01, 0, 0],
            CharProcs=pikepdf.Dictionary(b=glyph),
            Encoding=pikepdf.Dictionary(
                Type=pikepdf.Name.Encoding, Differences=pikepdf.Array([66, pikepdf.Name.b])
            ),
            FirstChar=66,
            LastChar=66,
            Widths=pikepdf.Array([100]),
        )
    )
    big = _rgb_image_stream(pdf, (1200, 1200), seed=3)
    # Glyph 'B' at 200 pt -> red square covering x=[100, 300], y=[400, 600] pt.
    _single_page_pdf(
        pdf,
        pikepdf.Dictionary(ImGlyph=red, ImBig=big),
        b"BT /FT3 200 Tf 100 400 Td (B) Tj ET q 144 0 0 144 50 50 cm /ImBig Do Q",
        resources={"Font": pikepdf.Dictionary(FT3=type3_font)},
    )
    pdf.save(src)

    out = tmp_path / "type3_out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=out)

    assert result.images_processed == 1  # ImBig only
    assert result.output_path == out
    with pikepdf.open(out) as out_pdf:
        assert "/ImGlyph" in out_pdf.pages[0].Resources.XObject
    r, g, b = render_page_pil(out, page_index=0, scale=1.0).getpixel((200, 842 - 500))
    assert r > 180 and g < 80 and b < 80, (r, g, b)


def test_image_shared_with_stamp_annotation_is_skipped_as_non_page_usage(tmp_path: Path) -> None:
    # B2: 36x36 pt on the page (2000 DPI) but 500x500 pt inside a Stamp appearance.
    src = tmp_path / "annot_shared.pdf"
    pdf = pikepdf.new()
    shared = _rgb_image_stream(pdf, (1000, 1000), seed=5)
    big = _rgb_image_stream(pdf, (1200, 1200), seed=6)

    appearance = pdf.make_stream(b"q 500 0 0 500 0 0 cm /ImShared Do Q")
    appearance.Type, appearance.Subtype = pikepdf.Name.XObject, pikepdf.Name.Form
    appearance.BBox = [0, 0, 500, 500]
    appearance.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(ImShared=shared))
    stamp = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Annot,
            Subtype=pikepdf.Name.Stamp,
            Rect=[50, 200, 550, 700],
            AP=pikepdf.Dictionary(N=appearance),
        )
    )
    _single_page_pdf(
        pdf,
        pikepdf.Dictionary(ImShared=shared, ImBig=big),
        b"q 36 0 0 36 10 10 cm /ImShared Do Q q 144 0 0 144 300 50 cm /ImBig Do Q",
        Annots=pikepdf.Array([stamp]),
    )
    pdf.save(src)

    out = tmp_path / "annot_shared_out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert result.skip_reasons == {"non_page_usage": 1}
    assert result.images_processed == 1  # ImBig only
    assert result.output_path == out
    with pikepdf.open(out) as out_pdf:
        im = out_pdf.pages[0].Resources.XObject.ImShared
        assert (int(im.Width), int(im.Height)) == (1000, 1000)


def test_image_used_in_tiling_pattern_is_skipped_as_non_page_usage(tmp_path: Path) -> None:
    src = tmp_path / "pattern_shared.pdf"
    pdf = pikepdf.new()
    shared = _rgb_image_stream(pdf, (1000, 1000), seed=7)
    pattern = pdf.make_stream(b"q 400 0 0 400 0 0 cm /ImShared Do Q")
    pattern.Type = pikepdf.Name.Pattern
    pattern.PatternType, pattern.PaintType, pattern.TilingType = 1, 1, 1
    pattern.BBox = [0, 0, 400, 400]
    pattern.XStep, pattern.YStep = 400, 400
    pattern.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(ImShared=shared))
    _single_page_pdf(
        pdf,
        pikepdf.Dictionary(ImShared=shared),
        b"q 36 0 0 36 10 10 cm /ImShared Do Q /Pattern cs /P1 scn 50 100 400 400 re f",
        resources={"Pattern": pikepdf.Dictionary(P1=pattern)},
    )
    pdf.save(src)

    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=tmp_path / "out.pdf")

    assert result.images_processed == 0
    assert result.skip_reasons == {"non_page_usage": 1}


def test_jpeg_with_mismatched_declared_dimensions_is_skipped(tmp_path: Path) -> None:
    # B4: dictionary claims 600x400, the JPEG data is really 1200x800.
    src = tmp_path / "jpeg_mismatch.pdf"
    pdf = pikepdf.new()
    stream = _jpeg_image_stream(pdf, actual_size=(1200, 800), declared_size=(600, 400))
    _single_page_pdf(pdf, pikepdf.Dictionary(Im0=stream), b"q 72 0 0 48 50 50 cm /Im0 Do Q")
    pdf.save(src)

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=tmp_path / "out.pdf")

    assert result.images_processed == 0
    assert result.skip_reasons == {"invalid_dimensions": 1}


def test_spoofed_jpeg_above_pixel_limit_is_skipped_without_decoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PIL import JpegImagePlugin

    import pdftoolkit.core.compress as compress_mod

    # Declared 100x100 (10_000 px) passes the metadata check; the JPEG is 400x400.
    monkeypatch.setattr(compress_mod, "MAX_IMAGE_PIXELS", 50_000)
    src = tmp_path / "jpeg_spoof.pdf"
    pdf = pikepdf.new()
    stream = _jpeg_image_stream(pdf, actual_size=(400, 400), declared_size=(100, 100))
    _single_page_pdf(pdf, pikepdf.Dictionary(Im0=stream), b"q 7.2 0 0 7.2 50 50 cm /Im0 Do Q")
    pdf.save(src)

    def forbid_pixel_decoding(self: object) -> None:
        raise AssertionError("JPEG pixel data must not be decoded")

    monkeypatch.setattr(JpegImagePlugin.JpegImageFile, "load", forbid_pixel_decoding)

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=tmp_path / "out.pdf")

    assert result.images_processed == 0
    assert result.skip_reasons == {"invalid_dimensions": 1}


def test_inflated_flate_stream_is_skipped_before_decoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import zlib

    # B4: declared 1000x1000 RGB (3 MB), but the Flate data inflates to 50 MB.
    src = tmp_path / "flate_bomb.pdf"
    pdf = pikepdf.new()
    stream = pikepdf.Stream(pdf, zlib.compress(b"\x00" * (50 * 1024 * 1024), level=9))
    stream.Filter = pikepdf.Name.FlateDecode
    stream.Type, stream.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
    stream.Width, stream.Height = 1000, 1000
    stream.ColorSpace, stream.BitsPerComponent = pikepdf.Name.DeviceRGB, 8
    _single_page_pdf(pdf, pikepdf.Dictionary(Im0=stream), b"q 100 0 0 100 50 50 cm /Im0 Do Q")
    pdf.save(src)

    decode_calls = 0
    original_as_pil = pikepdf.PdfImage.as_pil_image

    def counting_as_pil(self: pikepdf.PdfImage, *args: object, **kwargs: object) -> Image.Image:
        nonlocal decode_calls
        decode_calls += 1
        return original_as_pil(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(pikepdf.PdfImage, "as_pil_image", counting_as_pil)

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=tmp_path / "out.pdf")

    assert result.images_processed == 0
    assert result.skip_reasons == {"decode_error": 1}
    assert decode_calls == 0


def test_q_stack_overflow_without_cm_keeps_true_placement(tmp_path: Path) -> None:
    from pdftoolkit.core.placement import MAX_CTM_STACK_DEPTH, collect_image_placements

    # B5: outer 10x scale, then more nested q/Q than the stack holds, then 50x50 cm.
    # True placed size: 500 x 500 pt -> 1200 px / (500/72 in) = 172.8 DPI.
    src = tmp_path / "deep_q.pdf"
    pdf = pikepdf.new()
    stream = _rgb_image_stream(pdf, (1200, 1200), seed=8)
    nesting = MAX_CTM_STACK_DEPTH + 10
    content = (
        b"q 10 0 0 10 0 0 cm " + b"q " * nesting + b"Q " * nesting + b"50 0 0 50 0 0 cm /Im0 Do Q"
    )
    _single_page_pdf(pdf, pikepdf.Dictionary(Im0=stream), content)
    pdf.save(src)

    with pikepdf.open(src) as check:
        placements = next(iter(collect_image_placements(check).values()))
    assert len(placements) == 1
    assert placements[0].width_pt == pytest.approx(500.0)
    assert placements[0].height_pt == pytest.approx(500.0)
    assert placements[0].dpi_x == pytest.approx(172.8)


def test_q_stack_overflow_with_cm_is_treated_as_unknown_placement(tmp_path: Path) -> None:
    from pdftoolkit.core.placement import MAX_CTM_STACK_DEPTH, collect_image_placements

    # B5: `cm` inside the overflowed region makes the CTM untrackable; the image must
    # not get a (wrong, too high) DPI and must not be downsampled.
    src = tmp_path / "deep_q_cm.pdf"
    pdf = pikepdf.new()
    stream = _rgb_image_stream(pdf, (1200, 1200), seed=9)
    nesting = MAX_CTM_STACK_DEPTH + 10
    content = (
        b"q 10 0 0 10 0 0 cm "
        + b"q 0.5 0 0 0.5 0 0 cm " * nesting
        + b"Q " * nesting
        + b"50 0 0 50 0 0 cm /Im0 Do Q"
    )
    _single_page_pdf(pdf, pikepdf.Dictionary(Im0=stream), content)
    pdf.save(src)

    with pikepdf.open(src) as check:
        assert collect_image_placements(check) == {}

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=tmp_path / "out.pdf")

    assert result.images_processed == 0
    assert result.skip_reasons == {"placement_unknown": 1}


def test_form_with_font_only_resources_inherits_page_xobjects(tmp_path: Path) -> None:
    from pdftoolkit.core.placement import collect_image_placements, compute_ref_dpi

    # B6: the Form's /Resources has /Font but no /XObject; /ImPage comes from the page.
    # 900 px over 72 pt (1 inch) -> 900 DPI.
    src = tmp_path / "form_partial_resources.pdf"
    pdf = pikepdf.new()
    image = _rgb_image_stream(pdf, (900, 900), seed=10)
    form = pdf.make_stream(b"q 72 0 0 72 0 0 cm /ImPage Do Q")
    form.Type, form.Subtype = pikepdf.Name.XObject, pikepdf.Name.Form
    form.BBox = [0, 0, 100, 100]
    form.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary())
    _single_page_pdf(
        pdf, pikepdf.Dictionary(FmB=form, ImPage=image), b"q 1 0 0 1 100 100 cm /FmB Do Q"
    )
    pdf.save(src)

    with pikepdf.open(src) as check:
        image_objgen = check.pages[0].Resources.XObject.ImPage.objgen
        placements = collect_image_placements(check).get(image_objgen, [])
    assert len(placements) == 1
    assert placements[0].width_pt == pytest.approx(72.0)
    assert compute_ref_dpi(placements) == pytest.approx(900.0)

    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=tmp_path / "out.pdf")
    assert result.images_processed == 1


# --- Step 2: Tightened visual regression & real-world DCTDecode mixed tests ---------


def test_render_validator_rejects_vertically_flipped_image(fixtures_dir: Path) -> None:
    from scripts.try_compress import render_page_pil
    from tests.helpers import assert_renders_match, compute_render_diff

    orig = render_page_pil(fixtures_dir / "image_rotated_ctm.pdf", page_index=0, scale=1.0)

    # 1) Full-page vertical flip must fail with large ROI and block differences.
    flipped_page = orig.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    with pytest.raises(AssertionError):
        assert_renders_match(orig, flipped_page)

    # 2) Flipping only the non-white content region in place (the exact case that passed
    #    the old full-page MAD < 12.0 check with MAD ~ 1.96) must also fail decisively.
    roi_box = compute_render_diff(orig, orig).roi_box
    flipped_in_place = orig.copy()
    flipped_in_place.paste(
        orig.crop(roi_box).transpose(Image.Transpose.FLIP_TOP_BOTTOM),
        (roi_box[0], roi_box[1]),
    )
    with pytest.raises(AssertionError):
        assert_renders_match(orig, flipped_in_place)


def test_render_validator_rejects_shifted_image(fixtures_dir: Path) -> None:
    from scripts.try_compress import render_page_pil
    from tests.helpers import assert_renders_match

    orig = render_page_pil(fixtures_dir / "image_rotated_ctm.pdf", page_index=0, scale=1.0)
    shifted = Image.new("RGB", orig.size, (255, 255, 255))
    shifted.paste(orig, (15, 15))

    with pytest.raises(AssertionError):
        assert_renders_match(orig, shifted)


def test_jpeg_mixed_document_compressed_and_preserves_text_and_vectors(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    from scripts.try_compress import render_page_pil
    from tests.helpers import assert_renders_match

    # 1800x1350 DCTDecode (Q92) JPEG placed on 4x3 in (288x216 pt -> 450 DPI)
    # alongside vector rectangles/strokes and text. At MEDIUM (150 DPI), resized to 600x450.
    src = fixtures_dir / "image_jpeg_mixed.pdf"
    out = tmp_path / "jpeg_mixed_out.pdf"

    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert not result.already_optimized
    assert result.output_path == out
    assert result.compressed_size < result.original_size
    assert result.savings_percent > 50.0
    assert result.images_processed == 1
    assert result.images_skipped == 0
    assert result.images_unchanged == 0

    with pikepdf.open(out) as out_pdf:
        assert len(out_pdf.pages) == 1
        im = out_pdf.pages[0].Resources.XObject.Im0
        assert (int(im.Width), int(im.Height)) == (600, 450)
        assert str(im.Filter) == "/DCTDecode"
        raw_content = out_pdf.pages[0].Contents.read_bytes()
        assert b"Quarterly Report - Mixed JPEG & Vector" in raw_content
        assert b"re f" in raw_content

    assert_renders_match(render_page_pil(src), render_page_pil(out))


# --- Step 3: Document integrity (B3) & collection-stage cancellation (B11) -----------


def test_digital_signature_detected_in_compression_result(tmp_path: Path) -> None:
    src = tmp_path / "signed.pdf"
    pdf = pikepdf.new()
    im = _rgb_image_stream(pdf, (1200, 1200), seed=21)
    sig_value = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Sig,
            Filter=pikepdf.Name("/Adobe.PPKLite"),
            SubFilter=pikepdf.Name("/adbe.pkcs7.detached"),
            ByteRange=[0, 100, 200, 300],
            Contents=pikepdf.String("placeholder_sig"),
        )
    )
    sig_field = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Annot,
            Subtype=pikepdf.Name.Widget,
            FT=pikepdf.Name.Sig,
            T="Sig1",
            V=sig_value,
            Rect=[0, 0, 0, 0],
        )
    )
    _single_page_pdf(
        pdf,
        pikepdf.Dictionary(Im0=im),
        b"q 144 0 0 144 50 50 cm /Im0 Do Q",
        Annots=pikepdf.Array([sig_field]),
    )
    pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([sig_field]), SigFlags=3)
    pdf.save(src)

    out = tmp_path / "signed_out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=out)

    assert result.output_path == out
    assert result.has_digital_signature is True
    assert result.encryption_removed is False
    assert result.is_pdfa is False


def test_owner_password_only_pdf_marks_encryption_removed(tmp_path: Path) -> None:
    src = tmp_path / "owner_restricted.pdf"
    pdf = pikepdf.new()
    im = _rgb_image_stream(pdf, (1200, 1200), seed=22)
    _single_page_pdf(pdf, pikepdf.Dictionary(Im0=im), b"q 144 0 0 144 50 50 cm /Im0 Do Q")
    perms = pikepdf.Permissions(extract=False, modify_other=False)
    pdf.save(src, encryption=pikepdf.Encryption(user="", owner="owner-secret", allow=perms))

    out = tmp_path / "owner_restricted_out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert result.output_path == out
    assert result.encryption_removed is True
    assert result.has_digital_signature is False
    with pikepdf.open(out) as out_pdf:
        assert not out_pdf.is_encrypted


def test_pdfa1_metadata_detected_and_preserves_no_object_streams(tmp_path: Path) -> None:
    src = tmp_path / "archival_pdfa1.pdf"
    pdf = pikepdf.new()
    im = _rgb_image_stream(pdf, (1200, 1200), seed=23)
    _single_page_pdf(pdf, pikepdf.Dictionary(Im0=im), b"q 144 0 0 144 50 50 cm /Im0 Do Q")
    xmp = (
        b'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description rdf:about="" xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/">'
        b"<pdfaid:part>1</pdfaid:part><pdfaid:conformance>B</pdfaid:conformance>"
        b'</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>'
    )
    meta_stream = pdf.make_stream(xmp)
    meta_stream.Type = pikepdf.Name.Metadata
    meta_stream.Subtype = pikepdf.Name.XML
    pdf.Root.Metadata = meta_stream
    pdf.save(src, object_stream_mode=pikepdf.ObjectStreamMode.disable)

    out = tmp_path / "archival_pdfa1_out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=out)

    assert result.output_path == out
    assert result.is_pdfa is True
    with pikepdf.open(out) as out_pdf:
        has_objstm = any(
            isinstance(obj, pikepdf.Stream) and obj.get("/Type") == pikepdf.Name("/ObjStm")
            for obj in out_pdf.objects
        )
        assert not has_objstm


def test_cancellation_during_collect_images_aborts_before_processing(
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

    # First check_cancelled() is right after open_pdf; second/third are inside _collect_images.
    checks = 0

    def cancel_inside_collect() -> bool:
        nonlocal checks
        checks += 1
        return checks >= 3

    out = tmp_path / "cancelled_in_collect.pdf"
    with pytest.raises(CancelledError):
        compress_pdf(
            fixtures_dir / "image_multipage.pdf",
            output=out,
            is_cancelled=cancel_inside_collect,
        )

    assert process_calls == 0
    assert not out.exists()
    assert list(tmp_path.iterdir()) == []


# --- v0.3 Phase 5: Low-color lossless /FlateDecode resampling tests ------------------


def _make_low_color_diagram_image(size: tuple[int, int] = (1200, 900)) -> Image.Image:
    """Create a sharp 6-color synthetic chart/diagram RGB image (<= 256 unique colors)."""
    from PIL import ImageDraw

    w, h = size
    img = Image.new("RGB", size, (255, 255, 255))
    draw = ImageDraw.Draw(img)
    palette = (
        (30, 90, 180),
        (210, 60, 50),
        (40, 160, 90),
        (230, 160, 30),
        (35, 35, 35),
    )
    bar_w = max(12, w // 12)
    for idx, color in enumerate(palette):
        x0 = (w // 12) + idx * int(bar_w * 1.8)
        y0 = (h // 6) + (idx % 3) * (h // 8)
        draw.rectangle([x0, y0, x0 + bar_w, int(h * 0.85)], fill=color)
    draw.rectangle(
        [w // 16, h // 16, w - w // 16, int(h * 0.9)],
        outline=(35, 35, 35),
        width=max(2, w // 200),
    )
    assert img.getcolors(maxcolors=256) is not None
    return img


def test_low_color_flate_diagram_stays_flate_and_shrinks(tmp_path: Path) -> None:
    # 1200x900 6-color Flate diagram placed on 4x3 in (288x216 pt -> 300 DPI).
    # At MEDIUM (150 DPI), resampled to 600x450 as lossless /FlateDecode (never /DCTDecode).
    src = tmp_path / "diagram_flate.pdf"
    pdf = pikepdf.new()
    diagram = _make_low_color_diagram_image((1200, 900))
    stream = pdf.make_stream(diagram.tobytes())
    stream.Type, stream.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
    stream.Width, stream.Height = diagram.size
    stream.ColorSpace, stream.BitsPerComponent = pikepdf.Name.DeviceRGB, 8
    _single_page_pdf(pdf, pikepdf.Dictionary(Im0=stream), b"q 288 0 0 216 72 400 cm /Im0 Do Q")
    pdf.save(src)

    out = tmp_path / "diagram_flate_out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert not result.already_optimized
    assert result.output_path == out
    assert result.compressed_size < result.original_size
    assert result.images_processed == 1
    assert result.images_skipped == 0

    with pikepdf.open(out) as out_pdf:
        im = out_pdf.pages[0].Resources.XObject.Im0
        assert str(im.Filter) == "/FlateDecode"
        assert (int(im.Width), int(im.Height)) == (600, 450)
        # White background stays exact (255, 255, 255) with zero JPEG ringing
        decoded = pikepdf.PdfImage(im).as_pil_image(apply_mask=False)
        assert decoded.getpixel((5, 5)) == (255, 255, 255)


def test_high_color_flate_photo_still_uses_dct_jpeg(tmp_path: Path) -> None:
    # >256 unique colors in a high-DPI /FlateDecode image must continue using /DCTDecode.
    src = tmp_path / "rich_photo_flate.pdf"
    pdf = pikepdf.new()
    im = _rgb_image_stream(pdf, (1200, 900), seed=31)
    _single_page_pdf(pdf, pikepdf.Dictionary(Im0=im), b"q 288 0 0 216 72 400 cm /Im0 Do Q")
    pdf.save(src)

    with pikepdf.open(src) as orig_pdf:
        orig_pil = pikepdf.PdfImage(orig_pdf.pages[0].Resources.XObject.Im0).as_pil_image()
        assert orig_pil.getcolors(maxcolors=256) is None

    out = tmp_path / "rich_photo_out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert result.output_path == out
    assert result.images_processed == 1
    with pikepdf.open(out) as out_pdf:
        out_im = out_pdf.pages[0].Resources.XObject.Im0
        assert str(out_im.Filter) == "/DCTDecode"
        assert (int(out_im.Width), int(out_im.Height)) == (600, 450)


def test_low_color_dct_jpeg_input_does_not_switch_to_flate(tmp_path: Path) -> None:
    # Already-lossy /DCTDecode source with <= 256 colors must NOT enter the lossless Flate path.
    import io

    src = tmp_path / "low_color_jpeg.pdf"
    pdf = pikepdf.new()
    buf = io.BytesIO()
    Image.new("RGB", (1200, 900), (40, 100, 180)).save(buf, format="JPEG", quality=95)
    stream = pikepdf.Stream(pdf, buf.getvalue())
    stream.Filter = pikepdf.Name.DCTDecode
    stream.Type, stream.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
    stream.Width, stream.Height = 1200, 900
    stream.ColorSpace, stream.BitsPerComponent = pikepdf.Name.DeviceRGB, 8
    _single_page_pdf(pdf, pikepdf.Dictionary(Im0=stream), b"q 288 0 0 216 72 400 cm /Im0 Do Q")
    pdf.save(src)

    out = tmp_path / "low_color_jpeg_out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert result.output_path == out
    with pikepdf.open(out) as out_pdf:
        assert str(out_pdf.pages[0].Resources.XObject.Im0.Filter) == "/DCTDecode"


def test_already_small_low_color_flate_is_not_bloated_or_forced_to_jpeg(tmp_path: Path) -> None:
    import zlib

    # 1) Low-DPI optimal Flate diagram (150x100 on 150x100 pt -> 72 DPI <= 150 DPI)
    #    must not be upscaled or bloated.
    src_low_dpi = tmp_path / "small_low_dpi_diagram.pdf"
    pdf1 = pikepdf.new()
    small_diag = _make_low_color_diagram_image((150, 100))
    s1 = pikepdf.Stream(pdf1, zlib.compress(small_diag.tobytes(), level=9))
    s1.Filter = pikepdf.Name.FlateDecode
    s1.Type, s1.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
    s1.Width, s1.Height = small_diag.size
    s1.ColorSpace, s1.BitsPerComponent = pikepdf.Name.DeviceRGB, 8
    _single_page_pdf(pdf1, pikepdf.Dictionary(Im0=s1), b"q 150 0 0 100 72 400 cm /Im0 Do Q")
    pdf1.save(
        src_low_dpi, compress_streams=True, object_stream_mode=pikepdf.ObjectStreamMode.generate
    )

    res_low = compress_pdf(src_low_dpi, preset=CompressionPreset.MEDIUM, output=tmp_path / "o1.pdf")
    assert res_low.already_optimized
    assert res_low.output_path is None
    assert res_low.unchanged_reasons == {"dpi_below_target": 1}

    # 2) High-DPI 2-color 5x5 aperiodic block pattern whose crisp Flate stream grows
    #    under 1.5x non-integer resampling (600->400 gives 3.33 px/block, breaking 5-row
    #    repeats and introducing anti-aliased transition pixels) -> kept untouched as
    #    /FlateDecode ("not_smaller"), never forced to lossy JPEG.
    from PIL import ImageDraw

    src_compact = tmp_path / "compact_grid.pdf"
    pdf2 = pikepdf.new()
    grid_img = Image.new("RGB", (600, 600), (255, 255, 255))
    draw_grid = ImageDraw.Draw(grid_img)
    for by in range(120):
        for bx in range(120):
            if ((bx * 73) ^ (by * 37)) % 3 == 0:
                draw_grid.rectangle([bx * 5, by * 5, bx * 5 + 4, by * 5 + 4], fill=(20, 60, 140))
    s2 = pikepdf.Stream(pdf2, zlib.compress(grid_img.tobytes(), level=9))
    s2.Filter = pikepdf.Name.FlateDecode
    s2.Type, s2.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
    s2.Width, s2.Height = 600, 600
    s2.ColorSpace, s2.BitsPerComponent = pikepdf.Name.DeviceRGB, 8
    big_photo = _rgb_image_stream(pdf2, (1200, 1200), seed=41)
    _single_page_pdf(
        pdf2,
        pikepdf.Dictionary(ImGrid=s2, ImPhoto=big_photo),
        b"q 144 0 0 144 50 50 cm /ImGrid Do Q q 144 0 0 144 250 50 cm /ImPhoto Do Q",
    )
    pdf2.save(src_compact)

    out_compact = tmp_path / "o2.pdf"
    res_compact = compress_pdf(src_compact, preset=CompressionPreset.LOW, output=out_compact)
    assert res_compact.output_path == out_compact
    assert res_compact.images_processed == 1
    assert res_compact.images_unchanged == 1
    assert res_compact.unchanged_reasons == {"not_smaller": 1}
    with pikepdf.open(out_compact) as out_pdf:
        im_grid = out_pdf.pages[0].Resources.XObject.ImGrid
        assert str(im_grid.Filter) == "/FlateDecode"
        assert (int(im_grid.Width), int(im_grid.Height)) == (600, 600)

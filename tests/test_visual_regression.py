"""Visual regression tests for lossless low-color /FlateDecode resampling (v0.3 Phase 5)."""

from pathlib import Path

import pikepdf
from PIL import Image, ImageCms, ImageDraw
from scripts.try_compress import render_page_pil
from tests.helpers import assert_renders_match

from pdftoolkit.core import CompressionPreset, compress_pdf


def _build_sharp_diagram_rgb(size: tuple[int, int] = (1500, 1050)) -> Image.Image:
    """Build a crisp 7-color chart/diagram with geometric shapes and sharp contrast edges."""
    w, h = size
    img = Image.new("RGB", size, (255, 255, 255))
    draw = ImageDraw.Draw(img)

    # Header banner + crisp chart bars + circle + border (7 unique colors total)
    draw.rectangle([60, 50, w - 60, 160], fill=(24, 62, 128))
    colors = (
        (37, 99, 235),
        (220, 38, 38),
        (22, 163, 74),
        (217, 119, 6),
        (124, 58, 237),
    )
    for idx, col in enumerate(colors):
        x0 = 120 + idx * 250
        top = 260 + (idx % 3) * 140
        draw.rectangle([x0, top, x0 + 160, h - 120], fill=col)

    draw.ellipse([w - 420, 220, w - 120, 520], outline=(30, 30, 30), width=14)
    draw.rectangle([60, 50, w - 60, h - 60], outline=(30, 30, 30), width=8)
    assert img.getcolors(maxcolors=256) is not None
    return img


def test_low_color_flate_visual_integrity_and_zero_jpeg_ringing(tmp_path: Path) -> None:
    src = tmp_path / "sharp_diagram.pdf"
    pdf = pikepdf.new()
    diagram = _build_sharp_diagram_rgb((1500, 1050))

    srgb_bytes = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    icc_stream = pdf.make_stream(srgb_bytes)
    icc_stream.N = 3
    icc_stream.Alternate = pikepdf.Name.DeviceRGB

    stream = pdf.make_stream(diagram.tobytes())
    stream.Type, stream.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
    stream.Width, stream.Height = diagram.size
    stream.ColorSpace = pikepdf.Array([pikepdf.Name.ICCBased, icc_stream])
    stream.BitsPerComponent = 8

    # Placed on 5 x 3.5 in (360 x 252 pt) -> 300 DPI -> at MEDIUM (150 DPI): 750 x 525 px
    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 595, 842],
            Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=stream)),
            Contents=pdf.make_stream(b"q 360 0 0 252 110 380 cm /Im0 Do Q"),
        )
    )
    pdf.pages.append(page)
    pdf.save(src)

    out = tmp_path / "sharp_diagram_out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert not result.already_optimized
    assert result.output_path == out
    assert result.compressed_size < result.original_size
    assert result.images_processed == 1

    with pikepdf.open(out) as out_pdf:
        im = out_pdf.pages[0].Resources.XObject.Im0
        assert str(im.Filter) == "/FlateDecode"
        assert (int(im.Width), int(im.Height)) == (750, 525)
        assert isinstance(im.ColorSpace, pikepdf.Array)
        assert str(im.ColorSpace[0]) == "/ICCBased"

        # Verify zero JPEG ringing: flat background 3 px next to the bar stays pure white
        # (255, 255, 255) and interior bar pixels keep exact original RGB (37, 99, 235).
        decoded = pikepdf.PdfImage(im).as_pil_image(apply_mask=False)
        assert decoded.getpixel((143, 300)) == (255, 255, 255)
        assert decoded.getpixel((100, 300)) == (37, 99, 235)

    orig_render = render_page_pil(src, page_index=0, scale=1.5)
    comp_render = render_page_pil(out, page_index=0, scale=1.5)
    assert_renders_match(orig_render, comp_render, max_roi_mad=2.0, max_block_mad=10.0)


def test_low_color_flate_with_smask_preserves_alpha_and_renders_cleanly(tmp_path: Path) -> None:
    src = tmp_path / "low_color_smask.pdf"
    pdf = pikepdf.new()

    # 1200x800 4-color badge over transparent background (black hidden pixels where alpha == 0)
    w, h = 1200, 800
    badge_rgb = Image.new("RGB", (w, h), (0, 0, 0))
    draw_rgb = ImageDraw.Draw(badge_rgb)
    draw_rgb.rounded_rectangle([120, 100, w - 120, h - 100], radius=80, fill=(30, 88, 190))
    draw_rgb.rectangle([240, 260, w - 240, 380], fill=(255, 255, 255))
    draw_rgb.rectangle([240, 440, w - 380, 540], fill=(245, 180, 40))
    assert badge_rgb.getcolors(maxcolors=256) is not None

    mask = Image.new("L", (w, h), 0)
    draw_mask = ImageDraw.Draw(mask)
    draw_mask.rounded_rectangle([120, 100, w - 120, h - 100], radius=80, fill=230)

    im_stream = pdf.make_stream(badge_rgb.tobytes())
    im_stream.Type, im_stream.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
    im_stream.Width, im_stream.Height = w, h
    im_stream.ColorSpace, im_stream.BitsPerComponent = pikepdf.Name.DeviceRGB, 8

    sm_stream = pdf.make_stream(mask.tobytes())
    sm_stream.Type, sm_stream.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
    sm_stream.Width, sm_stream.Height = w, h
    sm_stream.ColorSpace, sm_stream.BitsPerComponent = pikepdf.Name.DeviceGray, 8
    im_stream.SMask = sm_stream

    # Colored vector backdrop underneath so alpha transparency is visually exercised!
    content = b"q 0.92 0.95 0.98 rg 60 350 360 240 re f Q\nq 288 0 0 192 96 374 cm /Im0 Do Q"
    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 595, 842],
            Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=im_stream)),
            Contents=pdf.make_stream(content),
        )
    )
    pdf.pages.append(page)
    pdf.save(src)

    out = tmp_path / "low_color_smask_out.pdf"
    result = compress_pdf(src, preset=CompressionPreset.MEDIUM, output=out)

    assert not result.already_optimized
    assert result.output_path == out
    assert result.compressed_size < result.original_size
    assert result.images_processed == 1

    with pikepdf.open(out) as out_pdf:
        im = out_pdf.pages[0].Resources.XObject.Im0
        sm = im.SMask
        assert str(im.Filter) == "/FlateDecode"
        assert str(sm.Filter) == "/FlateDecode"
        assert (int(im.Width), int(im.Height)) == (600, 400)
        assert (int(sm.Width), int(sm.Height)) == (600, 400)
        sm_pil = pikepdf.PdfImage(sm).as_pil_image(apply_mask=False)
        # Transparent corner stays 0 and opaque center stays 230
        assert sm_pil.getpixel((5, 5)) == 0
        assert sm_pil.getpixel((300, 200)) == 230

    assert_renders_match(
        render_page_pil(src, page_index=0, scale=1.5),
        render_page_pil(out, page_index=0, scale=1.5),
        max_roi_mad=1.5,
        max_block_mad=6.0,
    )

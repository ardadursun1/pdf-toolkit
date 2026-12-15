"""Generate the small, copyright-free PDF fixtures used by the test suite.

Run from the repository root:  python tests/fixtures/make_fixtures.py
The generated files are committed so tests do not depend on this script.
"""

import io
import math
from pathlib import Path

import pikepdf
from PIL import Image, ImageCms, ImageDraw

FIXTURES_DIR = Path(__file__).resolve().parent
TEXT_PAGE_COUNT = 3
ENCRYPTED_USER_PASSWORD = "secret"  # test-only dummy password, not a real secret
A4_MEDIABOX = [0, 0, 595, 842]  # 8.26 x 11.69 inches


def _make_text_pdf(page_count: int) -> pikepdf.Pdf:
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
        )
    )
    for page_number in range(1, page_count + 1):
        content = f"BT /F1 24 Tf 72 760 Td (PDF Toolkit test page {page_number}) Tj ET".encode()
        page = pikepdf.Page(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Page,
                MediaBox=A4_MEDIABOX,
                Resources=pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font)),
                Contents=pdf.make_stream(content),
            )
        )
        pdf.pages.append(page)
    return pdf


def _make_sample_rgb_image(width: int, height: int, seed: int = 0) -> Image.Image:
    """Create a rich, compressible gradient + pattern RGB image."""
    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img)
    step = 8
    for y in range(0, height, step):
        for x in range(0, width, step):
            r = (x * 255 // width + seed * 37) % 256
            g = (y * 255 // height + seed * 73) % 256
            b = ((x + y) * 255 // (width + height) + seed * 19) % 256
            draw.rectangle([x, y, x + step - 1, y + step - 1], fill=(r, g, b))
    return img


def _make_sample_gray_image(width: int, height: int, seed: int = 0) -> Image.Image:
    """Create a rich gradient + pattern grayscale ('L') image."""
    img = Image.new("L", (width, height))
    draw = ImageDraw.Draw(img)
    step = 8
    for y in range(0, height, step):
        for x in range(0, width, step):
            val = ((x * 180 // width) + (y * 75 // height) + seed * 29) % 256
            draw.rectangle([x, y, x + step - 1, y + step - 1], fill=val)
    return img


def _make_soft_alpha_mask(width: int, height: int) -> Image.Image:
    """Create a smooth radial/gradient 8-bit alpha mask."""
    mask = Image.new("L", (width, height), color=0)
    draw = ImageDraw.Draw(mask)
    steps = 32
    for i in range(steps):
        frac = (i + 1) / steps
        alpha = round(255 * frac)
        margin_x = round((1.0 - frac) * width * 0.35)
        margin_y = round((1.0 - frac) * height * 0.35)
        draw.ellipse(
            [margin_x, margin_y, width - 1 - margin_x, height - 1 - margin_y],
            fill=alpha,
        )
    return mask


def _make_image_stream(pdf: pikepdf.Pdf, img: Image.Image) -> pikepdf.Stream:
    """Embed a Pillow RGB or L image as a FlateDecode image XObject."""
    raw = img.tobytes()
    cs = pikepdf.Name.DeviceRGB if img.mode == "RGB" else pikepdf.Name.DeviceGray
    stream = pdf.make_stream(raw)
    stream.Type = pikepdf.Name.XObject
    stream.Subtype = pikepdf.Name.Image
    stream.Width = img.width
    stream.Height = img.height
    stream.ColorSpace = cs
    stream.BitsPerComponent = 8
    return stream


def _add_image_page(
    pdf: pikepdf.Pdf,
    image_stream: pikepdf.Stream,
    label: str = "Image Page",
    placed_w_pt: float = 450.0,
    placed_h_pt: float = 600.0,
) -> None:
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
        )
    )
    content = (
        f"BT /F1 18 Tf 72 800 Td ({label}) Tj ET\n"
        f"q {placed_w_pt:g} 0 0 {placed_h_pt:g} 72 150 cm /Im0 Do Q"
    ).encode()
    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=A4_MEDIABOX,
            Resources=pikepdf.Dictionary(
                Font=pikepdf.Dictionary(F1=font),
                XObject=pikepdf.Dictionary(Im0=image_stream),
            ),
            Contents=pdf.make_stream(content),
        )
    )
    pdf.pages.append(page)


def _save_large_rgb_pdf() -> None:
    # 2100 x 2970 px on A4
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(2100, 2970, seed=1)
    stream = _make_image_stream(pdf, img)
    _add_image_page(pdf, stream, "Large RGB Image Page")
    pdf.save(FIXTURES_DIR / "image_large_rgb.pdf", deterministic_id=True)


def _save_alpha_pdf() -> None:
    # Image with an SMask (transparency)
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(1800, 2500, seed=2)
    mask_img = _make_soft_alpha_mask(1800, 2500)
    stream = _make_image_stream(pdf, img)
    smask = _make_image_stream(pdf, mask_img)
    stream.SMask = smask
    _add_image_page(pdf, stream, "Alpha Image Page")
    pdf.save(FIXTURES_DIR / "image_alpha.pdf", deterministic_id=True)


def _save_smask_small_placement_pdf() -> None:
    # 1800 x 1200 px DeviceRGB + SMask placed on 3 x 2 inches (216 x 144 pt -> 600 DPI)
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(1800, 1200, seed=3)
    mask_img = _make_soft_alpha_mask(1800, 1200)
    stream = _make_image_stream(pdf, img)
    stream.SMask = _make_image_stream(pdf, mask_img)
    _add_image_page(pdf, stream, "SMask Small Placement", placed_w_pt=216.0, placed_h_pt=144.0)
    pdf.save(FIXTURES_DIR / "image_smask_rgb.pdf", deterministic_id=True)


def _save_smask_icc_rgb_pdf() -> None:
    # 1500 x 1000 px ICCBased (N=3) + SMask placed on 3 x 2 inches (216 x 144 pt -> 500 DPI)
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(1500, 1000, seed=4)
    mask_img = _make_soft_alpha_mask(1500, 1000)
    stream = _make_image_stream(pdf, img)
    srgb_bytes = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    icc_stream = pdf.make_stream(srgb_bytes)
    icc_stream.N = 3
    icc_stream.Alternate = pikepdf.Name.DeviceRGB
    stream.ColorSpace = pikepdf.Array([pikepdf.Name.ICCBased, icc_stream])
    stream.SMask = _make_image_stream(pdf, mask_img)
    _add_image_page(pdf, stream, "SMask ICC RGB", placed_w_pt=216.0, placed_h_pt=144.0)
    pdf.save(FIXTURES_DIR / "image_smask_icc_rgb.pdf", deterministic_id=True)


def _save_smask_icc_gray_pdf() -> None:
    # 1500 x 1000 px ICCBased (N=1) + SMask placed on 3 x 2 inches (216 x 144 pt -> 500 DPI)
    pdf = pikepdf.new()
    img = _make_sample_gray_image(1500, 1000, seed=6)
    mask_img = _make_soft_alpha_mask(1500, 1000)
    stream = _make_image_stream(pdf, img)
    icc_bytes = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    icc_stream = pdf.make_stream(icc_bytes)
    icc_stream.N = 1
    icc_stream.Alternate = pikepdf.Name.DeviceGray
    stream.ColorSpace = pikepdf.Array([pikepdf.Name.ICCBased, icc_stream])
    stream.SMask = _make_image_stream(pdf, mask_img)
    _add_image_page(pdf, stream, "SMask ICC Gray", placed_w_pt=216.0, placed_h_pt=144.0)
    pdf.save(FIXTURES_DIR / "image_smask_icc_gray.pdf", deterministic_id=True)


def _save_smask_diff_size_pdf() -> None:
    # Main 1600x1200 px, SMask 400x300 px, placed at 4x3 in (288x216 pt -> 400 DPI)
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(1600, 1200, seed=8)
    mask_img = _make_soft_alpha_mask(400, 300)
    stream = _make_image_stream(pdf, img)
    stream.SMask = _make_image_stream(pdf, mask_img)
    _add_image_page(pdf, stream, "SMask Diff Size", placed_w_pt=288.0, placed_h_pt=216.0)
    pdf.save(FIXTURES_DIR / "image_smask_diff_size.pdf", deterministic_id=True)


def _save_smask_halo_pdf() -> None:
    # Halo test fixture: 900 x 900 px placed on 3 x 3 inches (216 x 216 pt -> 300 DPI).
    # Visible region is a bright near-white circle (248, 250, 252) with a soft feathered edge;
    # transparent outside pixels (alpha == 0) have BLACK RGB (0, 0, 0).
    size = 900
    center = size / 2.0
    inner_r = 250.0
    outer_r = 340.0

    rgb_bytes = bytearray(size * size * 3)
    alpha_bytes = bytearray(size * size)

    for y in range(size):
        dy = y - center
        for x in range(size):
            dx = x - center
            dist = math.hypot(dx, dy)
            idx = y * size + x
            if dist <= outer_r:
                # Subtle bright gradient inside the visible/feathered circle
                r = 242 + (x * 12 // size)
                g = 245 + (y * 10 // size)
                b = 250
                rgb_bytes[idx * 3 : idx * 3 + 3] = bytes((r, g, b))
                if dist <= inner_r:
                    alpha_bytes[idx] = 255
                else:
                    t = (outer_r - dist) / (outer_r - inner_r)
                    alpha_bytes[idx] = max(1, min(254, round(255 * t)))
            else:
                # Completely transparent pixel with BLACK color (0, 0, 0)
                rgb_bytes[idx * 3 : idx * 3 + 3] = b"\x00\x00\x00"
                alpha_bytes[idx] = 0

    pdf = pikepdf.new()
    main_img = Image.frombytes("RGB", (size, size), bytes(rgb_bytes))
    mask_img = Image.frombytes("L", (size, size), bytes(alpha_bytes))
    stream = _make_image_stream(pdf, main_img)
    stream.SMask = _make_image_stream(pdf, mask_img)
    _add_image_page(pdf, stream, "Halo Test Page", placed_w_pt=216.0, placed_h_pt=216.0)
    pdf.save(FIXTURES_DIR / "image_smask_halo.pdf", deterministic_id=True)


def _save_multipage_images_pdf() -> None:
    pdf = pikepdf.new()
    for i in range(1, 4):
        img = _make_sample_rgb_image(2000, 2800, seed=i * 10)
        stream = _make_image_stream(pdf, img)
        _add_image_page(pdf, stream, f"Multipage Image {i}")
    pdf.save(FIXTURES_DIR / "image_multipage.pdf", deterministic_id=True)


def _save_shared_image_pdf() -> None:
    # Same image XObject referenced on two pages
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(2100, 2970, seed=5)
    shared_stream = _make_image_stream(pdf, img)
    _add_image_page(pdf, shared_stream, "Shared Image Page 1")
    _add_image_page(pdf, shared_stream, "Shared Image Page 2")
    pdf.save(FIXTURES_DIR / "image_shared_2_pages.pdf", deterministic_id=True)


def _save_rotated_ctm_pdf() -> None:
    # 600 x 300 px image placed with a 3-4-5 rotation+scale matrix:
    # a=120, b=90 -> width = hypot(120, 90) = 150 pt
    # c=-60, d=80 -> height = hypot(-60, 80) = 100 pt
    # Page has /Rotate 90.
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(600, 300, seed=7)
    stream = _make_image_stream(pdf, img)
    content = b"q 120 90 -60 80 200 300 cm /Im0 Do Q"
    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=A4_MEDIABOX,
            Rotate=90,
            Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=stream)),
            Contents=pdf.make_stream(content),
        )
    )
    pdf.pages.append(page)
    pdf.save(FIXTURES_DIR / "image_rotated_ctm.pdf", deterministic_id=True)


def _save_striped_pdf() -> None:
    # Simulate "Print to PDF" horizontal image strips:
    # 8 strips of 1800 x 250 px each (total 1800 x 2000 px), placed on a 6x8 inch region
    # (432 x 576 pt -> 432 x 72 pt per strip -> 300 DPI x 250 DPI).
    pdf = pikepdf.new()
    full_img = _make_sample_rgb_image(1800, 2000, seed=42)
    num_strips = 8
    strip_px_h = 2000 // num_strips  # 250 px
    strip_pt_w = 432.0  # 6 inches -> 1800 / 6 = 300 DPI
    strip_pt_h = 72.0  # 1 inch per strip -> 250 / 1 = 250 DPI

    xobjects = pikepdf.Dictionary()
    commands: list[str] = []
    for idx in range(num_strips):
        y_top_px = idx * strip_px_h
        crop = full_img.crop((0, y_top_px, 1800, y_top_px + strip_px_h))
        stream = _make_image_stream(pdf, crop)
        name = f"Im{idx}"
        xobjects[f"/{name}"] = stream
        # Place from top to bottom starting at y = 100 + (num_strips - 1 - idx) * strip_pt_h
        y_pt = 100.0 + (num_strips - 1 - idx) * strip_pt_h
        commands.append(f"q {strip_pt_w:.1f} 0 0 {strip_pt_h:.1f} 72 {y_pt:.1f} cm /{name} Do Q")

    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=A4_MEDIABOX,
            Resources=pikepdf.Dictionary(XObject=xobjects),
            Contents=pdf.make_stream("\n".join(commands).encode()),
        )
    )
    pdf.pages.append(page)
    pdf.save(FIXTURES_DIR / "image_striped.pdf", deterministic_id=True)


def _save_jpeg_mixed_pdf() -> None:
    # Realistic document page: high-DPI DCTDecode (JPEG, Q92) RGB photo/graphic
    # placed on 4 x 3 inches (288 x 216 pt -> 450 DPI for 1800 x 1350 px),
    # combined with title/body text and vector graphics (colored header bar & frame).
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(1800, 1350, seed=17)
    jpeg_buf = io.BytesIO()
    img.save(jpeg_buf, format="JPEG", quality=92)

    stream = pikepdf.Stream(pdf, jpeg_buf.getvalue())
    stream.Filter = pikepdf.Name.DCTDecode
    stream.Type = pikepdf.Name.XObject
    stream.Subtype = pikepdf.Name.Image
    stream.Width = img.width
    stream.Height = img.height
    stream.ColorSpace = pikepdf.Name.DeviceRGB
    stream.BitsPerComponent = 8

    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
        )
    )
    content = (
        b"q 0.12 0.34 0.58 rg 72 760 450 36 re f Q\n"
        b"BT /F1 18 Tf 1 1 1 rg 84 772 Td (Quarterly Report - Mixed JPEG & Vector) Tj ET\n"
        b"BT /F1 12 Tf 0.15 0.15 0.15 rg 72 725 Td "
        b"(High-DPI DCTDecode photo alongside sharp vector lines and body text.) Tj ET\n"
        b"q 288 0 0 216 72 470 cm /Im0 Do Q\n"
        b"q 1.5 w 0.12 0.34 0.58 RG 70 468 292 220 re S Q\n"
        b"q 0.85 0.32 0.18 rg 390 520 130 90 re f Q"
    )
    page = pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=A4_MEDIABOX,
            Resources=pikepdf.Dictionary(
                Font=pikepdf.Dictionary(F1=font),
                XObject=pikepdf.Dictionary(Im0=stream),
            ),
            Contents=pdf.make_stream(content),
        )
    )
    pdf.pages.append(page)
    pdf.save(FIXTURES_DIR / "image_jpeg_mixed.pdf", deterministic_id=True)


def main() -> None:
    """Write all fixtures into the fixtures directory (deterministic output)."""
    with _make_text_pdf(TEXT_PAGE_COUNT) as pdf:
        pdf.save(FIXTURES_DIR / "text_3_pages.pdf", deterministic_id=True)

    with _make_text_pdf(1) as pdf:
        pdf.save(
            FIXTURES_DIR / "encrypted.pdf",
            encryption=pikepdf.Encryption(user=ENCRYPTED_USER_PASSWORD, owner="owner-dummy"),
        )

    (FIXTURES_DIR / "corrupted.pdf").write_bytes(b"%PDF-1.7\nthis is not a real pdf body\n%%EOF\n")

    _save_large_rgb_pdf()
    _save_alpha_pdf()
    _save_smask_small_placement_pdf()
    _save_smask_icc_rgb_pdf()
    _save_smask_icc_gray_pdf()
    _save_smask_diff_size_pdf()
    _save_smask_halo_pdf()
    _save_multipage_images_pdf()
    _save_shared_image_pdf()
    _save_rotated_ctm_pdf()
    _save_striped_pdf()
    _save_jpeg_mixed_pdf()


if __name__ == "__main__":
    main()

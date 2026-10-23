"""Generate the small, copyright-free PDF fixtures used by the test suite.

Run from the repository root:  python tests/fixtures/make_fixtures.py
The generated files are committed so tests do not depend on this script.
"""

from pathlib import Path

import pikepdf
from PIL import Image, ImageDraw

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
    pdf: pikepdf.Pdf, image_stream: pikepdf.Stream, label: str = "Image Page"
) -> None:
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
        )
    )
    content = (
        f"BT /F1 18 Tf 72 800 Td ({label}) Tj ET\nq 450 0 0 600 72 150 cm /Im0 Do Q"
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
    # 2100 x 2970 px on A4 (~254 DPI > 200 DPI LOW preset)
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(2100, 2970, seed=1)
    stream = _make_image_stream(pdf, img)
    _add_image_page(pdf, stream, "Large RGB Image Page")
    pdf.save(FIXTURES_DIR / "image_large_rgb.pdf", deterministic_id=True)


def _save_alpha_pdf() -> None:
    # Image with an SMask (transparency) — must be skipped by compressor
    pdf = pikepdf.new()
    img = _make_sample_rgb_image(1800, 2500, seed=2)
    mask_img = Image.new("L", (1800, 2500), color=180)
    stream = _make_image_stream(pdf, img)
    smask = _make_image_stream(pdf, mask_img)
    stream.SMask = smask
    _add_image_page(pdf, stream, "Alpha Image Page")
    pdf.save(FIXTURES_DIR / "image_alpha.pdf", deterministic_id=True)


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
    _save_multipage_images_pdf()
    _save_shared_image_pdf()
    _save_rotated_ctm_pdf()
    _save_striped_pdf()


if __name__ == "__main__":
    main()

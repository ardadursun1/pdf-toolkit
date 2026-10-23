"""Generate the small, copyright-free PDF fixtures used by the test suite.

Run from the repository root:  python tests/fixtures/make_fixtures.py
The generated files are committed so tests do not depend on this script.
"""

from pathlib import Path

import pikepdf

FIXTURES_DIR = Path(__file__).resolve().parent
TEXT_PAGE_COUNT = 3
ENCRYPTED_USER_PASSWORD = "secret"  # test-only dummy password, not a real secret
A4_MEDIABOX = [0, 0, 595, 842]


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


if __name__ == "__main__":
    main()

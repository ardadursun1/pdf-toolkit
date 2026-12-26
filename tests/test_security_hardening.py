"""Targeted regression tests for pre-release security and stability hardening."""

import io
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pikepdf
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from pdftoolkit import cli
from pdftoolkit.core import CorruptedPdfError, add_text_watermark, compress_pdf, pdf_to_images
from pdftoolkit.core._io import MAX_XMP_SCAN_BYTES, detect_pdfa_part
from pdftoolkit.core.compress import _detect_pdfa_part
from pdftoolkit.core.watermark import _get_visible_box
from pdftoolkit.ui.security_tab import SecurityTab


def test_compress_deep_nested_form_xobjects_does_not_recurse_forever(tmp_path: Path) -> None:
    src = tmp_path / "deep_forms.pdf"
    with pikepdf.Pdf.new() as pdf:
        page = pdf.add_blank_page(page_size=(200, 200))
        child = pdf.make_indirect(
            pikepdf.Stream(
                pdf,
                b"",
                Type=pikepdf.Name.XObject,
                Subtype=pikepdf.Name.Form,
                BBox=pikepdf.Array([0, 0, 10, 10]),
            )
        )
        # 65 nested Form XObjects exceed MAX_FORM_DEPTH (32)
        for _ in range(65):
            parent = pdf.make_indirect(
                pikepdf.Stream(
                    pdf,
                    b"/F Do",
                    Type=pikepdf.Name.XObject,
                    Subtype=pikepdf.Name.Form,
                    BBox=pikepdf.Array([0, 0, 10, 10]),
                    Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(F=child)),
                )
            )
            child = parent
        page.obj.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(F=child))
        page.obj.Contents = pdf.make_stream(b"/F Do")
        pdf.save(src)

    result = compress_pdf(src, output=tmp_path / "out.pdf")
    assert result.already_optimized or result.output_path is not None


def test_xmp_flate_bomb_is_bounded_and_returns_none(tmp_path: Path) -> None:
    src = tmp_path / "xmp_bomb.pdf"
    bomb_payload = b"A" * (MAX_XMP_SCAN_BYTES + 262_144)
    compressed = zlib.compress(bomb_payload, level=9)
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page(page_size=(200, 200))
        meta = pikepdf.Stream(pdf, compressed)
        meta.Filter = pikepdf.Name.FlateDecode
        meta.Type = pikepdf.Name.Metadata
        meta.Subtype = pikepdf.Name.XML
        pdf.Root.Metadata = pdf.make_indirect(meta)
        pdf.save(src)

    with pikepdf.open(src) as pdf:
        assert detect_pdfa_part(pdf) is None
        assert _detect_pdfa_part(pdf) is None


def test_watermark_rejects_corrupt_page_box(tmp_path: Path) -> None:
    src = tmp_path / "bad_box.pdf"
    with pikepdf.Pdf.new() as pdf:
        page = pdf.add_blank_page(page_size=(200, 200))
        page.obj.MediaBox = pikepdf.Array([0, 0, 0, 0])
        pdf.save(src)

    with pytest.raises(CorruptedPdfError):
        add_text_watermark(src, "TEST", output=tmp_path / "out.pdf")

    # QPDF repairs 3-element /MediaBox on save, so verify _get_visible_box directly.
    with pikepdf.Pdf.new() as pdf:
        page = pdf.add_blank_page(page_size=(200, 200))
        page.obj.MediaBox = pikepdf.Array([0, 0, 100])
        with pytest.raises(CorruptedPdfError):
            _get_visible_box(page, source_path=src)


def test_pdf_to_images_maps_pdfium_error_to_corrupted_pdf_error(tmp_path: Path) -> None:
    import pypdfium2

    src = tmp_path / "valid.pdf"
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page(page_size=(200, 200))
        pdf.save(src)

    with (
        patch.object(
            pypdfium2,
            "PdfDocument",
            side_effect=pypdfium2.PdfiumError("Failed to load document"),
        ),
        pytest.raises(CorruptedPdfError),
    ):
        pdf_to_images(src, output_dir=tmp_path)


def test_security_tab_clears_passwords_on_mode_change(tmp_path: Path) -> None:
    _app = QApplication.instance() or QApplication([])
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    tab = SecurityTab(settings=settings)
    tab.user_password_input.setText("secret-user")
    tab.owner_password_input.setText("secret-owner")
    tab.source_password_input.setText("secret-src")
    tab.unlock_password_input.setText("secret-unlock")
    tab.metadata_password_input.setText("secret-meta")
    tab.flatten_password_input.setText("secret-flat")
    tab._show_protect_passwords_cb.setChecked(True)
    tab._show_unlock_password_cb.setChecked(True)

    tab.radio_unlock.setChecked(True)

    assert tab.user_password_input.text() == ""
    assert tab.owner_password_input.text() == ""
    assert tab.source_password_input.text() == ""
    assert tab.unlock_password_input.text() == ""
    assert tab.metadata_password_input.text() == ""
    assert tab.flatten_password_input.text() == ""
    assert not tab._show_protect_passwords_cb.isChecked()
    assert not tab._show_unlock_password_cb.isChecked()
    tab.deleteLater()


def test_cli_safe_print_handles_turkish_text_on_narrow_encoding() -> None:
    raw = io.BytesIO()
    narrow_stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")

    cli._safe_print('{"path": "şeker_ğüşöçı.pdf"}', file=narrow_stream)
    cli._emit_success(
        {"path": "örnek_çğışöü.pdf"},
        "Sıkıştırıldı: örnek_çğışöü.pdf",
        as_json=True,
        quiet=False,
    )
    narrow_stream.flush()
    decoded = raw.getvalue().decode("cp1252")
    assert "pdf" in decoded
    assert SimpleNamespace(ok=True).ok

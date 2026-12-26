"""UI tests for SecurityTab, encryption/decryption/metadata workers, and live retranslation."""

import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pikepdf
import pytest
from PySide6.QtCore import QEventLoop, QSettings, QThread, QTimer
from PySide6.QtWidgets import QApplication

from pdftoolkit import strings
from pdftoolkit.core import encrypt_pdf
from pdftoolkit.ui.main_window import MainWindow
from pdftoolkit.ui.theme import LanguageMode, save_language_mode


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _wait_for_thread(qapp: QApplication, thread: QThread | None, timeout_ms: int = 10_000) -> None:
    if thread is None:
        return
    loop = QEventLoop()
    thread.finished.connect(loop.quit)
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    qapp.processEvents()


def _make_metadata_flagged_pdf(path: Path) -> Path:
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page(page_size=(595, 842))
        pdf.docinfo["/Title"] = "Gizli Rapor"
        pdf.docinfo["/Author"] = "Ayşe Yılmaz"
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


def test_sidebar_opens_security_tab_and_switches_modes(qapp: QApplication) -> None:
    strings.set_language("tr")
    window = MainWindow()
    window.show()

    assert window.nav_list.count() == 7
    assert window.tool_title(5) == strings.get("tab_security")

    window.set_current_tool_index(5)
    tab = window.security_tab
    assert window.content_stack.currentWidget() is tab
    assert tab.mode_stack.currentIndex() == 0
    assert tab.radio_protect.isChecked()
    assert not tab.protect_button.isEnabled()

    tab.radio_unlock.setChecked(True)
    assert tab.mode_stack.currentIndex() == 1
    assert not tab.unlock_button.isEnabled()

    tab.radio_metadata.setChecked(True)
    assert tab.mode_stack.currentIndex() == 2
    assert not tab.clean_metadata_button.isEnabled()
    window.close()


def test_security_tab_accepts_encrypted_pdf_and_rejects_invalid_files(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    fake_dir = tmp_path / "folder.pdf"
    fake_dir.mkdir()
    txt_file = tmp_path / "note.txt"
    txt_file.write_text("hello", encoding="utf-8")

    window = MainWindow()
    window.show()
    window.set_current_tool_index(5)
    tab = window.security_tab

    # Reject non-PDF, fake folder, and corrupted PDF
    for bad in (txt_file, fake_dir, fixtures_dir / "corrupted.pdf"):
        tab.load_pdf(bad)
        assert tab.source_path is None
        assert tab.drop_area.is_error_status()

    # Accept user-password-protected PDF
    enc_pdf = fixtures_dir / "encrypted.pdf"
    tab.load_pdf(enc_pdf)
    assert tab.source_path == enc_pdf
    assert tab.is_password_protected
    assert not tab.drop_area.is_error_status()
    assert tab.unlock_button.isEnabled()
    assert tab.protect_button.isEnabled()
    assert tab.clean_metadata_button.isEnabled()
    window.close()


def test_security_protect_and_unlock_workflows(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    src = fixtures_dir / "text_3_pages.pdf"
    out_dir = tmp_path / "sec_out"
    out_dir.mkdir()

    window = MainWindow()
    window.show()
    window.set_current_tool_index(5)
    tab = window.security_tab
    tab.load_pdf(src)
    tab.set_output_directory(out_dir)

    # Empty password shows localized error without starting worker
    tab.start_protect()
    assert not window.is_running()
    assert tab.drop_area.is_error_status()
    assert "parola" in tab.drop_area.status_text().lower()

    # Valid AES-256 protection
    tab.user_password_input.setText("secret123")
    tab.allow_copy_checkbox.setChecked(False)
    tab.start_protect()
    assert window.is_running()
    assert not window.is_tool_enabled(0)
    assert not window.language_combo.isEnabled()
    _wait_for_thread(qapp, tab._thread)

    protected_path = out_dir / "text_3_pages_protected.pdf"
    assert protected_path.is_file()
    assert tab.result_group.isVisible()
    with pikepdf.open(protected_path, password="secret123") as pdf:
        assert int(pdf.encryption.R) == 6
        assert not pdf.allow.extract

    # Unlock unencrypted PDF -> skipped notice, no output written
    tab.radio_unlock.setChecked(True)
    tab.start_unlock()
    _wait_for_thread(qapp, tab._thread)
    assert tab.result_group.isVisible()
    assert strings.get("security_unlock_skipped") == tab.result_headline_label.text()
    assert not (out_dir / "text_3_pages_unlocked.pdf").exists()

    # Unlock encrypted PDF: wrong password fails, right password succeeds
    tab.load_pdf(protected_path)
    tab.set_output_directory(out_dir)
    tab.unlock_password_input.setText("wrong")
    tab.start_unlock()
    _wait_for_thread(qapp, tab._thread)
    assert tab.drop_area.is_error_status()

    tab.unlock_password_input.setText("secret123")
    tab.start_unlock()
    _wait_for_thread(qapp, tab._thread)
    unlocked_path = out_dir / "text_3_pages_protected_unlocked.pdf"
    assert unlocked_path.is_file()
    with pikepdf.open(unlocked_path) as pdf:
        assert not pdf.is_encrypted
    window.close()


def test_security_metadata_preview_clean_warnings_and_retranslate(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    original_lang = strings.get_language()
    ini_path = tmp_path / "sec_lang.ini"
    settings = QSettings(str(ini_path), QSettings.Format.IniFormat)
    save_language_mode(LanguageMode.TR, settings)

    try:
        rich = _make_metadata_flagged_pdf(tmp_path / "flagged.pdf")
        out_dir = tmp_path / "meta_out"
        out_dir.mkdir()

        window = MainWindow(settings=settings)
        window.show()
        window.set_current_tool_index(5)
        tab = window.security_tab

        tab.radio_metadata.setChecked(True)
        tab.load_pdf(rich)
        tab.set_output_directory(out_dir)
        preview = tab.metadata_preview_text.toPlainText()
        assert "Gizli Rapor" in preview
        assert "Ayşe Yılmaz" in preview
        assert "XMP" in preview

        # Live TR -> EN preserves loaded PDF, mode, and metadata preview
        tab.user_password_input.setText("keep-me")
        window.set_language_mode(LanguageMode.EN)
        assert window.tool_title(5) == "Security"
        assert tab.clean_metadata_button.text() == "Clean Metadata"
        assert tab.user_password_input.text() == "keep-me"
        assert "Gizli Rapor" in tab.metadata_preview_text.toPlainText()
        assert "Author:" in tab.metadata_preview_text.toPlainText()

        # Run CleanMetadataWorker and verify integrity warnings appear
        tab.start_clean_metadata()
        _wait_for_thread(qapp, tab._thread)
        cleaned = out_dir / "flagged_cleaned.pdf"
        assert cleaned.is_file()
        assert tab.result_group.isVisible()
        assert tab.warnings_label.isVisible()
        assert "PDF/A" in tab.warnings_label.text()

        # Cooperative cancel on close without QThread.terminate()
        enc_src = tmp_path / "enc_src.pdf"
        encrypt_pdf(fixtures_dir / "text_3_pages.pdf", user_password="abc", output=enc_src)
        tab.load_pdf(enc_src)
        tab.metadata_password_input.setText("abc")
        with patch.object(QThread, "terminate") as mock_terminate:
            tab.start_clean_metadata()
            window.close()
            _wait_for_thread(qapp, tab._thread, timeout_ms=15_000)
            mock_terminate.assert_not_called()
            assert not window.is_running()
    finally:
        strings.set_language(original_lang)


def _make_form_and_stamp_pdf(path: Path) -> Path:
    with pikepdf.new() as pdf:
        pdf.add_blank_page(page_size=(400, 300))
        ap_form = pdf.make_stream(b"q 0 0 1 rg 0 0 120 24 re f Q")
        ap_form.Type, ap_form.Subtype = pikepdf.Name.XObject, pikepdf.Name.Form
        ap_form.BBox = pikepdf.Array([0, 0, 120, 24])
        widget = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Widget,
                FT=pikepdf.Name.Tx,
                T="Name",
                Rect=pikepdf.Array([40, 200, 160, 224]),
                AP=pikepdf.Dictionary(N=pdf.make_indirect(ap_form)),
            )
        )
        stamp_ap = pdf.make_stream(b"q 1 0 0 rg 0 0 80 30 re f Q")
        stamp_ap.Type, stamp_ap.Subtype = pikepdf.Name.XObject, pikepdf.Name.Form
        stamp_ap.BBox = pikepdf.Array([0, 0, 80, 30])
        stamp = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Stamp,
                Rect=pikepdf.Array([40, 120, 120, 150]),
                AP=pikepdf.Dictionary(N=pdf.make_indirect(stamp_ap)),
            )
        )
        pdf.pages[0].obj.Annots = pikepdf.Array([widget, stamp])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([widget]))
        pdf.save(path)
    return path


def test_security_flatten_submode_end_to_end_skipped_encrypted_and_retranslate(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    original_lang = strings.get_language()
    try:
        settings = QSettings(str(tmp_path / "sec_flat.ini"), QSettings.Format.IniFormat)
        save_language_mode(LanguageMode.TR, settings)
        window = MainWindow(settings=settings)
        window.show()
        window.set_current_tool_index(5)
        tab = window.security_tab

        # Switch to 4th sub-mode (Flatten / Düzleştir)
        tab.radio_flatten.setChecked(True)
        assert tab.mode_stack.currentIndex() == 3
        assert not tab.flatten_button.isEnabled()

        form_pdf = _make_form_and_stamp_pdf(tmp_path / "doc.pdf")
        out_dir = tmp_path / "out"
        out_dir.mkdir()
        tab.load_pdf(form_pdf)
        tab.set_output_directory(out_dir)
        assert tab.desired_output_path() == out_dir / "doc_flattened.pdf"
        assert tab.flatten_button.isEnabled()

        # Unchecking both checkboxes disables the flatten button
        tab.flatten_forms_checkbox.setChecked(False)
        tab.flatten_annotations_checkbox.setChecked(False)
        assert not tab.flatten_button.isEnabled()
        tab.flatten_forms_checkbox.setChecked(True)
        tab.flatten_annotations_checkbox.setChecked(True)
        assert tab.flatten_button.isEnabled()

        # Live TR -> EN preserves mode & checkbox states
        window.set_language_mode(LanguageMode.EN)
        assert tab.radio_flatten.isChecked()
        assert tab.flatten_button.text() == "Flatten PDF"
        assert tab.flatten_forms_checkbox.isChecked()
        assert tab.flatten_annotations_checkbox.isChecked()

        # End-to-end FlattenPdfWorker run
        tab.start_flatten()
        _wait_for_thread(qapp, tab._thread)
        flattened = out_dir / "doc_flattened.pdf"
        assert flattened.is_file()
        assert tab.result_group.isVisible()
        assert "Forms: 1" in tab.result_headline_label.text()
        assert "Annotations: 1" in tab.result_headline_label.text()

        # Plain PDF without forms/annotations -> skipped message
        tab.load_pdf(fixtures_dir / "text_3_pages.pdf")
        tab.set_output_directory(out_dir)
        tab.start_flatten()
        _wait_for_thread(qapp, tab._thread)
        assert tab.result_group.isVisible()
        assert "no new file was created" in tab.result_headline_label.text().lower()

        # Encrypted PDF -> password input visible & works
        enc_src = tmp_path / "enc_form.pdf"
        encrypt_pdf(form_pdf, user_password="flatpw", output=enc_src)
        tab.load_pdf(enc_src)
        tab.set_output_directory(out_dir)
        tab.flatten_password_input.setText("flatpw")
        tab.start_flatten()
        _wait_for_thread(qapp, tab._thread)
        assert (out_dir / "enc_form_flattened.pdf").is_file()
        window.close()
    finally:
        strings.set_language(original_lang)

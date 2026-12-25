"""UI tests for ConvertTab, ImagesToPdfWorker, PdfToImagesWorker, and shared PDFIUM_LOCK."""

import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pikepdf
import pytest
from PIL import Image
from PySide6.QtCore import QEventLoop, QSettings, QThread, QTimer
from PySide6.QtWidgets import QApplication

from pdftoolkit import strings
from pdftoolkit.core import ImageFormat, PageSizePreset
from pdftoolkit.core._pdfium import PDFIUM_LOCK
from pdftoolkit.ui import worker as ui_worker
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


def test_thumbnail_worker_shares_core_pdfium_lock() -> None:
    assert ui_worker._PDFIUM_LOCK is PDFIUM_LOCK


def test_sidebar_opens_convert_tab_and_switches_modes(qapp: QApplication) -> None:
    strings.set_language("tr")
    window = MainWindow()
    window.show()

    assert window.nav_list.count() == 7
    assert window.tool_title(4) == strings.get("tab_convert")

    window.set_current_tool_index(4)
    c_tab = window.convert_tab
    assert window.content_stack.currentWidget() is c_tab
    assert c_tab.mode_stack.currentIndex() == 0
    assert c_tab.radio_images_to_pdf.isChecked()
    assert not c_tab.create_pdf_button.isEnabled()

    c_tab.radio_pdf_to_images.setChecked(True)
    assert c_tab.mode_stack.currentIndex() == 1
    assert not c_tab.export_images_button.isEnabled()

    c_tab.radio_images_to_pdf.setChecked(True)
    assert c_tab.mode_stack.currentIndex() == 0
    window.close()


def test_convert_images_to_pdf_queue_validation_and_end_to_end(
    qapp: QApplication, tmp_path: Path
) -> None:
    strings.set_language("tr")
    img_a = tmp_path / "a.png"
    img_b = tmp_path / "b.jpg"
    Image.new("RGB", (120, 80), (200, 40, 40)).save(img_a, format="PNG")
    Image.new("RGB", (80, 120), (40, 80, 200)).save(img_b, format="JPEG")

    bad_ext = tmp_path / "notes.txt"
    bad_ext.write_text("not an image", encoding="utf-8")
    fake_dir = tmp_path / "fake.png"
    fake_dir.mkdir()

    out_dir = tmp_path / "pdf_out"
    out_dir.mkdir()

    window = MainWindow()
    window.show()
    window.set_current_tool_index(4)
    tab = window.convert_tab

    # Invalid extension and fake directory are rejected cleanly
    assert tab.add_images([bad_ext, fake_dir]) == 0
    assert len(tab.image_paths) == 0
    assert tab.image_drop_area.is_error_status()
    assert not tab.create_pdf_button.isEnabled()

    # Add valid images and reorder [a, b] -> [b, a]
    assert tab.add_images([img_a, img_b]) == 2
    assert tab.image_paths == (img_a, img_b)
    tab.image_list.setCurrentRow(1)
    tab.move_up_button.click()
    assert tab.image_paths == (img_b, img_a)

    tab.set_page_size(PageSizePreset.A4)
    tab.set_pdf_output_directory(out_dir)
    assert tab.create_pdf_button.isEnabled()

    tab.start_images_to_pdf()
    assert window.is_running()
    assert not window.is_tool_enabled(0)
    assert not window.language_combo.isEnabled()

    _wait_for_thread(qapp, tab._thread)

    assert not window.is_running()
    assert tab.images_result_group.isVisible()
    expected_pdf = out_dir / "b_images.pdf"
    assert expected_pdf.is_file()
    with pikepdf.open(expected_pdf) as pdf:
        assert len(pdf.pages) == 2
    window.close()


def test_convert_pdf_to_images_validation_and_end_to_end(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    src = fixtures_dir / "text_3_pages.pdf"
    fake_pdf_dir = tmp_path / "folder.pdf"
    fake_pdf_dir.mkdir()
    out_dir = tmp_path / "img_out"
    out_dir.mkdir()

    window = MainWindow()
    window.show()
    window.set_current_tool_index(4)
    tab = window.convert_tab
    tab.radio_pdf_to_images.setChecked(True)

    # Reject fake folder, encrypted, and corrupted PDFs without crashing
    for bad in (fake_pdf_dir, fixtures_dir / "encrypted.pdf", fixtures_dir / "corrupted.pdf"):
        tab.load_pdf(bad)
        assert tab.current_pdf is None
        assert tab.pdf_drop_area.is_error_status()
        assert not tab.export_images_button.isEnabled()

    # Load valid PDF and test invalid page range rejection (creates no files)
    tab.load_pdf(src)
    assert tab.current_pdf is not None
    tab.set_images_output_directory(out_dir)
    tab.ranges_input.setText("1-99")
    tab.start_pdf_to_images()
    assert not window.is_running()
    assert tab.pdf_drop_area.is_error_status()
    assert not list(out_dir.iterdir())

    # Valid export: JPEG at 100 DPI for pages "1, 3"
    tab.ranges_input.setText("1, 3")
    tab.set_image_format(ImageFormat.JPEG)
    tab.dpi_spinbox.setValue(100)
    tab.start_pdf_to_images()
    assert window.is_running()
    _wait_for_thread(qapp, tab._thread)

    assert not window.is_running()
    assert tab.pdf_result_group.isVisible()
    exported_text = tab.exported_files_text.toPlainText()
    assert "text_3_pages_page_01.jpg" in exported_text
    assert "text_3_pages_page_03.jpg" in exported_text
    assert (out_dir / "text_3_pages_page_01.jpg").is_file()
    assert (out_dir / "text_3_pages_page_03.jpg").is_file()
    window.close()


def test_convert_tab_live_retranslate_and_cooperative_close_cancel(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    original_lang = strings.get_language()
    ini_path = tmp_path / "convert_lang.ini"
    settings = QSettings(str(ini_path), QSettings.Format.IniFormat)
    save_language_mode(LanguageMode.TR, settings)

    try:
        img = tmp_path / "sample.png"
        Image.new("RGB", (60, 60), (20, 120, 220)).save(img)
        pdf_src = fixtures_dir / "text_3_pages.pdf"
        out_dir = tmp_path / "cancel_out"
        out_dir.mkdir()

        window = MainWindow(settings=settings)
        window.show()
        window.set_current_tool_index(4)
        tab = window.convert_tab

        tab.add_images([img])
        tab.radio_pdf_to_images.setChecked(True)
        tab.load_pdf(pdf_src)
        tab.set_image_format(ImageFormat.JPEG)
        tab.dpi_spinbox.setValue(120)
        tab.ranges_input.setText("1-2")
        tab.set_images_output_directory(out_dir)

        # Live TR -> EN preserves all loaded state and updates labels
        window.set_language_mode(LanguageMode.EN)
        assert window.tool_title(4) == "Convert"
        assert tab.create_pdf_button.text() == "Create PDF"
        assert tab.export_images_button.text() == "Export Images"
        assert tab.page_size_combo.itemText(0) == "Fit image"
        assert tab.image_paths == (img,)
        assert tab.current_pdf is not None
        assert tab.selected_image_format() is ImageFormat.JPEG
        assert tab.dpi_spinbox.value() == 120
        assert tab.ranges_input.text() == "1-2"

        # Live EN -> TR
        window.set_language_mode(LanguageMode.TR)
        assert window.tool_title(4) == "Dönüştür"
        assert tab.create_pdf_button.text() == "PDF Oluştur"
        assert tab.export_images_button.text() == "Görselleri Dışa Aktar"

        # Cooperative cancel on window close without QThread.terminate()
        with patch.object(QThread, "terminate") as mock_terminate:
            tab.start_pdf_to_images()
            assert window.is_running()
            window.close()
            _wait_for_thread(qapp, tab._thread, timeout_ms=15_000)
            mock_terminate.assert_not_called()
            assert not window.is_running()
            assert not list(out_dir.glob(".*.tmp"))
    finally:
        strings.set_language(original_lang)

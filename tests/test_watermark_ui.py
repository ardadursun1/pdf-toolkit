"""UI tests for the Watermark & Page Numbers tab (7th sidebar tool)."""

import shutil
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pikepdf
import pytest
from PIL import Image
from PySide6.QtCore import QSettings, QThread
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication

from pdftoolkit import strings
from pdftoolkit.core import PageNumberFormat, PageNumberPosition, WatermarkPosition
from pdftoolkit.ui import watermark_tab as wm_module
from pdftoolkit.ui.main_window import MainWindow
from pdftoolkit.ui.theme import LanguageMode, save_language_mode


@pytest.fixture
def qapp() -> Iterator[QApplication]:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    yield app


@pytest.fixture(autouse=True)
def _restore_language() -> Iterator[None]:
    prev = strings.get_language()
    yield
    strings.set_language(prev)


def _wait_until(qapp: QApplication, predicate, timeout_s: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate():
        qapp.processEvents()
        if time.monotonic() > deadline:
            raise AssertionError("Timed out waiting for Qt condition")
        time.sleep(0.01)
    qapp.processEvents()


def _make_signed_pdf(path: Path) -> Path:
    with pikepdf.new() as pdf:
        pdf.add_blank_page(page_size=(300, 400))
        sig_field = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Widget,
                FT=pikepdf.Name.Sig,
                T="Sig1",
                Rect=pikepdf.Array([0, 0, 0, 0]),
                V=pikepdf.Dictionary(
                    Type=pikepdf.Name.Sig,
                    ByteRange=pikepdf.Array([0, 10, 20, 30]),
                ),
            )
        )
        pdf.pages[0].obj.Annots = pikepdf.Array([sig_field])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([sig_field]), SigFlags=3)
        pdf.save(path, object_stream_mode=pikepdf.ObjectStreamMode.disable)
    return path


def _make_stamp_png(path: Path) -> Path:
    img = Image.new("RGBA", (120, 60), (220, 40, 40, 180))
    img.save(path, format="PNG")
    img.close()
    return path


def test_sidebar_opens_watermark_tab_and_switches_modes(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    window.show()

    assert window.nav_list.count() == 7
    assert window.tool_title(6) == strings.get("tab_watermark")

    window.set_current_tool_index(6)
    tab = window.watermark_tab
    assert window.content_stack.currentWidget() is tab
    assert tab.mode_stack.currentIndex() == 0
    assert tab.radio_text.isChecked()
    assert not tab.run_button.isEnabled()

    src = tmp_path / "doc.pdf"
    shutil.copy2(fixtures_dir / "text_3_pages.pdf", src)
    tab.load_pdf(src)
    assert tab.run_button.isEnabled()
    assert tab.desired_output_path() == tmp_path / "doc_watermarked.pdf"
    assert "doc_watermarked.pdf" in tab.output_path_label.text()

    tab.radio_image.setChecked(True)
    assert tab.mode_stack.currentIndex() == 1
    assert tab.desired_output_path() == tmp_path / "doc_watermarked.pdf"

    tab.radio_page_numbers.setChecked(True)
    assert tab.mode_stack.currentIndex() == 2
    assert tab.desired_output_path() == tmp_path / "doc_numbered.pdf"
    assert "doc_numbered.pdf" in tab.output_path_label.text()
    window.close()


def test_watermark_tab_rejects_invalid_dir_encrypted_and_corrupt_files(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("en")
    window = MainWindow()
    tab = window.watermark_tab

    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("not a pdf", encoding="utf-8")
    tab.load_pdf(txt_file)
    assert tab.current_pdf is None
    assert tab.drop_area.is_error_status()
    assert not tab.run_button.isEnabled()

    fake_dir = tmp_path / "FakeFolder.pdf"
    fake_dir.mkdir()
    tab.load_pdf(fake_dir)
    assert tab.current_pdf is None
    assert tab.drop_area.is_error_status()

    tab.load_pdf(fixtures_dir / "encrypted.pdf")
    assert tab.current_pdf is None
    assert tab.drop_area.is_error_status()

    tab.load_pdf(fixtures_dir / "corrupted.pdf")
    assert tab.current_pdf is None
    assert tab.drop_area.is_error_status()
    window.close()


def test_watermark_tab_validation_errors_without_writing_files(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("en")
    window = MainWindow()
    tab = window.watermark_tab

    src = tmp_path / "sample.pdf"
    shutil.copy2(fixtures_dir / "text_3_pages.pdf", src)
    tab.load_pdf(src)

    # Empty watermark text
    tab.text_input.setText("   ")
    tab.start_operation()
    assert tab.drop_area.is_error_status()
    assert tab.drop_area.status_text() == strings.get("watermark_empty_text_error")
    assert not (tmp_path / "sample_watermarked.pdf").exists()

    # Missing watermark image
    tab.radio_image.setChecked(True)
    tab.start_operation()
    assert tab.drop_area.is_error_status()
    assert tab.drop_area.status_text() == strings.get("watermark_no_image_error")
    assert not (tmp_path / "sample_watermarked.pdf").exists()

    # Invalid page range
    tab.radio_text.setChecked(True)
    tab.text_input.setText("DRAFT")
    tab.page_ranges_input.setText("99-100")
    tab.start_operation()
    assert tab.drop_area.is_error_status()
    assert not tab.is_running()
    assert not (tmp_path / "sample_watermarked.pdf").exists()

    tab.page_ranges_input.setText("abc")
    tab.start_operation()
    assert tab.drop_area.is_error_status()
    assert not (tmp_path / "sample_watermarked.pdf").exists()
    window.close()


def test_text_watermark_end_to_end_and_integrity_warnings(
    qapp: QApplication, tmp_path: Path
) -> None:
    strings.set_language("en")
    src = _make_signed_pdf(tmp_path / "signed.pdf")
    original_bytes = src.read_bytes()

    window = MainWindow()
    window.show()
    window.set_current_tool_index(6)
    tab = window.watermark_tab
    tab.load_pdf(src)
    tab.text_input.setText("CONFIDENTIAL")
    tab.text_font_size_spin.setValue(36)
    tab.text_opacity_spin.setValue(40)
    tab.text_angle_spin.setValue(30)
    tab.start_operation()

    _wait_until(qapp, lambda: not tab.is_running() and tab.result_group.isVisible())

    out = tmp_path / "signed_watermarked.pdf"
    assert out.exists()
    assert src.read_bytes() == original_bytes
    assert "1/1" in tab.result_headline_label.text()
    assert tab.warnings_label.isVisible()
    assert "digital signature" in tab.warnings_label.text().lower()
    window.close()


def test_image_watermark_end_to_end(qapp: QApplication, fixtures_dir: Path, tmp_path: Path) -> None:
    strings.set_language("en")
    src = tmp_path / "doc.pdf"
    shutil.copy2(fixtures_dir / "text_3_pages.pdf", src)
    stamp = _make_stamp_png(tmp_path / "stamp.png")

    window = MainWindow()
    window.show()
    window.set_current_tool_index(6)
    tab = window.watermark_tab
    tab.load_pdf(src)
    tab.radio_image.setChecked(True)
    assert tab.set_watermark_image(stamp)
    assert tab.image_path_label.text() == "stamp.png"
    tab.image_scale_spin.setValue(25)
    tab.image_opacity_spin.setValue(50)
    tab.page_ranges_input.setText("1, 3")
    tab.start_operation()

    _wait_until(qapp, lambda: not tab.is_running() and tab.result_group.isVisible())

    out = tmp_path / "doc_watermarked.pdf"
    assert out.exists()
    assert "2/3" in tab.result_headline_label.text()
    assert not tab.warnings_label.isVisible()
    window.close()


def test_page_numbers_end_to_end(qapp: QApplication, fixtures_dir: Path, tmp_path: Path) -> None:
    strings.set_language("en")
    src = tmp_path / "book.pdf"
    shutil.copy2(fixtures_dir / "text_3_pages.pdf", src)

    window = MainWindow()
    window.show()
    window.set_current_tool_index(6)
    tab = window.watermark_tab
    tab.load_pdf(src)
    tab.radio_page_numbers.setChecked(True)
    tab.number_start_spin.setValue(5)
    tab.number_font_size_spin.setValue(14)
    tab.number_margin_spin.setValue(20)
    tab.page_ranges_input.setText("1-2")
    pos_idx = tab.number_position_combo.findData(PageNumberPosition.TOP_RIGHT.value)
    fmt_idx = tab.number_format_combo.findData(PageNumberFormat.DASHED.value)
    tab.number_position_combo.setCurrentIndex(pos_idx)
    tab.number_format_combo.setCurrentIndex(fmt_idx)
    tab.start_operation()

    _wait_until(qapp, lambda: not tab.is_running() and tab.result_group.isVisible())

    out = tmp_path / "book_numbered.pdf"
    assert out.exists()
    assert "2/3" in tab.result_headline_label.text()
    window.close()


def test_watermark_retranslate_preserves_state_and_warnings(
    qapp: QApplication, tmp_path: Path
) -> None:
    settings_file = tmp_path / "settings.ini"
    settings = QSettings(str(settings_file), QSettings.Format.IniFormat)
    save_language_mode(LanguageMode.TR, settings)

    src = _make_signed_pdf(tmp_path / "contract.pdf")
    window = MainWindow(settings=settings)
    window.show()
    window.set_current_tool_index(6)
    tab = window.watermark_tab
    tab.load_pdf(src)
    tab.text_input.setText("ÖZEL")
    tab.text_font_size_spin.setValue(54)
    tab.text_opacity_spin.setValue(45)
    pos_idx = tab.text_position_combo.findData(WatermarkPosition.TOP_LEFT.value)
    color_idx = tab.text_color_combo.findData("red")
    tab.text_position_combo.setCurrentIndex(pos_idx)
    tab.text_color_combo.setCurrentIndex(color_idx)
    tab.start_operation()
    _wait_until(qapp, lambda: not tab.is_running() and tab.result_group.isVisible())

    assert "dijital imza" in tab.warnings_label.text().lower()
    assert tab.text_color_combo.currentText() == "Kırmızı"

    window.set_language_mode(LanguageMode.EN)
    assert tab.text_input.text() == "ÖZEL"
    assert tab.text_font_size_spin.value() == 54
    assert tab.text_opacity_spin.value() == 45
    assert tab.text_position_combo.currentData() == WatermarkPosition.TOP_LEFT.value
    assert tab.text_position_combo.currentText() == "Top Left"
    assert tab.text_color_combo.currentData() == "red"
    assert tab.text_color_combo.currentText() == "Red"
    assert tab.run_button.text() == "Apply Text Watermark"
    assert "digital signature" in tab.warnings_label.text().lower()
    assert "1/1 pages" in tab.result_headline_label.text()
    window.close()


def test_watermark_locks_sidebar_and_close_cancels_cooperatively(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    terminate_called = False
    original_terminate = QThread.terminate

    def _forbid_terminate(self: QThread) -> None:
        nonlocal terminate_called
        terminate_called = True
        original_terminate(self)

    def _slow_text_watermark(source, text, *, is_cancelled=None, **_kwargs):
        started.set()
        for _ in range(200):
            if is_cancelled is not None and is_cancelled():
                from pdftoolkit.core import CancelledError

                raise CancelledError(source)
            time.sleep(0.01)
        raise AssertionError("Expected cooperative cancellation")

    monkeypatch.setattr(QThread, "terminate", _forbid_terminate)
    monkeypatch.setattr("pdftoolkit.ui.worker.add_text_watermark", _slow_text_watermark)

    strings.set_language("en")
    src = tmp_path / "slow.pdf"
    shutil.copy2(fixtures_dir / "text_3_pages.pdf", src)

    window = MainWindow()
    window.show()
    window.set_current_tool_index(6)
    tab = window.watermark_tab
    tab.load_pdf(src)
    tab.text_input.setText("WAIT")
    tab.start_operation()

    assert started.wait(timeout=3.0)
    assert window.is_running()
    assert not window.nav_list.isEnabled()
    assert not window.language_combo.isEnabled()

    # Attempt closing while running -> should ignore and request cooperative cancel
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted()

    _wait_until(qapp, lambda: not window.is_running())
    assert not terminate_called
    assert window.nav_list.isEnabled()
    assert window.language_combo.isEnabled()
    assert wm_module._MODE_TEXT == 0

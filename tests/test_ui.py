"""Tests for the PySide6 compression UI, background worker, and localized strings."""

import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEventLoop, QMimeData, QPointF, Qt, QThread, QTimer, QUrl
from PySide6.QtGui import QDropEvent, QGuiApplication
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from pdftoolkit import strings
from pdftoolkit.core import (
    CompressionPreset,
    CompressionResult,
    CorruptedPdfError,
    EncryptedPdfError,
    PdfWriteError,
)
from pdftoolkit.ui.main_window import MainWindow
from pdftoolkit.ui.worker import CompressionWorker


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _run_worker_in_thread(
    worker: CompressionWorker,
    cancel_on_first_progress: bool = False,
    timeout_ms: int = 10_000,
) -> dict[str, list[object]]:
    """Run ``worker`` inside a real ``QThread`` until the thread finishes."""
    thread = QThread()
    worker.moveToThread(thread)

    events: dict[str, list[object]] = {
        "progress": [],
        "finished": [],
        "failed": [],
        "cancelled": [],
    }
    loop = QEventLoop()

    def on_progress(done: int, total: int) -> None:
        events["progress"].append((done, total))
        if cancel_on_first_progress:
            worker.cancel()

    worker.progress.connect(on_progress, Qt.ConnectionType.DirectConnection)
    worker.finished.connect(lambda res: events["finished"].append(res))
    worker.failed.connect(lambda exc: events["failed"].append(exc))
    worker.cancelled.connect(lambda: events["cancelled"].append(True))

    worker.finished.connect(thread.quit)
    worker.failed.connect(thread.quit)
    worker.cancelled.connect(thread.quit)
    thread.finished.connect(loop.quit)
    thread.started.connect(worker.run)

    QTimer.singleShot(timeout_ms, loop.quit)
    thread.start()
    loop.exec()
    thread.wait(2000)
    return events


# --- strings.py tests -----------------------------------------------------------


def test_strings_all_keys_exist_in_tr_and_en() -> None:
    en_table = strings._STRINGS["en"]
    tr_table = strings._STRINGS["tr"]

    missing_in_tr = set(en_table.keys()) - set(tr_table.keys())
    missing_in_en = set(tr_table.keys()) - set(en_table.keys())

    assert not missing_in_tr, f"Keys missing in TR: {missing_in_tr}"
    assert not missing_in_en, f"Keys missing in EN: {missing_in_en}"

    for key, value in en_table.items():
        assert isinstance(value, str) and value.strip(), f"Empty EN value for {key}"
    for key, value in tr_table.items():
        assert isinstance(value, str) and value.strip(), f"Empty TR value for {key}"


def test_strings_reason_codes_localized_in_tr_and_en() -> None:
    reason_codes = (
        "dpi_below_target",
        "not_smaller",
        "smask_matte",
        "smask_in_data",
        "smask_shared",
        "smask_unsupported",
        "mask",
        "imagemask",
        "1bit",
        "jbig2",
        "ccitt",
        "unsupported_filter",
        "indexed",
        "cmyk",
        "unknown_colorspace",
        "decode_array",
        "unsupported_bit_depth",
        "invalid_image",
        "invalid_dimensions",
        "placement_unknown",
        "non_page_usage",
        "decode_error",
    )
    for lang in ("tr", "en"):
        strings.set_language(lang)
        for code in reason_codes:
            text = strings.format_reason(code)
            assert text and text != strings.get("reason_unknown", code=code)


# --- CompressionWorker tests ----------------------------------------------------


def test_worker_successful_compression_emits_finished_and_creates_output(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    source = fixtures_dir / "image_large_rgb.pdf"
    output = tmp_path / "out_compressed.pdf"
    worker = CompressionWorker(source=source, preset=CompressionPreset.MEDIUM, output=output)
    progress_spy = QSignalSpy(worker.progress)
    finished_spy = QSignalSpy(worker.finished)
    failed_spy = QSignalSpy(worker.failed)
    cancelled_spy = QSignalSpy(worker.cancelled)

    events = _run_worker_in_thread(worker)

    assert finished_spy.count() == 1
    assert failed_spy.count() == 0
    assert cancelled_spy.count() == 0
    assert progress_spy.count() >= 2
    assert len(events["finished"]) == 1
    result = events["finished"][0]
    assert isinstance(result, CompressionResult)
    assert result.output_path == output
    assert output.is_file()
    assert not list(tmp_path.glob("*.tmp"))


def test_worker_cancel_emits_cancelled_and_leaves_no_output_or_tmp(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    source = fixtures_dir / "image_large_rgb.pdf"
    output = tmp_path / "cancelled_out.pdf"
    worker = CompressionWorker(source=source, preset=CompressionPreset.HIGH, output=output)
    cancelled_spy = QSignalSpy(worker.cancelled)
    finished_spy = QSignalSpy(worker.finished)
    failed_spy = QSignalSpy(worker.failed)

    events = _run_worker_in_thread(worker, cancel_on_first_progress=True)

    assert cancelled_spy.count() == 1
    assert finished_spy.count() == 0
    assert failed_spy.count() == 0
    assert len(events["cancelled"]) == 1
    assert not output.exists()
    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob(".*.tmp"))


@pytest.mark.parametrize(
    ("fixture_name", "expected_error"),
    [
        ("corrupted.pdf", CorruptedPdfError),
        ("encrypted.pdf", EncryptedPdfError),
    ],
)
def test_worker_corrupted_or_encrypted_pdf_emits_failed_with_correct_error(
    qapp: QApplication,
    fixtures_dir: Path,
    tmp_path: Path,
    fixture_name: str,
    expected_error: type[Exception],
) -> None:
    source = fixtures_dir / fixture_name
    output = tmp_path / "should_not_exist.pdf"
    worker = CompressionWorker(source=source, preset=CompressionPreset.MEDIUM, output=output)
    failed_spy = QSignalSpy(worker.failed)
    finished_spy = QSignalSpy(worker.finished)
    cancelled_spy = QSignalSpy(worker.cancelled)

    events = _run_worker_in_thread(worker)

    assert failed_spy.count() == 1
    assert finished_spy.count() == 0
    assert cancelled_spy.count() == 0
    assert len(events["failed"]) == 1
    assert isinstance(events["failed"][0], expected_error)
    assert not output.exists()
    assert not list(tmp_path.glob(".*.tmp"))


# --- MainWindow tests -----------------------------------------------------------


def test_window_loads_pdf_info_and_rejects_non_pdf_or_broken_files(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()

    # Valid PDF populates file name, page count, size, and default output path
    pdf_path = fixtures_dir / "text_3_pages.pdf"
    window.load_pdf(pdf_path)

    assert window.current_pdf is not None
    assert window.current_pdf.page_count == 3
    status_text = window.drop_area.status_text()
    assert "text_3_pages.pdf" in status_text
    assert "3" in status_text
    assert not window.drop_area.is_error_status()
    assert window.compress_button.isEnabled()
    assert window.change_folder_button.isEnabled()
    assert window.desired_output_path() == pdf_path.with_name("text_3_pages_compressed.pdf")

    # Non-PDF file shows error_not_pdf and disables compress button
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("hello", encoding="utf-8")
    window.load_pdf(txt_file)

    assert window.current_pdf is None
    assert not window.compress_button.isEnabled()
    assert window.drop_area.is_error_status()
    assert window.drop_area.status_text() == strings.get("error_not_pdf")

    # Corrupted PDF shows error_corrupted
    corrupted = fixtures_dir / "corrupted.pdf"
    window.load_pdf(corrupted)

    assert window.current_pdf is None
    assert window.drop_area.is_error_status()
    assert window.drop_area.status_text() == strings.get("error_corrupted", name=corrupted.name)

    # Encrypted PDF shows error_encrypted
    encrypted = fixtures_dir / "encrypted.pdf"
    window.load_pdf(encrypted)

    assert window.current_pdf is None
    assert window.drop_area.is_error_status()
    assert window.drop_area.status_text() == strings.get("error_encrypted", name=encrypted.name)


def test_window_multiple_files_drop_takes_first_and_shows_notice(
    qapp: QApplication, fixtures_dir: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    first_pdf = fixtures_dir / "text_3_pages.pdf"
    second_pdf = fixtures_dir / "image_large_rgb.pdf"

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(first_pdf)), QUrl.fromLocalFile(str(second_pdf))])
    drop_event = QDropEvent(
        QPointF(10.0, 10.0),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    window.drop_area.dropEvent(drop_event)

    assert window.current_pdf is not None
    assert window.current_pdf.path == first_pdf
    assert strings.get("single_file_notice") in window.drop_area.status_text()


def test_window_disables_controls_while_running_and_reenables_on_finish(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    window.show()

    source = fixtures_dir / "image_large_rgb.pdf"
    window.load_pdf(source)
    window.set_output_directory(tmp_path)
    window.set_selected_preset(CompressionPreset.MEDIUM)

    window.start_compression()

    # Immediately after starting, controls must be disabled and progress/cancel visible
    assert window.is_running()
    assert not window.drop_area.isEnabled()
    assert not window.compress_button.isEnabled()
    assert not window.change_folder_button.isEnabled()
    assert not window._preset_group.isEnabled()
    assert window.progress_bar.isVisible()
    assert window.cancel_button.isVisible()

    # Wait for thread to finish via QEventLoop
    loop = QEventLoop()
    assert window._thread is not None
    window._thread.finished.connect(loop.quit)
    QTimer.singleShot(10_000, loop.quit)
    loop.exec()
    qapp.processEvents()

    assert not window.is_running()
    assert window.drop_area.isEnabled()
    assert window.compress_button.isEnabled()
    assert window.change_folder_button.isEnabled()
    assert window._preset_group.isEnabled()
    assert not window.progress_bar.isVisible()
    assert not window.cancel_button.isVisible()
    assert window.result_group.isVisible()
    assert (tmp_path / "image_large_rgb_compressed.pdf").is_file()
    window.close()


def test_window_result_panel_details_and_reset_on_new_file(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    window.show()

    fake_result = CompressionResult(
        source_path=fixtures_dir / "image_large_rgb.pdf",
        output_path=tmp_path / "out.pdf",
        original_size=100_000,
        compressed_size=40_000,
        images_processed=2,
        images_skipped=1,
        images_unchanged=1,
        already_optimized=False,
        skip_reasons={"smask_matte": 1},
        unchanged_reasons={"dpi_below_target": 1},
    )
    window._on_worker_finished(fake_result)

    assert window.result_group.isVisible()
    assert window._details_label.isVisible()
    details_text = window._details_label.text()
    assert strings.format_reason("smask_matte") in details_text
    assert strings.format_reason("dpi_below_target") in details_text

    # Selecting a new file clears the result panel
    window.load_pdf(fixtures_dir / "text_3_pages.pdf")
    assert not window.result_group.isVisible()
    window.close()


def test_window_unexpected_error_shows_copyable_details_and_write_error_message(
    qapp: QApplication, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    window.show()

    window._on_worker_failed(RuntimeError("boom in custom codec"))
    assert window.error_group.isVisible()
    assert "RuntimeError: boom in custom codec" in window._error_details_text.toPlainText()

    window._copy_error_details()
    clipboard = QGuiApplication.clipboard()
    assert clipboard is not None
    assert "RuntimeError: boom in custom codec" in clipboard.text()

    # PdfWriteError shows localized folder permission/change folder suggestion
    locked_target = tmp_path / "locked_compressed.pdf"
    window._on_worker_failed(PdfWriteError(locked_target))
    assert window.drop_area.is_error_status()
    assert locked_target.name in window.drop_area.status_text()
    window.close()


def test_window_close_while_running_cancels_cleanly_before_closing(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    window.show()
    window.load_pdf(fixtures_dir / "image_large_rgb.pdf")
    window.set_output_directory(tmp_path)

    with patch.object(QThread, "terminate") as mock_terminate:
        window.start_compression()
        assert window.is_running()
        # Trigger close while worker thread is active
        window.close()

        loop = QEventLoop()
        if window._thread is not None:
            window._thread.finished.connect(loop.quit)
            QTimer.singleShot(10_000, loop.quit)
            loop.exec()
        qapp.processEvents()

        mock_terminate.assert_not_called()
        assert not window.is_running()
        assert not list(tmp_path.glob(".*.tmp"))


def test_drop_area_rejects_directory_named_dot_pdf(qapp: QApplication, tmp_path: Path) -> None:
    strings.set_language("tr")
    window = MainWindow()
    fake_pdf_dir = tmp_path / "FakeFolder.pdf"
    fake_pdf_dir.mkdir()

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(fake_pdf_dir))])
    drop_event = QDropEvent(
        QPointF(10.0, 10.0),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    window.drop_area.dropEvent(drop_event)

    assert window.current_pdf is None
    assert not window.compress_button.isEnabled()
    assert window.drop_area.is_error_status()
    assert window.drop_area.status_text() == strings.get("error_not_pdf")


def test_window_result_panel_shows_integrity_warnings_and_non_page_usage_reason(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    for lang in ("tr", "en"):
        strings.set_language(lang)
        window = MainWindow()
        window.show()

        result_with_warnings = CompressionResult(
            source_path=fixtures_dir / "image_large_rgb.pdf",
            output_path=tmp_path / "out.pdf",
            original_size=200_000,
            compressed_size=90_000,
            images_processed=1,
            images_skipped=2,
            images_unchanged=0,
            already_optimized=False,
            skip_reasons={"non_page_usage": 2},
            has_digital_signature=True,
            encryption_removed=True,
            is_pdfa=True,
        )
        window._on_worker_finished(result_with_warnings)

        assert window.result_group.isVisible()
        assert window.warnings_label.isVisible()
        warnings_text = window.warnings_label.text()
        assert strings.get("warning_digital_signature") in warnings_text
        assert strings.get("warning_encryption_removed") in warnings_text
        assert strings.get("warning_pdfa") in warnings_text

        details_text = window._details_label.text()
        assert strings.format_reason("non_page_usage") in details_text
        assert "non_page_usage" not in details_text

        # When already_optimized is True, no output file was created so warnings stay hidden.
        optimized_result = CompressionResult(
            source_path=fixtures_dir / "image_large_rgb.pdf",
            output_path=None,
            original_size=90_000,
            compressed_size=90_000,
            images_processed=0,
            images_skipped=0,
            images_unchanged=1,
            already_optimized=True,
            has_digital_signature=True,
            encryption_removed=True,
            is_pdfa=True,
        )
        window._on_worker_finished(optimized_result)
        assert not window.warnings_label.isVisible()
        window.close()

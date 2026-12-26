"""Tests for the PySide6 compression/merge UI, background workers, and localized strings."""

import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pikepdf
import pytest
from PySide6.QtCore import QEventLoop, QMimeData, QPointF, QSettings, Qt, QThread, QTimer, QUrl
from PySide6.QtGui import QColor, QDropEvent, QGuiApplication, QImage, QPalette
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QFileDialog

from pdftoolkit import strings
from pdftoolkit.core import (
    CompressionPreset,
    CompressionResult,
    CorruptedPdfError,
    EncryptedPdfError,
    InsufficientFilesError,
    InvalidPageEditError,
    InvalidPageRangeError,
    InvalidTargetSizeError,
    MergeResult,
    PageSpec,
    PdfWriteError,
    SplitMode,
    SplitResult,
)
from pdftoolkit.ui.main_window import MainWindow
from pdftoolkit.ui.theme import (
    LanguageMode,
    ThemeMode,
    apply_language,
    apply_theme,
    capture_system_palette,
    load_language_mode,
    load_theme_mode,
    save_language_mode,
    save_theme_mode,
)
from pdftoolkit.ui.worker import (
    BatchCompressionWorker,
    CompressionWorker,
    MergeWorker,
    PageEditWorker,
    SplitWorker,
    TargetSizeWorker,
    ThumbnailWorker,
)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _run_worker_in_thread(
    worker: (
        CompressionWorker
        | TargetSizeWorker
        | BatchCompressionWorker
        | MergeWorker
        | SplitWorker
        | PageEditWorker
    ),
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

    # Single-file DropArea (multiple=False, e.g. SplitTab) takes first PDF and shows notice.
    split_drop = QDropEvent(
        QPointF(10.0, 10.0),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    window.split_tab.drop_area.dropEvent(split_drop)
    assert window.split_tab.current_pdf is not None
    assert window.split_tab.current_pdf.path == first_pdf
    assert strings.get("single_file_notice") in window.split_tab.drop_area.status_text()

    # CompressTab DropArea (multiple=True) queues both dropped PDFs for batch compression.
    compress_drop = QDropEvent(
        QPointF(10.0, 10.0),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    window.drop_area.dropEvent(compress_drop)
    assert window.current_pdf is not None
    assert window.current_pdf.path == first_pdf
    assert window.compress_tab.queued_paths == (first_pdf, second_pdf)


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


# --- Tabbed MainWindow, MergeWorker & MergeTab tests ----------------------------


def _make_labeled_ui_pdf(path: Path, labels: list[str], *, width: int = 595) -> Path:
    """Create a small valid PDF with distinct page text markers and width."""
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
        )
    )
    for label in labels:
        stream = pdf.make_stream(f"BT /F1 16 Tf 72 720 Td ({label}) Tj ET".encode())
        pdf.pages.append(
            pikepdf.Page(
                pikepdf.Dictionary(
                    Type=pikepdf.Name.Page,
                    MediaBox=[0, 0, width, 842],
                    Resources=pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font)),
                    Contents=stream,
                )
            )
        )
    pdf.save(path)
    return path


def test_main_window_has_compress_and_merge_tabs_and_locks_tabs_while_running(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    for lang in ("tr", "en"):
        strings.set_language(lang)
        window = MainWindow()
        window.show()

        assert window.sidebar.objectName() == "sidebar"
        assert window.nav_list.count() == 7
        assert window.content_stack.count() == 7
        assert window.tool_title(0) == strings.get("tab_compress")
        assert window.tool_title(1) == strings.get("tab_merge")
        assert window.tool_title(2) == strings.get("tab_split")
        assert window.tool_title(3) == strings.get("tab_pages")
        assert window.tool_title(4) == strings.get("tab_convert")
        assert window.tool_title(5) == strings.get("tab_security")
        assert window.tool_title(6) == strings.get("tab_watermark")
        assert window.content_stack.currentWidget() is window.compress_tab

        window.nav_list.setCurrentRow(1)
        assert window.content_stack.currentWidget() is window.merge_tab

        window.nav_list.setCurrentRow(2)
        assert window.content_stack.currentWidget() is window.split_tab

        window.nav_list.setCurrentRow(3)
        assert window.content_stack.currentWidget() is window.pages_tab

        window.nav_list.setCurrentRow(4)
        assert window.content_stack.currentWidget() is window.convert_tab

        window.nav_list.setCurrentRow(5)
        assert window.content_stack.currentWidget() is window.security_tab

        window.set_current_tool_index(0)
        assert window.content_stack.currentWidget() is window.compress_tab
        window.close()

    # Verify sidebar navigation and inactive items are locked while a job is running
    strings.set_language("tr")
    window = MainWindow()
    window.show()
    window.load_pdf(fixtures_dir / "image_large_rgb.pdf")
    window.set_output_directory(tmp_path)
    window.start_compression()

    assert window.is_running()
    assert not window.is_tool_enabled(1)
    assert not window.is_tool_enabled(2)
    assert not window.is_tool_enabled(3)
    assert not window.is_tool_enabled(4)
    assert not window.is_tool_enabled(5)
    assert not window.nav_list.isEnabled()
    assert not window.language_combo.isEnabled()
    window.set_current_tool_index(1)
    assert window.content_stack.currentWidget() is window.compress_tab

    loop = QEventLoop()
    assert window._thread is not None
    window._thread.finished.connect(loop.quit)
    QTimer.singleShot(10_000, loop.quit)
    loop.exec()
    qapp.processEvents()

    assert not window.is_running()
    assert window.is_tool_enabled(0)
    assert window.is_tool_enabled(1)
    assert window.is_tool_enabled(2)
    assert window.is_tool_enabled(3)
    assert window.is_tool_enabled(4)
    assert window.is_tool_enabled(5)
    assert window.nav_list.isEnabled()
    assert window.language_combo.isEnabled()
    window.close()


def test_merge_worker_success_cancel_and_error_forwarding(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    first = fixtures_dir / "text_3_pages.pdf"
    second = fixtures_dir / "image_large_rgb.pdf"
    merged_out = tmp_path / "worker_merged.pdf"

    worker = MergeWorker(sources=[first, second], output=merged_out)
    events = _run_worker_in_thread(worker)
    assert len(events["finished"]) == 1
    assert not events["failed"]
    assert not events["cancelled"]
    result = events["finished"][0]
    assert isinstance(result, MergeResult)
    assert result.total_pages == 4
    assert merged_out.is_file()

    # Cooperative cancellation
    cancelled_out = tmp_path / "worker_cancelled.pdf"
    cancel_worker = MergeWorker(sources=[first, second], output=cancelled_out)
    cancel_events = _run_worker_in_thread(cancel_worker, cancel_on_first_progress=True)
    assert len(cancel_events["cancelled"]) == 1
    assert not cancel_events["finished"]
    assert not cancelled_out.exists()
    assert not list(tmp_path.glob(".*.tmp"))

    # InsufficientFilesError forwarded via failed signal without crashing
    bad_worker = MergeWorker(sources=[first], output=tmp_path / "insufficient.pdf")
    bad_events = _run_worker_in_thread(bad_worker)
    assert len(bad_events["failed"]) == 1
    assert isinstance(bad_events["failed"][0], InsufficientFilesError)


def test_merge_tab_button_activation_with_zero_one_and_two_files(
    qapp: QApplication, fixtures_dir: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    merge_tab = window.merge_tab

    # 0 files: merge, clear, folder, move, remove all disabled
    assert len(merge_tab.entries) == 0
    assert not merge_tab.merge_button.isEnabled()
    assert not merge_tab.clear_list_button.isEnabled()
    assert not merge_tab.change_folder_button.isEnabled()
    assert not merge_tab.move_up_button.isEnabled()
    assert not merge_tab.move_down_button.isEnabled()
    assert not merge_tab.remove_selected_button.isEnabled()
    assert merge_tab.desired_output_path() is None

    # 1 file: merge button still disabled, clear & change folder enabled
    first = fixtures_dir / "text_3_pages.pdf"
    assert merge_tab.add_pdfs([first]) == 1
    assert len(merge_tab.entries) == 1
    assert not merge_tab.merge_button.isEnabled()
    assert merge_tab.clear_list_button.isEnabled()
    assert merge_tab.change_folder_button.isEnabled()
    assert merge_tab.remove_selected_button.isEnabled()
    assert merge_tab.desired_output_path() == first.with_name("text_3_pages_merged.pdf")

    # 2 files: merge button becomes enabled
    second = fixtures_dir / "image_large_rgb.pdf"
    assert merge_tab.add_pdfs([second]) == 1
    assert len(merge_tab.entries) == 2
    assert merge_tab.merge_button.isEnabled()


def test_merge_tab_add_reorder_remove_and_clear_controls(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    merge_tab = window.merge_tab

    doc_a = _make_labeled_ui_pdf(tmp_path / "alpha.pdf", ["A1"])
    doc_b = _make_labeled_ui_pdf(tmp_path / "beta.pdf", ["B1", "B2"])
    doc_c = _make_labeled_ui_pdf(tmp_path / "gamma.pdf", ["C1"])

    # Multi-file dialog via Add PDFs button
    with patch.object(
        QFileDialog,
        "getOpenFileNames",
        return_value=([str(doc_a), str(doc_b), str(doc_c)], "PDF (*.pdf)"),
    ):
        merge_tab.add_button.click()

    assert [e.path for e in merge_tab.entries] == [doc_a, doc_b, doc_c]
    assert merge_tab.file_list.count() == 3
    assert merge_tab.desired_output_path() == tmp_path / "alpha_merged.pdf"

    # Row 0 selected: Move Up disabled, Move Down enabled
    merge_tab.file_list.setCurrentRow(0)
    assert not merge_tab.move_up_button.isEnabled()
    assert merge_tab.move_down_button.isEnabled()

    # Move row 0 down -> [beta, alpha, gamma], selection follows to row 1
    merge_tab.move_down_button.click()
    assert [e.path for e in merge_tab.entries] == [doc_b, doc_a, doc_c]
    assert merge_tab.file_list.currentRow() == 1
    assert merge_tab.desired_output_path() == tmp_path / "beta_merged.pdf"

    # Move row 2 (gamma) up twice to index 0 -> [gamma, beta, alpha]
    merge_tab.file_list.setCurrentRow(2)
    assert merge_tab.move_up_button.isEnabled()
    assert not merge_tab.move_down_button.isEnabled()
    merge_tab.move_up_button.click()
    merge_tab.move_up_button.click()
    assert [e.path for e in merge_tab.entries] == [doc_c, doc_b, doc_a]
    assert merge_tab.file_list.currentRow() == 0
    assert merge_tab.desired_output_path() == tmp_path / "gamma_merged.pdf"

    # Remove middle item (beta) -> [gamma, alpha], merge button stays enabled (2 items)
    merge_tab.file_list.setCurrentRow(1)
    merge_tab.remove_selected_button.click()
    assert [e.path for e in merge_tab.entries] == [doc_c, doc_a]
    assert merge_tab.file_list.count() == 2
    assert merge_tab.merge_button.isEnabled()

    # Remove one more -> 1 item left, merge button disables
    merge_tab.remove_selected_button.click()
    assert len(merge_tab.entries) == 1
    assert not merge_tab.merge_button.isEnabled()

    # Clear list -> 0 items, placeholder restored, controls disabled
    merge_tab.clear_list_button.click()
    assert len(merge_tab.entries) == 0
    assert merge_tab.file_list.count() == 0
    assert merge_tab.desired_output_path() is None
    assert not merge_tab.merge_button.isEnabled()
    assert not merge_tab.clear_list_button.isEnabled()
    assert not merge_tab.remove_selected_button.isEnabled()


def test_merge_tab_rejects_non_pdf_fake_folder_encrypted_and_corrupted_files(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    merge_tab = window.merge_tab

    txt_file = tmp_path / "readme.txt"
    txt_file.write_text("not a pdf", encoding="utf-8")
    fake_pdf_dir = tmp_path / "FakeFolder.pdf"
    fake_pdf_dir.mkdir()

    # Drop non-PDF file -> rejected with error_not_pdf
    for bad_path in (txt_file, fake_pdf_dir):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(bad_path))])
        drop_event = QDropEvent(
            QPointF(10.0, 10.0),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        merge_tab.drop_area.dropEvent(drop_event)
        assert len(merge_tab.entries) == 0
        assert merge_tab.drop_area.is_error_status()
        assert merge_tab.drop_area.status_text() == strings.get("error_not_pdf")

    # Corrupted PDF -> localized error_corrupted without crashing
    corrupted = fixtures_dir / "corrupted.pdf"
    assert merge_tab.add_pdfs([corrupted]) == 0
    assert len(merge_tab.entries) == 0
    assert merge_tab.drop_area.is_error_status()
    assert merge_tab.drop_area.status_text() == strings.get("error_corrupted", name=corrupted.name)

    # Encrypted PDF -> localized error_encrypted without crashing
    encrypted = fixtures_dir / "encrypted.pdf"
    assert merge_tab.add_pdfs([encrypted]) == 0
    assert len(merge_tab.entries) == 0
    assert merge_tab.drop_area.is_error_status()
    assert merge_tab.drop_area.status_text() == strings.get("error_encrypted", name=encrypted.name)

    # Multi-file drop mixing valid PDFs and corrupted/folder items keeps valid ones and warns
    valid_a = fixtures_dir / "text_3_pages.pdf"
    valid_b = fixtures_dir / "image_large_rgb.pdf"
    mixed_mime = QMimeData()
    mixed_mime.setUrls(
        [
            QUrl.fromLocalFile(str(valid_a)),
            QUrl.fromLocalFile(str(fake_pdf_dir)),
            QUrl.fromLocalFile(str(corrupted)),
            QUrl.fromLocalFile(str(valid_b)),
        ]
    )
    mixed_drop = QDropEvent(
        QPointF(10.0, 10.0),
        Qt.DropAction.CopyAction,
        mixed_mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    merge_tab.drop_area.dropEvent(mixed_drop)
    assert [e.path for e in merge_tab.entries] == [valid_a, valid_b]
    assert merge_tab.merge_button.isEnabled()
    assert merge_tab.drop_area.is_error_status()


def test_merge_tab_end_to_end_reordered_merge_and_integrity_warnings(
    qapp: QApplication, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    window.show()
    window.set_current_tool_index(1)
    merge_tab = window.merge_tab

    # Build doc_1 (PDF/A-1 + signature, 1 page) and doc_2 (owner-encrypted, 2 pages)
    raw_1 = _make_labeled_ui_pdf(tmp_path / "raw1.pdf", ["FIRST_ADDED"], width=420)
    doc_1 = tmp_path / "first.pdf"
    with pikepdf.open(raw_1) as pdf:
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
        pdf.save(doc_1, object_stream_mode=pikepdf.ObjectStreamMode.disable)

    raw_2 = _make_labeled_ui_pdf(
        tmp_path / "raw2.pdf",
        ["SECOND_P1", "SECOND_P2"],
        width=612,
    )
    doc_2 = tmp_path / "second.pdf"
    with pikepdf.open(raw_2) as pdf:
        perms = pikepdf.Permissions(extract=False, modify_other=False)
        pdf.save(
            doc_2,
            encryption=pikepdf.Encryption(user="", owner="owner-secret", allow=perms),
        )

    out_dir = tmp_path / "merged_out"
    out_dir.mkdir()

    # Add [doc_1, doc_2], then move doc_2 UP so UI order becomes [doc_2, doc_1]
    merge_tab.add_pdfs([doc_1, doc_2])
    merge_tab.file_list.setCurrentRow(1)
    merge_tab.move_up_button.click()
    merge_tab.set_output_directory(out_dir)

    expected_out = out_dir / "second_merged.pdf"
    assert merge_tab.desired_output_path() == expected_out

    merge_tab.start_merge()
    assert window.is_running()
    assert not window.is_tool_enabled(0)
    assert not merge_tab.merge_button.isEnabled()

    loop = QEventLoop()
    assert merge_tab._thread is not None
    merge_tab._thread.finished.connect(loop.quit)
    QTimer.singleShot(10_000, loop.quit)
    loop.exec()
    qapp.processEvents()

    assert not window.is_running()
    assert expected_out.is_file()
    assert merge_tab.result_group.isVisible()
    assert "2" in merge_tab.result_headline_label.text()
    assert "3" in merge_tab.result_headline_label.text()
    assert expected_out.name in merge_tab.result_output_label.text()

    # All 3 integrity warnings must be visible
    assert merge_tab.warnings_label.isVisible()
    warnings_text = merge_tab.warnings_label.text()
    assert strings.get("warning_digital_signature") in warnings_text
    assert strings.get("warning_encryption_removed") in warnings_text
    assert strings.get("warning_pdfa") in warnings_text

    # Verify merged PDF pages follow the reordered UI sequence [doc_2 (2p), doc_1 (1p)]
    with pikepdf.open(expected_out) as merged_pdf:
        assert len(merged_pdf.pages) == 3
        assert b"SECOND_P1" in merged_pdf.pages[0].Contents.read_bytes()
        assert b"SECOND_P2" in merged_pdf.pages[1].Contents.read_bytes()
        assert b"FIRST_ADDED" in merged_pdf.pages[2].Contents.read_bytes()
        assert [int(v) for v in merged_pdf.pages[0].MediaBox] == [0, 0, 612, 842]
        assert [int(v) for v in merged_pdf.pages[2].MediaBox] == [0, 0, 420, 842]

    window.close()


def test_window_close_while_merging_cancels_cooperatively_without_terminate(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    window.show()
    window.set_current_tool_index(1)
    merge_tab = window.merge_tab

    # Queue several real PDFs so the merge worker is active when window.close() fires
    sources = [
        fixtures_dir / "image_large_rgb.pdf",
        fixtures_dir / "text_3_pages.pdf",
        fixtures_dir / "image_shared_2_pages.pdf",
        fixtures_dir / "image_large_rgb.pdf",
    ]
    merge_tab.add_pdfs(sources)
    merge_tab.set_output_directory(tmp_path)

    with patch.object(QThread, "terminate") as mock_terminate:
        merge_tab.start_merge()
        assert window.is_running()
        window.close()

        loop = QEventLoop()
        if merge_tab._thread is not None:
            merge_tab._thread.finished.connect(loop.quit)
            QTimer.singleShot(10_000, loop.quit)
            loop.exec()
        qapp.processEvents()

        mock_terminate.assert_not_called()
        assert not window.is_running()
        assert not list(tmp_path.glob(".*.tmp"))


# --- SplitWorker & SplitTab tests -----------------------------------------------


def test_split_tab_initial_state_button_activation_and_mode_toggles(
    qapp: QApplication, fixtures_dir: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    window.set_current_tool_index(2)
    split_tab = window.split_tab

    # No PDF loaded: split & change folder disabled; RANGES mode default
    assert split_tab.current_pdf is None
    assert not split_tab.split_button.isEnabled()
    assert not split_tab.change_folder_button.isEnabled()
    assert split_tab.selected_mode() is SplitMode.RANGES
    assert split_tab.ranges_input.isEnabled()
    assert not split_tab.every_n_spinbox.isEnabled()
    assert split_tab.desired_output_dir() is None

    # Toggle EVERY_PAGE -> both ranges_input and every_n_spinbox disabled
    split_tab.radio_every_page.setChecked(True)
    assert split_tab.selected_mode() is SplitMode.EVERY_PAGE
    assert not split_tab.ranges_input.isEnabled()
    assert not split_tab.every_n_spinbox.isEnabled()

    # Toggle EVERY_N_PAGES -> only every_n_spinbox enabled
    split_tab.radio_every_n.setChecked(True)
    assert split_tab.selected_mode() is SplitMode.EVERY_N_PAGES
    assert not split_tab.ranges_input.isEnabled()
    assert split_tab.every_n_spinbox.isEnabled()

    # Toggle back to RANGES -> only ranges_input enabled
    split_tab.radio_ranges.setChecked(True)
    assert split_tab.selected_mode() is SplitMode.RANGES
    assert split_tab.ranges_input.isEnabled()
    assert not split_tab.every_n_spinbox.isEnabled()

    # Load valid PDF -> split_button & change_folder_button enable, default dir set
    src = fixtures_dir / "text_3_pages.pdf"
    split_tab.load_pdf(src)
    assert split_tab.current_pdf is not None
    assert split_tab.current_pdf.page_count == 3
    assert split_tab.split_button.isEnabled()
    assert split_tab.change_folder_button.isEnabled()
    assert split_tab.desired_output_dir() == src.parent


def test_split_tab_rejects_non_pdf_fake_folder_encrypted_and_corrupted_files(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    split_tab = window.split_tab

    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("hello", encoding="utf-8")
    fake_pdf_dir = tmp_path / "FakeFolder.pdf"
    fake_pdf_dir.mkdir()

    for bad_path in (txt_file, fake_pdf_dir):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(bad_path))])
        drop_event = QDropEvent(
            QPointF(10.0, 10.0),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        split_tab.drop_area.dropEvent(drop_event)
        assert split_tab.current_pdf is None
        assert not split_tab.split_button.isEnabled()
        assert split_tab.drop_area.is_error_status()
        assert split_tab.drop_area.status_text() == strings.get("error_not_pdf")

    corrupted = fixtures_dir / "corrupted.pdf"
    split_tab.load_pdf(corrupted)
    assert split_tab.current_pdf is None
    assert not split_tab.split_button.isEnabled()
    assert split_tab.drop_area.is_error_status()
    assert split_tab.drop_area.status_text() == strings.get("error_corrupted", name=corrupted.name)

    encrypted = fixtures_dir / "encrypted.pdf"
    split_tab.load_pdf(encrypted)
    assert split_tab.current_pdf is None
    assert not split_tab.split_button.isEnabled()
    assert split_tab.drop_area.is_error_status()
    assert split_tab.drop_area.status_text() == strings.get("error_encrypted", name=encrypted.name)


def test_split_tab_invalid_ranges_show_localized_error_and_create_no_files(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    split_tab = window.split_tab

    out_dir = tmp_path / "no_files_expected"
    out_dir.mkdir()

    split_tab.load_pdf(fixtures_dir / "text_3_pages.pdf")
    split_tab.set_output_directory(out_dir)
    split_tab.set_selected_mode(SplitMode.RANGES)

    # Empty string
    split_tab.ranges_input.setText("")
    split_tab.split_button.click()
    assert not split_tab.is_running()
    assert split_tab.drop_area.is_error_status()
    assert split_tab.drop_area.status_text() == strings.get("error_empty_page_range")
    assert list(out_dir.iterdir()) == []

    # Descending ("5-2") and out-of-bounds ("1-99") ranges
    for bad_range in ("5-2", "1-99"):
        split_tab.ranges_input.setText(bad_range)
        split_tab.split_button.click()
        assert not split_tab.is_running()
        assert split_tab.drop_area.is_error_status()
        assert split_tab.drop_area.status_text() == strings.get(
            "error_invalid_page_range_with_max",
            max_page=3,
        )
        assert list(out_dir.iterdir()) == []


def test_split_worker_and_tab_end_to_end_all_three_modes_and_integrity_warnings(
    qapp: QApplication, tmp_path: Path
) -> None:
    strings.set_language("tr")

    # Prepare a 5-page PDF with digital signature, PDF/A-1 XMP, and owner password
    raw_pdf = _make_labeled_ui_pdf(
        tmp_path / "raw5.pdf",
        ["SP1", "SP2", "SP3", "SP4", "SP5"],
    )
    flagged_src = tmp_path / "contract.pdf"
    with pikepdf.open(raw_pdf) as pdf:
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
                T="SigSplit",
                V=sig_val,
                Rect=[0, 0, 0, 0],
            )
        )
        pdf.pages[0].obj.Annots = pikepdf.Array([sig_field])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([sig_field]), SigFlags=3)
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
        perms = pikepdf.Permissions(extract=False, modify_other=False)
        pdf.save(
            flagged_src,
            object_stream_mode=pikepdf.ObjectStreamMode.disable,
            encryption=pikepdf.Encryption(user="", owner="owner-secret", allow=perms),
        )

    # Verify SplitWorker directly: success, cooperative cancellation, and InvalidPageRangeError
    direct_dir = tmp_path / "direct_worker_out"
    direct_dir.mkdir()
    ok_worker = SplitWorker(
        source=flagged_src,
        mode=SplitMode.RANGES,
        output_dir=direct_dir,
        page_ranges="1, 3",
    )
    ok_events = _run_worker_in_thread(ok_worker)
    assert len(ok_events["finished"]) == 1
    assert isinstance(ok_events["finished"][0], SplitResult)
    assert ok_events["finished"][0].output_count == 2

    cancel_dir = tmp_path / "cancel_worker_out"
    cancel_dir.mkdir()
    cancel_worker = SplitWorker(
        source=flagged_src,
        mode=SplitMode.EVERY_PAGE,
        output_dir=cancel_dir,
    )
    cancel_events = _run_worker_in_thread(cancel_worker, cancel_on_first_progress=True)
    assert len(cancel_events["cancelled"]) == 1
    assert list(cancel_dir.iterdir()) == []

    bad_worker = SplitWorker(
        source=flagged_src,
        mode=SplitMode.RANGES,
        output_dir=tmp_path,
        page_ranges="9-1",
    )
    bad_events = _run_worker_in_thread(bad_worker)
    assert len(bad_events["failed"]) == 1
    assert isinstance(bad_events["failed"][0], InvalidPageRangeError)

    window = MainWindow()
    window.show()
    window.set_current_tool_index(2)
    split_tab = window.split_tab
    split_tab.load_pdf(flagged_src)

    def run_current_split_and_wait() -> None:
        split_tab.start_split()
        assert window.is_running()
        assert not window.is_tool_enabled(0)
        assert not window.is_tool_enabled(1)
        assert not window.nav_list.isEnabled()
        loop = QEventLoop()
        assert split_tab._thread is not None
        split_tab._thread.finished.connect(loop.quit)
        QTimer.singleShot(10_000, loop.quit)
        loop.exec()
        qapp.processEvents()
        assert not window.is_running()

    # Mode 1: RANGES ("1-2, 5" -> 2 output files + all 3 integrity warnings)
    dir_ranges = tmp_path / "ui_ranges"
    dir_ranges.mkdir()
    split_tab.set_output_directory(dir_ranges)
    split_tab.set_selected_mode(SplitMode.RANGES)
    split_tab.ranges_input.setText("1-2, 5")
    run_current_split_and_wait()

    assert len(list(dir_ranges.glob("*.pdf"))) == 2
    assert split_tab.result_group.isVisible()
    assert "2" in split_tab.result_headline_label.text()
    assert "contract_pages_1-2.pdf" in split_tab.files_list_text.toPlainText()
    assert "contract_page_5.pdf" in split_tab.files_list_text.toPlainText()
    assert split_tab.warnings_label.isVisible()
    warnings_text = split_tab.warnings_label.text()
    assert strings.get("warning_digital_signature") in warnings_text
    assert strings.get("warning_encryption_removed") in warnings_text
    assert strings.get("warning_pdfa") in warnings_text

    # Mode 2: EVERY_PAGE (5 pages -> 5 output files)
    dir_every = tmp_path / "ui_every_page"
    dir_every.mkdir()
    split_tab.set_output_directory(dir_every)
    split_tab.set_selected_mode(SplitMode.EVERY_PAGE)
    run_current_split_and_wait()

    assert len(list(dir_every.glob("*.pdf"))) == 5
    assert "5" in split_tab.result_headline_label.text()
    assert len(split_tab.files_list_text.toPlainText().splitlines()) == 5

    # Mode 3: EVERY_N_PAGES (5 pages, N=2 -> 3 output files)
    dir_every_n = tmp_path / "ui_every_n"
    dir_every_n.mkdir()
    split_tab.set_output_directory(dir_every_n)
    split_tab.set_selected_mode(SplitMode.EVERY_N_PAGES)
    split_tab.every_n_spinbox.setValue(2)
    run_current_split_and_wait()

    assert len(list(dir_every_n.glob("*.pdf"))) == 3
    assert "3" in split_tab.result_headline_label.text()
    assert "contract_pages_1-2.pdf" in split_tab.files_list_text.toPlainText()
    assert "contract_pages_3-4.pdf" in split_tab.files_list_text.toPlainText()
    assert "contract_page_5.pdf" in split_tab.files_list_text.toPlainText()

    window.close()


def test_window_close_while_splitting_cancels_cooperatively_without_terminate(
    qapp: QApplication, tmp_path: Path
) -> None:
    strings.set_language("tr")
    many_pages_pdf = _make_labeled_ui_pdf(
        tmp_path / "many.pdf",
        [f"PAGE_{i}" for i in range(1, 25)],
    )
    out_dir = tmp_path / "split_close_out"
    out_dir.mkdir()

    window = MainWindow()
    window.show()
    window.set_current_tool_index(2)
    split_tab = window.split_tab
    split_tab.load_pdf(many_pages_pdf)
    split_tab.set_output_directory(out_dir)
    split_tab.set_selected_mode(SplitMode.EVERY_PAGE)

    with patch.object(QThread, "terminate") as mock_terminate:
        split_tab.start_split()
        assert window.is_running()
        assert not window.is_tool_enabled(0)
        assert not window.is_tool_enabled(1)

        window.close()

        loop = QEventLoop()
        if split_tab._thread is not None:
            split_tab._thread.finished.connect(loop.quit)
            QTimer.singleShot(10_000, loop.quit)
            loop.exec()
        qapp.processEvents()

        mock_terminate.assert_not_called()
        assert not window.is_running()
        assert not list(out_dir.glob(".*.tmp"))


# --- PagesTab, ThumbnailWorker & PageEditWorker tests ---------------------------


def test_pages_tab_initial_state_placeholder_cards_and_invalid_file_rejection(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    window.set_current_tool_index(3)
    pages_tab = window.pages_tab

    # No PDF loaded: Save, folder, and all toolbar buttons disabled
    assert pages_tab.current_pdf is None
    assert not pages_tab.save_button.isEnabled()
    assert not pages_tab.change_folder_button.isEnabled()
    assert not pages_tab.rotate_left_button.isEnabled()
    assert not pages_tab.rotate_right_button.isEnabled()
    assert not pages_tab.move_earlier_button.isEnabled()
    assert not pages_tab.move_later_button.isEnabled()
    assert not pages_tab.delete_button.isEnabled()
    assert not pages_tab.reset_button.isEnabled()
    assert pages_tab.desired_output_path() is None

    # Valid 3-page PDF immediately creates 3 numbered cards and enables Save
    valid_pdf = fixtures_dir / "text_3_pages.pdf"
    pages_tab.load_pdf(valid_pdf, auto_start_thumbnails=False)
    assert pages_tab.current_pdf is not None
    assert pages_tab.page_grid.count() == 3
    assert pages_tab.save_button.isEnabled()
    assert pages_tab.change_folder_button.isEnabled()
    assert pages_tab.current_page_specs() == (
        PageSpec(0, 0),
        PageSpec(1, 0),
        PageSpec(2, 0),
    )
    assert pages_tab.desired_output_path() == valid_pdf.with_name("text_3_pages_edited.pdf")

    # Non-PDF and .pdf-named directory are rejected cleanly
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("hello", encoding="utf-8")
    fake_pdf_dir = tmp_path / "FakeFolder.pdf"
    fake_pdf_dir.mkdir()

    for bad_path in (txt_file, fake_pdf_dir):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(bad_path))])
        drop_event = QDropEvent(
            QPointF(10.0, 10.0),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        pages_tab.drop_area.dropEvent(drop_event)
        assert pages_tab.current_pdf is None
        assert pages_tab.page_grid.count() == 0
        assert not pages_tab.save_button.isEnabled()
        assert pages_tab.drop_area.is_error_status()
        assert pages_tab.drop_area.status_text() == strings.get("error_not_pdf")

    # Corrupted & encrypted PDFs show localized error messages without crashing
    corrupted = fixtures_dir / "corrupted.pdf"
    pages_tab.load_pdf(corrupted, auto_start_thumbnails=False)
    assert pages_tab.current_pdf is None
    assert not pages_tab.save_button.isEnabled()
    assert pages_tab.drop_area.status_text() == strings.get("error_corrupted", name=corrupted.name)

    encrypted = fixtures_dir / "encrypted.pdf"
    pages_tab.load_pdf(encrypted, auto_start_thumbnails=False)
    assert pages_tab.current_pdf is None
    assert not pages_tab.save_button.isEnabled()
    assert pages_tab.drop_area.status_text() == strings.get("error_encrypted", name=encrypted.name)
    window.close()


def test_pages_tab_reorder_rotate_delete_guard_and_reset(
    qapp: QApplication, fixtures_dir: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    pages_tab = window.pages_tab
    pages_tab.load_pdf(fixtures_dir / "text_3_pages.pdf", auto_start_thumbnails=False)

    # Row 0 selected: Move Earlier disabled, Move Later enabled, Reset disabled
    assert pages_tab.page_grid.currentRow() == 0
    assert not pages_tab.move_earlier_button.isEnabled()
    assert pages_tab.move_later_button.isEnabled()
    assert not pages_tab.reset_button.isEnabled()

    # Move row 0 later -> [1, 0, 2]; selection follows to row 1
    pages_tab.move_later_button.click()
    assert [s.source_index for s in pages_tab.current_page_specs()] == [1, 0, 2]
    assert pages_tab.page_grid.currentRow() == 1
    assert pages_tab.move_earlier_button.isEnabled()
    assert pages_tab.move_later_button.isEnabled()
    assert pages_tab.reset_button.isEnabled()

    # Move row 2 earlier twice -> [2, 1, 0]
    pages_tab.page_grid.clearSelection()
    pages_tab.page_grid.setCurrentRow(2)
    pages_tab.page_grid.item(2).setSelected(True)
    pages_tab.move_earlier_button.click()
    pages_tab.move_earlier_button.click()
    assert [s.source_index for s in pages_tab.current_page_specs()] == [2, 1, 0]

    # Rotate Left (0 -> 270) then Rotate Right (270 -> 0 modulo 360) then Right (0 -> 90)
    pages_tab.rotate_left_button.click()
    assert pages_tab.current_page_specs()[0] == PageSpec(2, 270)
    pages_tab.rotate_right_button.click()
    assert pages_tab.current_page_specs()[0] == PageSpec(2, 0)
    pages_tab.rotate_right_button.click()
    assert pages_tab.current_page_specs()[0] == PageSpec(2, 90)

    # Multi-selecting all 3 pages disables move buttons AND prevents deleting all pages
    pages_tab.page_grid.selectAll()
    qapp.processEvents()
    assert not pages_tab.move_earlier_button.isEnabled()
    assert not pages_tab.move_later_button.isEnabled()
    assert not pages_tab.delete_button.isEnabled()
    pages_tab.delete_selected()
    assert pages_tab.page_grid.count() == 3
    assert pages_tab.drop_area.is_error_status()
    assert pages_tab.drop_area.status_text() == strings.get("error_cannot_delete_all_pages")

    # Select 2 of the 3 pages -> Delete removes those 2, leaving 1 page
    pages_tab.page_grid.clearSelection()
    pages_tab.page_grid.item(0).setSelected(True)
    pages_tab.page_grid.item(1).setSelected(True)
    qapp.processEvents()
    assert pages_tab.delete_button.isEnabled()
    pages_tab.delete_button.click()
    assert pages_tab.page_grid.count() == 1
    assert pages_tab.current_page_specs() == (PageSpec(0, 0),)

    # Last remaining page cannot be deleted
    assert not pages_tab.delete_button.isEnabled()
    pages_tab.delete_selected()
    assert pages_tab.page_grid.count() == 1
    assert pages_tab.drop_area.status_text() == strings.get("error_cannot_delete_all_pages")

    # Reset restores all 3 pages in original order with 0° rotation
    assert pages_tab.reset_button.isEnabled()
    pages_tab.reset_button.click()
    assert pages_tab.current_page_specs() == (
        PageSpec(0, 0),
        PageSpec(1, 0),
        PageSpec(2, 0),
    )
    assert not pages_tab.has_modifications()
    assert not pages_tab.reset_button.isEnabled()
    window.close()


def test_thumbnail_worker_qimage_rendering_source_index_mapping_and_cancel(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")

    # 1) Real ThumbnailWorker renders detached QImage objects on a background QThread
    thumb_worker = ThumbnailWorker(fixtures_dir / "text_3_pages.pdf", max_edge_px=160)
    thumb_thread = QThread()
    thumb_worker.moveToThread(thumb_thread)

    rendered: list[tuple[int, QImage]] = []
    loop = QEventLoop()
    thumb_worker.thumbnail_ready.connect(lambda idx, img: rendered.append((idx, img)))
    thumb_worker.finished.connect(thumb_thread.quit)
    thumb_worker.cancelled.connect(thumb_thread.quit)
    thumb_worker.preview_unavailable.connect(thumb_thread.quit)
    thumb_thread.finished.connect(loop.quit)
    thumb_thread.started.connect(thumb_worker.run)

    QTimer.singleShot(10_000, loop.quit)
    thumb_thread.start()
    loop.exec()
    thumb_thread.wait(2000)

    assert [idx for idx, _ in rendered] == [0, 1, 2]
    for _, qimg in rendered:
        assert isinstance(qimg, QImage)
        assert not qimg.isNull()
        assert max(qimg.width(), qimg.height()) <= 162

    # 2) Late thumbnail_ready signal updates the card matching source_index (not row index)
    four_page_pdf = _make_labeled_ui_pdf(tmp_path / "four.pdf", ["P1", "P2", "P3", "P4"])
    window = MainWindow()
    window.show()
    window.set_current_tool_index(3)
    pages_tab = window.pages_tab
    pages_tab.load_pdf(four_page_pdf, auto_start_thumbnails=False)

    # Delete row 0 (source_index=0), then move source_index=3 to row 0 and rotate +90°
    pages_tab.delete_button.click()  # remaining: [1, 2, 3]
    pages_tab.page_grid.clearSelection()
    pages_tab.page_grid.setCurrentRow(2)
    pages_tab.page_grid.item(2).setSelected(True)
    pages_tab.move_earlier_button.click()
    pages_tab.move_earlier_button.click()
    pages_tab.rotate_right_button.click()
    assert pages_tab.current_page_specs() == (
        PageSpec(3, 90),
        PageSpec(1, 0),
        PageSpec(2, 0),
    )

    synthetic_img = QImage(160, 100, QImage.Format.Format_RGB888)
    synthetic_img.fill(QColor(40, 120, 200))
    pages_tab._on_thumbnail_ready(3, synthetic_img)

    assert pages_tab.has_cached_thumbnail(3)
    assert not pages_tab.has_cached_thumbnail(1)
    assert not pages_tab.has_cached_thumbnail(2)
    # Reset preserves cached thumbnails without re-rendering
    pages_tab.reset_button.click()
    assert pages_tab.has_cached_thumbnail(3)
    assert pages_tab.page_grid.count() == 4

    # 3) Missing pypdfium2 falls back gracefully to numbered placeholder cards
    with patch("pdftoolkit.ui.worker._import_pdfium", side_effect=ImportError("no pdfium")):
        pages_tab.load_pdf(four_page_pdf, auto_start_thumbnails=True)
        wait_loop = QEventLoop()
        if pages_tab._thumb_thread is not None:
            pages_tab._thumb_thread.finished.connect(wait_loop.quit)
            QTimer.singleShot(5_000, wait_loop.quit)
            wait_loop.exec()
        qapp.processEvents()
        assert pages_tab.page_grid.count() == 4
        assert pages_tab.preview_status_label.isVisible()
        assert pages_tab.preview_status_label.text() == strings.get("pages_preview_unavailable")

    # 4) Reloading another PDF and closing window cooperatively stop active ThumbnailWorker
    many_pdf = _make_labeled_ui_pdf(
        tmp_path / "many_thumbs.pdf",
        [f"T_{i}" for i in range(1, 20)],
    )
    with patch.object(QThread, "terminate") as mock_terminate:
        pages_tab.load_pdf(many_pdf, auto_start_thumbnails=True)
        pages_tab.load_pdf(fixtures_dir / "text_3_pages.pdf", auto_start_thumbnails=True)
        window.close()
        qapp.processEvents()
        mock_terminate.assert_not_called()
        assert not pages_tab.is_thumbnail_running()


def test_pages_tab_and_worker_end_to_end_save_rotations_order_and_warnings(
    qapp: QApplication, tmp_path: Path
) -> None:
    strings.set_language("tr")

    # Build 4-page PDF: page 3 has pre-existing /Rotate=90 + signature + owner enc + PDF/A-1
    raw_pdf = _make_labeled_ui_pdf(
        tmp_path / "raw4.pdf", ["PG_ZERO", "PG_ONE", "PG_TWO", "PG_THREE"]
    )
    flagged_src = tmp_path / "portfolio.pdf"
    with pikepdf.open(raw_pdf) as pdf:
        pdf.pages[3].Rotate = 90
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
                T="SigPages",
                V=sig_val,
                Rect=[0, 0, 0, 0],
            )
        )
        pdf.pages[0].obj.Annots = pikepdf.Array([sig_field])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([sig_field]), SigFlags=3)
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
        perms = pikepdf.Permissions(extract=False, modify_other=False)
        pdf.save(
            flagged_src,
            object_stream_mode=pikepdf.ObjectStreamMode.disable,
            encryption=pikepdf.Encryption(user="", owner="owner-secret", allow=perms),
        )

    # Direct PageEditWorker error forwarding check (empty pages -> InvalidPageEditError)
    bad_worker = PageEditWorker(source=flagged_src, pages=[], output=tmp_path / "bad.pdf")
    bad_events = _run_worker_in_thread(bad_worker)
    assert len(bad_events["failed"]) == 1
    assert isinstance(bad_events["failed"][0], InvalidPageEditError)

    out_dir = tmp_path / "edited_out"
    out_dir.mkdir()

    window = MainWindow()
    window.show()
    window.set_current_tool_index(3)
    pages_tab = window.pages_tab
    pages_tab.load_pdf(flagged_src, auto_start_thumbnails=False)
    pages_tab.set_output_directory(out_dir)

    # 1) Delete page 1 (PG_ONE) -> [0, 2, 3]
    pages_tab.page_grid.clearSelection()
    pages_tab.page_grid.setCurrentRow(1)
    pages_tab.page_grid.item(1).setSelected(True)
    pages_tab.delete_button.click()

    # 2) Move page 3 (now at row 2) to row 0 and rotate +180° ((90 + 180) % 360 = 270)
    pages_tab.page_grid.clearSelection()
    pages_tab.page_grid.setCurrentRow(2)
    pages_tab.page_grid.item(2).setSelected(True)
    pages_tab.move_earlier_button.click()
    pages_tab.move_earlier_button.click()
    pages_tab.rotate_right_button.click()
    pages_tab.rotate_right_button.click()

    # 3) Rotate page 0 (now at row 1) left (-90° -> 270)
    pages_tab.page_grid.clearSelection()
    pages_tab.page_grid.setCurrentRow(1)
    pages_tab.page_grid.item(1).setSelected(True)
    pages_tab.rotate_left_button.click()

    assert pages_tab.current_page_specs() == (
        PageSpec(3, 180),
        PageSpec(0, 270),
        PageSpec(2, 0),
    )

    pages_tab.start_save()
    assert window.is_running()
    assert not window.is_tool_enabled(0)
    assert not window.is_tool_enabled(1)
    assert not window.is_tool_enabled(2)
    assert not window.nav_list.isEnabled()

    loop = QEventLoop()
    assert pages_tab._thread is not None
    pages_tab._thread.finished.connect(loop.quit)
    QTimer.singleShot(10_000, loop.quit)
    loop.exec()
    qapp.processEvents()

    assert not window.is_running()
    expected_out = out_dir / "portfolio_edited.pdf"
    assert expected_out.is_file()
    assert pages_tab.result_group.isVisible()
    assert "3" in pages_tab.result_headline_label.text()
    assert expected_out.name in pages_tab.result_output_label.text()

    assert pages_tab.warnings_label.isVisible()
    warnings_text = pages_tab.warnings_label.text()
    assert strings.get("warning_digital_signature") in warnings_text
    assert strings.get("warning_encryption_removed") in warnings_text
    assert strings.get("warning_pdfa") in warnings_text

    with pikepdf.open(expected_out) as out_pdf:
        assert len(out_pdf.pages) == 3
        assert b"PG_THREE" in out_pdf.pages[0].Contents.read_bytes()
        assert b"PG_ZERO" in out_pdf.pages[1].Contents.read_bytes()
        assert b"PG_TWO" in out_pdf.pages[2].Contents.read_bytes()
        assert int(out_pdf.pages[0].obj.get("/Rotate", 0)) == 270
        assert int(out_pdf.pages[1].obj.get("/Rotate", 0)) == 270
        assert int(out_pdf.pages[2].obj.get("/Rotate", 0)) == 0

    window.close()


def test_window_close_while_saving_pages_cancels_cooperatively_without_terminate(
    qapp: QApplication, tmp_path: Path
) -> None:
    strings.set_language("tr")
    many_pages_pdf = _make_labeled_ui_pdf(
        tmp_path / "many_edit.pdf",
        [f"ED_{i}" for i in range(1, 30)],
    )
    out_dir = tmp_path / "pages_close_out"
    out_dir.mkdir()

    window = MainWindow()
    window.show()
    window.set_current_tool_index(3)
    pages_tab = window.pages_tab
    pages_tab.load_pdf(many_pages_pdf, auto_start_thumbnails=False)
    pages_tab.set_output_directory(out_dir)

    with patch.object(QThread, "terminate") as mock_terminate:
        pages_tab.start_save()
        assert window.is_running()
        assert not window.is_tool_enabled(0)
        assert not window.is_tool_enabled(1)
        assert not window.is_tool_enabled(2)

        window.close()

        loop = QEventLoop()
        if pages_tab._thread is not None:
            pages_tab._thread.finished.connect(loop.quit)
            QTimer.singleShot(10_000, loop.quit)
            loop.exec()
        qapp.processEvents()

        mock_terminate.assert_not_called()
        assert not window.is_running()
        assert not list(out_dir.glob(".*.tmp"))


# --- Phase 4 Step 2: Target-size & Batch Compression UI tests -------------------


def _make_flagged_image_pdf(src_image_pdf: Path, dst: Path) -> Path:
    """Attach a digital signature, owner password, and PDF/A-1 metadata to an image PDF."""
    with pikepdf.open(src_image_pdf) as pdf:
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
                T="SigCompress",
                V=sig_val,
                Rect=[0, 0, 0, 0],
            )
        )
        pdf.pages[0].Annots = pikepdf.Array([sig_field])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([sig_field]), SigFlags=3)

        xmp = (
            b'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
            b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            b'<rdf:Description rdf:about="" xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/">'
            b"<pdfaid:part>1</pdfaid:part><pdfaid:conformance>B</pdfaid:conformance>"
            b"</rdf:Description></rdf:RDF><?xpacket end='w'?>"
        )
        meta = pdf.make_stream(xmp)
        meta.Type = pikepdf.Name.Metadata
        meta.Subtype = pikepdf.Name.XML
        pdf.Root.Metadata = meta

        pdf.save(
            dst,
            object_stream_mode=pikepdf.ObjectStreamMode.disable,
            encryption=pikepdf.Encryption(
                user="",
                owner="owner-secret",
                allow=pikepdf.Permissions(extract=False),
            ),
        )
    return dst


def test_compress_tab_target_size_radio_toggles_spinbox_unit_and_byte_math(
    qapp: QApplication,
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    tab = window.compress_tab

    # Default state: MEDIUM checked, target size spinbox & unit combo disabled
    assert tab.radio_medium.isChecked()
    assert not tab.is_target_size_mode()
    assert not tab.target_size_spinbox.isEnabled()
    assert not tab.target_unit_combo.isEnabled()
    assert tab.target_size_spinbox.minimum() == pytest.approx(0.1)
    assert tab.target_size_spinbox.maximum() == pytest.approx(10000.0)
    assert tab.target_size_spinbox.decimals() == 1
    assert tab.target_size_spinbox.value() == pytest.approx(2.0)
    assert tab.target_unit_combo.currentData() == "MB"

    # Selecting Target Size enables spinbox & unit combo and computes exact bytes
    tab.radio_target_size.setChecked(True)
    assert tab.is_target_size_mode()
    assert tab.target_size_spinbox.isEnabled()
    assert tab.target_unit_combo.isEnabled()
    assert tab.target_size_bytes() == 2 * 1024 * 1024

    tab.set_target_size_mode(1.5, "MB")
    assert tab.target_size_bytes() == int(round(1.5 * 1024 * 1024))

    tab.set_target_size_mode(250.0, "KB")
    assert tab.target_unit_combo.currentData() == "KB"
    assert tab.target_size_bytes() == 250 * 1024

    # Switching back to any preset disables target controls
    for preset in (CompressionPreset.LOW, CompressionPreset.HIGH, CompressionPreset.MEDIUM):
        tab.set_selected_preset(preset)
        assert not tab.is_target_size_mode()
        assert not tab.target_size_spinbox.isEnabled()
        assert not tab.target_unit_combo.isEnabled()


def test_target_size_worker_and_tab_end_to_end_met_under_unreachable_and_warnings(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")

    # Worker error forwarding on invalid target_bytes
    bad_worker = TargetSizeWorker(
        source=fixtures_dir / "image_large_rgb.pdf",
        target_bytes=0,
        output=tmp_path / "never.pdf",
    )
    bad_events = _run_worker_in_thread(bad_worker)
    assert len(bad_events["failed"]) == 1
    assert isinstance(bad_events["failed"][0], InvalidTargetSizeError)

    flagged_src = _make_flagged_image_pdf(
        fixtures_dir / "image_large_rgb.pdf",
        tmp_path / "flagged_image.pdf",
    )
    out_dir = tmp_path / "target_ui_out"
    out_dir.mkdir()

    window = MainWindow()
    window.show()
    tab = window.compress_tab

    def run_and_wait() -> None:
        tab.start_compression()
        loop = QEventLoop()
        assert tab._thread is not None
        tab._thread.finished.connect(loop.quit)
        QTimer.singleShot(15_000, loop.quit)
        loop.exec()
        qapp.processEvents()

    # 1) Target met (80 KB) + integrity warnings
    tab.load_pdf(flagged_src)
    tab.set_output_directory(out_dir)
    tab.set_target_size_mode(80.0, "KB")
    run_and_wait()

    out_met = out_dir / "flagged_image_compressed.pdf"
    assert out_met.is_file()
    assert out_met.stat().st_size <= 80 * 1024
    assert tab.result_group.isVisible()
    assert tab.show_in_folder_button.isVisible()
    assert "DPI" in tab.result_size_label.text()
    assert out_met.name in tab.result_size_label.text()
    assert tab.warnings_label.isVisible()
    w_text = tab.warnings_label.text()
    assert strings.get("warning_digital_signature") in w_text
    assert strings.get("warning_encryption_removed") in w_text
    assert strings.get("warning_pdfa") in w_text

    # 2) Already under target (10 MB) -> no new file created, warnings & folder button hidden
    under_dir = tmp_path / "under_out"
    under_dir.mkdir()
    tab.load_pdf(flagged_src)
    tab.set_output_directory(under_dir)
    tab.set_target_size_mode(10.0, "MB")
    run_and_wait()

    assert list(under_dir.iterdir()) == []
    assert tab.result_group.isVisible()
    assert not tab.show_in_folder_button.isVisible()
    assert not tab.warnings_label.isVisible()
    assert "≤" in tab.result_headline_label.text()

    # 3) Unreachable tiny target (0.1 KB) -> floor (72 DPI / Q45) applied, best effort saved
    floor_dir = tmp_path / "floor_out"
    floor_dir.mkdir()
    tab.load_pdf(fixtures_dir / "image_large_rgb.pdf")
    tab.set_output_directory(floor_dir)
    tab.set_target_size_mode(0.1, "KB")
    run_and_wait()

    floor_out = floor_dir / "image_large_rgb_compressed.pdf"
    assert floor_out.is_file()
    assert tab.result_group.isVisible()
    assert tab.show_in_folder_button.isVisible()
    assert "72 DPI / Q45" in tab.result_headline_label.text()
    assert "72 DPI / JPEG Q45" in tab.result_size_label.text()
    window.close()


def test_compress_tab_multi_queue_add_folder_remove_clear_and_invalid_drops(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    window = MainWindow()
    window.show()
    tab = window.compress_tab

    # Empty folder via Add Folder button shows notice without crashing
    empty_dir = tmp_path / "empty_folder"
    empty_dir.mkdir()
    with patch.object(QFileDialog, "getExistingDirectory", return_value=str(empty_dir)):
        tab.add_folder_button.click()
    assert tab.queued_paths == ()
    assert tab.drop_area.is_error_status()
    assert tab.drop_area.status_text() == strings.get("compress_empty_folder_notice")
    assert not tab.compress_button.isEnabled()

    # Folder containing 2 PDFs (unsorted names), a .txt file, and a FakeSub.pdf directory
    mixed_dir = tmp_path / "mixed_folder"
    mixed_dir.mkdir()
    zeta_pdf = mixed_dir / "zeta.pdf"
    alpha_pdf = mixed_dir / "Alpha.PDF"
    zeta_pdf.write_bytes((fixtures_dir / "text_3_pages.pdf").read_bytes())
    alpha_pdf.write_bytes((fixtures_dir / "image_large_rgb.pdf").read_bytes())
    (mixed_dir / "readme.txt").write_text("ignore", encoding="utf-8")
    (mixed_dir / "FakeSub.pdf").mkdir()

    with patch.object(QFileDialog, "getExistingDirectory", return_value=str(mixed_dir)):
        tab.add_folder_button.click()

    # Added alphabetically (Alpha.PDF, zeta.pdf) and multi-file queue container is visible
    assert tab.queued_paths == (alpha_pdf, zeta_pdf)
    assert tab.queue_container.isVisible()
    assert tab.queue_list.count() == 2
    assert tab.compress_button.isEnabled()

    # Add a 3rd PDF via add_pdfs
    third_pdf = fixtures_dir / "image_jpeg_mixed.pdf"
    tab.add_pdfs([third_pdf])
    assert tab.queued_paths == (alpha_pdf, zeta_pdf, third_pdf)
    assert tab.queue_list.count() == 3

    # Remove middle item -> 2 items remain, queue container stays visible
    tab.queue_list.setCurrentRow(1)
    tab.remove_selected_button.click()
    assert tab.queued_paths == (alpha_pdf, third_pdf)
    assert tab.queue_container.isVisible()

    # Remove another item -> 1 item remains, collapses back to single-file summary view
    tab.queue_list.setCurrentRow(1)
    tab.remove_selected_button.click()
    assert tab.queued_paths == (alpha_pdf,)
    assert not tab.queue_container.isVisible()
    assert alpha_pdf.name in tab.drop_area.status_text()

    # Clear queue resets everything
    tab.clear_queue_button.click()
    assert tab.queued_paths == ()
    assert tab.current_pdf is None
    assert not tab.compress_button.isEnabled()

    # Dropping .txt and FakeFolder.pdf directory onto DropArea(multiple=True) is still rejected
    txt_file = tmp_path / "bad.txt"
    txt_file.write_text("not pdf", encoding="utf-8")
    fake_pdf_dir = tmp_path / "FakeFolder.pdf"
    fake_pdf_dir.mkdir()

    for invalid_target in (txt_file, fake_pdf_dir):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(invalid_target))])
        drop_event = QDropEvent(
            QPointF(10.0, 10.0),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        tab.drop_area.dropEvent(drop_event)
        assert tab.queued_paths == ()
        assert tab.drop_area.is_error_status()
        assert tab.drop_area.status_text() == strings.get("error_not_pdf")

    window.close()


def test_batch_compression_worker_and_tab_preset_and_target_modes_with_error_isolation(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")
    signed_valid = _make_flagged_image_pdf(
        fixtures_dir / "image_large_rgb.pdf",
        tmp_path / "valid_signed.pdf",
    )
    second_valid = tmp_path / "valid_mixed.pdf"
    second_valid.write_bytes((fixtures_dir / "image_jpeg_mixed.pdf").read_bytes())

    window = MainWindow()
    window.show()
    tab = window.compress_tab

    def run_and_wait() -> None:
        tab.start_compression()
        loop = QEventLoop()
        assert tab._thread is not None
        tab._thread.finished.connect(loop.quit)
        QTimer.singleShot(20_000, loop.quit)
        loop.exec()
        qapp.processEvents()

    # 1) Preset mode batch with mixed valid + corrupted + encrypted files
    out_preset = tmp_path / "batch_preset_out"
    out_preset.mkdir()
    tab.add_pdfs(
        [
            signed_valid,
            fixtures_dir / "corrupted.pdf",
            fixtures_dir / "encrypted.pdf",
            second_valid,
        ]
    )
    tab.set_output_directory(out_preset)
    tab.set_selected_preset(CompressionPreset.HIGH)
    run_and_wait()

    assert (out_preset / "valid_signed_compressed.pdf").is_file()
    assert (out_preset / "valid_mixed_compressed.pdf").is_file()
    assert tab.result_group.isVisible()
    assert tab.batch_files_text.isVisible()
    headline = tab.result_headline_label.text()
    assert "2" in headline  # 2 succeeded & 2 failed
    per_file_text = tab.batch_files_text.toPlainText()
    assert "valid_signed.pdf" in per_file_text
    assert "corrupted.pdf" in per_file_text
    assert "encrypted.pdf" in per_file_text
    assert "valid_mixed.pdf" in per_file_text
    assert tab.warnings_label.isVisible()
    assert strings.get("warning_digital_signature") in tab.warnings_label.text()

    # 2) Target-size mode batch (45 KB ceiling)
    out_target = tmp_path / "batch_target_out"
    out_target.mkdir()
    tab.clear_files()
    tab.add_pdfs([signed_valid, fixtures_dir / "corrupted.pdf", second_valid])
    tab.set_output_directory(out_target)
    tab.set_target_size_mode(45.0, "KB")
    run_and_wait()

    out_1 = out_target / "valid_signed_compressed.pdf"
    out_2 = out_target / "valid_mixed_compressed.pdf"
    assert out_1.is_file() and out_1.stat().st_size <= 45 * 1024
    assert out_2.is_file() and out_2.stat().st_size <= 45 * 1024
    assert tab.batch_files_text.isVisible()
    assert "corrupted.pdf" in tab.batch_files_text.toPlainText()
    window.close()


def test_window_locks_tabs_and_cancels_cooperatively_on_close_for_target_and_batch_workers(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    strings.set_language("tr")

    # A) Close while TargetSizeWorker is active
    target_out_dir = tmp_path / "target_cancel_dir"
    target_out_dir.mkdir()
    win_target = MainWindow()
    win_target.show()
    win_target.compress_tab.load_pdf(fixtures_dir / "image_multipage.pdf")
    win_target.compress_tab.set_output_directory(target_out_dir)
    win_target.compress_tab.set_target_size_mode(50.0, "KB")

    with patch.object(QThread, "terminate") as mock_terminate_a:
        win_target.start_compression()
        assert win_target.is_running()
        assert not win_target.is_tool_enabled(1)
        assert not win_target.is_tool_enabled(2)
        assert not win_target.is_tool_enabled(3)
        assert not win_target.nav_list.isEnabled()

        win_target.close()
        loop_a = QEventLoop()
        thread_a = win_target.compress_tab._thread
        if thread_a is not None:
            thread_a.finished.connect(loop_a.quit)
            QTimer.singleShot(15_000, loop_a.quit)
            loop_a.exec()
            assert thread_a.wait(15_000)
        qapp.processEvents()

        mock_terminate_a.assert_not_called()
        assert not win_target.is_running()
        assert not list(target_out_dir.glob(".*.tmp"))
        win_target.deleteLater()
        qapp.processEvents()

    # B) Close while BatchCompressionWorker is active
    batch_out_dir = tmp_path / "batch_cancel_dir"
    batch_out_dir.mkdir()
    win_batch = MainWindow()
    win_batch.show()
    win_batch.compress_tab.add_pdfs(
        [
            fixtures_dir / "image_multipage.pdf",
            fixtures_dir / "image_striped.pdf",
            fixtures_dir / "image_large_rgb.pdf",
        ]
    )
    win_batch.compress_tab.set_output_directory(batch_out_dir)
    win_batch.compress_tab.set_target_size_mode(60.0, "KB")

    with patch.object(QThread, "terminate") as mock_terminate_b:
        win_batch.start_compression()
        assert win_batch.is_running()
        assert not win_batch.is_tool_enabled(1)
        assert not win_batch.is_tool_enabled(2)
        assert not win_batch.is_tool_enabled(3)
        assert not win_batch.nav_list.isEnabled()

        win_batch.close()
        loop_b = QEventLoop()
        thread_b = win_batch.compress_tab._thread
        if thread_b is not None:
            thread_b.finished.connect(loop_b.quit)
            QTimer.singleShot(15_000, loop_b.quit)
            loop_b.exec()
            assert thread_b.wait(15_000)
        qapp.processEvents()

        mock_terminate_b.assert_not_called()
        assert not win_batch.is_running()
        assert not list(batch_out_dir.glob(".*.tmp"))
        win_batch.deleteLater()
        qapp.processEvents()


def test_sidebar_theme_selector_updates_palette_and_persists_in_isolated_qsettings(
    qapp: QApplication, tmp_path: Path
) -> None:
    strings.set_language("tr")
    ini_path = tmp_path / "theme_settings.ini"
    settings = QSettings(str(ini_path), QSettings.Format.IniFormat)

    original_style = qapp.style().objectName()
    qapp.setStyle("Fusion")
    captured_system = capture_system_palette(qapp)

    try:
        assert load_theme_mode(settings) is ThemeMode.SYSTEM

        win1 = MainWindow(settings=settings)
        win1.show()
        assert win1.theme_combo.count() == 3
        assert win1.theme_mode() is ThemeMode.SYSTEM

        # Switch to DARK via combo box -> dark Window color, bright WindowText, saved to INI
        dark_idx = win1.theme_combo.findData(ThemeMode.DARK)
        assert dark_idx >= 0
        win1.theme_combo.setCurrentIndex(dark_idx)
        assert win1.theme_mode() is ThemeMode.DARK
        assert load_theme_mode(settings) is ThemeMode.DARK
        assert qapp.palette().color(QPalette.ColorRole.Window).lightness() < 60
        assert qapp.palette().color(QPalette.ColorRole.WindowText).lightness() > 200

        # Switch to LIGHT -> bright Window color, dark WindowText, saved to INI
        win1.set_theme_mode(ThemeMode.LIGHT)
        assert win1.theme_mode() is ThemeMode.LIGHT
        assert load_theme_mode(settings) is ThemeMode.LIGHT
        assert qapp.palette().color(QPalette.ColorRole.Window).lightness() > 200
        assert qapp.palette().color(QPalette.ColorRole.WindowText).lightness() < 60

        # Persist DARK, close window, reset app palette to LIGHT, then reopen with same INI
        win1.set_theme_mode(ThemeMode.DARK)
        win1.close()
        apply_theme(qapp, ThemeMode.LIGHT)
        assert qapp.palette().color(QPalette.ColorRole.Window).lightness() > 200

        reloaded_settings = QSettings(str(ini_path), QSettings.Format.IniFormat)
        win2 = MainWindow(settings=reloaded_settings)
        win2.show()
        assert win2.theme_mode() is ThemeMode.DARK
        assert qapp.palette().color(QPalette.ColorRole.Window).lightness() < 60

        # Switch back to SYSTEM -> restores captured startup palette
        win2.set_theme_mode(ThemeMode.SYSTEM)
        assert win2.theme_mode() is ThemeMode.SYSTEM
        assert load_theme_mode(reloaded_settings) is ThemeMode.SYSTEM
        assert qapp.palette().color(QPalette.ColorRole.Window) == captured_system.color(
            QPalette.ColorRole.Window
        )
        win2.close()

        # Corrupt / unknown persisted string falls back safely to ThemeMode.SYSTEM
        reloaded_settings.setValue("ui/theme_mode", "neon-invalid")
        reloaded_settings.sync()
        assert load_theme_mode(reloaded_settings) is ThemeMode.SYSTEM

        save_theme_mode(ThemeMode.LIGHT, reloaded_settings)
        assert load_theme_mode(reloaded_settings) is ThemeMode.LIGHT
    finally:
        apply_theme(qapp, ThemeMode.SYSTEM)
        if original_style:
            qapp.setStyle(original_style)


def test_language_mode_persistence_and_system_fallback(qapp: QApplication, tmp_path: Path) -> None:
    original_lang = strings.get_language()
    ini_path = tmp_path / "language_settings.ini"
    settings = QSettings(str(ini_path), QSettings.Format.IniFormat)

    try:
        assert load_language_mode(settings) is LanguageMode.SYSTEM

        save_language_mode(LanguageMode.EN, settings)
        assert load_language_mode(settings) is LanguageMode.EN
        assert apply_language(LanguageMode.EN) == "en"
        assert strings.get_language() == "en"

        save_language_mode(LanguageMode.TR, settings)
        assert load_language_mode(settings) is LanguageMode.TR
        assert apply_language(LanguageMode.TR) == "tr"
        assert strings.get_language() == "tr"

        # Reopening MainWindow with same INI restores persisted language mode & active language
        strings.set_language("en")
        reloaded = QSettings(str(ini_path), QSettings.Format.IniFormat)
        win = MainWindow(settings=reloaded)
        win.show()
        assert win.language_mode() is LanguageMode.TR
        assert strings.get_language() == "tr"
        assert win.tool_title(0) == "Sıkıştır"
        assert win.language_combo.itemText(0) == "Sistem"
        assert win.language_combo.itemText(1) == "English"
        assert win.language_combo.itemText(2) == "Türkçe"
        win.close()

        # Unknown persisted value falls back cleanly to SYSTEM
        reloaded.setValue("ui/language_mode", "xx-invalid")
        reloaded.sync()
        assert load_language_mode(reloaded) is LanguageMode.SYSTEM

        resolved = apply_language(LanguageMode.SYSTEM)
        assert resolved in strings.SUPPORTED_LANGUAGES
        assert strings.get_language() == resolved
    finally:
        strings.set_language(original_lang)


def test_live_language_switch_retranslates_sidebar_and_all_tabs_without_losing_state(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    original_lang = strings.get_language()
    ini_path = tmp_path / "live_lang.ini"
    settings = QSettings(str(ini_path), QSettings.Format.IniFormat)
    save_language_mode(LanguageMode.TR, settings)

    try:
        window = MainWindow(settings=settings)
        window.show()
        assert window.language_mode() is LanguageMode.TR

        # Populate meaningful state across all 4 tabs
        c_tab = window.compress_tab
        c_tab.add_pdfs([fixtures_dir / "image_large_rgb.pdf", fixtures_dir / "text_3_pages.pdf"])
        c_tab.set_target_size_mode(4.5, "MB")

        m_tab = window.merge_tab
        m_tab.add_pdfs([fixtures_dir / "text_3_pages.pdf", fixtures_dir / "image_large_rgb.pdf"])

        s_tab = window.split_tab
        s_tab.load_pdf(fixtures_dir / "text_3_pages.pdf")
        s_tab.ranges_input.setText("1-2, 3")
        s_tab.every_n_spinbox.setValue(2)

        p_tab = window.pages_tab
        p_tab.load_pdf(fixtures_dir / "text_3_pages.pdf", auto_start_thumbnails=False)
        p_tab.page_grid.clearSelection()
        p_tab.page_grid.setCurrentRow(0)
        p_tab.page_grid.item(0).setSelected(True)
        p_tab.rotate_right_button.click()
        p_tab.page_grid.clearSelection()
        p_tab.page_grid.setCurrentRow(1)
        p_tab.page_grid.item(1).setSelected(True)
        p_tab.delete_button.click()

        expected_specs = (PageSpec(0, 90), PageSpec(2, 0))
        assert p_tab.current_page_specs() == expected_specs
        assert p_tab.page_grid.item(0).text() == "Sayfa 1 (90°)"

        # Live switch TR -> EN via combo box
        en_idx = window.language_combo.findData(LanguageMode.EN.value)
        assert en_idx >= 0
        window.language_combo.setCurrentIndex(en_idx)

        assert strings.get_language() == "en"
        assert load_language_mode(settings) is LanguageMode.EN
        assert [window.tool_title(i) for i in range(7)] == [
            "Compress",
            "Merge",
            "Split",
            "Pages",
            "Convert",
            "Security",
            "Watermark",
        ]
        assert window._language_label.text() == "Language"
        assert window._theme_label.text() == "Theme"
        assert window.language_combo.itemText(0) == "System"
        assert window.language_combo.itemText(1) == "English"
        assert window.language_combo.itemText(2) == "Türkçe"
        assert window.theme_combo.itemText(0) == "System"
        assert window.theme_combo.itemText(1) == "Light"
        assert window.theme_combo.itemText(2) == "Dark"

        assert c_tab.compress_button.text() == "Compress"
        assert m_tab.merge_button.text() == "Merge"
        assert s_tab.split_button.text() == "Split"
        assert s_tab.ranges_input.placeholderText() == "e.g. 1-3, 5, 8-10"
        assert p_tab.save_button.text() == "Save"
        assert p_tab.page_grid.item(0).text() == "Page 1 (90°)"
        assert "Keeping 2/3 pages" in p_tab.summary_label.text()

        # Verify zero state loss across all 4 tabs
        assert len(c_tab.queued_paths) == 2
        assert c_tab.is_target_size_mode()
        assert c_tab.target_size_spinbox.value() == 4.5
        assert c_tab.target_unit_combo.currentData() == "MB"
        assert len(m_tab.entries) == 2
        assert s_tab.current_pdf is not None
        assert s_tab.current_pdf.path.name == "text_3_pages.pdf"
        assert s_tab.ranges_input.text() == "1-2, 3"
        assert s_tab.every_n_spinbox.value() == 2
        assert p_tab.current_page_specs() == expected_specs

        # Live switch EN -> TR
        window.set_language_mode(LanguageMode.TR)
        assert strings.get_language() == "tr"
        assert load_language_mode(settings) is LanguageMode.TR
        assert [window.tool_title(i) for i in range(7)] == [
            "Sıkıştır",
            "Birleştir",
            "Böl",
            "Sayfalar",
            "Dönüştür",
            "Güvenlik",
            "Filigran",
        ]
        assert window._language_label.text() == "Dil"
        assert window._theme_label.text() == "Tema"
        assert window.theme_combo.itemText(1) == "Açık"
        assert window.theme_combo.itemText(2) == "Koyu"
        assert c_tab.compress_button.text() == "Sıkıştır"
        assert m_tab.merge_button.text() == "Birleştir"
        assert s_tab.split_button.text() == "Böl"
        assert p_tab.save_button.text() == "Kaydet"
        assert p_tab.page_grid.item(0).text() == "Sayfa 1 (90°)"
        assert p_tab.current_page_specs() == expected_specs
        window.close()
    finally:
        strings.set_language(original_lang)

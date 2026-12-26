"""Tests for GUI 'Open With' startup arguments and macOS QFileOpenEvent routing."""

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtGui import QFileOpenEvent
from PySide6.QtWidgets import QApplication

from pdftoolkit.main import FileOpenEventFilter, extract_startup_paths
from pdftoolkit.ui.main_window import MainWindow


@pytest.fixture
def qapp() -> Iterator[QApplication]:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    yield app


def test_extract_startup_paths_skips_flags() -> None:
    raw = ["-platform", "-style", "--debug", "", "a.pdf", r"C:\docs\report.pdf"]
    result = extract_startup_paths(raw)
    assert result == [Path("a.pdf"), Path(r"C:\docs\report.pdf")]


def test_open_startup_files_routes_single_multi_encrypted_and_ignores_invalid(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = MainWindow()
    window.show()

    # Invalid / missing / directory / non-PDF inputs are safely ignored
    txt = tmp_path / "note.txt"
    txt.write_text("hello", encoding="utf-8")
    fake_dir = tmp_path / "FakeFolder.pdf"
    fake_dir.mkdir()
    assert window.open_startup_files([tmp_path / "missing.pdf", txt, fake_dir]) is False
    assert window.current_tool_index() == 0
    assert window.compress_tab.queued_paths == ()

    # Single normal PDF loads into Compress tab
    p1 = tmp_path / "one.pdf"
    p2 = tmp_path / "two.pdf"
    shutil.copy2(fixtures_dir / "text_3_pages.pdf", p1)
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", p2)

    assert window.open_startup_files([p1]) is True
    assert window.current_tool_index() == 0
    assert window.compress_tab.queued_paths == (p1,)

    # Single encrypted PDF routes directly to Security tab (index 5)
    enc = fixtures_dir / "encrypted.pdf"
    assert window.open_startup_files([enc]) is True
    assert window.current_tool_index() == 5
    assert window.security_tab.source_path == enc
    assert window.security_tab.is_password_protected is True

    # Multiple valid PDFs load into Compress queue
    window.compress_tab.clear_files()
    assert window.open_startup_files([p1, p2, txt, fake_dir]) is True
    assert window.current_tool_index() == 0
    assert window.compress_tab.queued_paths == (p1, p2)

    # Rejected cleanly when a worker is active
    monkeypatch.setattr(window, "is_running", lambda: True)
    assert window.open_startup_files([enc]) is False
    assert window.current_tool_index() == 0
    window.close()


def test_file_open_event_filter_routes_to_main_window(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path
) -> None:
    window = MainWindow()
    window.show()
    event_filter = FileOpenEventFilter(window, parent=qapp)
    p1 = tmp_path / "opened.pdf"
    shutil.copy2(fixtures_dir / "text_3_pages.pdf", p1)

    event = QFileOpenEvent(str(p1))
    handled = event_filter.eventFilter(qapp, event)
    assert handled is True
    assert window.current_tool_index() == 0
    assert window.compress_tab.queued_paths == (p1,)
    window.close()

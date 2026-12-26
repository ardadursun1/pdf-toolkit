"""Tests for v0.4 Phase 1 UX polish: neutral System palette, shortcuts, and last directories."""

import shutil
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings, Qt, QThread
from PySide6.QtGui import QColor, QKeySequence, QPalette
from PySide6.QtWidgets import QApplication, QFileDialog

from pdftoolkit import strings
from pdftoolkit.ui import theme as theme_mod
from pdftoolkit.ui.main_window import MainWindow
from pdftoolkit.ui.theme import (
    ThemeMode,
    apply_theme,
    build_dark_palette,
    build_light_palette,
    build_system_palette,
    load_last_input_dir,
    load_last_output_dir,
    save_last_input_dir,
    save_last_output_dir,
)


@pytest.fixture
def qapp() -> Iterator[QApplication]:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    yield app


@pytest.fixture(autouse=True)
def _restore_theme_and_language(qapp: QApplication) -> Iterator[None]:
    prev_lang = strings.get_language()
    prev_sys = theme_mod._system_palette
    prev_pal = QPalette(qapp.palette())
    yield
    strings.set_language(prev_lang)
    theme_mod._system_palette = prev_sys
    qapp.setPalette(prev_pal)


def _wait_until(qapp: QApplication, predicate, timeout_s: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate():
        qapp.processEvents()
        if time.monotonic() > deadline:
            raise AssertionError("Timed out waiting for Qt condition")
        time.sleep(0.01)
    qapp.processEvents()


def _make_purple_tinted_palette(*, dark: bool) -> QPalette:
    pal = QPalette()
    purple_accent = QColor("#881798")
    purple_surface = QColor("#3d1847") if dark else QColor("#e3c2ee")
    purple_alt = QColor("#4d1f59") if dark else QColor("#d5a9e3")
    purple_btn = QColor("#572464") if dark else QColor("#cda0dc")
    fg = QColor("#f5f5f5") if dark else QColor("#181818")
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        pal.setColor(group, QPalette.ColorRole.Window, purple_surface)
        pal.setColor(group, QPalette.ColorRole.WindowText, fg)
        pal.setColor(group, QPalette.ColorRole.Base, purple_surface)
        pal.setColor(group, QPalette.ColorRole.AlternateBase, purple_alt)
        pal.setColor(group, QPalette.ColorRole.Button, purple_btn)
        pal.setColor(group, QPalette.ColorRole.ButtonText, fg)
        pal.setColor(group, QPalette.ColorRole.Highlight, purple_accent)
        pal.setColor(group, QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    return pal


# --- 1. System theme neutral surfaces -----------------------------------------------


@pytest.mark.parametrize("is_dark", [False, True])
def test_system_theme_keeps_surfaces_neutral_with_colored_os_accent(
    qapp: QApplication, is_dark: bool
) -> None:
    fake_os = _make_purple_tinted_palette(dark=is_dark)
    theme_mod._system_palette = QPalette(fake_os)

    result = apply_theme(qapp, ThemeMode.SYSTEM)

    # Polarity follows the OS window lightness
    window_lightness = result.color(QPalette.ColorRole.Window).lightness()
    if is_dark:
        assert window_lightness < 80
    else:
        assert window_lightness > 200

    # All surface roles match our neutral base palette exactly (no OS purple tint)
    expected_base = build_dark_palette() if is_dark else build_light_palette()
    for role in (
        QPalette.ColorRole.Window,
        QPalette.ColorRole.Base,
        QPalette.ColorRole.AlternateBase,
        QPalette.ColorRole.Button,
    ):
        assert result.color(role) == expected_base.color(role), (
            f"Role {role} kept OS tint: {result.color(role).name()}"
        )

    # OS accent color is preserved ONLY on active highlight roles
    assert result.color(QPalette.ColorRole.Highlight) == QColor("#881798")
    assert result.color(QPalette.ColorRole.HighlightedText) == QColor("#ffffff")

    # Explicit LIGHT and DARK palettes stay intact
    light = apply_theme(qapp, ThemeMode.LIGHT)
    assert light.color(QPalette.ColorRole.Window) == build_light_palette().color(
        QPalette.ColorRole.Window
    )
    assert light.color(QPalette.ColorRole.Highlight) == build_light_palette().color(
        QPalette.ColorRole.Highlight
    )

    dark = apply_theme(qapp, ThemeMode.DARK)
    assert dark.color(QPalette.ColorRole.Window) == build_dark_palette().color(
        QPalette.ColorRole.Window
    )
    assert dark.color(QPalette.ColorRole.Highlight) == build_dark_palette().color(
        QPalette.ColorRole.Highlight
    )

    # build_system_palette with explicit argument works independently
    direct = build_system_palette(fake_os)
    assert direct.color(QPalette.ColorRole.AlternateBase) == expected_base.color(
        QPalette.ColorRole.AlternateBase
    )
    assert direct.color(QPalette.ColorRole.Highlight) == QColor("#881798")


# --- 2. Keyboard shortcuts ----------------------------------------------------------


def test_keyboard_shortcuts_switch_tools_and_open_active_dialog(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)
    window = MainWindow(settings=settings)
    window.show()

    # Tooltips include Ctrl+1 .. Ctrl+7 hints
    for idx in range(7):
        assert f"Ctrl+{idx + 1}" in window.nav_list.item(idx).toolTip()

    # Verify shortcuts are registered on the window
    key_texts = {
        s.key().toString(QKeySequence.SequenceFormat.PortableText) for s in window._shortcuts
    }
    for idx in range(1, 8):
        assert f"Ctrl+{idx}" in key_texts
    assert "Ctrl+O" in key_texts
    assert (
        QKeySequence(Qt.Key.Key_Escape).toString(QKeySequence.SequenceFormat.PortableText)
        in key_texts
    )

    # Ctrl+1..Ctrl+7 switch directly to every tool
    shortcut_by_key = {
        s.key().toString(QKeySequence.SequenceFormat.PortableText): s for s in window._shortcuts
    }
    for idx in range(7):
        shortcut_by_key[f"Ctrl+{idx + 1}"].activated.emit()
        assert window.current_tool_index() == idx

    # Ctrl+O invokes the active tool's file dialog (including both ConvertTab modes)
    calls: list[str] = []
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileNames",
        lambda *_args, **_kw: (calls.append("multi"), ([], ""))[1],
    )
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        lambda *_args, **_kw: (calls.append("single"), ("", ""))[1],
    )

    shortcut_by_key["Ctrl+1"].activated.emit()  # Compress (multiple=True)
    shortcut_by_key["Ctrl+O"].activated.emit()
    assert calls[-1] == "multi"

    shortcut_by_key["Ctrl+3"].activated.emit()  # Split (multiple=False)
    shortcut_by_key["Ctrl+O"].activated.emit()
    assert calls[-1] == "single"

    shortcut_by_key["Ctrl+5"].activated.emit()  # Convert
    window.convert_tab.radio_images_to_pdf.setChecked(True)
    shortcut_by_key["Ctrl+O"].activated.emit()
    assert calls[-1] == "multi"

    window.convert_tab.radio_pdf_to_images.setChecked(True)
    shortcut_by_key["Ctrl+O"].activated.emit()
    assert calls[-1] == "single"
    window.close()


def test_shortcuts_locked_while_running_and_esc_cancels_cooperatively(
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
        raise AssertionError("Expected cooperative cancellation via Esc")

    monkeypatch.setattr(QThread, "terminate", _forbid_terminate)
    monkeypatch.setattr("pdftoolkit.ui.worker.add_text_watermark", _slow_text_watermark)

    dialog_calls: list[str] = []
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        lambda *_args, **_kw: (dialog_calls.append("single"), ("", ""))[1],
    )

    settings = QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)
    src = tmp_path / "slow.pdf"
    shutil.copy2(fixtures_dir / "text_3_pages.pdf", src)

    window = MainWindow(settings=settings)
    window.show()
    window.set_current_tool_index(6)
    tab = window.watermark_tab
    tab.load_pdf(src)
    tab.text_input.setText("WAIT")
    tab.start_operation()

    assert started.wait(timeout=3.0)
    assert window.is_running()

    shortcut_by_key = {
        s.key().toString(QKeySequence.SequenceFormat.PortableText): s for s in window._shortcuts
    }
    # Tool switching and Ctrl+O must be blocked while running
    shortcut_by_key["Ctrl+1"].activated.emit()
    assert window.current_tool_index() == 6
    shortcut_by_key["Ctrl+O"].activated.emit()
    assert dialog_calls == []

    # Esc cancels cooperatively without closing the window or terminating QThread
    esc_key = QKeySequence(Qt.Key.Key_Escape).toString(QKeySequence.SequenceFormat.PortableText)
    shortcut_by_key[esc_key].activated.emit()

    _wait_until(qapp, lambda: not window.is_running())
    assert not terminate_called
    assert window.isVisible()
    window.close()


# --- 3. Last-used input / output directory persistence -----------------------------


def test_last_directories_persist_and_handle_deleted_folders(tmp_path: Path) -> None:
    ini_path = tmp_path / "prefs.ini"
    in_dir = tmp_path / "inputs"
    out_dir = tmp_path / "outputs"
    in_dir.mkdir()
    out_dir.mkdir()
    sample_pdf = in_dir / "doc.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4")

    settings1 = QSettings(str(ini_path), QSettings.Format.IniFormat)
    assert load_last_input_dir(settings1) == ""
    assert load_last_output_dir(settings1) == ""

    # Passing a file saves its parent directory; passing a dir saves the dir itself
    save_last_input_dir(sample_pdf, settings1)
    save_last_output_dir(out_dir, settings1)

    # Read back from a fresh QSettings instance on the same INI file
    settings2 = QSettings(str(ini_path), QSettings.Format.IniFormat)
    assert Path(load_last_input_dir(settings2)) == in_dir
    assert Path(load_last_output_dir(settings2)) == out_dir

    # Deleting directories yields "" cleanly without raising
    shutil.rmtree(in_dir)
    shutil.rmtree(out_dir)
    assert load_last_input_dir(settings2) == ""
    assert load_last_output_dir(settings2) == ""


def test_file_dialogs_use_persisted_dirs_without_changing_default_output(
    qapp: QApplication, fixtures_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ini_path = tmp_path / "prefs.ini"
    in_dir = tmp_path / "chosen_in"
    out_dir = tmp_path / "chosen_out"
    in_dir.mkdir()
    out_dir.mkdir()
    src_pdf = in_dir / "sample.pdf"
    shutil.copy2(fixtures_dir / "text_3_pages.pdf", src_pdf)

    settings = QSettings(str(ini_path), QSettings.Format.IniFormat)
    save_last_input_dir(in_dir, settings)
    save_last_output_dir(out_dir, settings)

    seen_open_dirs: list[str] = []
    seen_out_dirs: list[str] = []

    def _fake_open(_parent, _title, start_dir, _filter):
        seen_open_dirs.append(start_dir)
        return str(src_pdf), "PDF files (*.pdf)"

    def _fake_existing_dir(_parent, _title, start_dir):
        seen_out_dirs.append(start_dir)
        return str(out_dir)

    monkeypatch.setattr(QFileDialog, "getOpenFileName", _fake_open)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", _fake_existing_dir)

    window = MainWindow(settings=settings)
    window.set_current_tool_index(2)  # Split tab
    tab = window.split_tab
    tab.open_file_dialog()
    assert seen_open_dirs == [str(in_dir)]
    assert tab.current_pdf is not None
    # Default output directory remains next to the loaded PDF, NOT overridden globally
    assert tab.desired_output_dir() == in_dir

    tab._choose_output_folder()
    assert seen_out_dirs == [str(out_dir)]
    assert tab.desired_output_dir() == out_dir
    window.close()

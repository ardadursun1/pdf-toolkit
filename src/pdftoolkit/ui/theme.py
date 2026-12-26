"""Application theme & language management and QSettings persistence."""

from enum import StrEnum
from pathlib import Path

from PySide6.QtCore import QLocale, QSettings
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from pdftoolkit import strings

__all__ = [
    "LanguageMode",
    "ThemeMode",
    "apply_language",
    "apply_theme",
    "build_dark_palette",
    "build_light_palette",
    "build_system_palette",
    "capture_system_palette",
    "load_language_mode",
    "load_last_input_dir",
    "load_last_output_dir",
    "load_theme_mode",
    "save_language_mode",
    "save_last_input_dir",
    "save_last_output_dir",
    "save_theme_mode",
]

_SETTINGS_ORGANIZATION = "PDFToolkit"
_SETTINGS_APPLICATION = "PDFToolkit"
_THEME_SETTINGS_KEY = "ui/theme_mode"
_LANGUAGE_SETTINGS_KEY = "ui/language_mode"
_LAST_INPUT_DIR_KEY = "paths/last_input_dir"
_LAST_OUTPUT_DIR_KEY = "paths/last_output_dir"

_system_palette: QPalette | None = None


class ThemeMode(StrEnum):
    """Supported application color-scheme modes."""

    SYSTEM = "system"
    LIGHT = "light"
    DARK = "dark"


class LanguageMode(StrEnum):
    """Supported UI language selection modes."""

    SYSTEM = "system"
    EN = "en"
    TR = "tr"


def _resolve_settings(settings: QSettings | None) -> QSettings:
    if settings is not None:
        return settings
    return QSettings(_SETTINGS_ORGANIZATION, _SETTINGS_APPLICATION)


def load_theme_mode(settings: QSettings | None = None) -> ThemeMode:
    """Load persisted ``ThemeMode`` from ``settings`` (defaults to ``ThemeMode.SYSTEM``)."""
    store = _resolve_settings(settings)
    raw = store.value(_THEME_SETTINGS_KEY, ThemeMode.SYSTEM.value)
    if isinstance(raw, str):
        normalized = raw.strip().lower()
        for candidate in ThemeMode:
            if candidate.value == normalized:
                return candidate
    return ThemeMode.SYSTEM


def save_theme_mode(mode: ThemeMode, settings: QSettings | None = None) -> None:
    """Persist ``mode`` into ``settings`` and flush changes."""
    store = _resolve_settings(settings)
    store.setValue(_THEME_SETTINGS_KEY, mode.value)
    store.sync()


def load_language_mode(settings: QSettings | None = None) -> LanguageMode:
    """Load persisted ``LanguageMode`` from ``settings`` (defaults to ``LanguageMode.SYSTEM``)."""
    store = _resolve_settings(settings)
    raw = store.value(_LANGUAGE_SETTINGS_KEY, LanguageMode.SYSTEM.value)
    if isinstance(raw, str):
        normalized = raw.strip().lower()
        for candidate in LanguageMode:
            if candidate.value == normalized:
                return candidate
    return LanguageMode.SYSTEM


def save_language_mode(mode: LanguageMode, settings: QSettings | None = None) -> None:
    """Persist ``mode`` into ``settings`` and flush changes."""
    store = _resolve_settings(settings)
    store.setValue(_LANGUAGE_SETTINGS_KEY, mode.value)
    store.sync()


def _load_existing_dir(key: str, settings: QSettings | None = None) -> str:
    store = _resolve_settings(settings)
    raw = store.value(key, "")
    if not isinstance(raw, str):
        return ""
    value = raw.strip()
    if not value:
        return ""
    try:
        candidate = Path(value)
        if candidate.is_dir():
            return str(candidate)
    except OSError:
        return ""
    return ""


def _save_dir(key: str, path: Path | str, settings: QSettings | None = None) -> None:
    if not path:
        return
    try:
        candidate = Path(path)
        target = candidate if candidate.is_dir() else candidate.parent
        if not target.is_dir():
            return
    except OSError:
        return
    store = _resolve_settings(settings)
    store.setValue(key, str(target))
    store.sync()


def load_last_input_dir(settings: QSettings | None = None) -> str:
    """Return the persisted last input directory if it still exists, else ``""``."""
    return _load_existing_dir(_LAST_INPUT_DIR_KEY, settings)


def save_last_input_dir(path: Path | str, settings: QSettings | None = None) -> None:
    """Persist the directory containing ``path`` (or ``path`` itself if a folder)."""
    _save_dir(_LAST_INPUT_DIR_KEY, path, settings)


def load_last_output_dir(settings: QSettings | None = None) -> str:
    """Return the persisted last output directory if it still exists, else ``""``."""
    return _load_existing_dir(_LAST_OUTPUT_DIR_KEY, settings)


def save_last_output_dir(path: Path | str, settings: QSettings | None = None) -> None:
    """Persist the chosen output folder (or parent directory of ``path``)."""
    _save_dir(_LAST_OUTPUT_DIR_KEY, path, settings)


def apply_language(mode: LanguageMode) -> str:
    """Apply ``mode`` to ``pdftoolkit.strings`` and return the resolved language code."""
    if mode is LanguageMode.SYSTEM:
        strings.set_language(QLocale.system().name())
    else:
        strings.set_language(mode.value)
    return strings.get_language()


def capture_system_palette(app: QApplication) -> QPalette:
    """Snapshot ``app``'s current startup palette so ``ThemeMode.SYSTEM`` can restore it."""
    global _system_palette
    _system_palette = QPalette(app.palette())
    return QPalette(_system_palette)


def build_light_palette() -> QPalette:
    """Construct a clean, high-readability Fusion light ``QPalette``."""
    palette = QPalette()

    window = QColor(245, 246, 248)
    text = QColor(24, 26, 31)
    base = QColor(255, 255, 255)
    alt_base = QColor(235, 238, 243)
    button = QColor(238, 240, 244)
    mid = QColor(186, 192, 204)
    highlight = QColor(37, 99, 235)
    highlighted_text = QColor(255, 255, 255)
    disabled_text = QColor(145, 152, 163)

    palette.setColor(QPalette.ColorRole.Window, window)
    palette.setColor(QPalette.ColorRole.WindowText, text)
    palette.setColor(QPalette.ColorRole.Base, base)
    palette.setColor(QPalette.ColorRole.AlternateBase, alt_base)
    palette.setColor(QPalette.ColorRole.ToolTipBase, base)
    palette.setColor(QPalette.ColorRole.ToolTipText, text)
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(118, 125, 136))
    palette.setColor(QPalette.ColorRole.Text, text)
    palette.setColor(QPalette.ColorRole.Button, button)
    palette.setColor(QPalette.ColorRole.ButtonText, text)
    palette.setColor(QPalette.ColorRole.BrightText, QColor(220, 38, 38))
    palette.setColor(QPalette.ColorRole.Light, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.Midlight, QColor(224, 228, 234))
    palette.setColor(QPalette.ColorRole.Mid, mid)
    palette.setColor(QPalette.ColorRole.Dark, QColor(140, 146, 158))
    palette.setColor(QPalette.ColorRole.Shadow, QColor(92, 98, 110))
    palette.setColor(QPalette.ColorRole.Highlight, highlight)
    palette.setColor(QPalette.ColorRole.HighlightedText, highlighted_text)
    palette.setColor(QPalette.ColorRole.Link, highlight)

    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled_text)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled_text)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled_text)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Base, QColor(243, 244, 247))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Button, QColor(235, 237, 241))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Highlight, mid)
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.HighlightedText,
        highlighted_text,
    )
    return palette


def build_dark_palette() -> QPalette:
    """Construct a high-contrast Fusion dark ``QPalette``."""
    palette = QPalette()

    window = QColor(28, 30, 36)
    text = QColor(236, 239, 244)
    base = QColor(20, 22, 27)
    alt_base = QColor(36, 39, 47)
    button = QColor(42, 46, 55)
    mid = QColor(70, 76, 90)
    highlight = QColor(59, 130, 246)
    highlighted_text = QColor(255, 255, 255)
    disabled_text = QColor(112, 118, 130)

    palette.setColor(QPalette.ColorRole.Window, window)
    palette.setColor(QPalette.ColorRole.WindowText, text)
    palette.setColor(QPalette.ColorRole.Base, base)
    palette.setColor(QPalette.ColorRole.AlternateBase, alt_base)
    palette.setColor(QPalette.ColorRole.ToolTipBase, alt_base)
    palette.setColor(QPalette.ColorRole.ToolTipText, text)
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(138, 145, 158))
    palette.setColor(QPalette.ColorRole.Text, text)
    palette.setColor(QPalette.ColorRole.Button, button)
    palette.setColor(QPalette.ColorRole.ButtonText, text)
    palette.setColor(QPalette.ColorRole.BrightText, QColor(248, 113, 113))
    palette.setColor(QPalette.ColorRole.Light, QColor(64, 70, 82))
    palette.setColor(QPalette.ColorRole.Midlight, QColor(52, 57, 67))
    palette.setColor(QPalette.ColorRole.Mid, mid)
    palette.setColor(QPalette.ColorRole.Dark, QColor(18, 20, 24))
    palette.setColor(QPalette.ColorRole.Shadow, QColor(10, 11, 14))
    palette.setColor(QPalette.ColorRole.Highlight, highlight)
    palette.setColor(QPalette.ColorRole.HighlightedText, highlighted_text)
    palette.setColor(QPalette.ColorRole.Link, QColor(96, 165, 250))

    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled_text)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled_text)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled_text)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Base, QColor(25, 27, 33))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Button, QColor(34, 37, 44))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Highlight, QColor(58, 64, 76))
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.HighlightedText,
        QColor(156, 162, 174),
    )
    return palette


def _refresh_widget_stylesheets(app: QApplication) -> None:
    """Re-apply palette-driven QSS rules on live widgets so role colors update immediately."""
    app_sheet = app.styleSheet()
    if app_sheet:
        app.setStyleSheet(app_sheet)

    for top_widget in app.topLevelWidgets():
        top_sheet = top_widget.styleSheet()
        if top_sheet:
            top_widget.setStyleSheet(top_sheet)
        for child in top_widget.findChildren(QWidget):
            child_sheet = child.styleSheet()
            if child_sheet:
                child.setStyleSheet(child_sheet)
        top_widget.update()


def build_system_palette(system_palette: QPalette | None = None) -> QPalette:
    """Construct a neutral-surface palette matching OS light/dark polarity.

    Preserves only ``Highlight`` and ``HighlightedText`` from ``system_palette``
    so Windows accent colors tint active selections without bleeding into
    ``#sidebar`` or unselected radio buttons.
    """
    src = system_palette if system_palette is not None else _system_palette
    is_dark = src is not None and src.color(QPalette.ColorRole.Window).lightness() < 128
    palette = build_dark_palette() if is_dark else build_light_palette()

    if src is not None:
        highlight = src.color(QPalette.ColorRole.Highlight)
        highlighted_text = src.color(QPalette.ColorRole.HighlightedText)
        if highlight.isValid() and highlighted_text.isValid():
            for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
                palette.setColor(group, QPalette.ColorRole.Highlight, highlight)
                palette.setColor(group, QPalette.ColorRole.HighlightedText, highlighted_text)
    return palette


def apply_theme(app: QApplication, mode: ThemeMode) -> QPalette:
    """Apply ``mode`` palette under the ``Fusion`` style and refresh live widget styles."""
    if _system_palette is None:
        capture_system_palette(app)

    if app.style().objectName().lower() != "fusion":
        app.setStyle("Fusion")

    if mode is ThemeMode.LIGHT:
        palette = build_light_palette()
    elif mode is ThemeMode.DARK:
        palette = build_dark_palette()
    else:
        palette = build_system_palette(_system_palette)

    app.setPalette(palette)
    _refresh_widget_stylesheets(app)
    return palette

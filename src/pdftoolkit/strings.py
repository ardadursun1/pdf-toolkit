"""All user-facing texts (Turkish + English) live here.

Usage::

    from pdftoolkit import strings
    strings.set_language("tr")
    strings.get("app_title")
"""

DEFAULT_LANGUAGE = "en"

_STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "app_title": "PDF Toolkit",
        "drop_hint": "Drag and drop a PDF file here",
        "browse_button": "Choose PDF…",
        "file_dialog_title": "Choose a PDF file",
        "file_dialog_filter": "PDF files (*.pdf)",
        "file_summary": "{name} — {size}",
        "error_not_pdf": "Only PDF files are supported.",
        "error_not_found": "File not found: {name}",
        "error_access": "The file cannot be read. Check permissions or close other programs "
        "using it: {name}",
        "error_encrypted": "This PDF is password protected: {name}",
        "error_corrupted": "This file is not a valid PDF or is corrupted: {name}",
        "error_unexpected": "An unexpected error occurred while reading: {name}",
    },
    "tr": {
        "app_title": "PDF Toolkit",
        "drop_hint": "PDF dosyasını buraya sürükleyip bırakın",
        "browse_button": "PDF seç…",
        "file_dialog_title": "Bir PDF dosyası seçin",
        "file_dialog_filter": "PDF dosyaları (*.pdf)",
        "file_summary": "{name} — {size}",
        "error_not_pdf": "Yalnızca PDF dosyaları destekleniyor.",
        "error_not_found": "Dosya bulunamadı: {name}",
        "error_access": "Dosya okunamıyor. İzinleri kontrol edin veya dosyayı kullanan "
        "programları kapatın: {name}",
        "error_encrypted": "Bu PDF parola korumalı: {name}",
        "error_corrupted": "Bu dosya geçerli bir PDF değil veya bozuk: {name}",
        "error_unexpected": "Dosya okunurken beklenmeyen bir hata oluştu: {name}",
    },
}

_current_language = DEFAULT_LANGUAGE


def set_language(language_code: str) -> None:
    """Select the UI language. Unknown codes fall back to English.

    Args:
        language_code: Language code such as ``"tr"``, ``"en"`` or ``"tr_TR"``.
    """
    global _current_language
    short_code = language_code.split("_")[0].split("-")[0].lower()
    _current_language = short_code if short_code in _STRINGS else DEFAULT_LANGUAGE


def get(key: str, **kwargs: object) -> str:
    """Return the localized text for ``key``, formatted with ``kwargs``.

    Falls back to English if the key is missing in the current language.
    """
    table = _STRINGS[_current_language]
    template = table.get(key) or _STRINGS[DEFAULT_LANGUAGE][key]
    return template.format(**kwargs) if kwargs else template

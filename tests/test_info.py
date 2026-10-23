import hashlib
from pathlib import Path

import pytest

from pdftoolkit.core import (
    CorruptedPdfError,
    EncryptedPdfError,
    PdfInfo,
    PdfNotFoundError,
    PdfToolkitError,
    get_pdf_info,
)


def test_returns_page_count_and_size(fixtures_dir: Path) -> None:
    pdf_path = fixtures_dir / "text_3_pages.pdf"

    info = get_pdf_info(pdf_path)

    assert info == PdfInfo(path=pdf_path, page_count=3, file_size=pdf_path.stat().st_size)
    assert info.file_size > 0


def test_accepts_str_path(fixtures_dir: Path) -> None:
    info = get_pdf_info(str(fixtures_dir / "text_3_pages.pdf"))

    assert info.page_count == 3
    assert isinstance(info.path, Path)


def test_does_not_modify_original(fixtures_dir: Path) -> None:
    pdf_path = fixtures_dir / "text_3_pages.pdf"
    before = hashlib.sha256(pdf_path.read_bytes()).hexdigest()

    get_pdf_info(pdf_path)

    assert hashlib.sha256(pdf_path.read_bytes()).hexdigest() == before


def test_encrypted_pdf_raises(fixtures_dir: Path) -> None:
    with pytest.raises(EncryptedPdfError):
        get_pdf_info(fixtures_dir / "encrypted.pdf")


def test_corrupted_pdf_raises(fixtures_dir: Path) -> None:
    with pytest.raises(CorruptedPdfError):
        get_pdf_info(fixtures_dir / "corrupted.pdf")


def test_empty_file_raises(tmp_path: Path) -> None:
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")

    with pytest.raises(CorruptedPdfError):
        get_pdf_info(empty)


def test_non_pdf_content_raises(tmp_path: Path) -> None:
    fake = tmp_path / "image.pdf"
    fake.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    with pytest.raises(CorruptedPdfError):
        get_pdf_info(fake)


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(PdfNotFoundError):
        get_pdf_info(tmp_path / "does_not_exist.pdf")


def test_directory_raises(tmp_path: Path) -> None:
    with pytest.raises(PdfNotFoundError):
        get_pdf_info(tmp_path)


def test_errors_share_base_class_and_keep_path(fixtures_dir: Path) -> None:
    pdf_path = fixtures_dir / "corrupted.pdf"

    with pytest.raises(PdfToolkitError) as exc_info:
        get_pdf_info(pdf_path)

    assert exc_info.value.path == pdf_path

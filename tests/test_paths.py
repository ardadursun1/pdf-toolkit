from pathlib import Path

import pytest

from pdftoolkit.core.paths import (
    default_merged_output_path,
    default_output_path,
    next_available_path,
    reserve_output_path,
)


def test_default_output_path_adds_tag(tmp_path: Path) -> None:
    assert default_output_path(tmp_path / "report.pdf", "compressed") == (
        tmp_path / "report_compressed.pdf"
    )


def test_default_output_path_normalizes_suffix_and_keeps_unicode(tmp_path: Path) -> None:
    assert default_output_path(tmp_path / "Özet Belge.PDF", "compressed") == (
        tmp_path / "Özet Belge_compressed.pdf"
    )


def test_next_available_returns_desired_when_free(tmp_path: Path) -> None:
    desired = tmp_path / "a_compressed.pdf"

    assert next_available_path(desired) == desired
    assert not desired.exists()


def test_next_available_numbers_when_taken(tmp_path: Path) -> None:
    desired = tmp_path / "a_compressed.pdf"
    desired.touch()
    (tmp_path / "a_compressed (1).pdf").touch()

    assert next_available_path(desired) == tmp_path / "a_compressed (2).pdf"


def test_reserve_creates_placeholder_and_never_reuses(tmp_path: Path) -> None:
    desired = tmp_path / "a_compressed.pdf"

    first = reserve_output_path(desired)
    second = reserve_output_path(desired)

    assert first == desired
    assert second == tmp_path / "a_compressed (1).pdf"
    assert first.is_file() and first.stat().st_size == 0
    assert second.is_file()


def test_reserve_does_not_touch_existing_file(tmp_path: Path) -> None:
    desired = tmp_path / "a_compressed.pdf"
    desired.write_bytes(b"existing")

    reserved = reserve_output_path(desired)

    assert reserved != desired
    assert desired.read_bytes() == b"existing"


def test_reserve_in_missing_directory_raises_oserror(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        reserve_output_path(tmp_path / "missing" / "a.pdf")


@pytest.mark.parametrize("reserved_name", ["NUL", "CON.pdf", "aux.pdf", "COM1.pdf", "lpt9.pdf"])
def test_reserve_rejects_windows_reserved_device_names(tmp_path: Path, reserved_name: str) -> None:
    from pdftoolkit.core.errors import PdfWriteError

    with pytest.raises(PdfWriteError):
        reserve_output_path(tmp_path / reserved_name)


def test_hardlink_source_equals_output_writes_compressed_copy_without_touching_original(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    import hashlib
    import os
    import shutil

    from pdftoolkit.core import CompressionPreset, compress_pdf

    src = tmp_path / "report.pdf"
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", src)
    alias = tmp_path / "report_hardlink.pdf"
    try:
        os.link(src, alias)
    except OSError:
        pytest.skip("Filesystem does not support hard links")

    before_hash = hashlib.sha256(src.read_bytes()).hexdigest()
    result = compress_pdf(src, preset=CompressionPreset.HIGH, output=alias)

    assert hashlib.sha256(src.read_bytes()).hexdigest() == before_hash
    assert hashlib.sha256(alias.read_bytes()).hexdigest() == before_hash
    assert result.output_path == tmp_path / "report_compressed.pdf"
    assert result.output_path is not None and result.output_path.is_file()


def test_default_merged_output_path_uses_first_source_dir_or_custom_dir(tmp_path: Path) -> None:
    first = tmp_path / "Chapter 1.PDF"
    custom_dir = tmp_path / "exports"

    assert default_merged_output_path(first) == tmp_path / "Chapter 1_merged.pdf"
    assert default_merged_output_path(first, custom_dir) == custom_dir / "Chapter 1_merged.pdf"

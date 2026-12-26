from pathlib import Path

import pytest

from pdftoolkit.core.paths import (
    default_cleaned_output_path,
    default_edited_output_path,
    default_flattened_output_path,
    default_images_pdf_output_path,
    default_merged_output_path,
    default_numbered_output_path,
    default_output_path,
    default_pdf_image_output_path,
    default_protected_output_path,
    default_split_output_path,
    default_unlocked_output_path,
    default_watermarked_output_path,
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


def test_default_split_output_path_default_dir_custom_dir_and_reserved_names(
    tmp_path: Path,
) -> None:
    from pdftoolkit.core.errors import PdfWriteError

    src = tmp_path / "Rapor 2026.PDF"
    custom_dir = tmp_path / "parcalar"
    custom_dir.mkdir()

    # Default folder (source.parent) and custom folder
    default_target = default_split_output_path(src, "pages_1-3")
    custom_target = default_split_output_path(src, "page_01", custom_dir)
    assert default_target == tmp_path / "Rapor 2026_pages_1-3.pdf"
    assert custom_target == custom_dir / "Rapor 2026_page_01.pdf"

    # Collision numbering via reserve_output_path
    first_reserved = reserve_output_path(custom_target)
    second_reserved = reserve_output_path(custom_target)
    assert first_reserved == custom_dir / "Rapor 2026_page_01.pdf"
    assert second_reserved == custom_dir / "Rapor 2026_page_01 (1).pdf"

    # Reserved Windows device name in output_dir or stem-before-dot is rejected
    for bad_dir_name in ("NUL", "CON.pdf", "aux", "COM1"):
        bad_target = default_split_output_path(src, "page_1", tmp_path / bad_dir_name)
        with pytest.raises(PdfWriteError):
            reserve_output_path(bad_target)

    reserved_stem_target = default_split_output_path(tmp_path / "CON.v1.pdf", "page_1")
    with pytest.raises(PdfWriteError):
        reserve_output_path(reserved_stem_target)


def test_default_edited_output_path_default_dir_custom_dir_and_reserved_names(
    tmp_path: Path,
) -> None:
    from pdftoolkit.core.errors import PdfWriteError

    src = tmp_path / "Sunum Taslağı.PDF"
    custom_dir = tmp_path / "duzenlenen"
    custom_dir.mkdir()

    default_target = default_edited_output_path(src)
    custom_target = default_edited_output_path(src, custom_dir)
    assert default_target == tmp_path / "Sunum Taslağı_edited.pdf"
    assert custom_target == custom_dir / "Sunum Taslağı_edited.pdf"

    # Collision numbering via reserve_output_path
    first_reserved = reserve_output_path(custom_target)
    second_reserved = reserve_output_path(custom_target)
    assert first_reserved == custom_dir / "Sunum Taslağı_edited.pdf"
    assert second_reserved == custom_dir / "Sunum Taslağı_edited (1).pdf"

    # Reserved Windows device names in output_dir or stem-before-dot are rejected
    for bad_dir_name in ("NUL", "CON.pdf", "aux", "LPT1"):
        bad_target = default_edited_output_path(src, tmp_path / bad_dir_name)
        with pytest.raises(PdfWriteError):
            reserve_output_path(bad_target)

    reserved_stem_target = default_edited_output_path(tmp_path / "CON.draft.pdf")
    with pytest.raises(PdfWriteError):
        reserve_output_path(reserved_stem_target)


def test_default_convert_output_paths_and_reserved_names(tmp_path: Path) -> None:
    from pdftoolkit.core.errors import PdfWriteError

    first_img = tmp_path / "Foto 01.JPG"
    custom_dir = tmp_path / "cikti"
    custom_dir.mkdir()

    assert default_images_pdf_output_path(first_img) == tmp_path / "Foto 01_images.pdf"
    assert (
        default_images_pdf_output_path(first_img, custom_dir) == custom_dir / "Foto 01_images.pdf"
    )

    pdf_src = tmp_path / "Belge.PDF"
    assert default_pdf_image_output_path(pdf_src, 1, 9, "PNG") == tmp_path / "Belge_page_01.png"
    assert (
        default_pdf_image_output_path(pdf_src, 7, 120, ".JPG", custom_dir)
        == custom_dir / "Belge_page_007.jpg"
    )

    for bad_dir_name in ("NUL", "CON.pdf", "aux", "COM2"):
        with pytest.raises(PdfWriteError):
            reserve_output_path(default_images_pdf_output_path(first_img, tmp_path / bad_dir_name))
        with pytest.raises(PdfWriteError):
            reserve_output_path(
                default_pdf_image_output_path(pdf_src, 1, 5, "png", tmp_path / bad_dir_name)
            )


def test_default_security_output_paths_and_reserved_names(tmp_path: Path) -> None:
    from pdftoolkit.core.errors import PdfWriteError

    src = tmp_path / "Sozlesme.PDF"
    custom_dir = tmp_path / "guvenli"
    custom_dir.mkdir()

    assert default_protected_output_path(src) == tmp_path / "Sozlesme_protected.pdf"
    assert default_protected_output_path(src, custom_dir) == custom_dir / "Sozlesme_protected.pdf"
    assert default_unlocked_output_path(src) == tmp_path / "Sozlesme_unlocked.pdf"
    assert default_unlocked_output_path(src, custom_dir) == custom_dir / "Sozlesme_unlocked.pdf"
    assert default_cleaned_output_path(src) == tmp_path / "Sozlesme_cleaned.pdf"
    assert default_cleaned_output_path(src, custom_dir) == custom_dir / "Sozlesme_cleaned.pdf"

    for bad_dir_name in ("NUL", "CON.pdf", "aux", "LPT1"):
        for helper in (
            default_protected_output_path,
            default_unlocked_output_path,
            default_cleaned_output_path,
        ):
            with pytest.raises(PdfWriteError):
                reserve_output_path(helper(src, tmp_path / bad_dir_name))


def test_default_watermark_and_numbered_output_paths(tmp_path: Path) -> None:
    from pdftoolkit.core.errors import PdfWriteError

    src = tmp_path / "Teklif.PDF"
    custom_dir = tmp_path / "filigran"
    custom_dir.mkdir()

    assert default_watermarked_output_path(src) == tmp_path / "Teklif_watermarked.pdf"
    assert default_watermarked_output_path(src, custom_dir) == custom_dir / "Teklif_watermarked.pdf"
    assert default_numbered_output_path(src) == tmp_path / "Teklif_numbered.pdf"
    assert default_numbered_output_path(src, custom_dir) == custom_dir / "Teklif_numbered.pdf"

    for bad_dir_name in ("NUL", "CON.pdf", "aux", "COM3"):
        for helper in (default_watermarked_output_path, default_numbered_output_path):
            with pytest.raises(PdfWriteError):
                reserve_output_path(helper(src, tmp_path / bad_dir_name))


def test_default_flattened_output_path_and_reserved_names(tmp_path: Path) -> None:
    from pdftoolkit.core.errors import PdfWriteError

    src = tmp_path / "Form.PDF"
    custom_dir = tmp_path / "duz"
    custom_dir.mkdir()

    assert default_flattened_output_path(src) == tmp_path / "Form_flattened.pdf"
    assert default_flattened_output_path(src, custom_dir) == custom_dir / "Form_flattened.pdf"

    first = reserve_output_path(default_flattened_output_path(src, custom_dir))
    second = reserve_output_path(default_flattened_output_path(src, custom_dir))
    assert first == custom_dir / "Form_flattened.pdf"
    assert second == custom_dir / "Form_flattened (1).pdf"

    for bad_dir_name in ("NUL", "CON.pdf", "aux", "LPT2"):
        with pytest.raises(PdfWriteError):
            reserve_output_path(default_flattened_output_path(src, tmp_path / bad_dir_name))

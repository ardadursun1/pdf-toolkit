"""Unit tests for target-size compression (compress_to_target_size) and batch compression."""

import hashlib
import os
import shutil
from pathlib import Path

import pikepdf
import pytest

from pdftoolkit.core import (
    CancelledError,
    CompressionPreset,
    CorruptedPdfError,
    EncryptedPdfError,
    InsufficientFilesError,
    InvalidTargetSizeError,
    PdfNotFoundError,
    PdfWriteError,
    compress_batch,
    compress_pdf,
    compress_to_target_size,
    get_pdf_info,
)
from pdftoolkit.core.compress import (
    MAX_TARGET_SIZE_ATTEMPTS,
    MIN_TARGET_DPI,
    MIN_TARGET_JPEG_QUALITY,
    TARGET_SIZE_CANDIDATES,
)


def _make_already_optimized_pdf(fixtures_dir: Path, dst: Path) -> Path:
    with pikepdf.open(fixtures_dir / "text_3_pages.pdf") as pdf:
        pdf.remove_unreferenced_resources()
        pdf.save(
            dst,
            compress_streams=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
        )
    return dst


# --- 1. compress_to_target_size validation & error isolation -----------------------


@pytest.mark.parametrize("bad_target", [0, -1, -100, True, False, 1.5, "50000", None])
def test_target_size_rejects_invalid_target_bytes_before_opening_file(
    bad_target: object, tmp_path: Path
) -> None:
    missing = tmp_path / "does_not_exist.pdf"

    with pytest.raises(InvalidTargetSizeError):
        compress_to_target_size(missing, bad_target)  # type: ignore[arg-type]

    assert list(tmp_path.iterdir()) == []


def test_target_size_source_and_output_errors_leave_no_temp_files(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    with pytest.raises(PdfNotFoundError):
        compress_to_target_size(tmp_path / "missing.pdf", 50_000, output=tmp_path / "a.pdf")

    with pytest.raises(EncryptedPdfError):
        compress_to_target_size(fixtures_dir / "encrypted.pdf", 50_000, output=tmp_path / "b.pdf")

    with pytest.raises(CorruptedPdfError):
        compress_to_target_size(fixtures_dir / "corrupted.pdf", 50_000, output=tmp_path / "c.pdf")

    with pytest.raises(PdfWriteError):
        compress_to_target_size(
            fixtures_dir / "image_large_rgb.pdf",
            50_000,
            output=tmp_path / "CON.pdf",
        )

    with pytest.raises(PdfWriteError):
        compress_to_target_size(
            fixtures_dir / "image_large_rgb.pdf",
            50_000,
            output=tmp_path / "missing_dir" / "out.pdf",
        )

    assert list(tmp_path.iterdir()) == []


# --- 2. Already under target -------------------------------------------------------


def test_target_size_already_under_target_skips_without_writing_any_file(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    src = tmp_path / "doc.pdf"
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", src)
    orig_size = src.stat().st_size

    progress_events: list[tuple[int, int]] = []
    res = compress_to_target_size(
        src,
        orig_size,
        output=tmp_path / "should_not_exist.pdf",
        progress=lambda d, t: progress_events.append((d, t)),
    )

    assert res.already_under_target is True
    assert res.target_met is True
    assert res.attempts == 0
    assert res.chosen_dpi is None
    assert res.chosen_quality is None
    assert res.result.already_optimized is True
    assert res.result.skipped is True
    assert res.result.output_path is None
    assert res.result.compressed_size == orig_size
    assert progress_events[-1] == (100, 100)
    # Only the copied source file exists in tmp_path
    assert list(tmp_path.iterdir()) == [src]


# --- 3. Meeting target, highest-quality selection & attempt bound ------------------


def test_target_size_meets_target_picks_highest_fitting_quality_and_cleans_staging(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    src = fixtures_dir / "image_large_rgb.pdf"

    low_res = compress_pdf(src, preset=CompressionPreset.LOW, output=tmp_path / "ref_low.pdf")
    high_res = compress_pdf(src, preset=CompressionPreset.HIGH, output=tmp_path / "ref_high.pdf")
    assert high_res.compressed_size < low_res.compressed_size < low_res.original_size

    # Pick a target between HIGH (100 DPI / Q60) and LOW (200 DPI / Q85)
    mid_target = (low_res.compressed_size + high_res.compressed_size) // 2
    out_dir = tmp_path / "work"
    out_dir.mkdir()
    out_path = out_dir / "targeted.pdf"

    progress_events: list[tuple[int, int]] = []
    res = compress_to_target_size(
        src,
        mid_target,
        output=out_path,
        progress=lambda d, t: progress_events.append((d, t)),
    )

    assert res.target_met is True
    assert res.already_under_target is False
    assert 1 <= res.attempts <= MAX_TARGET_SIZE_ATTEMPTS
    assert res.result.output_path == out_path
    assert out_path.is_file()
    assert res.result.compressed_size == out_path.stat().st_size
    assert res.result.compressed_size <= mid_target
    assert not res.result.skipped

    assert res.chosen_dpi is not None and res.chosen_quality is not None
    assert (res.chosen_dpi, res.chosen_quality) in TARGET_SIZE_CANDIDATES
    assert res.chosen_dpi >= 100 > MIN_TARGET_DPI
    assert res.chosen_quality >= 60 > MIN_TARGET_JPEG_QUALITY

    # Output PDF is valid and all staging .tmp files were cleaned up
    assert get_pdf_info(out_path).page_count == 1
    assert list(out_dir.iterdir()) == [out_path]

    # Progress must be monotonically non-decreasing and end at 100%
    dones = [d for d, _ in progress_events]
    assert dones == sorted(dones)
    assert progress_events[0][0] == 0
    assert progress_events[-1] == (100, 100)

    # Also verify generous target (< original_size, >= LOW) picks top candidate (200, 85)
    top_out = out_dir / "top_quality.pdf"
    top_res = compress_to_target_size(src, low_res.compressed_size, output=top_out)
    assert top_res.target_met is True
    assert (top_res.chosen_dpi, top_res.chosen_quality) == (200, 85)
    assert 1 <= top_res.attempts <= MAX_TARGET_SIZE_ATTEMPTS


# --- 4. Unreachable tiny target respects quality floor -----------------------------


def test_target_size_unreachable_floor_saves_best_effort_or_skips_if_not_smaller(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    # A) Compressible image PDF with impossible 100-byte target -> best effort at 72 DPI / Q45
    img_dir = tmp_path / "img_case"
    img_dir.mkdir()
    img_out = img_dir / "best_effort.pdf"

    res = compress_to_target_size(
        fixtures_dir / "image_large_rgb.pdf",
        100,
        output=img_out,
    )

    assert res.target_met is False
    assert res.already_under_target is False
    assert 1 <= res.attempts <= MAX_TARGET_SIZE_ATTEMPTS
    assert res.chosen_dpi == MIN_TARGET_DPI == 72
    assert res.chosen_quality == MIN_TARGET_JPEG_QUALITY == 45
    assert res.result.output_path == img_out
    assert img_out.is_file()
    assert res.result.compressed_size < res.result.original_size
    assert get_pdf_info(img_out).page_count == 1
    assert list(img_dir.iterdir()) == [img_out]

    # B) Already-optimized text PDF with 100-byte target -> skipped without writing a copy
    opt_dir = tmp_path / "opt_case"
    opt_dir.mkdir()
    opt_src = _make_already_optimized_pdf(fixtures_dir, tmp_path / "already_opt.pdf")

    opt_res = compress_to_target_size(opt_src, 100, output=opt_dir / "should_skip.pdf")

    assert opt_res.target_met is False
    assert opt_res.already_under_target is False
    assert 1 <= opt_res.attempts <= MAX_TARGET_SIZE_ATTEMPTS
    assert opt_res.chosen_dpi is None
    assert opt_res.chosen_quality is None
    assert opt_res.result.skipped is True
    assert opt_res.result.output_path is None
    assert list(opt_dir.iterdir()) == []


# --- 5. Source protection, collision numbering, cancellation & interrupt -----------


def test_target_size_protects_source_handles_collisions_and_cleans_up_on_cancel(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    work = tmp_path / "protect"
    work.mkdir()
    src = work / "report.pdf"
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", src)
    src_hash = hashlib.sha256(src.read_bytes()).hexdigest()

    # output == src redirects safely to report_compressed.pdf
    first = compress_to_target_size(src, 120_000, output=src)
    assert hashlib.sha256(src.read_bytes()).hexdigest() == src_hash
    assert first.result.output_path == work / "report_compressed.pdf"
    assert first.result.output_path.is_file()
    first_bytes = first.result.output_path.read_bytes()

    # Running again without output argument numbers collision as report_compressed (1).pdf
    second = compress_to_target_size(src, 120_000)
    assert second.result.output_path == work / "report_compressed (1).pdf"
    assert second.result.output_path.is_file()
    assert (work / "report_compressed.pdf").read_bytes() == first_bytes

    # Hardlink to source is also recognized as samefile and never overwritten
    hardlink = work / "report_link.pdf"
    try:
        os.link(src, hardlink)
    except OSError:
        pass
    else:
        linked = compress_to_target_size(src, 120_000, output=hardlink)
        assert hashlib.sha256(src.read_bytes()).hexdigest() == src_hash
        assert linked.result.output_path == work / "report_compressed (2).pdf"

    # Cancellation during binary search cleans up all staged .tmp files
    cancel_dir = tmp_path / "cancel_case"
    cancel_dir.mkdir()
    progress_calls = 0

    def on_progress(_done: int, _total: int) -> None:
        nonlocal progress_calls
        progress_calls += 1

    with pytest.raises(CancelledError):
        compress_to_target_size(
            fixtures_dir / "image_multipage.pdf",
            80_000,
            output=cancel_dir / "aborted.pdf",
            progress=on_progress,
            is_cancelled=lambda: progress_calls >= 3,
        )
    assert list(cancel_dir.iterdir()) == []

    # KeyboardInterrupt during search also cleans up all staged .tmp files
    kb_calls = 0

    def raise_kb() -> bool:
        nonlocal kb_calls
        kb_calls += 1
        if kb_calls >= 5:
            raise KeyboardInterrupt
        return False

    with pytest.raises(KeyboardInterrupt):
        compress_to_target_size(
            fixtures_dir / "image_multipage.pdf",
            80_000,
            output=cancel_dir / "kb_aborted.pdf",
            is_cancelled=raise_kb,
        )
    assert list(cancel_dir.iterdir()) == []


# --- 6. compress_batch standard preset/level and target_bytes workflows ------------


def test_compress_batch_preset_and_target_size_modes(fixtures_dir: Path, tmp_path: Path) -> None:
    in_dir = tmp_path / "inputs"
    in_dir.mkdir()
    f1 = in_dir / "one.pdf"
    f2 = in_dir / "two.pdf"
    f3_opt = _make_already_optimized_pdf(fixtures_dir, in_dir / "three_opt.pdf")
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", f1)
    shutil.copy2(fixtures_dir / "image_jpeg_mixed.pdf", f2)

    # A) Standard preset/level mode into custom output_dir
    out_preset = tmp_path / "out_preset"
    out_preset.mkdir()
    events_a: list[tuple[int, int]] = []
    batch_a = compress_batch(
        [f1, f2, f3_opt],
        level=CompressionPreset.HIGH,
        output_dir=out_preset,
        progress=lambda d, t: events_a.append((d, t)),
    )

    assert batch_a.total_files == 3
    assert batch_a.succeeded_count == 2
    assert batch_a.skipped_count == 1
    assert batch_a.failed_count == 0
    assert batch_a.items[0].succeeded and batch_a.items[0].status == "succeeded"
    assert batch_a.items[1].succeeded and batch_a.items[1].status == "succeeded"
    assert batch_a.items[2].skipped and batch_a.items[2].status == "skipped"
    assert batch_a.total_original_size == (
        f1.stat().st_size + f2.stat().st_size + f3_opt.stat().st_size
    )
    assert batch_a.total_compressed_size < batch_a.total_original_size
    assert batch_a.savings_percent > 0.0
    assert (out_preset / "one_compressed.pdf").is_file()
    assert (out_preset / "two_compressed.pdf").is_file()
    assert not (out_preset / "three_opt_compressed.pdf").exists()
    assert [d for d, _ in events_a] == sorted(d for d, _ in events_a)
    assert events_a[-1] == (300, 300)

    # B) Target-size batch mode (f1 & f2 > target_limit; f3_opt <= target_limit -> skipped)
    out_target = tmp_path / "out_target"
    out_target.mkdir()
    target_limit = 45_000
    assert f1.stat().st_size > target_limit
    assert f2.stat().st_size > target_limit
    assert f3_opt.stat().st_size <= target_limit
    batch_b = compress_batch(
        [f1, f2, f3_opt],
        target_bytes=target_limit,
        output_dir=out_target,
    )

    assert batch_b.total_files == 3
    assert batch_b.succeeded_count == 2
    assert batch_b.skipped_count == 1
    assert batch_b.failed_count == 0
    for item in batch_b.items[:2]:
        assert item.succeeded
        assert item.target_result is not None
        assert item.target_result.target_met is True
        assert item.result is not None
        assert item.result.compressed_size <= target_limit
        assert item.result.output_path is not None and item.result.output_path.is_file()
    assert batch_b.items[2].skipped
    assert batch_b.items[2].target_result is not None
    assert batch_b.items[2].target_result.already_under_target is True


# --- 7. compress_batch error isolation & same-filename collision safety ------------


def test_compress_batch_isolates_per_file_errors_and_numbers_duplicate_names(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    dir_a = tmp_path / "dept_a"
    dir_b = tmp_path / "dept_b"
    out_dir = tmp_path / "shared_out"
    dir_a.mkdir()
    dir_b.mkdir()
    out_dir.mkdir()

    valid_1 = dir_a / "report.pdf"
    valid_2 = dir_b / "report.pdf"
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", valid_1)
    shutil.copy2(fixtures_dir / "image_jpeg_mixed.pdf", valid_2)
    hash_1 = hashlib.sha256(valid_1.read_bytes()).hexdigest()
    hash_2 = hashlib.sha256(valid_2.read_bytes()).hexdigest()

    batch = compress_batch(
        [
            valid_1,
            fixtures_dir / "corrupted.pdf",
            fixtures_dir / "encrypted.pdf",
            valid_2,
        ],
        preset=CompressionPreset.MEDIUM,
        output_dir=out_dir,
    )

    assert batch.total_files == 4
    assert batch.succeeded_count == 2
    assert batch.skipped_count == 0
    assert batch.failed_count == 2

    assert batch.items[0].succeeded
    assert batch.items[0].result is not None
    assert batch.items[0].result.output_path == out_dir / "report_compressed.pdf"

    assert batch.items[1].failed and batch.items[1].status == "failed"
    assert isinstance(batch.items[1].error, CorruptedPdfError)
    assert batch.items[1].error_message

    assert batch.items[2].failed and batch.items[2].status == "failed"
    assert isinstance(batch.items[2].error, EncryptedPdfError)
    assert batch.items[2].error_message

    assert batch.items[3].succeeded
    assert batch.items[3].result is not None
    assert batch.items[3].result.output_path == out_dir / "report_compressed (1).pdf"

    # Both outputs exist, have distinct sizes/contents, no .tmp leftovers, sources untouched
    assert (out_dir / "report_compressed.pdf").is_file()
    assert (out_dir / "report_compressed (1).pdf").is_file()
    assert [p for p in out_dir.iterdir() if p.suffix == ".tmp"] == []
    assert hashlib.sha256(valid_1.read_bytes()).hexdigest() == hash_1
    assert hashlib.sha256(valid_2.read_bytes()).hexdigest() == hash_2


# --- 8. compress_batch validation & mid-batch cancellation -------------------------


def test_compress_batch_validation_and_mid_batch_cancellation_preserves_completed_files(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    with pytest.raises(InsufficientFilesError):
        compress_batch([])

    with pytest.raises(InvalidTargetSizeError):
        compress_batch([fixtures_dir / "image_large_rgb.pdf"], target_bytes=0)

    with pytest.raises(PdfWriteError):
        compress_batch(
            [fixtures_dir / "image_large_rgb.pdf"],
            output_dir=tmp_path / "nonexistent_output_dir",
        )

    out_dir = tmp_path / "batch_cancel_out"
    out_dir.mkdir()
    f1 = tmp_path / "first_doc.pdf"
    f2 = tmp_path / "second_doc.pdf"
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", f1)
    shutil.copy2(fixtures_dir / "image_multipage.pdf", f2)

    # Cancel once progress crosses into the 2nd file (done > 100 out of 200)
    should_cancel = False

    def track_progress(done: int, _total: int) -> None:
        nonlocal should_cancel
        if done > 100:
            should_cancel = True

    with pytest.raises(CancelledError):
        compress_batch(
            [f1, f2],
            preset=CompressionPreset.MEDIUM,
            output_dir=out_dir,
            progress=track_progress,
            is_cancelled=lambda: should_cancel,
        )

    # 1st file output is preserved and valid; 2nd file left zero partial or .tmp artifacts
    first_out = out_dir / "first_doc_compressed.pdf"
    assert first_out.is_file()
    assert get_pdf_info(first_out).page_count == 1
    assert list(out_dir.iterdir()) == [first_out]

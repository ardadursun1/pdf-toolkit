"""Unit tests for pure-Python PDF merging (`pdftoolkit.core.merge`)."""

import hashlib
import os
import shutil
from pathlib import Path

import pikepdf
import pytest

import pdftoolkit.core._io as io_mod
from pdftoolkit.core import (
    CancelledError,
    CorruptedPdfError,
    EncryptedPdfError,
    InsufficientFilesError,
    MergeResult,
    PdfNotFoundError,
    PdfToolkitError,
    PdfWriteError,
    get_pdf_info,
    merge_pdfs,
)


def _make_labeled_pdf(
    path: Path,
    labels: list[str],
    *,
    mediabox: list[int] | None = None,
) -> Path:
    """Create a small valid PDF where each page contains a distinct text marker and MediaBox."""
    box = mediabox or [0, 0, 595, 842]
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
        )
    )
    for label in labels:
        content = f"BT /F1 18 Tf 72 720 Td ({label}) Tj ET".encode()
        pdf.pages.append(
            pikepdf.Page(
                pikepdf.Dictionary(
                    Type=pikepdf.Name.Page,
                    MediaBox=box,
                    Resources=pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font)),
                    Contents=pdf.make_stream(content),
                )
            )
        )
    pdf.save(path)
    return path


def test_merge_two_and_three_pdfs_preserves_exact_page_order_and_metadata(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    doc_a = _make_labeled_pdf(
        tmp_path / "a.pdf", ["DOC_A_P1", "DOC_A_P2"], mediabox=[0, 0, 400, 600]
    )
    doc_b = _make_labeled_pdf(tmp_path / "b.pdf", ["DOC_B_P1"], mediabox=[0, 0, 612, 792])
    doc_c = _make_labeled_pdf(
        tmp_path / "c.pdf",
        ["DOC_C_P1", "DOC_C_P2", "DOC_C_P3"],
        mediabox=[0, 0, 595, 842],
    )

    # 2-file merge
    two_out = tmp_path / "two.pdf"
    res_two = merge_pdfs([doc_a, doc_b], output=two_out)
    assert isinstance(res_two, MergeResult)
    assert res_two.source_paths == (doc_a, doc_b)
    assert res_two.output_path == two_out
    assert res_two.input_count == 2
    assert res_two.total_pages == 3
    assert res_two.output_size == two_out.stat().st_size > 0

    # 3-file merge verifying exact page order, text markers, and per-page MediaBox
    three_out = tmp_path / "three.pdf"
    res_three = merge_pdfs([doc_c, doc_a, doc_b], output=three_out)
    assert res_three.input_count == 3
    assert res_three.total_pages == 6
    assert res_three.output_size == three_out.stat().st_size > 0
    assert get_pdf_info(three_out).page_count == 6

    expected_markers = [
        (b"DOC_C_P1", [0, 0, 595, 842]),
        (b"DOC_C_P2", [0, 0, 595, 842]),
        (b"DOC_C_P3", [0, 0, 595, 842]),
        (b"DOC_A_P1", [0, 0, 400, 600]),
        (b"DOC_A_P2", [0, 0, 400, 600]),
        (b"DOC_B_P1", [0, 0, 612, 792]),
    ]
    with pikepdf.open(three_out) as merged:
        assert len(merged.pages) == 6
        for idx, (marker, expected_box) in enumerate(expected_markers):
            page = merged.pages[idx]
            assert marker in page.Contents.read_bytes()
            assert [int(v) for v in page.MediaBox] == expected_box

    # Also verify merging real image + text fixtures
    fx_out = tmp_path / "fixtures_merged.pdf"
    res_fx = merge_pdfs(
        [
            fixtures_dir / "text_3_pages.pdf",
            fixtures_dir / "image_large_rgb.pdf",
            fixtures_dir / "image_shared_2_pages.pdf",
        ],
        output=fx_out,
    )
    assert res_fx.total_pages == 6
    assert get_pdf_info(fx_out).page_count == 6


def test_merge_same_file_multiple_times_doubles_pages_and_keeps_source_untouched(
    tmp_path: Path,
) -> None:
    src = _make_labeled_pdf(tmp_path / "repeat.pdf", ["P1_MARKER", "P2_MARKER"])
    before_hash = hashlib.sha256(src.read_bytes()).hexdigest()

    result = merge_pdfs([src, src])

    assert hashlib.sha256(src.read_bytes()).hexdigest() == before_hash
    assert result.output_path == tmp_path / "repeat_merged.pdf"
    assert result.input_count == 2
    assert result.total_pages == 4
    with pikepdf.open(result.output_path) as merged:
        assert len(merged.pages) == 4
        assert b"P1_MARKER" in merged.pages[0].Contents.read_bytes()
        assert b"P2_MARKER" in merged.pages[1].Contents.read_bytes()
        assert b"P1_MARKER" in merged.pages[2].Contents.read_bytes()
        assert b"P2_MARKER" in merged.pages[3].Contents.read_bytes()


def test_default_output_naming_and_collision_numbering(tmp_path: Path) -> None:
    first = _make_labeled_pdf(tmp_path / "invoice.pdf", ["INV_1"])
    second = _make_labeled_pdf(tmp_path / "appendix.pdf", ["APP_1"])

    res1 = merge_pdfs([first, second])
    assert res1.output_path == tmp_path / "invoice_merged.pdf"
    first_merged_bytes = res1.output_path.read_bytes()

    # Second merge with the same default target must number instead of overwriting
    res2 = merge_pdfs([first, second])
    assert res2.output_path == tmp_path / "invoice_merged (1).pdf"
    assert (tmp_path / "invoice_merged.pdf").read_bytes() == first_merged_bytes


def test_never_overwrites_any_input_file_including_second_source_case_or_hardlink(
    tmp_path: Path,
) -> None:
    first = _make_labeled_pdf(tmp_path / "first.pdf", ["FIRST"])
    second = _make_labeled_pdf(tmp_path / "second.pdf", ["SECOND"])
    first_hash = hashlib.sha256(first.read_bytes()).hexdigest()
    second_hash = hashlib.sha256(second.read_bytes()).hexdigest()

    # 1) output == first input
    res_first = merge_pdfs([first, second], output=first)
    assert res_first.output_path == tmp_path / "first_merged.pdf"
    assert hashlib.sha256(first.read_bytes()).hexdigest() == first_hash

    # 2) output == second input (and case-different variant on case-insensitive FS)
    res_second = merge_pdfs([first, second], output=tmp_path / "SECOND.PDF")
    assert res_second.output_path != first
    assert res_second.output_path != second
    assert hashlib.sha256(second.read_bytes()).hexdigest() == second_hash

    # 3) output == hardlink to second input
    alias = tmp_path / "second_alias.pdf"
    try:
        os.link(second, alias)
    except OSError:
        pytest.skip("Filesystem does not support hard links")

    res_hl = merge_pdfs([first, second], output=alias)
    assert res_hl.output_path == tmp_path / "second_alias_merged.pdf"
    assert hashlib.sha256(second.read_bytes()).hexdigest() == second_hash
    assert hashlib.sha256(alias.read_bytes()).hexdigest() == second_hash


@pytest.mark.parametrize("reserved_name", ["NUL", "CON.pdf", "aux.pdf", "COM1.pdf"])
def test_merge_rejects_windows_reserved_output_names(tmp_path: Path, reserved_name: str) -> None:
    first = _make_labeled_pdf(tmp_path / "a.pdf", ["A"])
    second = _make_labeled_pdf(tmp_path / "b.pdf", ["B"])

    with pytest.raises(PdfWriteError):
        merge_pdfs([first, second], output=tmp_path / reserved_name)


def test_error_isolation_and_temp_cleanup_on_invalid_inputs(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    valid = _make_labeled_pdf(tmp_path / "valid.pdf", ["OK"])
    out_dir = tmp_path / "clean_out"
    out_dir.mkdir()

    # 0 files -> InsufficientFilesError (subclass of PdfToolkitError)
    with pytest.raises(InsufficientFilesError) as exc0:
        merge_pdfs([], output=out_dir / "zero.pdf")
    assert isinstance(exc0.value, PdfToolkitError)

    # 1 file -> InsufficientFilesError
    with pytest.raises(InsufficientFilesError) as exc1:
        merge_pdfs([valid], output=out_dir / "one.pdf")
    assert exc1.value.path == valid

    # Missing file -> PdfNotFoundError
    with pytest.raises(PdfNotFoundError):
        merge_pdfs([valid, tmp_path / "missing.pdf"], output=out_dir / "missing_out.pdf")

    # Password-protected PDF -> EncryptedPdfError
    with pytest.raises(EncryptedPdfError):
        merge_pdfs([valid, fixtures_dir / "encrypted.pdf"], output=out_dir / "enc_out.pdf")

    # Corrupted PDF -> CorruptedPdfError
    with pytest.raises(CorruptedPdfError):
        merge_pdfs([valid, fixtures_dir / "corrupted.pdf"], output=out_dir / "corrupt_out.pdf")

    # Nonexistent output directory -> PdfWriteError
    with pytest.raises(PdfWriteError):
        merge_pdfs([valid, valid], output=tmp_path / "no_such_dir" / "out.pdf")

    # Target directory must contain zero leftover .tmp or 0-byte placeholder files
    assert list(out_dir.iterdir()) == []


def test_progress_reporting_cancellation_and_keyboard_interrupt_cleanup(tmp_path: Path) -> None:
    a = _make_labeled_pdf(tmp_path / "a.pdf", ["A"])
    b = _make_labeled_pdf(tmp_path / "b.pdf", ["B"])
    c = _make_labeled_pdf(tmp_path / "c.pdf", ["C"])
    out_dir = tmp_path / "work"
    out_dir.mkdir()

    # 1) Normal run reports (0, 4), (1, 4), (2, 4), (3, 4), (4, 4)
    progress_events: list[tuple[int, int]] = []
    res = merge_pdfs(
        [a, b, c],
        output=out_dir / "ok.pdf",
        progress=lambda done, total: progress_events.append((done, total)),
    )
    assert res.total_pages == 3
    assert progress_events == [(0, 4), (1, 4), (2, 4), (3, 4), (4, 4)]

    # 2) Mid-merge cancellation raises CancelledError and leaves no temp/output files
    cancel_dir = tmp_path / "cancelled"
    cancel_dir.mkdir()
    seen: list[tuple[int, int]] = []
    with pytest.raises(CancelledError):
        merge_pdfs(
            [a, b, c],
            output=cancel_dir / "aborted.pdf",
            progress=lambda done, total: seen.append((done, total)),
            is_cancelled=lambda: len(seen) >= 2,
        )
    assert list(cancel_dir.iterdir()) == []

    # 3) KeyboardInterrupt mid-merge also cleans up .tmp
    kb_dir = tmp_path / "kb"
    kb_dir.mkdir()
    checks = 0

    def raise_interrupt() -> bool:
        nonlocal checks
        checks += 1
        if checks >= 3:
            raise KeyboardInterrupt
        return False

    with pytest.raises(KeyboardInterrupt):
        merge_pdfs([a, b, c], output=kb_dir / "interrupted.pdf", is_cancelled=raise_interrupt)
    assert list(kb_dir.iterdir()) == []


def test_merge_propagates_document_integrity_flags_and_preserves_pdfa1_streams(
    tmp_path: Path,
) -> None:
    plain = _make_labeled_pdf(tmp_path / "plain.pdf", ["PLAIN"])

    # 1) Digitally signed source
    signed_path = tmp_path / "signed.pdf"
    with pikepdf.open(plain) as pdf:
        sig_val = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Sig,
                Filter=pikepdf.Name("/Adobe.PPKLite"),
                SubFilter=pikepdf.Name("/adbe.pkcs7.detached"),
                ByteRange=[0, 100, 200, 300],
                Contents=pikepdf.String("sig"),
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
        pdf.save(signed_path)

    res_sig = merge_pdfs([plain, signed_path], output=tmp_path / "out_sig.pdf")
    assert res_sig.has_digital_signature is True
    assert res_sig.encryption_removed is False
    assert res_sig.is_pdfa is False

    # 2) Owner-password restricted source (empty user password)
    owner_path = tmp_path / "owner.pdf"
    with pikepdf.open(plain) as pdf:
        perms = pikepdf.Permissions(extract=False, modify_other=False)
        pdf.save(
            owner_path,
            encryption=pikepdf.Encryption(user="", owner="owner-pass", allow=perms),
        )

    res_enc = merge_pdfs([owner_path, plain], output=tmp_path / "out_enc.pdf")
    assert res_enc.encryption_removed is True
    assert res_enc.has_digital_signature is False
    with pikepdf.open(res_enc.output_path) as out_pdf:
        assert not out_pdf.is_encrypted

    # 3) PDF/A-1 source -> is_pdfa=True and no /ObjStm generated in merged output
    pdfa1_path = tmp_path / "pdfa1.pdf"
    with pikepdf.open(plain) as pdf:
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
        pdf.save(pdfa1_path, object_stream_mode=pikepdf.ObjectStreamMode.disable)

    res_pdfa = merge_pdfs([plain, pdfa1_path], output=tmp_path / "out_pdfa1.pdf")
    assert res_pdfa.is_pdfa is True
    with pikepdf.open(res_pdfa.output_path) as out_pdf:
        has_objstm = any(
            isinstance(obj, pikepdf.Stream) and obj.get("/Type") == pikepdf.Name("/ObjStm")
            for obj in out_pdf.objects
        )
        assert not has_objstm


def test_permission_error_retries_then_succeeds_and_cleans_up_on_exhaustion(
    fixtures_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = tmp_path / "a.pdf"
    b = tmp_path / "b.pdf"
    shutil.copy2(fixtures_dir / "text_3_pages.pdf", a)
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", b)

    sleeps: list[float] = []
    monkeypatch.setattr(io_mod.time, "sleep", lambda delay: sleeps.append(delay))

    # 1) Transient PermissionError twice -> succeeds on 3rd attempt
    orig_replace = io_mod.replace_file
    attempts = 0

    def flaky_replace(src: Path, dst: Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            raise PermissionError("transient Windows file lock")
        orig_replace(src, dst)

    monkeypatch.setattr(io_mod, "replace_file", flaky_replace)

    ok_out = tmp_path / "retry_merged.pdf"
    res = merge_pdfs([a, b], output=ok_out)
    assert attempts == 3
    assert sleeps == [0.05, 0.1]
    assert res.output_path == ok_out
    assert res.total_pages == 4
    assert [p for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []

    # 2) Persistent PermissionError -> 5 attempts total, PdfWriteError, zero leftover files
    sleeps.clear()
    fail_dir = tmp_path / "locked_dir"
    fail_dir.mkdir()
    fail_attempts = 0

    def always_locked(_src: Path, _dst: Path) -> None:
        nonlocal fail_attempts
        fail_attempts += 1
        raise PermissionError("permanently locked")

    monkeypatch.setattr(io_mod, "replace_file", always_locked)

    with pytest.raises(PdfWriteError):
        merge_pdfs([a, b], output=fail_dir / "never.pdf")

    assert fail_attempts == 5
    assert sleeps == [0.05, 0.1, 0.2, 0.4]
    assert list(fail_dir.iterdir()) == []

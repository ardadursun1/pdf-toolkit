"""Unit tests for pure-Python PDF splitting (`pdftoolkit.core.split`)."""

import hashlib
from pathlib import Path

import pikepdf
import pytest

import pdftoolkit.core._io as io_mod
from pdftoolkit.core import (
    CancelledError,
    CorruptedPdfError,
    EncryptedPdfError,
    InvalidPageRangeError,
    PdfNotFoundError,
    PdfToolkitError,
    PdfWriteError,
    SplitMode,
    SplitResult,
    get_pdf_info,
    parse_page_ranges,
    split_pdf,
)


def _make_distinct_pages_pdf(path: Path, page_count: int) -> Path:
    """Create a multi-page PDF where page ``i`` (1-based) has unique text and width."""
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
        )
    )
    for page_num in range(1, page_count + 1):
        width = 400 + page_num * 20
        content = f"BT /F1 16 Tf 50 700 Td (SPLIT_PAGE_{page_num}_MARKER) Tj ET".encode()
        pdf.pages.append(
            pikepdf.Page(
                pikepdf.Dictionary(
                    Type=pikepdf.Name.Page,
                    MediaBox=[0, 0, width, 800],
                    Resources=pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font)),
                    Contents=pdf.make_stream(content),
                )
            )
        )
    pdf.save(path)
    return path


def _assert_pdf_pages_match(pdf_path: Path, expected_pages_1based: list[int]) -> None:
    """Assert that ``pdf_path`` contains the exact markers and MediaBox widths in order."""
    with pikepdf.open(pdf_path) as pdf:
        assert len(pdf.pages) == len(expected_pages_1based)
        for idx, page_num in enumerate(expected_pages_1based):
            page = pdf.pages[idx]
            marker = f"SPLIT_PAGE_{page_num}_MARKER".encode()
            assert marker in page.Contents.read_bytes()
            assert [int(v) for v in page.MediaBox] == [0, 0, 400 + page_num * 20, 800]


# --- 1. parse_page_ranges unit tests --------------------------------------------


def test_parse_page_ranges_valid_specifications() -> None:
    assert parse_page_ranges("1-3, 5, 8-10", 10) == ((1, 3), (5, 5), (8, 10))
    assert parse_page_ranges("  1 - 3 ,  5 , 8 - 10  ", 12) == ((1, 3), (5, 5), (8, 10))
    assert parse_page_ranges("5, 1-2", 5) == ((5, 5), (1, 2))
    assert parse_page_ranges("1", 1) == ((1, 1),)
    assert parse_page_ranges("4-4, 2-3, 2", 4) == ((4, 4), (2, 3), (2, 2))


@pytest.mark.parametrize(
    ("spec", "total_pages"),
    [
        ("", 10),
        ("   ", 10),
        ("1,,3", 10),
        (",1-2", 10),
        ("1-2,", 10),
        ("1-", 10),
        ("-3", 10),
        ("-", 10),
        ("0", 10),
        ("0-3", 10),
        ("1-99", 10),
        ("11", 10),
        ("5-2", 10),
        ("1-2-3", 10),
        ("abc", 10),
        ("1-a", 10),
        ("+2", 10),
        ("1.5", 10),
        ("1", 0),
    ],
)
def test_parse_page_ranges_invalid_specifications_raise(spec: str, total_pages: int) -> None:
    with pytest.raises(InvalidPageRangeError) as exc_info:
        parse_page_ranges(spec, total_pages)
    assert isinstance(exc_info.value, PdfToolkitError)


# --- 2. End-to-end tests for RANGES, EVERY_PAGE, and EVERY_N_PAGES --------------


def test_split_ranges_mode_end_to_end_and_preserves_images(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    src = _make_distinct_pages_pdf(tmp_path / "book.pdf", 5)
    src_hash = hashlib.sha256(src.read_bytes()).hexdigest()
    out_dir = tmp_path / "ranges_out"
    out_dir.mkdir()

    result = split_pdf(src, SplitMode.RANGES, output_dir=out_dir, page_ranges="1-2, 4")

    assert isinstance(result, SplitResult)
    assert result.source_path == src
    assert result.output_dir == out_dir
    assert result.mode is SplitMode.RANGES
    assert result.source_pages == 5
    assert result.output_count == 2
    assert result.output_paths == (
        out_dir / "book_pages_1-2.pdf",
        out_dir / "book_page_4.pdf",
    )
    assert result.total_output_size == sum(p.stat().st_size for p in result.output_paths)
    assert hashlib.sha256(src.read_bytes()).hexdigest() == src_hash

    _assert_pdf_pages_match(result.output_paths[0], [1, 2])
    _assert_pdf_pages_match(result.output_paths[1], [4])

    # Reverse user order ("5, 1-2") produces files in the requested order
    rev_dir = tmp_path / "rev_out"
    rev_dir.mkdir()
    rev_res = split_pdf(src, SplitMode.RANGES, output_dir=rev_dir, page_ranges="5, 1-2")
    assert rev_res.output_paths == (
        rev_dir / "book_page_5.pdf",
        rev_dir / "book_pages_1-2.pdf",
    )
    _assert_pdf_pages_match(rev_res.output_paths[0], [5])
    _assert_pdf_pages_match(rev_res.output_paths[1], [1, 2])

    # Image XObject fixture preserves image streams when split
    img_out_dir = tmp_path / "img_split"
    img_out_dir.mkdir()
    img_src = fixtures_dir / "image_shared_2_pages.pdf"
    img_res = split_pdf(img_src, SplitMode.RANGES, output_dir=img_out_dir, page_ranges="2")
    assert img_res.output_count == 1
    assert get_pdf_info(img_res.output_paths[0]).page_count == 1
    with pikepdf.open(img_res.output_paths[0]) as split_img_pdf:
        xobjects = split_img_pdf.pages[0].Resources.XObject
        assert len(xobjects) >= 1


def test_split_every_page_mode_zero_padding_and_total_size(tmp_path: Path) -> None:
    src = _make_distinct_pages_pdf(tmp_path / "slides.pdf", 12)
    out_dir = tmp_path / "every_page_out"
    out_dir.mkdir()

    result = split_pdf(src, SplitMode.EVERY_PAGE, output_dir=out_dir)

    assert result.mode is SplitMode.EVERY_PAGE
    assert result.source_pages == 12
    assert result.output_count == 12
    expected_names = [f"slides_page_{i:02d}.pdf" for i in range(1, 13)]
    actual_names = [p.name for p in result.output_paths]
    assert actual_names == expected_names
    # Zero-padded filenames preserve alphabetical order == page order
    assert sorted(actual_names) == expected_names
    assert result.total_output_size == sum(p.stat().st_size for p in result.output_paths) > 0

    for page_num, out_path in enumerate(result.output_paths, start=1):
        _assert_pdf_pages_match(out_path, [page_num])


def test_split_every_n_pages_mode_chunks_oversized_n_and_invalid_n(tmp_path: Path) -> None:
    src = _make_distinct_pages_pdf(tmp_path / "manual.pdf", 5)
    src_hash = hashlib.sha256(src.read_bytes()).hexdigest()

    # 5 pages with every_n=2 -> 3 files with [2, 2, 1] pages
    dir_n2 = tmp_path / "n2"
    dir_n2.mkdir()
    res_n2 = split_pdf(src, SplitMode.EVERY_N_PAGES, output_dir=dir_n2, every_n=2)
    assert res_n2.output_count == 3
    assert res_n2.output_paths == (
        dir_n2 / "manual_pages_1-2.pdf",
        dir_n2 / "manual_pages_3-4.pdf",
        dir_n2 / "manual_page_5.pdf",
    )
    _assert_pdf_pages_match(res_n2.output_paths[0], [1, 2])
    _assert_pdf_pages_match(res_n2.output_paths[1], [3, 4])
    _assert_pdf_pages_match(res_n2.output_paths[2], [5])

    # every_n >= total_pages -> single <stem>_pages_1-<total>.pdf file, source untouched
    dir_n10 = tmp_path / "n10"
    dir_n10.mkdir()
    res_n10 = split_pdf(src, SplitMode.EVERY_N_PAGES, output_dir=dir_n10, every_n=10)
    assert res_n10.output_count == 1
    assert res_n10.output_paths == (dir_n10 / "manual_pages_1-5.pdf",)
    _assert_pdf_pages_match(res_n10.output_paths[0], [1, 2, 3, 4, 5])
    assert hashlib.sha256(src.read_bytes()).hexdigest() == src_hash

    # Invalid every_n values -> InvalidPageRangeError, zero files created
    bad_dir = tmp_path / "bad_n"
    bad_dir.mkdir()
    for invalid_n in (0, -1, -5, None, True):
        with pytest.raises(InvalidPageRangeError) as exc_info:
            split_pdf(
                src,
                SplitMode.EVERY_N_PAGES,
                output_dir=bad_dir,
                every_n=invalid_n,  # type: ignore[arg-type]
            )
        assert exc_info.value.path == src
    assert list(bad_dir.iterdir()) == []


# --- 3. Collision numbering & original file safety ------------------------------


def test_split_numbers_collisions_without_touching_existing_or_source_files(
    tmp_path: Path,
) -> None:
    src = _make_distinct_pages_pdf(tmp_path / "report.pdf", 3)
    src_bytes = src.read_bytes()

    # Pre-populate colliding output files in the same folder as source
    existing_1 = tmp_path / "report_page_1.pdf"
    existing_2 = tmp_path / "report_page_2.pdf"
    existing_1.write_bytes(b"pre-existing-file-1")
    existing_2.write_bytes(b"pre-existing-file-2")

    result = split_pdf(src, SplitMode.EVERY_PAGE)

    assert result.output_dir == tmp_path
    assert result.output_paths == (
        tmp_path / "report_page_1 (1).pdf",
        tmp_path / "report_page_2 (1).pdf",
        tmp_path / "report_page_3.pdf",
    )
    assert src.read_bytes() == src_bytes
    assert existing_1.read_bytes() == b"pre-existing-file-1"
    assert existing_2.read_bytes() == b"pre-existing-file-2"
    _assert_pdf_pages_match(result.output_paths[0], [1])
    _assert_pdf_pages_match(result.output_paths[1], [2])
    _assert_pdf_pages_match(result.output_paths[2], [3])


# --- 4. Error isolation & clean directory guarantees ---------------------------


def test_split_error_isolation_leaves_no_temp_or_partial_files(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    valid = _make_distinct_pages_pdf(tmp_path / "valid.pdf", 4)
    out_dir = tmp_path / "clean_target"
    out_dir.mkdir()

    # Missing source -> PdfNotFoundError
    with pytest.raises(PdfNotFoundError):
        split_pdf(tmp_path / "missing.pdf", SplitMode.EVERY_PAGE, output_dir=out_dir)

    # User-password encrypted source -> EncryptedPdfError
    with pytest.raises(EncryptedPdfError):
        split_pdf(fixtures_dir / "encrypted.pdf", SplitMode.EVERY_PAGE, output_dir=out_dir)

    # Corrupted source -> CorruptedPdfError
    with pytest.raises(CorruptedPdfError):
        split_pdf(fixtures_dir / "corrupted.pdf", SplitMode.EVERY_PAGE, output_dir=out_dir)

    # Invalid range in RANGES mode -> InvalidPageRangeError before creating any file
    with pytest.raises(InvalidPageRangeError):
        split_pdf(valid, SplitMode.RANGES, output_dir=out_dir, page_ranges="1-2, 99")

    # Missing page_ranges in RANGES mode -> InvalidPageRangeError
    with pytest.raises(InvalidPageRangeError):
        split_pdf(valid, SplitMode.RANGES, output_dir=out_dir)

    # Nonexistent output_dir -> PdfWriteError
    with pytest.raises(PdfWriteError):
        split_pdf(valid, SplitMode.EVERY_PAGE, output_dir=tmp_path / "does_not_exist")

    # Regular file passed as output_dir -> PdfWriteError
    not_a_dir = tmp_path / "plain_file.txt"
    not_a_dir.write_text("x", encoding="utf-8")
    with pytest.raises(PdfWriteError):
        split_pdf(valid, SplitMode.EVERY_PAGE, output_dir=not_a_dir)

    # Windows reserved device name as output_dir -> PdfWriteError
    for reserved in ("NUL", "CON.pdf"):
        with pytest.raises(PdfWriteError):
            split_pdf(valid, SplitMode.EVERY_PAGE, output_dir=tmp_path / reserved)

    assert list(out_dir.iterdir()) == []


# --- 5. Cancellation, progress reporting, and batch rollback --------------------


def test_split_progress_and_mid_batch_cancellation_rolls_back_only_new_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = _make_distinct_pages_pdf(tmp_path / "deck.pdf", 5)

    # 1) Normal run progress sequence: (0, 5), (1, 5), ..., (5, 5)
    ok_dir = tmp_path / "ok"
    ok_dir.mkdir()
    events: list[tuple[int, int]] = []
    res = split_pdf(
        src,
        SplitMode.EVERY_PAGE,
        output_dir=ok_dir,
        progress=lambda done, total: events.append((done, total)),
    )
    assert res.output_count == 5
    assert events == [(0, 5), (1, 5), (2, 5), (3, 5), (4, 5), (5, 5)]

    # 2) Cancel during part 3 of 5: parts 1 & 2 and .tmp are rolled back;
    #    pre-existing unrelated AND colliding files remain untouched.
    cancel_dir = tmp_path / "cancel_rollback"
    cancel_dir.mkdir()
    bystander = cancel_dir / "keep_me.pdf"
    bystander.write_bytes(b"untouched-bystander")
    preexisting_page1 = cancel_dir / "deck_page_1.pdf"
    preexisting_page1.write_bytes(b"original-page-1")

    seen_progress: list[tuple[int, int]] = []
    with pytest.raises(CancelledError):
        split_pdf(
            src,
            SplitMode.EVERY_PAGE,
            output_dir=cancel_dir,
            progress=lambda done, total: seen_progress.append((done, total)),
            # Cancel right after 2 parts have been completed ((0,5), (1,5), (2,5))
            is_cancelled=lambda: len(seen_progress) >= 3,
        )

    assert bystander.read_bytes() == b"untouched-bystander"
    assert preexisting_page1.read_bytes() == b"original-page-1"
    assert sorted(p.name for p in cancel_dir.iterdir()) == ["deck_page_1.pdf", "keep_me.pdf"]

    # 3) KeyboardInterrupt after 2 parts also rolls back newly created files and .tmp
    kb_dir = tmp_path / "kb_rollback"
    kb_dir.mkdir()
    kb_progress: list[tuple[int, int]] = []

    def interrupt_after_two() -> bool:
        if len(kb_progress) >= 3:
            raise KeyboardInterrupt
        return False

    with pytest.raises(KeyboardInterrupt):
        split_pdf(
            src,
            SplitMode.EVERY_PAGE,
            output_dir=kb_dir,
            progress=lambda done, total: kb_progress.append((done, total)),
            is_cancelled=interrupt_after_two,
        )
    assert list(kb_dir.iterdir()) == []

    # 4) Write failure on part 3 also rolls back parts 1 & 2 and leaves no .tmp
    fail_dir = tmp_path / "write_fail_rollback"
    fail_dir.mkdir()
    monkeypatch.setattr(io_mod.time, "sleep", lambda _delay: None)
    orig_replace = io_mod.replace_file
    completed_replaces = 0

    def fail_on_third_part(temp: Path, final: Path) -> None:
        nonlocal completed_replaces
        if completed_replaces >= 2:
            raise PermissionError("locked on 3rd split output")
        completed_replaces += 1
        orig_replace(temp, final)

    monkeypatch.setattr(io_mod, "replace_file", fail_on_third_part)
    with pytest.raises(PdfWriteError):
        split_pdf(src, SplitMode.EVERY_PAGE, output_dir=fail_dir)

    assert list(fail_dir.iterdir()) == []


# --- 6. Document integrity flags & PDF/A-1 object stream preservation -----------


def test_split_detects_signature_owner_encryption_and_preserves_pdfa1_streams(
    tmp_path: Path,
) -> None:
    base = _make_distinct_pages_pdf(tmp_path / "base.pdf", 2)

    # 1) Digital signature
    signed_src = tmp_path / "signed.pdf"
    with pikepdf.open(base) as pdf:
        sig_val = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Sig,
                Filter=pikepdf.Name("/Adobe.PPKLite"),
                ByteRange=[0, 100, 200, 300],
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
        pdf.save(signed_src)

    sig_dir = tmp_path / "sig_out"
    sig_dir.mkdir()
    res_sig = split_pdf(signed_src, SplitMode.EVERY_PAGE, output_dir=sig_dir)
    assert res_sig.has_digital_signature is True
    assert res_sig.encryption_removed is False
    assert res_sig.is_pdfa is False

    # 2) Owner-password restricted PDF (empty user password)
    owner_src = tmp_path / "owner.pdf"
    with pikepdf.open(base) as pdf:
        perms = pikepdf.Permissions(extract=False, modify_other=False)
        pdf.save(
            owner_src,
            encryption=pikepdf.Encryption(user="", owner="owner-secret", allow=perms),
        )

    enc_dir = tmp_path / "enc_out"
    enc_dir.mkdir()
    res_enc = split_pdf(owner_src, SplitMode.EVERY_PAGE, output_dir=enc_dir)
    assert res_enc.encryption_removed is True
    assert res_enc.has_digital_signature is False
    for out_file in res_enc.output_paths:
        with pikepdf.open(out_file) as out_pdf:
            assert not out_pdf.is_encrypted

    # 3) PDF/A-1 metadata -> is_pdfa=True and no /ObjStm generated in split outputs
    pdfa1_src = tmp_path / "pdfa1.pdf"
    with pikepdf.open(base) as pdf:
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
        pdf.save(pdfa1_src, object_stream_mode=pikepdf.ObjectStreamMode.disable)

    pdfa_dir = tmp_path / "pdfa_out"
    pdfa_dir.mkdir()
    res_pdfa = split_pdf(pdfa1_src, SplitMode.EVERY_PAGE, output_dir=pdfa_dir)
    assert res_pdfa.is_pdfa is True
    for out_file in res_pdfa.output_paths:
        with pikepdf.open(out_file) as out_pdf:
            has_objstm = any(
                isinstance(obj, pikepdf.Stream) and obj.get("/Type") == pikepdf.Name("/ObjStm")
                for obj in out_pdf.objects
            )
            assert not has_objstm

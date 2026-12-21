"""Unit tests for pure-Python PDF page editing (`pdftoolkit.core.pages`)."""

import hashlib
import os
import warnings
from pathlib import Path

import pikepdf
import pytest

import pdftoolkit.core._io as io_mod
from pdftoolkit.core import (
    CancelledError,
    CorruptedPdfError,
    EncryptedPdfError,
    InvalidPageEditError,
    PageEditResult,
    PageSpec,
    PdfNotFoundError,
    PdfToolkitError,
    PdfWriteError,
    edit_pdf_pages,
)
from pdftoolkit.core.pages import VALID_ROTATIONS


def _make_editable_pdf(
    path: Path,
    page_count: int,
    *,
    rotations: dict[int, int] | None = None,
) -> Path:
    """Create a multi-page PDF where 0-based page ``i`` has unique text, width, and rotation."""
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
        )
    )
    rot_map = rotations or {}
    for idx in range(page_count):
        width = 400 + idx * 25
        content = f"BT /F1 16 Tf 48 700 Td (EDIT_PAGE_{idx}_MARKER) Tj ET".encode()
        page_dict = pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, width, 800],
            Resources=pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font)),
            Contents=pdf.make_stream(content),
        )
        if idx in rot_map:
            page_dict.Rotate = rot_map[idx]
        pdf.pages.append(pikepdf.Page(page_dict))
    pdf.save(path)
    return path


def _read_page_state(pdf_path: Path) -> list[tuple[bytes, int, int]]:
    """Return ``[(contents_bytes, width, rotate_deg), ...]`` for each page in ``pdf_path``."""
    states: list[tuple[bytes, int, int]] = []
    with pikepdf.open(pdf_path) as pdf:
        for page in pdf.pages:
            raw_rot = page.obj.get("/Rotate")
            rot = int(raw_rot) % 360 if raw_rot is not None else 0
            states.append((page.Contents.read_bytes(), int(page.MediaBox[2]), rot))
    return states


# --- 1. Deletion, reordering, relative modulo-360 rotation, and combined edits --


def test_delete_only_keeps_relative_order_and_marks_reordered_false(tmp_path: Path) -> None:
    src = _make_editable_pdf(tmp_path / "doc.pdf", 3)
    out = tmp_path / "deleted.pdf"

    result = edit_pdf_pages(src, [PageSpec(0), PageSpec(2)], output=out)

    assert isinstance(result, PageEditResult)
    assert result.source_path == src
    assert result.output_path == out
    assert result.source_pages == 3
    assert result.output_pages == 2
    assert result.removed_count == 1
    assert result.rotated_count == 0
    assert result.reordered is False
    assert result.output_size == out.stat().st_size > 0

    states = _read_page_state(out)
    assert len(states) == 2
    assert b"EDIT_PAGE_0_MARKER" in states[0][0] and states[0][1] == 400 and states[0][2] == 0
    assert b"EDIT_PAGE_2_MARKER" in states[1][0] and states[1][1] == 450 and states[1][2] == 0


def test_reorder_only_marks_reordered_true_and_preserves_page_contents(tmp_path: Path) -> None:
    src = _make_editable_pdf(tmp_path / "doc.pdf", 3)
    out = tmp_path / "reordered.pdf"

    result = edit_pdf_pages(src, [PageSpec(2), PageSpec(0), PageSpec(1)], output=out)

    assert result.source_pages == 3
    assert result.output_pages == 3
    assert result.removed_count == 0
    assert result.rotated_count == 0
    assert result.reordered is True

    states = _read_page_state(out)
    assert [w for _, w, _ in states] == [450, 400, 425]
    assert b"EDIT_PAGE_2_MARKER" in states[0][0]
    assert b"EDIT_PAGE_0_MARKER" in states[1][0]
    assert b"EDIT_PAGE_1_MARKER" in states[2][0]


def test_relative_rotation_modulo_360_with_existing_and_inherited_rotate(tmp_path: Path) -> None:
    assert VALID_ROTATIONS == (0, 90, 180, 270)
    # Page 0: Rotate=0, Page 1: Rotate=90, Page 2: Rotate=180, Page 3: Rotate=270
    src = _make_editable_pdf(
        tmp_path / "prerotated.pdf",
        4,
        rotations={1: 90, 2: 180, 3: 270},
    )
    out = tmp_path / "rotated.pdf"

    result = edit_pdf_pages(
        src,
        [
            PageSpec(0, 90),  # 0 + 90 -> 90
            PageSpec(1, 180),  # 90 + 180 -> 270
            PageSpec(2, 270),  # (180 + 270) % 360 -> 90
            PageSpec(3, 0),  # unchanged -> 270 (not counted in rotated_count)
        ],
        output=out,
    )

    assert result.removed_count == 0
    assert result.rotated_count == 3
    assert result.reordered is False
    states = _read_page_state(out)
    assert [rot for _, _, rot in states] == [90, 270, 90, 270]

    # Also test inherited /Rotate on parent /Pages dictionary
    inherited_src = tmp_path / "inherited_rot.pdf"
    with pikepdf.open(_make_editable_pdf(tmp_path / "raw_inh.pdf", 2)) as pdf:
        pdf.Root.Pages.Rotate = 90
        pdf.save(inherited_src)

    inh_out = tmp_path / "inherited_edited.pdf"
    edit_pdf_pages(inherited_src, [PageSpec(0, 270), PageSpec(1, 0)], output=inh_out)
    inh_states = _read_page_state(inh_out)
    assert [rot for _, _, rot in inh_states] == [0, 90]


def test_combined_delete_reorder_rotate_leaves_source_untouched_and_preserves_images(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    src = _make_editable_pdf(tmp_path / "combo.pdf", 5, rotations={4: 180})
    src_hash = hashlib.sha256(src.read_bytes()).hexdigest()
    out = tmp_path / "combo_out.pdf"

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        result = edit_pdf_pages(
            src,
            [
                PageSpec(4, 90),  # (180 + 90) % 360 = 270
                PageSpec(1, 0),  # 0
                PageSpec(2, 270),  # 270
            ],
            output=out,
        )

    assert hashlib.sha256(src.read_bytes()).hexdigest() == src_hash
    assert result.source_pages == 5
    assert result.output_pages == 3
    assert result.removed_count == 2
    assert result.rotated_count == 2
    assert result.reordered is True
    assert result.output_size == out.stat().st_size > 0

    states = _read_page_state(out)
    assert len(states) == 3
    assert b"EDIT_PAGE_4_MARKER" in states[0][0] and states[0][1] == 500 and states[0][2] == 270
    assert b"EDIT_PAGE_1_MARKER" in states[1][0] and states[1][1] == 425 and states[1][2] == 0
    assert b"EDIT_PAGE_2_MARKER" in states[2][0] and states[2][1] == 450 and states[2][2] == 270

    # Shared image fixture: reorder + rotate preserves shared XObject without warnings
    img_out = tmp_path / "shared_edited.pdf"
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        img_res = edit_pdf_pages(
            fixtures_dir / "image_shared_2_pages.pdf",
            [PageSpec(1, 90), PageSpec(0, 0)],
            output=img_out,
        )
    assert img_res.output_pages == 2
    assert img_res.reordered is True
    assert img_res.rotated_count == 1
    with pikepdf.open(img_out) as edited_img:
        assert edited_img.pages[0].Resources.XObject["/Im0"].objgen == (
            edited_img.pages[1].Resources.XObject["/Im0"].objgen
        )


# --- 2. Validation failures (InvalidPageEditError) ------------------------------


@pytest.mark.parametrize(
    "bad_specs",
    [
        [],  # empty list (cannot delete all pages)
        [PageSpec(-1, 0)],  # negative index
        [PageSpec(3, 0)],  # index == total_pages
        [PageSpec(99, 0)],  # index > total_pages
        [PageSpec(0, 0), PageSpec(0, 90)],  # duplicate index
        [PageSpec(1, 0), PageSpec(2, 0), PageSpec(1, 0)],  # non-adjacent duplicate
        [PageSpec(0, 45)],  # non-right-angle rotation
        [PageSpec(0, -90)],  # negative rotation
        [PageSpec(0, 360)],  # 360 not in VALID_ROTATIONS
        [PageSpec(True, 0)],  # bool source_index
        [PageSpec(False, 0)],  # bool source_index (False == 0)
        [PageSpec(0, True)],  # bool rotation
        [PageSpec(0, False)],  # bool rotation (False == 0)
        [0, 1],  # raw ints instead of PageSpec
    ],
)
def test_invalid_page_specs_raise_before_creating_any_file(
    tmp_path: Path, bad_specs: list[object]
) -> None:
    src = _make_editable_pdf(tmp_path / "src.pdf", 3)
    out_dir = tmp_path / "no_files"
    out_dir.mkdir()

    with pytest.raises(InvalidPageEditError) as exc_info:
        edit_pdf_pages(
            src,
            bad_specs,  # type: ignore[arg-type]
            output=out_dir / "should_not_exist.pdf",
        )

    assert isinstance(exc_info.value, PdfToolkitError)
    assert exc_info.value.path == src
    assert list(out_dir.iterdir()) == []


# --- 3. Output naming, collision numbering, and source overwrite protection -----


def test_default_naming_collision_numbering_overwrite_guard_and_reserved_names(
    tmp_path: Path,
) -> None:
    src = _make_editable_pdf(tmp_path / "proposal.pdf", 2)
    src_hash = hashlib.sha256(src.read_bytes()).hexdigest()

    # 1) Default <stem>_edited.pdf and collision <stem>_edited (1).pdf
    res1 = edit_pdf_pages(src, [PageSpec(0, 90)])
    assert res1.output_path == tmp_path / "proposal_edited.pdf"
    first_bytes = res1.output_path.read_bytes()

    res2 = edit_pdf_pages(src, [PageSpec(1, 0)])
    assert res2.output_path == tmp_path / "proposal_edited (1).pdf"
    assert (tmp_path / "proposal_edited.pdf").read_bytes() == first_bytes

    # 2) output == source (and case variant) redirects safely without touching source
    res_same = edit_pdf_pages(src, [PageSpec(0)], output=src)
    assert res_same.output_path == tmp_path / "proposal_edited (2).pdf"
    assert hashlib.sha256(src.read_bytes()).hexdigest() == src_hash

    res_case = edit_pdf_pages(src, [PageSpec(0)], output=tmp_path / "PROPOSAL.PDF")
    assert res_case.output_path != src
    assert hashlib.sha256(src.read_bytes()).hexdigest() == src_hash

    # 3) Windows reserved output names raise PdfWriteError
    for reserved in ("NUL", "CON.pdf", "aux.pdf", "COM1.pdf"):
        with pytest.raises(PdfWriteError):
            edit_pdf_pages(src, [PageSpec(0)], output=tmp_path / reserved)

    # 4) Hardlink to source also redirects safely without touching source
    alias = tmp_path / "proposal_link.pdf"
    try:
        os.link(src, alias)
    except OSError:
        pytest.skip("Filesystem does not support hard links")

    res_link = edit_pdf_pages(src, [PageSpec(1, 180)], output=alias)
    assert res_link.output_path == tmp_path / "proposal_link_edited.pdf"
    assert hashlib.sha256(src.read_bytes()).hexdigest() == src_hash
    assert hashlib.sha256(alias.read_bytes()).hexdigest() == src_hash


# --- 4. Error isolation & clean directory guarantees ----------------------------


def test_error_isolation_on_missing_encrypted_corrupted_and_bad_dir(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    valid = _make_editable_pdf(tmp_path / "valid.pdf", 2)
    out_dir = tmp_path / "clean_out"
    out_dir.mkdir()

    with pytest.raises(PdfNotFoundError):
        edit_pdf_pages(tmp_path / "missing.pdf", [PageSpec(0)], output=out_dir / "a.pdf")

    with pytest.raises(EncryptedPdfError):
        edit_pdf_pages(fixtures_dir / "encrypted.pdf", [PageSpec(0)], output=out_dir / "b.pdf")

    with pytest.raises(CorruptedPdfError):
        edit_pdf_pages(fixtures_dir / "corrupted.pdf", [PageSpec(0)], output=out_dir / "c.pdf")

    with pytest.raises(PdfWriteError):
        edit_pdf_pages(valid, [PageSpec(0)], output=tmp_path / "no_such_dir" / "d.pdf")

    assert list(out_dir.iterdir()) == []


# --- 5. Progress, cooperative cancellation, KeyboardInterrupt & Windows retry ---


def test_progress_cancellation_keyboard_interrupt_and_permission_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = _make_editable_pdf(tmp_path / "slides.pdf", 3)

    # 1) Normal progress sequence for 3 output pages: (0, 4)..(4, 4)
    ok_dir = tmp_path / "ok"
    ok_dir.mkdir()
    events: list[tuple[int, int]] = []
    res = edit_pdf_pages(
        src,
        [PageSpec(2, 90), PageSpec(0), PageSpec(1)],
        output=ok_dir / "edited.pdf",
        progress=lambda done, total: events.append((done, total)),
    )
    assert res.output_pages == 3
    assert events == [(0, 4), (1, 4), (2, 4), (3, 4), (4, 4)]

    # 2) Mid-operation cancellation raises CancelledError and cleans up .tmp
    cancel_dir = tmp_path / "cancel"
    cancel_dir.mkdir()
    seen: list[tuple[int, int]] = []
    with pytest.raises(CancelledError):
        edit_pdf_pages(
            src,
            [PageSpec(0), PageSpec(1), PageSpec(2)],
            output=cancel_dir / "cancelled.pdf",
            progress=lambda done, total: seen.append((done, total)),
            is_cancelled=lambda: len(seen) >= 2,
        )
    assert list(cancel_dir.iterdir()) == []

    # 3) KeyboardInterrupt cleans up .tmp
    kb_dir = tmp_path / "kb"
    kb_dir.mkdir()
    checks = 0

    def raise_kb() -> bool:
        nonlocal checks
        checks += 1
        if checks >= 3:
            raise KeyboardInterrupt
        return False

    with pytest.raises(KeyboardInterrupt):
        edit_pdf_pages(
            src,
            [PageSpec(0), PageSpec(1), PageSpec(2)],
            output=kb_dir / "kb.pdf",
            is_cancelled=raise_kb,
        )
    assert list(kb_dir.iterdir()) == []

    # 4) Transient PermissionError retries and succeeds; persistent lock cleans up
    sleeps: list[float] = []
    monkeypatch.setattr(io_mod.time, "sleep", lambda delay: sleeps.append(delay))
    orig_replace = io_mod.replace_file
    attempts = 0

    def flaky_replace(temp: Path, final: Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            raise PermissionError("transient lock")
        orig_replace(temp, final)

    monkeypatch.setattr(io_mod, "replace_file", flaky_replace)
    retry_out = tmp_path / "retry_ok.pdf"
    retry_res = edit_pdf_pages(src, [PageSpec(0, 180)], output=retry_out)
    assert attempts == 3
    assert sleeps == [0.05, 0.1]
    assert retry_res.output_path == retry_out
    assert retry_out.is_file()

    sleeps.clear()
    locked_dir = tmp_path / "locked"
    locked_dir.mkdir()
    fail_attempts = 0

    def always_locked(_temp: Path, _final: Path) -> None:
        nonlocal fail_attempts
        fail_attempts += 1
        raise PermissionError("permanent lock")

    monkeypatch.setattr(io_mod, "replace_file", always_locked)
    with pytest.raises(PdfWriteError):
        edit_pdf_pages(src, [PageSpec(0)], output=locked_dir / "fail.pdf")

    assert fail_attempts == 5
    assert sleeps == [0.05, 0.1, 0.2, 0.4]
    assert list(locked_dir.iterdir()) == []


# --- 6. Document integrity flags & PDF/A-1 object stream preservation -----------


def test_page_edit_detects_signature_owner_encryption_and_preserves_pdfa1_streams(
    tmp_path: Path,
) -> None:
    base = _make_editable_pdf(tmp_path / "base.pdf", 2)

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

    res_sig = edit_pdf_pages(signed_src, [PageSpec(1, 90)], output=tmp_path / "out_sig.pdf")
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

    res_enc = edit_pdf_pages(owner_src, [PageSpec(0, 180)], output=tmp_path / "out_enc.pdf")
    assert res_enc.encryption_removed is True
    assert res_enc.has_digital_signature is False
    with pikepdf.open(res_enc.output_path) as out_pdf:
        assert not out_pdf.is_encrypted

    # 3) PDF/A-1 metadata -> is_pdfa=True and no /ObjStm generated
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

    res_pdfa = edit_pdf_pages(
        pdfa1_src,
        [PageSpec(1), PageSpec(0, 90)],
        output=tmp_path / "out_pdfa1.pdf",
    )
    assert res_pdfa.is_pdfa is True
    with pikepdf.open(res_pdfa.output_path) as out_pdf:
        has_objstm = any(
            isinstance(obj, pikepdf.Stream) and obj.get("/Type") == pikepdf.Name("/ObjStm")
            for obj in out_pdf.objects
        )
        assert not has_objstm

"""Unit tests for AES-256 encryption, decryption, metadata reading, and metadata cleaning."""

from pathlib import Path

import pikepdf
import pytest

from pdftoolkit.core import (
    CancelledError,
    CorruptedPdfError,
    EncryptedPdfError,
    EncryptionPermissions,
    InvalidPasswordError,
    PdfNotFoundError,
    PdfWriteError,
    clean_pdf_metadata,
    decrypt_pdf,
    encrypt_pdf,
    read_pdf_metadata,
)


def _make_rich_pdf(path: Path) -> Path:
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page(page_size=(595, 842))
        pdf.docinfo["/Title"] = "Yıllık Rapor 2026"
        pdf.docinfo["/Author"] = "Özgür Şahin"
        pdf.docinfo["/Subject"] = "Güvenlik İncelemesi"
        pdf.docinfo["/Keywords"] = "pdf, gizlilik, Türkçe"
        pdf.docinfo["/Creator"] = "CustomWriter"
        pdf.docinfo["/Producer"] = "CustomProducer"
        pdf.docinfo["/CreationDate"] = "D:20260101120000Z"
        pdf.docinfo["/ModDate"] = "D:20260102120000Z"
        pdf.docinfo["/CompanyDept"] = "Ar-Ge"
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
        sig_val = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Sig,
                Filter=pikepdf.Name("/Adobe.PPKLite"),
                ByteRange=[0, 10, 20, 30],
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
        pdf.save(path, object_stream_mode=pikepdf.ObjectStreamMode.disable)
    return path


def test_encrypt_pdf_aes256_user_and_owner_permissions(fixtures_dir: Path, tmp_path: Path) -> None:
    src = fixtures_dir / "text_3_pages.pdf"
    original_bytes = src.read_bytes()

    # Empty password pair fails before opening file
    with pytest.raises(InvalidPasswordError):
        encrypt_pdf(tmp_path / "nonexistent.pdf", user_password="", owner_password="")

    # User password encryption (R=6 / AES-256)
    protected = tmp_path / "secret.pdf"
    progress_calls: list[tuple[int, int]] = []
    res = encrypt_pdf(
        src,
        user_password="user-pass-123",
        output=protected,
        progress=lambda done, total: progress_calls.append((done, total)),
    )
    assert res.output_path == protected
    assert not res.skipped
    assert res.output_size == protected.stat().st_size > 0
    assert progress_calls == [(1, 1)]
    assert src.read_bytes() == original_bytes

    with pytest.raises(pikepdf.PasswordError):
        pikepdf.open(protected)
    with pikepdf.open(protected, password="user-pass-123") as pdf:
        assert pdf.is_encrypted
        assert int(pdf.encryption.R) == 6
        assert len(pdf.pages) == 3

    # Owner-only password with restricted permissions
    restricted = tmp_path / "restricted.pdf"
    encrypt_pdf(
        src,
        owner_password="owner-only-pass",
        permissions=EncryptionPermissions(allow_print=False, allow_copy=False, allow_modify=False),
        output=restricted,
    )
    with pikepdf.open(restricted) as pdf:
        assert pdf.is_encrypted
        assert int(pdf.encryption.R) == 6
        assert not pdf.allow.print_highres
        assert not pdf.allow.print_lowres
        assert not pdf.allow.extract
        assert not pdf.allow.modify_other

    # output == source redirects instead of overwriting original
    copy_src = tmp_path / "input.pdf"
    copy_src.write_bytes(original_bytes)
    redirected = encrypt_pdf(copy_src, user_password="pw", output=copy_src)
    assert redirected.output_path != copy_src
    assert copy_src.read_bytes() == original_bytes

    # Cancel cleans up .tmp and creates no output
    cancel_dir = tmp_path / "cancel_enc"
    cancel_dir.mkdir()
    with pytest.raises(CancelledError):
        encrypt_pdf(
            src,
            user_password="pw",
            output=cancel_dir / "aborted.pdf",
            is_cancelled=lambda: True,
        )
    assert not list(cancel_dir.iterdir())


def test_decrypt_pdf_user_owner_unencrypted_and_errors(fixtures_dir: Path, tmp_path: Path) -> None:
    src = fixtures_dir / "text_3_pages.pdf"

    # Unencrypted PDF returns skipped=True without writing any output file
    skip_res = decrypt_pdf(src, output=tmp_path / "should_not_exist.pdf")
    assert skip_res.skipped
    assert skip_res.output_path is None
    assert skip_res.output_size == 0
    assert not skip_res.encryption_removed
    assert not (tmp_path / "should_not_exist.pdf").exists()

    # User-password protected PDF
    enc_user = tmp_path / "user_enc.pdf"
    encrypt_pdf(src, user_password="open-me", output=enc_user)

    with pytest.raises(EncryptedPdfError):
        decrypt_pdf(enc_user, password="")
    with pytest.raises(InvalidPasswordError):
        decrypt_pdf(enc_user, password="wrong-password")

    unlocked_user = tmp_path / "user_unlocked.pdf"
    dec_res = decrypt_pdf(enc_user, password="open-me", output=unlocked_user)
    assert not dec_res.skipped
    assert dec_res.encryption_removed
    assert dec_res.output_path == unlocked_user
    with pikepdf.open(unlocked_user) as pdf:
        assert not pdf.is_encrypted
        assert len(pdf.pages) == 3

    # Owner-password-only PDF unlocks cleanly with empty password
    enc_owner = tmp_path / "owner_enc.pdf"
    encrypt_pdf(
        src,
        owner_password="owner-secret",
        permissions=EncryptionPermissions(allow_copy=False),
        output=enc_owner,
    )
    unlocked_owner = tmp_path / "owner_unlocked.pdf"
    owner_dec = decrypt_pdf(enc_owner, output=unlocked_owner)
    assert owner_dec.encryption_removed
    with pikepdf.open(unlocked_owner) as pdf:
        assert not pdf.is_encrypted

    # Error handling
    with pytest.raises(PdfNotFoundError):
        decrypt_pdf(tmp_path / "missing.pdf")
    with pytest.raises(CorruptedPdfError):
        decrypt_pdf(fixtures_dir / "corrupted.pdf")
    with pytest.raises(PdfWriteError):
        decrypt_pdf(enc_user, password="open-me", output=tmp_path / "NUL.pdf")


def test_read_and_clean_pdf_metadata_strips_docinfo_and_xmp(tmp_path: Path) -> None:
    rich = _make_rich_pdf(tmp_path / "rich.pdf")

    before = read_pdf_metadata(rich)
    assert before.title == "Yıllık Rapor 2026"
    assert before.author == "Özgür Şahin"
    assert before.subject == "Güvenlik İncelemesi"
    assert before.keywords == "pdf, gizlilik, Türkçe"
    assert before.creator == "CustomWriter"
    assert before.producer == "CustomProducer"
    assert before.creation_date == "D:20260101120000Z"
    assert before.mod_date == "D:20260102120000Z"
    assert ("CompanyDept", "Ar-Ge") in before.extra_fields
    assert before.has_xmp
    assert before.total_fields == 10

    cleaned_path = tmp_path / "cleaned.pdf"
    clean_res = clean_pdf_metadata(rich, output=cleaned_path)
    assert clean_res.output_path == cleaned_path
    assert clean_res.removed_fields == 9
    assert clean_res.xmp_removed
    assert clean_res.has_digital_signature
    assert clean_res.is_pdfa
    assert clean_res.output_size == cleaned_path.stat().st_size > 0

    after = read_pdf_metadata(cleaned_path)
    assert after.title == ""
    assert after.author == ""
    assert after.subject == ""
    assert after.keywords == ""
    assert after.creator == ""
    assert after.producer == ""
    assert after.creation_date == ""
    assert after.mod_date == ""
    assert after.extra_fields == ()
    assert not after.has_xmp
    assert after.total_fields == 0

    # Original file remains completely untouched
    still_rich = read_pdf_metadata(rich)
    assert still_rich.total_fields == 10

    # Cancellation leaves no temp or output files
    cancel_dir = tmp_path / "cancel_clean"
    cancel_dir.mkdir()
    with pytest.raises(CancelledError):
        clean_pdf_metadata(rich, output=cancel_dir / "out.pdf", is_cancelled=lambda: True)
    assert not list(cancel_dir.iterdir())

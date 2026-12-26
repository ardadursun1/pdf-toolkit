"""Unit and render verification tests for vector-preserving ``flatten_pdf``."""

import hashlib
from pathlib import Path

import pikepdf
import pypdfium2 as pdfium
import pytest
from PIL import Image
from scripts.try_compress import render_page_pil
from tests.helpers import assert_renders_match

from pdftoolkit.core import (
    CancelledError,
    EncryptedPdfError,
    InvalidPasswordError,
    flatten_pdf,
)


def _render_with_forms(path: Path, page_index: int = 0, scale: float = 1.5) -> Image.Image:
    doc = pdfium.PdfDocument(str(path))
    try:
        doc.init_forms()
        page = doc[page_index]
        try:
            bitmap = page.render(scale=scale, may_draw_forms=True)
            try:
                return bitmap.to_pil().convert("RGB")
            finally:
                bitmap.close()
        finally:
            page.close()
    finally:
        doc.close()


def _make_form_stream(pdf: pikepdf.Pdf, content: bytes, bbox: list[float]) -> pikepdf.Stream:
    form = pdf.make_stream(content)
    form.Type = pikepdf.Name.XObject
    form.Subtype = pikepdf.Name.Form
    form.BBox = pikepdf.Array(bbox)
    return pdf.make_indirect(form)


def _make_form_and_checkbox_pdf(path: Path) -> Path:
    with pikepdf.new() as pdf:
        pdf.add_blank_page(page_size=(400, 300))
        # Text widget with /AP /N
        text_ap = _make_form_stream(
            pdf,
            b"q 0.90 0.95 1 rg 0 0 180 28 re f 0 0 0.7 rg 2 2 176 24 re f Q\n",
            [0, 0, 180, 28],
        )
        text_widget = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Widget,
                FT=pikepdf.Name.Tx,
                T="FullName",
                V="Ada Lovelace",
                Rect=pikepdf.Array([40, 200, 220, 228]),
                AP=pikepdf.Dictionary(N=text_ap),
            )
        )
        # Checkbox widget with /AP /N state dict (/Yes & /Off) and /AS /Yes
        yes_ap = _make_form_stream(
            pdf,
            b"q 0 0.6 0 rg 0 0 24 24 re f Q\n",
            [0, 0, 24, 24],
        )
        off_ap = _make_form_stream(
            pdf,
            b"q 0.9 0.9 0.9 rg 0 0 24 24 re f Q\n",
            [0, 0, 24, 24],
        )
        checkbox_widget = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Widget,
                FT=pikepdf.Name.Btn,
                T="Agree",
                AS=pikepdf.Name.Yes,
                V=pikepdf.Name.Yes,
                Rect=pikepdf.Array([40, 140, 64, 164]),
                AP=pikepdf.Dictionary(N=pikepdf.Dictionary(Yes=yes_ap, Off=off_ap)),
            )
        )
        pdf.pages[0].obj.Annots = pikepdf.Array([text_widget, checkbox_widget])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([text_widget, checkbox_widget]))
        pdf.save(path)
    return path


def test_flatten_widgets_with_ap_and_checkbox_state_dict(tmp_path: Path) -> None:
    src = _make_form_and_checkbox_pdf(tmp_path / "forms.pdf")
    orig_hash = hashlib.sha256(src.read_bytes()).hexdigest()

    result = flatten_pdf(src)

    assert not result.skipped
    assert result.output_path == tmp_path / "forms_flattened.pdf"
    assert result.flattened_pages == 1
    assert result.flattened_forms == 2
    assert result.flattened_annotations == 0
    assert result.output_size > 0
    assert hashlib.sha256(src.read_bytes()).hexdigest() == orig_hash

    with pikepdf.open(result.output_path) as out_pdf:
        assert "/AcroForm" not in out_pdf.Root
        assert "/Annots" not in out_pdf.pages[0].obj
        xobjects = out_pdf.pages[0].Resources.get("/XObject")
        assert isinstance(xobjects, pikepdf.Dictionary)
        assert len(xobjects) == 2

    # Visual fidelity matches original annotation rendering pixel-for-pixel
    assert_renders_match(
        _render_with_forms(src, page_index=0, scale=1.5),
        render_page_pil(result.output_path, page_index=0, scale=1.5),
        max_roi_mad=1.0,
        max_block_mad=4.0,
    )


def test_flatten_widget_without_ap_draws_fallback_text(tmp_path: Path) -> None:
    src = tmp_path / "no_ap.pdf"
    with pikepdf.new() as pdf:
        pdf.add_blank_page(page_size=(300, 200))
        widget = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Widget,
                FT=pikepdf.Name.Tx,
                T="Notes",
                V="FALLBACK TEXT",
                Rect=pikepdf.Array([40, 100, 240, 128]),
            )
        )
        pdf.pages[0].obj.Annots = pikepdf.Array([widget])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([widget]))
        pdf.save(src)

    result = flatten_pdf(src)
    assert not result.skipped
    assert result.output_path is not None
    assert result.flattened_forms == 1

    with pikepdf.open(result.output_path) as out_pdf:
        assert "/AcroForm" not in out_pdf.Root
        assert "/Annots" not in out_pdf.pages[0].obj

    # Verify fallback text rendered dark pixels inside the field rectangle
    rendered = render_page_pil(result.output_path, page_index=0, scale=2.0).convert("L")
    crop = rendered.crop((80, 144, 480, 200))
    dark_pixels = sum(1 for px in crop.get_flattened_data() if px < 180)
    assert dark_pixels > 50


def test_flatten_preserves_links_handles_hidden_and_selective_modes(tmp_path: Path) -> None:
    src = tmp_path / "mixed.pdf"
    with pikepdf.new() as pdf:
        pdf.add_blank_page(page_size=(400, 300))
        widget = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Widget,
                FT=pikepdf.Name.Tx,
                T="Field1",
                Rect=pikepdf.Array([20, 200, 150, 224]),
                AP=pikepdf.Dictionary(
                    N=_make_form_stream(pdf, b"q 0 0 1 rg 0 0 130 24 re f Q", [0, 0, 130, 24])
                ),
            )
        )
        stamp = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Stamp,
                Rect=pikepdf.Array([20, 120, 120, 160]),
                AP=pikepdf.Dictionary(
                    N=_make_form_stream(pdf, b"q 1 0 0 rg 0 0 100 40 re f Q", [0, 0, 100, 40])
                ),
            )
        )
        hidden_annot = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Square,
                F=2,  # Hidden flag
                Rect=pikepdf.Array([200, 120, 260, 160]),
                AP=pikepdf.Dictionary(
                    N=_make_form_stream(pdf, b"q 0 0 0 rg 0 0 60 40 re f Q", [0, 0, 60, 40])
                ),
            )
        )
        link = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Link,
                Rect=pikepdf.Array([20, 40, 160, 60]),
                A=pikepdf.Dictionary(S=pikepdf.Name.URI, URI="https://example.com"),
            )
        )
        pdf.pages[0].obj.Annots = pikepdf.Array([widget, stamp, hidden_annot, link])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([widget]))
        pdf.save(src)

    # Forms only
    forms_only = flatten_pdf(
        src,
        flatten_forms=True,
        flatten_annotations=False,
        output=tmp_path / "forms_only.pdf",
    )
    assert forms_only.flattened_forms == 1
    assert forms_only.flattened_annotations == 0
    with pikepdf.open(forms_only.output_path) as out_pdf:
        assert "/AcroForm" not in out_pdf.Root
        subtypes = [str(a.get("/Subtype")) for a in out_pdf.pages[0].obj.Annots]
        assert subtypes == ["/Stamp", "/Square", "/Link"]

    # Annotations only
    annots_only = flatten_pdf(
        src,
        flatten_forms=False,
        flatten_annotations=True,
        output=tmp_path / "annots_only.pdf",
    )
    assert annots_only.flattened_forms == 0
    assert annots_only.flattened_annotations == 2
    with pikepdf.open(annots_only.output_path) as out_pdf:
        assert "/AcroForm" in out_pdf.Root
        subtypes = [str(a.get("/Subtype")) for a in out_pdf.pages[0].obj.Annots]
        assert subtypes == ["/Widget", "/Link"]
        # Hidden annotation was NOT drawn into page XObjects
        assert len(out_pdf.pages[0].Resources.XObject) == 1


def test_flatten_skipped_validation_password_integrity_and_cancel(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    # Both flags False -> ValueError before opening file
    with pytest.raises(ValueError):
        flatten_pdf(tmp_path / "missing.pdf", flatten_forms=False, flatten_annotations=False)

    # Plain PDF without forms/annotations -> skipped=True, no file written
    plain_res = flatten_pdf(
        fixtures_dir / "text_3_pages.pdf", output=tmp_path / "should_not_exist.pdf"
    )
    assert plain_res.skipped is True
    assert plain_res.output_path is None
    assert plain_res.output_size == 0
    assert not (tmp_path / "should_not_exist.pdf").exists()

    # Encrypted PDF: empty password -> EncryptedPdfError, wrong -> InvalidPasswordError
    src_form = _make_form_and_checkbox_pdf(tmp_path / "plain_form.pdf")
    locked = tmp_path / "locked_form.pdf"
    with pikepdf.open(src_form) as pdf:
        pdf.save(locked, encryption=pikepdf.Encryption(user="pw123", owner="own456", R=6))

    with pytest.raises(EncryptedPdfError):
        flatten_pdf(locked)
    with pytest.raises(InvalidPasswordError):
        flatten_pdf(locked, password="wrong")
    unlocked_res = flatten_pdf(locked, password="pw123", output=tmp_path / "unlocked_flat.pdf")
    assert not unlocked_res.skipped
    assert unlocked_res.encryption_removed is True

    # output=source redirects safely without overwriting original
    orig_bytes = src_form.read_bytes()
    safe_res = flatten_pdf(src_form, output=src_form)
    assert safe_res.output_path == tmp_path / "plain_form_flattened.pdf"
    assert src_form.read_bytes() == orig_bytes

    # Cancellation leaves no .tmp files behind
    cancel_dir = tmp_path / "cancel_dir"
    cancel_dir.mkdir()
    with pytest.raises(CancelledError):
        flatten_pdf(src_form, output=cancel_dir / "out.pdf", is_cancelled=lambda: True)
    assert list(cancel_dir.iterdir()) == []

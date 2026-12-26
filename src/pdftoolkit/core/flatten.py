"""Pure-Python vector-preserving PDF form field and annotation flattening."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pikepdf

from pdftoolkit.core._io import (
    create_temp_file,
    detect_pdfa_part,
    file_size,
    has_digital_signature,
    move_temp_into_place,
    paths_refer_to_same_file,
    remove_file,
    save_pdf_to_temp,
)
from pdftoolkit.core.errors import (
    CancelledError,
    CorruptedPdfError,
    EncryptedPdfError,
    InvalidPasswordError,
    PdfAccessError,
    PdfNotFoundError,
    PdfWriteError,
)
from pdftoolkit.core.paths import (
    default_flattened_output_path,
    has_reserved_windows_component,
)

ProgressCallback = Callable[[int, int], None]
CancelCheck = Callable[[], bool]

# PDF annotation flag bits (ISO 32000-1 Table 165)
_FLAG_HIDDEN = 1 << 1  # bit 2
_FLAG_NO_VIEW = 1 << 5  # bit 6


@dataclass(frozen=True, slots=True)
class FlattenResult:
    """Summary returned by ``flatten_pdf``."""

    source_path: Path
    output_path: Path | None
    total_pages: int
    flattened_pages: int
    flattened_forms: int
    flattened_annotations: int
    output_size: int
    skipped: bool = False
    has_digital_signature: bool = False
    encryption_removed: bool = False
    is_pdfa: bool = False


def _check_cancelled(is_cancelled: CancelCheck | None, path: Path) -> None:
    if is_cancelled is not None and is_cancelled():
        raise CancelledError(path)


def _open_pdf_with_password(path: Path, password: str = "") -> pikepdf.Pdf:
    """Open ``path`` using ``password`` without ever logging password contents."""
    if not path.is_file():
        raise PdfNotFoundError(path)
    try:
        return pikepdf.open(path, password=password)
    except pikepdf.PasswordError as exc:
        if password == "":
            raise EncryptedPdfError(path) from exc
        raise InvalidPasswordError(path, "Incorrect password for PDF") from exc
    except pikepdf.PdfError as exc:
        raise CorruptedPdfError(path) from exc
    except FileNotFoundError as exc:
        raise PdfNotFoundError(path) from exc
    except OSError as exc:
        raise PdfAccessError(path) from exc


def _resolve_non_overwriting_output(src_path: Path, output: Path | None) -> Path:
    desired = Path(output) if output is not None else default_flattened_output_path(src_path)
    if paths_refer_to_same_file(src_path, desired):
        desired = default_flattened_output_path(desired)
    if has_reserved_windows_component(desired) or not desired.parent.is_dir():
        raise PdfWriteError(desired)
    return desired


def _parse_rect(obj: pikepdf.Object | None) -> tuple[float, float, float, float] | None:
    if not isinstance(obj, pikepdf.Array) or len(obj) < 4:
        return None
    try:
        x0, y0, x1, y1 = (float(obj[0]), float(obj[1]), float(obj[2]), float(obj[3]))
    except (TypeError, ValueError):
        return None
    llx, urx = min(x0, x1), max(x0, x1)
    lly, ury = min(y0, y1), max(y0, y1)
    if urx <= llx or ury <= lly:
        return None
    return llx, lly, urx, ury


def _is_hidden_or_noview(annot: pikepdf.Dictionary) -> bool:
    try:
        flags = int(annot.get("/F", 0))
    except (TypeError, ValueError):
        return False
    return bool(flags & (_FLAG_HIDDEN | _FLAG_NO_VIEW))


def _resolve_appearance_stream(annot: pikepdf.Dictionary) -> pikepdf.Stream | None:
    ap = annot.get("/AP")
    if not isinstance(ap, pikepdf.Dictionary):
        return None
    normal = ap.get("/N")
    if isinstance(normal, pikepdf.Stream):
        return normal
    if isinstance(normal, pikepdf.Dictionary):
        state = annot.get("/AS")
        if state is None:
            val = annot.get("/V")
            if isinstance(val, pikepdf.Name):
                state = val
        if state is not None:
            chosen = normal.get(state)
            if isinstance(chosen, pikepdf.Stream):
                return chosen
        # Do not guess an arbitrary state if /AS is missing and /Off is not appropriate.
    return None


def _extract_fallback_text(annot: pikepdf.Dictionary, subtype: str) -> str:
    """Return text to draw when ``/AP /N`` is absent on a filled widget or FreeText annot."""
    if subtype == "/Widget":
        raw_val = annot.get("/V")
        if raw_val is None:
            parent = annot.get("/Parent")
            if isinstance(parent, pikepdf.Dictionary):
                raw_val = parent.get("/V")
        if raw_val is None:
            return ""
        if isinstance(raw_val, pikepdf.Name):
            name_str = str(raw_val).lstrip("/")
            return "" if name_str in ("", "Off") else name_str
        text = str(raw_val).strip()
        return text
    if subtype == "/FreeText":
        raw_contents = annot.get("/Contents")
        if raw_contents is None:
            return ""
        return str(raw_contents).strip()
    return ""


def _pdf_literal_string(text: str) -> bytes:
    """Encode ``text`` into a WinAnsi-safe PDF literal string inside ``(...)``."""
    raw = text.encode("latin-1", errors="replace")
    escaped = raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
    return b"(" + escaped + b")"


def _build_fallback_text_form(
    pdf: pikepdf.Pdf,
    text: str,
    width: float,
    height: float,
) -> pikepdf.Stream:
    """Synthesize a vector Form XObject displaying ``text`` inside ``(0, 0, width, height)``."""
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
            Encoding=pikepdf.Name.WinAnsiEncoding,
        )
    )
    font_size = max(6.0, min(14.0, height * 0.62))
    baseline_y = max(2.0, (height - font_size) * 0.5 + font_size * 0.15)
    literal = _pdf_literal_string(text)
    content = (
        f"q\nBT /Helv {font_size:.2f} Tf 0 g 2.50 {baseline_y:.2f} Td ".encode("ascii")
        + literal
        + b" Tj ET\nQ\n"
    )
    form = pikepdf.Stream(pdf, content)
    form.Type = pikepdf.Name.XObject
    form.Subtype = pikepdf.Name.Form
    form.BBox = pikepdf.Array([0, 0, width, height])
    form.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(Helv=font))
    return pdf.make_indirect(form)


def _compute_placement_ctm(
    ap_stream: pikepdf.Stream,
    rect: tuple[float, float, float, float],
) -> tuple[float, float, float, float, float, float]:
    """Compute CTM mapping transformed appearance ``/BBox`` onto ``rect`` (ISO 32000-1 12.5.5)."""
    llx, lly, urx, ury = rect
    rw, rh = urx - llx, ury - lly

    bbox = _parse_rect(ap_stream.get("/BBox"))
    if bbox is None:
        return (1.0, 0.0, 0.0, 1.0, llx, lly)

    bx0, by0, bx1, by1 = bbox
    corners = [(bx0, by0), (bx1, by0), (bx1, by1), (bx0, by1)]
    raw_matrix = ap_stream.get("/Matrix")
    if isinstance(raw_matrix, pikepdf.Array) and len(raw_matrix) >= 6:
        try:
            a, b, c, d, e, f = (float(raw_matrix[i]) for i in range(6))
        except (TypeError, ValueError):
            a, b, c, d, e, f = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    else:
        a, b, c, d, e, f = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

    tx_corners = [(a * x + c * y + e, b * x + d * y + f) for x, y in corners]
    min_x = min(px for px, _ in tx_corners)
    max_x = max(px for px, _ in tx_corners)
    min_y = min(py for _, py in tx_corners)
    max_y = max(py for _, py in tx_corners)
    tw, th = max_x - min_x, max_y - min_y
    if tw <= 1e-6 or th <= 1e-6:
        return (1.0, 0.0, 0.0, 1.0, llx, lly)

    sx = rw / tw
    sy = rh / th
    tx = llx - sx * min_x
    ty = lly - sy * min_y
    return (sx, 0.0, 0.0, sy, tx, ty)


def _ensure_page_xobjects(page: pikepdf.Page) -> pikepdf.Dictionary:
    resources = page.obj.get("/Resources")
    if not isinstance(resources, pikepdf.Dictionary):
        resources = pikepdf.Dictionary()
        page.obj.Resources = resources
    xobjects = resources.get("/XObject")
    if not isinstance(xobjects, pikepdf.Dictionary):
        xobjects = pikepdf.Dictionary()
        resources.XObject = xobjects
    return xobjects


def _next_xobject_name(xobjects: pikepdf.Dictionary, counter: list[int]) -> str:
    while True:
        name = f"FlatAP{counter[0]}"
        counter[0] += 1
        if f"/{name}" not in xobjects:
            return name


def _append_overlay_commands(pdf: pikepdf.Pdf, page: pikepdf.Page, overlay: bytes) -> None:
    """Wrap existing page content in ``q ... Q`` and append vector overlay commands."""
    save_stream = pdf.make_stream(b"q\n")
    end_stream = pdf.make_stream(b"\nQ\n" + overlay)
    contents = page.obj.get("/Contents")
    if contents is None:
        page.obj.Contents = pdf.make_stream(overlay)
    elif isinstance(contents, pikepdf.Array):
        new_arr = pikepdf.Array([save_stream])
        for item in contents:
            new_arr.append(item)
        new_arr.append(end_stream)
        page.obj.Contents = new_arr
    else:
        page.obj.Contents = pikepdf.Array([save_stream, contents, end_stream])


def _annot_matches_target(
    subtype: str,
    *,
    flatten_forms: bool,
    flatten_annotations: bool,
) -> bool:
    if subtype == "/Link":
        return False
    if subtype == "/Widget":
        return flatten_forms
    return flatten_annotations


def _has_anything_to_flatten(
    pdf: pikepdf.Pdf,
    *,
    flatten_forms: bool,
    flatten_annotations: bool,
) -> bool:
    if flatten_forms and isinstance(pdf.Root, pikepdf.Dictionary) and "/AcroForm" in pdf.Root:
        return True
    for page in pdf.pages:
        annots = page.obj.get("/Annots")
        if not isinstance(annots, pikepdf.Array):
            continue
        for annot in annots:
            if not isinstance(annot, pikepdf.Dictionary):
                continue
            subtype = str(annot.get("/Subtype", ""))
            if _annot_matches_target(
                subtype,
                flatten_forms=flatten_forms,
                flatten_annotations=flatten_annotations,
            ):
                return True
    return False


def flatten_pdf(
    source: Path,
    *,
    flatten_forms: bool = True,
    flatten_annotations: bool = True,
    password: str = "",
    output: Path | None = None,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> FlattenResult:
    """Flatten interactive form fields and/or annotations into page vector streams.

    Leaves ``source`` untouched. ``/Link`` annotations are always preserved.
    When neither forms nor matching annotations exist, returns ``skipped=True``
    without writing an output file.
    """
    if not flatten_forms and not flatten_annotations:
        raise ValueError("At least one of flatten_forms or flatten_annotations must be True")

    src_path = Path(source)
    desired_output = _resolve_non_overwriting_output(src_path, output)

    with _open_pdf_with_password(src_path, password) as pdf:
        total_pages = len(pdf.pages)
        sig = has_digital_signature(pdf)
        was_encrypted = bool(pdf.is_encrypted)
        pdfa_part = detect_pdfa_part(pdf)

        if not _has_anything_to_flatten(
            pdf, flatten_forms=flatten_forms, flatten_annotations=flatten_annotations
        ):
            if progress is not None:
                progress(total_pages, total_pages)
            return FlattenResult(
                source_path=src_path,
                output_path=None,
                total_pages=total_pages,
                flattened_pages=0,
                flattened_forms=0,
                flattened_annotations=0,
                output_size=0,
                skipped=True,
                has_digital_signature=sig,
                encryption_removed=was_encrypted,
                is_pdfa=pdfa_part is not None,
            )

        temp_path = create_temp_file(desired_output)
        committed = False
        flattened_pages = 0
        flattened_forms = 0
        flattened_annotations = 0
        name_counter = [0]

        try:
            for page_idx, page in enumerate(pdf.pages):
                _check_cancelled(is_cancelled, src_path)
                annots = page.obj.get("/Annots")
                page_changed = False

                if isinstance(annots, pikepdf.Array):
                    remaining = pikepdf.Array()
                    overlay_cmds: list[bytes] = []
                    xobjects: pikepdf.Dictionary | None = None

                    for raw_annot in annots:
                        if not isinstance(raw_annot, pikepdf.Dictionary):
                            remaining.append(raw_annot)
                            continue
                        subtype = str(raw_annot.get("/Subtype", ""))
                        if not _annot_matches_target(
                            subtype,
                            flatten_forms=flatten_forms,
                            flatten_annotations=flatten_annotations,
                        ):
                            remaining.append(raw_annot)
                            continue

                        page_changed = True
                        if subtype == "/Widget":
                            flattened_forms += 1
                        else:
                            flattened_annotations += 1

                        if _is_hidden_or_noview(raw_annot):
                            continue

                        rect = _parse_rect(raw_annot.get("/Rect"))
                        if rect is None:
                            continue

                        ap_stream = _resolve_appearance_stream(raw_annot)
                        form_obj: pikepdf.Stream | None = None
                        if ap_stream is not None:
                            form_obj = (
                                ap_stream if ap_stream.is_indirect else pdf.make_indirect(ap_stream)
                            )
                        else:
                            fallback_text = _extract_fallback_text(raw_annot, subtype)
                            if fallback_text:
                                rw = rect[2] - rect[0]
                                rh = rect[3] - rect[1]
                                form_obj = _build_fallback_text_form(pdf, fallback_text, rw, rh)

                        if form_obj is not None:
                            if xobjects is None:
                                xobjects = _ensure_page_xobjects(page)
                            xo_name = _next_xobject_name(xobjects, name_counter)
                            xobjects[f"/{xo_name}"] = form_obj
                            a, b, c, d, e, f = _compute_placement_ctm(form_obj, rect)
                            cmd = (
                                f"q {a:.6g} {b:.6g} {c:.6g} {d:.6g} {e:.6g} {f:.6g} cm "
                                f"/{xo_name} Do Q\n"
                            ).encode("ascii")
                            overlay_cmds.append(cmd)

                    if page_changed:
                        flattened_pages += 1
                        if overlay_cmds:
                            _append_overlay_commands(pdf, page, b"".join(overlay_cmds))
                        if len(remaining) > 0:
                            page.obj.Annots = remaining
                        elif "/Annots" in page.obj:
                            del page.obj["/Annots"]

                if progress is not None:
                    progress(page_idx + 1, total_pages)

            if (
                flatten_forms
                and isinstance(pdf.Root, pikepdf.Dictionary)
                and "/AcroForm" in pdf.Root
            ):
                del pdf.Root["/AcroForm"]

            _check_cancelled(is_cancelled, src_path)
            save_pdf_to_temp(
                pdf,
                temp_path,
                desired_output,
                preserve_object_streams=(pdfa_part == 1),
            )
        except BaseException:
            if not committed:
                remove_file(temp_path)
            raise

    try:
        final_path = move_temp_into_place(temp_path, desired_output)
        committed = True
    finally:
        if not committed:
            remove_file(temp_path)
    return FlattenResult(
        source_path=src_path,
        output_path=final_path,
        total_pages=total_pages,
        flattened_pages=flattened_pages,
        flattened_forms=flattened_forms,
        flattened_annotations=flattened_annotations,
        output_size=file_size(final_path, report_as=final_path),
        skipped=False,
        has_digital_signature=sig,
        encryption_removed=was_encrypted,
        is_pdfa=pdfa_part is not None,
    )

"""Pure-Python PDF page deletion, reordering, and rotation via pikepdf.

Builds a new PDF containing the caller-specified subset and sequence of 0-based
source pages, applying relative clockwise rotations (``0``, ``90``, ``180``, or
``270`` degrees) modulo 360. The source PDF is never modified or overwritten.
"""

from collections.abc import Callable, Sequence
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
    InvalidPageEditError,
    PdfWriteError,
)
from pdftoolkit.core.paths import (
    default_edited_output_path,
    has_reserved_windows_component,
)
from pdftoolkit.core.placement import inherited_page_value
from pdftoolkit.core.reader import open_pdf

ProgressCallback = Callable[[int, int], None]
CancelCheck = Callable[[], bool]

VALID_ROTATIONS: tuple[int, int, int, int] = (0, 90, 180, 270)


@dataclass(frozen=True, slots=True)
class PageSpec:
    """Instruction for a single output page in ``edit_pdf_pages``.

    Attributes:
        source_index: **0-based** index into ``source`` PDF's pages
            (``0 <= source_index < total_pages``).
        rotation: Relative clockwise rotation in degrees (``0``, ``90``, ``180``,
            or ``270``) added modulo 360 to the source page's existing rotation.
    """

    source_index: int
    rotation: int = 0


@dataclass(frozen=True, slots=True)
class PageEditResult:
    """Outcome of ``edit_pdf_pages``.

    Attributes:
        source_path: Input PDF path (never modified).
        output_path: Final written edited PDF path.
        source_pages: Total page count of the input PDF.
        output_pages: Total page count of the edited output PDF.
        removed_count: Number of source pages omitted from the output.
        rotated_count: Number of output pages with a non-zero ``rotation`` delta.
        reordered: ``True`` if the relative order of kept pages changed;
            ``False`` when pages were only deleted or rotated in original order.
        output_size: Size of the output PDF in bytes.
        has_digital_signature: ``True`` if the source PDF contained a digital signature.
        encryption_removed: ``True`` if the source PDF had owner-password encryption.
        is_pdfa: ``True`` if the source PDF declared PDF/A metadata.
    """

    source_path: Path
    output_path: Path
    source_pages: int
    output_pages: int
    removed_count: int
    rotated_count: int
    reordered: bool
    output_size: int
    has_digital_signature: bool = False
    encryption_removed: bool = False
    is_pdfa: bool = False


def _validate_page_specs(
    pages: Sequence[PageSpec],
    *,
    total_pages: int,
    source_path: Path,
) -> tuple[PageSpec, ...]:
    """Validate ``pages`` before creating any file and return an immutable tuple."""
    if isinstance(pages, (str, bytes)):
        raise InvalidPageEditError("pages must be a sequence of PageSpec", path=source_path)
    try:
        specs = tuple(pages)
    except TypeError as exc:
        raise InvalidPageEditError(
            "pages must be a sequence of PageSpec",
            path=source_path,
        ) from exc

    if not specs:
        raise InvalidPageEditError(
            "At least one page must remain; pages list cannot be empty",
            path=source_path,
        )

    seen_indices: set[int] = set()
    for spec in specs:
        if not isinstance(spec, PageSpec):
            raise InvalidPageEditError(
                f"Expected PageSpec instance, got {type(spec).__name__}",
                path=source_path,
            )

        idx = spec.source_index
        if isinstance(idx, bool) or not isinstance(idx, int):
            raise InvalidPageEditError(
                f"source_index must be an int (not bool), got {idx!r}",
                path=source_path,
            )
        if idx < 0 or idx >= total_pages:
            raise InvalidPageEditError(
                f"source_index {idx} is out of bounds for {total_pages}-page document",
                path=source_path,
            )
        if idx in seen_indices:
            raise InvalidPageEditError(
                f"Duplicate source_index {idx} is not allowed",
                path=source_path,
            )
        seen_indices.add(idx)

        rot = spec.rotation
        if isinstance(rot, bool) or not isinstance(rot, int) or rot not in VALID_ROTATIONS:
            raise InvalidPageEditError(
                f"rotation must be one of {VALID_ROTATIONS}, got {rot!r}",
                path=source_path,
            )

    return specs


def _resolve_edited_output(source_path: Path, output: Path | str | None) -> Path:
    """Return desired output path, redirecting away if ``output`` matches ``source_path``."""
    if output is None:
        return default_edited_output_path(source_path)
    candidate = Path(output)
    if paths_refer_to_same_file(source_path, candidate):
        return default_edited_output_path(candidate)
    return candidate


def _effective_page_rotation(page: pikepdf.Page) -> int:
    """Return ``page``'s effective ``/Rotate`` angle modulo 360 (including inherited)."""
    raw_rotate = inherited_page_value(page.obj, "/Rotate")
    if raw_rotate is None:
        return 0
    try:
        return int(raw_rotate) % 360
    except (TypeError, ValueError):
        return 0


def edit_pdf_pages(
    source: Path | str,
    pages: Sequence[PageSpec],
    *,
    output: Path | str | None = None,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> PageEditResult:
    """Delete, reorder, and/or rotate pages of ``source`` into a new PDF file.

    ``source`` is opened read-only and never modified or overwritten. All
    ``PageSpec`` entries are validated before creating any file on disk.

    Args:
        source: Path to the input PDF file.
        pages: Non-empty sequence of unique 0-based ``PageSpec`` instructions.
        output: Desired output path. Defaults to ``<stem>_edited.pdf`` next to ``source``.
        progress: Called as ``progress(done, total)``; ``done == total`` on completion.
        is_cancelled: Polled between steps; returning ``True`` aborts cleanly.

    Returns:
        A ``PageEditResult`` summarizing page counts, edits, size, and integrity flags.

    Raises:
        PdfNotFoundError, PdfAccessError: ``source`` cannot be read.
        EncryptedPdfError: ``source`` requires a user password.
        CorruptedPdfError: ``source`` is invalid or contains zero pages.
        InvalidPageEditError: ``pages`` is empty, has out-of-range/duplicate indices,
            uses ``bool`` values, or specifies a rotation outside ``(0, 90, 180, 270)``.
        PdfWriteError: The output cannot be written (permissions, reserved name, disk full).
        CancelledError: ``is_cancelled`` returned ``True``; no output was produced.
    """
    source_path = Path(source)

    def report(done: int, total: int) -> None:
        if progress is not None:
            progress(done, total)

    def check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            raise CancelledError(source_path)

    check_cancelled()

    temp_path: Path | None = None
    try:
        with open_pdf(source_path) as src_pdf:
            total_pages = len(src_pdf.pages)
            if total_pages < 1:
                raise CorruptedPdfError(source_path)

            specs = _validate_page_specs(
                pages,
                total_pages=total_pages,
                source_path=source_path,
            )

            desired_output = _resolve_edited_output(source_path, output)
            if has_reserved_windows_component(desired_output):
                raise PdfWriteError(desired_output)

            encryption_removed = bool(src_pdf.is_encrypted)
            sig_present = has_digital_signature(src_pdf)
            pdfa_part = detect_pdfa_part(src_pdf)
            is_pdfa = pdfa_part is not None
            is_pdfa1 = pdfa_part == 1

            total_steps = len(specs) + 1  # +1 for final save
            check_cancelled()
            temp_path = create_temp_file(desired_output)
            report(0, total_steps)

            try:
                with pikepdf.Pdf.new() as dst:
                    use_add_pages = hasattr(dst, "add_pages_from")
                    for done, spec in enumerate(specs, start=1):
                        check_cancelled()
                        src_page = src_pdf.pages[spec.source_index]
                        existing_rot = _effective_page_rotation(src_page)

                        if use_add_pages:
                            dst.add_pages_from(src_pdf, [spec.source_index])
                        else:
                            dst.pages.append(src_page)

                        dst_page = dst.pages[-1]
                        if spec.rotation != 0:
                            new_rot = (existing_rot + spec.rotation) % 360
                            dst_page.rotate(new_rot, relative=False)
                        elif existing_rot != 0 and "/Rotate" not in dst_page.obj:
                            dst_page.rotate(existing_rot, relative=False)

                        report(done, total_steps)

                    check_cancelled()
                    save_pdf_to_temp(
                        dst,
                        temp_path,
                        desired_output,
                        preserve_object_streams=is_pdfa1,
                    )
            except pikepdf.PdfError as exc:
                raise CorruptedPdfError(source_path) from exc

        # Both dst and src_pdf handles are now closed before atomic replacement.
        check_cancelled()
        final_path = move_temp_into_place(temp_path, desired_output)
        temp_path = None
        output_size = file_size(final_path, report_as=final_path)
        report(total_steps, total_steps)

        indices = [spec.source_index for spec in specs]
        removed_count = total_pages - len(specs)
        rotated_count = sum(1 for spec in specs if spec.rotation != 0)
        reordered = indices != sorted(indices)

        return PageEditResult(
            source_path=source_path,
            output_path=final_path,
            source_pages=total_pages,
            output_pages=len(specs),
            removed_count=removed_count,
            rotated_count=rotated_count,
            reordered=reordered,
            output_size=output_size,
            has_digital_signature=sig_present,
            encryption_removed=encryption_removed,
            is_pdfa=is_pdfa,
        )
    finally:
        if temp_path is not None:
            remove_file(temp_path)

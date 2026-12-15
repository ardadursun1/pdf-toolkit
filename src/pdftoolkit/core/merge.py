"""Pure-Python PDF merging via pikepdf.

Combines two or more PDFs in exact input order without modifying any source
file. All source ``pikepdf.Pdf`` handles remain open via ``contextlib.ExitStack``
until ``dst.save()`` completes, and are closed before atomic file replacement
so no open handles remain on Windows.
"""

from collections.abc import Callable, Sequence
from contextlib import ExitStack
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
    InsufficientFilesError,
)
from pdftoolkit.core.paths import default_merged_output_path
from pdftoolkit.core.reader import open_pdf

ProgressCallback = Callable[[int, int], None]
CancelCheck = Callable[[], bool]

MIN_MERGE_FILES = 2


@dataclass(frozen=True, slots=True)
class MergeResult:
    """Outcome of ``merge_pdfs``.

    Attributes:
        source_paths: Ordered input PDF paths (never modified).
        output_path: Final written merged PDF path.
        input_count: Number of input files merged.
        total_pages: Total page count in the merged output PDF.
        output_size: Size of the merged output file in bytes.
        has_digital_signature: ``True`` if any source PDF contained a digital signature.
        encryption_removed: ``True`` if any source PDF had owner-password encryption.
        is_pdfa: ``True`` if any source PDF declared PDF/A metadata.
    """

    source_paths: tuple[Path, ...]
    output_path: Path
    input_count: int
    total_pages: int
    output_size: int
    has_digital_signature: bool = False
    encryption_removed: bool = False
    is_pdfa: bool = False


def _resolve_merge_output(source_paths: tuple[Path, ...], output: Path | str | None) -> Path:
    """Return desired output path, redirecting away if ``output`` matches any source file."""
    if output is None:
        return default_merged_output_path(source_paths[0])
    candidate = Path(output)
    if any(paths_refer_to_same_file(src, candidate) for src in source_paths):
        return default_merged_output_path(candidate)
    return candidate


def merge_pdfs(
    sources: Sequence[Path | str],
    output: Path | str | None = None,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> MergeResult:
    """Merge two or more PDFs into a new file in the given order.

    No source file is ever modified or overwritten. Output is staged to a
    temporary file in the target folder and atomically moved into a reserved
    non-overwriting path (``" (N)"`` suffix on collision).

    Args:
        sources: Sequence of at least two input PDF paths (duplicates allowed).
        output: Desired output path. Defaults to ``<first_stem>_merged.pdf``
            next to the first source file.
        progress: Called as ``progress(done, total)``; ``done == total`` at completion.
        is_cancelled: Polled between steps; returning ``True`` aborts cleanly.

    Returns:
        A ``MergeResult`` summarizing the merged output and integrity flags.

    Raises:
        InsufficientFilesError: Fewer than two input files were provided.
        PdfNotFoundError, PdfAccessError: A source file cannot be read.
        EncryptedPdfError: A source file requires a user password.
        CorruptedPdfError: A source file is invalid or damaged.
        PdfWriteError: The output cannot be written (permissions, reserved name, disk full).
        CancelledError: ``is_cancelled`` returned ``True``; no output was produced.
    """
    source_paths = tuple(Path(s) for s in sources)
    if len(source_paths) < MIN_MERGE_FILES:
        ref_path = source_paths[0] if source_paths else Path()
        raise InsufficientFilesError(ref_path, min_files=MIN_MERGE_FILES)

    first_source = source_paths[0]
    desired_output = _resolve_merge_output(source_paths, output)

    def report(done: int, total: int) -> None:
        if progress is not None:
            progress(done, total)

    def check_cancelled(current_path: Path = first_source) -> None:
        if is_cancelled is not None and is_cancelled():
            raise CancelledError(current_path)

    total_steps = len(source_paths) + 1  # +1 for final save

    temp_path: Path | None = None
    try:
        check_cancelled()
        # Verify writable target folder and non-reserved name before opening inputs.
        temp_path = create_temp_file(desired_output)
        report(0, total_steps)

        total_pages = 0
        any_signature = False
        any_encryption_removed = False
        any_pdfa = False
        any_pdfa1 = False

        with ExitStack() as stack:
            dst = stack.enter_context(pikepdf.Pdf.new())
            src_pdf: pikepdf.Pdf | None = None

            for done, src_path in enumerate(source_paths, start=1):
                check_cancelled(src_path)
                src_pdf = stack.enter_context(open_pdf(src_path))
                try:
                    if src_pdf.is_encrypted:
                        any_encryption_removed = True
                    if not any_signature and has_digital_signature(src_pdf):
                        any_signature = True
                    pdfa_part = detect_pdfa_part(src_pdf)
                    if pdfa_part is not None:
                        any_pdfa = True
                        if pdfa_part == 1:
                            any_pdfa1 = True

                    page_count = len(src_pdf.pages)
                    if hasattr(dst, "add_pages_from"):
                        dst.add_pages_from(src_pdf)
                    else:
                        dst.pages.extend(src_pdf.pages)
                    total_pages += page_count
                except pikepdf.PdfError as exc:
                    raise CorruptedPdfError(src_path) from exc

                report(done, total_steps)

            # Drop local handle reference before ExitStack closes all PDFs.
            src_pdf = None

            check_cancelled()
            try:
                save_pdf_to_temp(
                    dst,
                    temp_path,
                    desired_output,
                    preserve_object_streams=any_pdfa1,
                )
            except pikepdf.PdfError as exc:
                raise CorruptedPdfError(first_source) from exc

        check_cancelled()
        final_path = move_temp_into_place(temp_path, desired_output)
        temp_path = None
        output_size = file_size(final_path, report_as=final_path)
        report(total_steps, total_steps)

        return MergeResult(
            source_paths=source_paths,
            output_path=final_path,
            input_count=len(source_paths),
            total_pages=total_pages,
            output_size=output_size,
            has_digital_signature=any_signature,
            encryption_removed=any_encryption_removed,
            is_pdfa=any_pdfa,
        )
    finally:
        if temp_path is not None:
            remove_file(temp_path)

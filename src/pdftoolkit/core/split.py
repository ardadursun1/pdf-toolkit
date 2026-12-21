"""Pure-Python PDF splitting via pikepdf.

Supports splitting a source PDF by 1-based inclusive page ranges (``RANGES``),
into individual single-page files (``EVERY_PAGE``), or into fixed-size chunks
(``EVERY_N_PAGES``). The source file is never modified or overwritten, and any
cancellation or mid-run failure rolls back all files created during the call.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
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
    InvalidPageRangeError,
    PdfWriteError,
)
from pdftoolkit.core.paths import (
    default_split_output_path,
    has_reserved_windows_component,
)
from pdftoolkit.core.reader import open_pdf

ProgressCallback = Callable[[int, int], None]
CancelCheck = Callable[[], bool]


class SplitMode(StrEnum):
    """Supported PDF splitting modes."""

    RANGES = "ranges"
    EVERY_PAGE = "every_page"
    EVERY_N_PAGES = "every_n_pages"


@dataclass(frozen=True, slots=True)
class SplitResult:
    """Outcome of ``split_pdf``.

    Attributes:
        source_path: Input PDF path (never modified).
        output_paths: Ordered paths of all newly written split PDF files.
        output_dir: Directory where output files were written.
        mode: Split mode used for this operation.
        source_pages: Total page count of the source PDF.
        output_count: Number of output PDF files produced.
        total_output_size: Sum of sizes (in bytes) of all produced output files.
        has_digital_signature: ``True`` if the source PDF contained a digital signature.
        encryption_removed: ``True`` if the source PDF had owner-password encryption.
        is_pdfa: ``True`` if the source PDF declared PDF/A metadata.
    """

    source_path: Path
    output_paths: tuple[Path, ...]
    output_dir: Path
    mode: SplitMode
    source_pages: int
    output_count: int
    total_output_size: int
    has_digital_signature: bool = False
    encryption_removed: bool = False
    is_pdfa: bool = False


def _parse_positive_page_int(token: str, *, full_spec: str) -> int:
    """Parse an ASCII unsigned positive page integer or raise ``InvalidPageRangeError``."""
    if not token or not token.isascii() or not token.isdigit():
        raise InvalidPageRangeError(f"Invalid page number {token!r} in range {full_spec!r}")
    value = int(token)
    if value < 1:
        raise InvalidPageRangeError(f"Page numbers must be >= 1 in range {full_spec!r}")
    return value


def parse_page_ranges(spec: str, total_pages: int) -> tuple[tuple[int, int], ...]:
    """Parse a 1-based inclusive page range string such as ``"1-3, 5, 8-10"``.

    Preserves the exact order specified by the user.

    Args:
        spec: Comma-separated 1-based page numbers or ``start-end`` ranges.
        total_pages: Total page count of the source PDF (must be ``>= 1``).

    Returns:
        Tuple of ``(start_page, end_page)`` 1-based inclusive pairs.

    Raises:
        InvalidPageRangeError: ``spec`` is empty, malformed, descending, or out of bounds.
    """
    if isinstance(total_pages, bool) or not isinstance(total_pages, int) or total_pages < 1:
        raise InvalidPageRangeError("Document must contain at least 1 page")
    if not isinstance(spec, str) or not spec.strip():
        raise InvalidPageRangeError("Page range specification cannot be empty")

    ranges: list[tuple[int, int]] = []
    for raw_part in spec.split(","):
        part = raw_part.strip()
        if not part:
            raise InvalidPageRangeError(f"Empty range segment in {spec!r}")

        if "-" in part:
            endpoints = part.split("-")
            if len(endpoints) != 2:
                raise InvalidPageRangeError(f"Malformed page range segment {part!r}")
            start_str, end_str = endpoints[0].strip(), endpoints[1].strip()
            if not start_str or not end_str:
                raise InvalidPageRangeError(f"Incomplete page range segment {part!r}")
            start = _parse_positive_page_int(start_str, full_spec=spec)
            end = _parse_positive_page_int(end_str, full_spec=spec)
            if start > end:
                raise InvalidPageRangeError(f"Descending page range {start}-{end} is not allowed")
        else:
            start = _parse_positive_page_int(part, full_spec=spec)
            end = start

        if end > total_pages:
            raise InvalidPageRangeError(f"Page {end} exceeds document page count ({total_pages})")

        ranges.append((start, end))

    return tuple(ranges)


def _range_suffix(start: int, end: int) -> str:
    """Return ``page_<N>`` for a single page or ``pages_<S>-<E>`` for a multi-page span."""
    if start == end:
        return f"page_{start}"
    return f"pages_{start}-{end}"


def _build_split_plan(
    *,
    source_path: Path,
    split_mode: SplitMode,
    total_pages: int,
    page_ranges: str | None,
    every_n: int | None,
) -> list[tuple[tuple[int, int], str]]:
    """Validate mode arguments and return ``[((start, end), suffix), ...]``."""
    if split_mode is SplitMode.RANGES:
        if page_ranges is None or not isinstance(page_ranges, str):
            raise InvalidPageRangeError(
                "page_ranges must be provided when mode is SplitMode.RANGES",
                path=source_path,
            )
        try:
            parsed = parse_page_ranges(page_ranges, total_pages)
        except InvalidPageRangeError as exc:
            raise InvalidPageRangeError(exc.reason, path=source_path) from exc
        return [((start, end), _range_suffix(start, end)) for start, end in parsed]

    if split_mode is SplitMode.EVERY_PAGE:
        width = len(str(total_pages))
        return [((page, page), f"page_{page:0{width}d}") for page in range(1, total_pages + 1)]

    if split_mode is SplitMode.EVERY_N_PAGES:
        if (
            every_n is None
            or isinstance(every_n, bool)
            or not isinstance(every_n, int)
            or every_n < 1
        ):
            raise InvalidPageRangeError(
                "every_n must be an integer >= 1 when mode is SplitMode.EVERY_N_PAGES",
                path=source_path,
            )
        if every_n >= total_pages:
            return [((1, total_pages), f"pages_1-{total_pages}")]
        plan: list[tuple[tuple[int, int], str]] = []
        for start in range(1, total_pages + 1, every_n):
            end = min(start + every_n - 1, total_pages)
            plan.append(((start, end), _range_suffix(start, end)))
        return plan

    raise InvalidPageRangeError(f"Unsupported split mode: {split_mode!r}", path=source_path)


def _resolve_split_output(source_path: Path, suffix: str, target_dir: Path) -> Path:
    """Build desired split path, redirecting away if it could ever alias ``source_path``."""
    candidate = default_split_output_path(source_path, suffix, target_dir)
    if paths_refer_to_same_file(source_path, candidate):
        return default_split_output_path(candidate, suffix, target_dir)
    return candidate


def split_pdf(
    source: Path | str,
    mode: SplitMode,
    *,
    output_dir: Path | str | None = None,
    page_ranges: str | None = None,
    every_n: int | None = None,
    progress: ProgressCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> SplitResult:
    """Split ``source`` into one or more new PDF files according to ``mode``.

    No existing file (including ``source``) is ever modified or overwritten.
    If cancelled or if writing any part fails, all temporary and newly created
    output files from this invocation are deleted before re-raising.

    Args:
        source: Path to the source PDF file.
        mode: Splitting strategy (``RANGES``, ``EVERY_PAGE``, or ``EVERY_N_PAGES``).
        output_dir: Target folder for output files; defaults to ``source.parent``.
        page_ranges: Required for ``SplitMode.RANGES`` (e.g. ``"1-3, 5, 8-10"``).
        every_n: Required for ``SplitMode.EVERY_N_PAGES`` (integer ``>= 1``).
        progress: Called as ``progress(done, total)`` after each part.
        is_cancelled: Polled between steps; returning ``True`` aborts and rolls back.

    Returns:
        A ``SplitResult`` summarizing all produced files and integrity flags.

    Raises:
        PdfNotFoundError, PdfAccessError: ``source`` cannot be read.
        EncryptedPdfError: ``source`` requires a user password.
        CorruptedPdfError: ``source`` is invalid or contains zero pages.
        InvalidPageRangeError: ``mode`` arguments or page ranges are invalid.
        PdfWriteError: ``output_dir`` is missing/unwritable or uses a reserved name.
        CancelledError: ``is_cancelled`` returned ``True``; all partial outputs removed.
    """
    source_path = Path(source)
    target_dir = Path(output_dir) if output_dir is not None else source_path.parent

    def report(done: int, total: int) -> None:
        if progress is not None:
            progress(done, total)

    def check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            raise CancelledError(source_path)

    check_cancelled()

    try:
        split_mode = mode if isinstance(mode, SplitMode) else SplitMode(mode)
    except ValueError as exc:
        raise InvalidPageRangeError(
            f"Unsupported split mode: {mode!r}",
            path=source_path,
        ) from exc

    with open_pdf(source_path) as src_pdf:
        total_pages = len(src_pdf.pages)
        if total_pages < 1:
            raise CorruptedPdfError(source_path)

        plan = _build_split_plan(
            source_path=source_path,
            split_mode=split_mode,
            total_pages=total_pages,
            page_ranges=page_ranges,
            every_n=every_n,
        )

        # Validate target directory and all desired filenames before creating any file.
        if (
            has_reserved_windows_component(target_dir)
            or not target_dir.exists()
            or not target_dir.is_dir()
        ):
            raise PdfWriteError(target_dir)

        desired_paths = [
            _resolve_split_output(source_path, suffix, target_dir) for _, suffix in plan
        ]
        for desired in desired_paths:
            if has_reserved_windows_component(desired):
                raise PdfWriteError(desired)

        encryption_removed = bool(src_pdf.is_encrypted)
        sig_present = has_digital_signature(src_pdf)
        pdfa_part = detect_pdfa_part(src_pdf)
        is_pdfa = pdfa_part is not None
        is_pdfa1 = pdfa_part == 1

        total_parts = len(plan)
        created_outputs: list[Path] = []
        current_temp: Path | None = None
        total_output_size = 0

        try:
            check_cancelled()
            # Probe folder writability upfront using the first part's temp file.
            current_temp = create_temp_file(desired_paths[0])
            report(0, total_parts)

            for idx, (((start_page, end_page), _suffix), desired) in enumerate(
                zip(plan, desired_paths, strict=True),
                start=1,
            ):
                check_cancelled()
                if current_temp is None:
                    current_temp = create_temp_file(desired)

                try:
                    with pikepdf.Pdf.new() as dst:
                        if hasattr(dst, "add_pages_from"):
                            dst.add_pages_from(src_pdf, range(start_page - 1, end_page))
                        else:
                            dst.pages.extend(src_pdf.pages[start_page - 1 : end_page])
                        check_cancelled()
                        save_pdf_to_temp(
                            dst,
                            current_temp,
                            desired,
                            preserve_object_streams=is_pdfa1,
                        )
                except pikepdf.PdfError as exc:
                    raise CorruptedPdfError(source_path) from exc

                check_cancelled()
                final_path = move_temp_into_place(current_temp, desired)
                current_temp = None
                created_outputs.append(final_path)
                total_output_size += file_size(final_path, report_as=final_path)
                report(idx, total_parts)

        except BaseException:
            if current_temp is not None:
                remove_file(current_temp)
                current_temp = None
            for created in reversed(created_outputs):
                remove_file(created)
            raise

    return SplitResult(
        source_path=source_path,
        output_paths=tuple(created_outputs),
        output_dir=target_dir,
        mode=split_mode,
        source_pages=total_pages,
        output_count=len(created_outputs),
        total_output_size=total_output_size,
        has_digital_signature=sig_present,
        encryption_removed=encryption_removed,
        is_pdfa=is_pdfa,
    )

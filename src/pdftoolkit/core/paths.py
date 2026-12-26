"""Safe output path selection. Never returns a path that would overwrite an existing file."""

from collections.abc import Iterator
from pathlib import Path

from pdftoolkit.core.errors import PdfWriteError

PDF_SUFFIX = ".pdf"
MERGED_TAG = "merged"
EDITED_TAG = "edited"
IMAGES_PDF_TAG = "images"
PROTECTED_TAG = "protected"
UNLOCKED_TAG = "unlocked"
CLEANED_TAG = "cleaned"
WATERMARKED_TAG = "watermarked"
NUMBERED_TAG = "numbered"
FLATTENED_TAG = "flattened"
MAX_NUMBERED_CANDIDATES = 10_000
WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def is_reserved_windows_name(path: Path) -> bool:
    """Return ``True`` if ``path`` uses a reserved Windows device name (e.g. ``CON.pdf``)."""
    name = path.name
    if not name:
        return False
    stem_before_first_dot = name.split(".", 1)[0].rstrip(" ")
    return stem_before_first_dot.upper() in WINDOWS_RESERVED_NAMES


def has_reserved_windows_component(path: Path) -> bool:
    """Return ``True`` if ``path`` or any of its directory components is a Windows device name."""
    if is_reserved_windows_name(path):
        return True
    return any(is_reserved_windows_name(Path(part)) for part in path.parts)


def default_output_path(
    source: Path,
    tag: str = "compressed",
    output_dir: Path | None = None,
) -> Path:
    """Return ``<dir>/<stem>_<tag>.pdf`` in ``output_dir`` or next to ``source``.

    Args:
        source: The input file.
        tag: Operation tag such as ``"compressed"``.
        output_dir: Optional target folder; defaults to ``source.parent``.
    """
    src = Path(source)
    default_path = src.with_name(f"{src.stem}_{tag}{PDF_SUFFIX}")
    if output_dir is None:
        return default_path
    return Path(output_dir) / default_path.name


def default_merged_output_path(first_source: Path, output_dir: Path | None = None) -> Path:
    """Return ``<dir>/<first_stem>_merged.pdf`` in ``output_dir`` or next to ``first_source``.

    Args:
        first_source: The first input PDF file whose stem is used for naming.
        output_dir: Optional target folder; defaults to ``first_source.parent``.
    """
    default_path = default_output_path(Path(first_source), MERGED_TAG)
    if output_dir is None:
        return default_path
    return Path(output_dir) / default_path.name


def default_split_output_path(
    source: Path,
    suffix: str,
    output_dir: Path | None = None,
) -> Path:
    """Return ``<dir>/<stem>_<suffix>.pdf`` in ``output_dir`` or next to ``source``.

    Args:
        source: The input PDF file whose stem is used for naming.
        suffix: Split part tag such as ``"page_01"`` or ``"pages_1-3"``.
        output_dir: Optional target folder; defaults to ``source.parent``.
    """
    default_path = default_output_path(Path(source), suffix)
    if output_dir is None:
        return default_path
    return Path(output_dir) / default_path.name


def default_edited_output_path(source: Path, output_dir: Path | None = None) -> Path:
    """Return ``<dir>/<stem>_edited.pdf`` in ``output_dir`` or next to ``source``.

    Args:
        source: The input PDF file whose stem is used for naming.
        output_dir: Optional target folder; defaults to ``source.parent``.
    """
    default_path = default_output_path(Path(source), EDITED_TAG)
    if output_dir is None:
        return default_path
    return Path(output_dir) / default_path.name


def default_images_pdf_output_path(first_image: Path, output_dir: Path | None = None) -> Path:
    """Return ``<dir>/<stem>_images.pdf`` in ``output_dir`` or next to ``first_image``.

    Args:
        first_image: The first input image file whose stem is used for naming.
        output_dir: Optional target folder; defaults to ``first_image.parent``.
    """
    return default_output_path(Path(first_image), IMAGES_PDF_TAG, output_dir=output_dir)


def default_pdf_image_output_path(
    source: Path,
    page_number: int,
    total_pages: int,
    ext: str,
    output_dir: Path | None = None,
) -> Path:
    """Return zero-padded ``<dir>/<stem>_page_01.<ext>`` for an exported PDF page.

    Args:
        source: The input PDF file whose stem is used for naming.
        page_number: 1-based page number to include in the filename.
        total_pages: Total page count of ``source`` (controls zero-padding width).
        ext: Output file extension such as ``"png"`` or ``"jpg"`` (leading dot optional).
        output_dir: Optional target folder; defaults to ``source.parent``.
    """
    src = Path(source)
    clean_ext = ext.lstrip(".").lower()
    width = max(2, len(str(max(1, total_pages))))
    filename = f"{src.stem}_page_{page_number:0{width}d}.{clean_ext}"
    if output_dir is None:
        return src.with_name(filename)
    return Path(output_dir) / filename


def default_protected_output_path(source: Path, output_dir: Path | None = None) -> Path:
    """Return ``<dir>/<stem>_protected.pdf`` in ``output_dir`` or next to ``source``."""
    return default_output_path(Path(source), PROTECTED_TAG, output_dir=output_dir)


def default_unlocked_output_path(source: Path, output_dir: Path | None = None) -> Path:
    """Return ``<dir>/<stem>_unlocked.pdf`` in ``output_dir`` or next to ``source``."""
    return default_output_path(Path(source), UNLOCKED_TAG, output_dir=output_dir)


def default_cleaned_output_path(source: Path, output_dir: Path | None = None) -> Path:
    """Return ``<dir>/<stem>_cleaned.pdf`` in ``output_dir`` or next to ``source``."""
    return default_output_path(Path(source), CLEANED_TAG, output_dir=output_dir)


def default_watermarked_output_path(source: Path, output_dir: Path | None = None) -> Path:
    """Return ``<dir>/<stem>_watermarked.pdf`` in ``output_dir`` or next to ``source``."""
    return default_output_path(Path(source), WATERMARKED_TAG, output_dir=output_dir)


def default_numbered_output_path(source: Path, output_dir: Path | None = None) -> Path:
    """Return ``<dir>/<stem>_numbered.pdf`` in ``output_dir`` or next to ``source``."""
    return default_output_path(Path(source), NUMBERED_TAG, output_dir=output_dir)


def default_flattened_output_path(source: Path, output_dir: Path | None = None) -> Path:
    """Return ``<dir>/<stem>_flattened.pdf`` in ``output_dir`` or next to ``source``."""
    return default_output_path(Path(source), FLATTENED_TAG, output_dir=output_dir)


def _candidates(desired: Path) -> Iterator[Path]:
    yield desired
    for number in range(1, MAX_NUMBERED_CANDIDATES + 1):
        yield desired.with_name(f"{desired.stem} ({number}){desired.suffix}")


def next_available_path(desired: Path) -> Path:
    """Return ``desired`` or the first free ``<stem> (N)<suffix>`` variant.

    This only checks existence and does not reserve the name; use
    ``reserve_output_path`` right before writing.

    Raises:
        FileExistsError: All numbered candidates are taken.
    """
    for candidate in _candidates(desired):
        if not candidate.exists():
            return candidate
    raise FileExistsError(desired)


def reserve_output_path(desired: Path) -> Path:
    """Atomically create an empty placeholder at the first free candidate and return it.

    Exclusive creation (``"x"`` mode) prevents races with other processes: the
    returned path is owned by the caller, who should replace it with the real
    output (e.g. ``Path.replace``) or delete it on failure.

    Raises:
        PdfWriteError: ``desired`` uses a reserved Windows device name.
        FileExistsError: All numbered candidates are taken.
        OSError: The directory is missing or not writable.
    """
    if has_reserved_windows_component(desired):
        raise PdfWriteError(desired)
    for candidate in _candidates(desired):
        if has_reserved_windows_component(candidate):
            raise PdfWriteError(candidate)
        try:
            with candidate.open("x"):
                pass
        except FileExistsError:
            continue
        return candidate
    raise FileExistsError(desired)

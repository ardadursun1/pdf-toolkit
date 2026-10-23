"""Safe output path selection. Never returns a path that would overwrite an existing file."""

from collections.abc import Iterator
from pathlib import Path

PDF_SUFFIX = ".pdf"
MAX_NUMBERED_CANDIDATES = 10_000


def default_output_path(source: Path, tag: str) -> Path:
    """Return ``<dir>/<stem>_<tag>.pdf`` next to ``source``.

    Args:
        source: The input file.
        tag: Operation tag such as ``"compressed"``.
    """
    return source.with_name(f"{source.stem}_{tag}{PDF_SUFFIX}")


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
        FileExistsError: All numbered candidates are taken.
        OSError: The directory is missing or not writable.
    """
    for candidate in _candidates(desired):
        try:
            with candidate.open("x"):
                pass
        except FileExistsError:
            continue
        return candidate
    raise FileExistsError(desired)

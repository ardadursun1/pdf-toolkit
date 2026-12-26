"""Shared atomic file-writing, Windows lock retry, and PDF integrity helpers.

Pure Python + pikepdf; shared across ``merge.py`` and upcoming ``split.py`` /
``pages.py`` modules while leaving ``compress.py`` untouched.
"""

import logging
import os
import re
import tempfile
import time
import zlib
from collections.abc import Callable
from pathlib import Path

import pikepdf

from pdftoolkit.core.errors import PdfAccessError, PdfWriteError
from pdftoolkit.core.paths import is_reserved_windows_name, reserve_output_path

logger = logging.getLogger(__name__)

# 5 attempts total (4 sleeps: 50ms, 100ms, 200ms, 400ms) for transient Windows file locks.
PERMISSION_RETRY_DELAYS_SEC = (0.05, 0.1, 0.2, 0.4)
MAX_SIGNATURE_TREE_DEPTH = 32
MAX_XMP_SCAN_BYTES = 1_048_576
_PDFA_PART_RE = re.compile(
    rb"""(?:<pdfaid:part\b[^>]*>\s*(\d+)\s*</pdfaid:part>|\bpdfaid:part\s*=\s*["']\s*(\d+)\s*["'])""",
    re.IGNORECASE,
)


def paths_refer_to_same_file(path_a: Path, path_b: Path) -> bool:
    """Return ``True`` if ``path_a`` and ``path_b`` refer to the same file (links/case)."""
    try:
        if path_a.exists() and path_b.exists() and os.path.samefile(path_a, path_b):
            return True
    except OSError:
        pass
    try:
        return path_a.resolve() == path_b.resolve()
    except OSError:
        return False


def retry_on_permission_error(action: Callable[[], None]) -> None:
    """Run ``action()``, retrying up to 5 times total on ``PermissionError`` only."""
    for delay in PERMISSION_RETRY_DELAYS_SEC:
        try:
            action()
            return
        except PermissionError:
            time.sleep(delay)
    action()


def replace_file(src: Path, dst: Path) -> None:
    """Atomically replace ``dst`` with ``src`` on the same volume."""
    src.replace(dst)


def unlink_file(path: Path) -> None:
    """Remove ``path`` if it exists."""
    path.unlink(missing_ok=True)


def remove_file(path: Path) -> None:
    """Delete ``path`` with ``PermissionError`` retries, logging on persistent failure."""
    try:
        retry_on_permission_error(lambda: unlink_file(path))
    except OSError as exc:
        logger.warning("Could not remove temporary file %s: %s", path, exc)


def file_size(path: Path, report_as: Path | None = None) -> int:
    """Return size of ``path`` in bytes, mapping ``OSError`` to a toolkit error."""
    try:
        return path.stat().st_size
    except OSError as exc:
        if report_as is not None:
            raise PdfWriteError(report_as) from exc
        raise PdfAccessError(path) from exc


def create_temp_file(desired_output: Path) -> Path:
    """Create and verify a writable ``.tmp`` file in ``desired_output.parent``."""
    if is_reserved_windows_name(desired_output):
        raise PdfWriteError(desired_output)
    try:
        handle, name = tempfile.mkstemp(
            prefix=f".{desired_output.stem}.", suffix=".tmp", dir=desired_output.parent
        )
        os.close(handle)
    except OSError as exc:
        raise PdfWriteError(desired_output) from exc
    return Path(name)


def save_pdf_to_temp(
    pdf: pikepdf.Pdf,
    temp_path: Path,
    desired_output: Path,
    *,
    preserve_object_streams: bool = False,
) -> None:
    """Write ``pdf`` to ``temp_path`` with compressed streams."""
    object_stream_mode = (
        pikepdf.ObjectStreamMode.preserve
        if preserve_object_streams
        else pikepdf.ObjectStreamMode.generate
    )
    try:
        pdf.save(
            temp_path,
            compress_streams=True,
            object_stream_mode=object_stream_mode,
        )
    except OSError as exc:
        raise PdfWriteError(desired_output) from exc


def move_temp_into_place(temp_path: Path, desired_output: Path) -> Path:
    """Reserve a non-overwriting destination and atomically move ``temp_path`` onto it."""
    try:
        final_path = reserve_output_path(desired_output)
    except OSError as exc:
        raise PdfWriteError(desired_output) from exc
    try:
        retry_on_permission_error(lambda: replace_file(temp_path, final_path))
    except OSError as exc:
        remove_file(final_path)  # clean up our empty placeholder
        raise PdfWriteError(final_path) from exc
    return final_path


# --- PDF document integrity detection --------------------------------------------


def _is_signature_dict(obj: pikepdf.Object | None) -> bool:
    if not isinstance(obj, pikepdf.Dictionary):
        return False
    if (
        obj.get("/FT") == pikepdf.Name.Sig
        or obj.get("/Type") == pikepdf.Name.Sig
        or "/ByteRange" in obj
    ):
        return True
    val = obj.get("/V")
    return isinstance(val, pikepdf.Dictionary) and (
        val.get("/Type") == pikepdf.Name.Sig or "/ByteRange" in val
    )


def _scan_signature_nodes(
    nodes: pikepdf.Object | None,
    visited: set[tuple[int, int]],
    depth: int = 0,
) -> bool:
    if depth > MAX_SIGNATURE_TREE_DEPTH or not isinstance(nodes, pikepdf.Array):
        return False
    for node in nodes:
        if not isinstance(node, pikepdf.Dictionary):
            continue
        key = node.objgen
        if key != (0, 0):
            if key in visited:
                continue
            visited.add(key)
        if _is_signature_dict(node):
            return True
        if _scan_signature_nodes(node.get("/Kids"), visited, depth + 1):
            return True
    return False


def has_digital_signature(pdf: pikepdf.Pdf) -> bool:
    """Return ``True`` if AcroForm fields, ``/Perms``, or page annotations contain a signature."""
    visited: set[tuple[int, int]] = set()
    root = pdf.Root
    if isinstance(root, pikepdf.Dictionary):
        acroform = root.get("/AcroForm")
        if isinstance(acroform, pikepdf.Dictionary) and _scan_signature_nodes(
            acroform.get("/Fields"), visited
        ):
            return True
        perms = root.get("/Perms")
        if isinstance(perms, pikepdf.Dictionary) and any(
            _is_signature_dict(perm_entry) for _, perm_entry in perms.items()
        ):
            return True
    return any(_scan_signature_nodes(page.obj.get("/Annots"), visited) for page in pdf.pages)


def read_bounded_xmp_bytes(metadata: pikepdf.Stream) -> bytes | None:
    """Read up to ``MAX_XMP_SCAN_BYTES`` from an XMP stream without unbounded inflation."""
    raw_filter = metadata.get("/Filter")
    try:
        if raw_filter is None:
            return bytes(metadata.read_raw_bytes()[:MAX_XMP_SCAN_BYTES])
        if isinstance(raw_filter, pikepdf.Name) and raw_filter == pikepdf.Name.FlateDecode:
            raw = metadata.read_raw_bytes()
            decompressor = zlib.decompressobj()
            data = decompressor.decompress(raw, MAX_XMP_SCAN_BYTES)
            if decompressor.unconsumed_tail:
                return None
            return data
        if len(metadata.read_raw_bytes()) > MAX_XMP_SCAN_BYTES:
            return None
        return bytes(metadata.read_bytes())[:MAX_XMP_SCAN_BYTES]
    except (pikepdf.PdfError, MemoryError, zlib.error):
        return None


def detect_pdfa_part(pdf: pikepdf.Pdf) -> int | None:
    """Return the declared ``pdfaid:part`` integer from ``/Root /Metadata``, or ``None``."""
    root = pdf.Root
    if not isinstance(root, pikepdf.Dictionary):
        return None
    metadata = root.get("/Metadata")
    if not isinstance(metadata, pikepdf.Stream):
        return None
    raw_xmp = read_bounded_xmp_bytes(metadata)
    if raw_xmp is None:
        return None
    match = _PDFA_PART_RE.search(raw_xmp)
    if match is None:
        return None
    part_bytes = match.group(1) or match.group(2)
    try:
        return int(part_bytes)
    except (TypeError, ValueError):
        return None

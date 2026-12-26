"""Pure-Python command-line interface for PDF Toolkit (zero PySide6/UI imports)."""

import argparse
import contextlib
import dataclasses
import enum
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pdftoolkit import __version__
from pdftoolkit.core import (
    CancelledError,
    CompressionPreset,
    EncryptionPermissions,
    ImageFormat,
    InsufficientFilesError,
    InvalidPageEditError,
    InvalidTargetSizeError,
    InvalidWatermarkError,
    PageSizePreset,
    PageSpec,
    PdfToolkitError,
    SplitMode,
    WatermarkPosition,
    add_image_watermark,
    add_page_numbers,
    add_text_watermark,
    clean_pdf_metadata,
    compress_batch,
    compress_pdf,
    compress_to_target_size,
    decrypt_pdf,
    edit_pdf_pages,
    encrypt_pdf,
    flatten_pdf,
    get_pdf_info,
    images_to_pdf,
    merge_pdfs,
    parse_page_ranges,
    pdf_to_images,
    read_pdf_metadata,
    split_pdf,
)
from pdftoolkit.core._io import detect_pdfa_part, has_digital_signature
from pdftoolkit.core.reader import open_pdf
from pdftoolkit.core.watermark import PageNumberFormat, PageNumberPosition

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_CANCELLED = 130

_SIZE_MULTIPLIERS: dict[str, int] = {
    "": 1,
    "B": 1,
    "KB": 1024,
    "MB": 1024 * 1024,
    "GB": 1024 * 1024 * 1024,
}
_SIZE_PATTERN = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([KMG]?B)?\s*$", re.IGNORECASE)

_PRESET_MAP: dict[str, CompressionPreset] = {
    "low": CompressionPreset.LOW,
    "medium": CompressionPreset.MEDIUM,
    "high": CompressionPreset.HIGH,
}

_PAGE_SIZE_MAP: dict[str, PageSizePreset] = {
    "fit": PageSizePreset.FIT_IMAGE,
    "a4": PageSizePreset.A4,
    "letter": PageSizePreset.LETTER,
}

_IMAGE_FORMAT_MAP: dict[str, ImageFormat] = {
    "png": ImageFormat.PNG,
    "jpeg": ImageFormat.JPEG,
}

_COLOR_PRESETS: dict[str, tuple[int, int, int]] = {
    "gray": (128, 128, 128),
    "black": (30, 30, 30),
    "red": (185, 28, 28),
    "blue": (29, 78, 216),
    "green": (21, 128, 61),
}

_WM_POSITIONS: dict[str, WatermarkPosition] = {p.value: p for p in WatermarkPosition}
_PN_POSITIONS: dict[str, PageNumberPosition] = {p.value: p for p in PageNumberPosition}
_PN_FORMATS: dict[str, PageNumberFormat] = {f.value: f for f in PageNumberFormat}


def _to_jsonable(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, CompressionPreset):
        return value.name.lower()
    if isinstance(value, enum.Enum):
        return value.value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: _to_jsonable(getattr(value, field.name))
            for field in dataclasses.fields(value)
        }
    if isinstance(value, dict):
        return {str(k): _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(item) for item in value]
    return value


def _parse_target_size(raw: str) -> int:
    match = _SIZE_PATTERN.match(raw)
    if match is None:
        raise InvalidTargetSizeError(f"Invalid target size: {raw!r} (expected e.g. 2MB, 500KB)")
    amount = float(match.group(1))
    unit = (match.group(2) or "").upper()
    value = int(round(amount * _SIZE_MULTIPLIERS[unit]))
    if value <= 0:
        raise InvalidTargetSizeError(f"Target size must be > 0 bytes: {raw!r}")
    return value


def _parse_color(raw: str) -> tuple[int, int, int]:
    key = raw.strip().lower()
    if key in _COLOR_PRESETS:
        return _COLOR_PRESETS[key]
    parts = [part.strip() for part in raw.split(",")]
    if len(parts) != 3:
        raise InvalidWatermarkError(
            f"Invalid color {raw!r}; use gray|black|red|blue|green or R,G,B"
        )
    try:
        rgb = tuple(int(p) for p in parts)
    except ValueError as exc:
        raise InvalidWatermarkError(f"Invalid RGB color {raw!r}") from exc
    if any(not (0 <= ch <= 255) for ch in rgb):
        raise InvalidWatermarkError(f"RGB color channels must be 0..255: {raw!r}")
    return rgb[0], rgb[1], rgb[2]


def _read_password_stdin() -> str:
    return sys.stdin.readline().rstrip("\r\n")


def _sanitize_error_message(message: str, secrets: Sequence[str]) -> str:
    sanitized = message
    for secret in secrets:
        if secret:
            sanitized = sanitized.replace(secret, "***")
    return sanitized


def _configure_utf8_streams() -> None:
    """Best-effort UTF-8 reconfiguration for Windows consoles with narrow encodings."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            with contextlib.suppress(OSError, ValueError):
                reconfigure(encoding="utf-8", errors="replace")


def _safe_print(text: str, *, file: Any = None) -> None:
    """Print ``text`` without crashing when the target stream rejects non-ASCII chars."""
    target = sys.stdout if file is None else file
    try:
        print(text, file=target)
    except UnicodeEncodeError:
        enc = getattr(target, "encoding", None) or "utf-8"
        safe_text = text.encode(enc, errors="replace").decode(enc, errors="replace")
        print(safe_text, file=target)


def _emit_success(
    payload: dict[str, Any],
    summary: str,
    *,
    as_json: bool,
    quiet: bool,
) -> None:
    if as_json:
        _safe_print(json.dumps(_to_jsonable(payload), ensure_ascii=False))
    elif not quiet:
        _safe_print(summary)


def _emit_error(
    error_type: str,
    message: str,
    *,
    as_json: bool,
    secrets: Sequence[str] = (),
) -> None:
    safe_msg = _sanitize_error_message(message, secrets)
    if as_json:
        _safe_print(
            json.dumps({"ok": False, "error": error_type, "message": safe_msg}, ensure_ascii=False),
            file=sys.stderr,
        )
    else:
        _safe_print(f"Error ({error_type}): {safe_msg}", file=sys.stderr)


def _expand_compress_inputs(raw_inputs: Sequence[str]) -> tuple[list[Path], bool]:
    files: list[Path] = []
    saw_dir = False
    for entry in raw_inputs:
        path = Path(entry)
        if path.is_dir():
            saw_dir = True
            files.extend(
                sorted(
                    child
                    for child in path.iterdir()
                    if child.is_file() and child.suffix.lower() == ".pdf"
                )
            )
        else:
            files.append(path)
    return files, saw_dir


def _build_page_specs(
    total_pages: int,
    *,
    delete_spec: str | None,
    rotate_spec: str | None,
    order_spec: str | None,
) -> list[PageSpec]:
    deleted: set[int] = set()
    if delete_spec:
        for start, end in parse_page_ranges(delete_spec, total_pages):
            for page_num in range(start, end + 1):
                deleted.add(page_num - 1)

    rotations: dict[int, int] = {}
    if rotate_spec:
        for raw_item in rotate_spec.split(","):
            item = raw_item.strip()
            if not item:
                continue
            if ":" not in item:
                raise InvalidPageEditError(f"Invalid rotation entry {item!r}; expected PAGE:DEG")
            page_str, deg_str = item.split(":", 1)
            try:
                page_num = int(page_str.strip())
                degrees = int(deg_str.strip())
            except ValueError as exc:
                raise InvalidPageEditError(f"Invalid rotation entry {item!r}") from exc
            if not (1 <= page_num <= total_pages):
                raise InvalidPageEditError(f"Page {page_num} out of range 1..{total_pages}")
            rotations[page_num - 1] = degrees % 360

    if order_spec:
        ordered_indices: list[int] = []
        for raw_item in order_spec.split(","):
            token = raw_item.strip()
            if not token:
                raise InvalidPageEditError(f"Invalid page order specification: {order_spec!r}")
            try:
                page_num = int(token)
            except ValueError as exc:
                raise InvalidPageEditError(f"Invalid page number {token!r} in --order") from exc
            if not (1 <= page_num <= total_pages):
                raise InvalidPageEditError(f"Page {page_num} out of range 1..{total_pages}")
            ordered_indices.append(page_num - 1)
    else:
        ordered_indices = list(range(total_pages))

    specs = [
        PageSpec(source_index=idx, rotation=rotations.get(idx, 0))
        for idx in ordered_indices
        if idx not in deleted
    ]
    if not specs:
        raise InvalidPageEditError("Cannot remove all pages from the document")
    return specs


# --- Subcommand handlers ------------------------------------------------------------


def _cmd_info(args: argparse.Namespace) -> tuple[dict[str, Any], str, int]:
    source = Path(args.source)
    info = get_pdf_info(source)
    with open_pdf(source) as pdf:
        encrypted = bool(pdf.is_encrypted)
        signed = has_digital_signature(pdf)
        pdfa_part = detect_pdfa_part(pdf)
    payload = {
        "ok": True,
        "command": "info",
        "path": info.path,
        "page_count": info.page_count,
        "file_size": info.file_size,
        "is_encrypted": encrypted,
        "has_digital_signature": signed,
        "is_pdfa": pdfa_part is not None,
        "pdfa_part": pdfa_part,
    }
    summary = (
        f"{info.path.name}: {info.page_count} pages, {info.file_size} bytes"
        + (" [encrypted]" if encrypted else "")
        + (" [signed]" if signed else "")
        + (f" [PDF/A-{pdfa_part}]" if pdfa_part is not None else "")
    )
    return payload, summary, EXIT_OK


def _cmd_compress(args: argparse.Namespace) -> tuple[dict[str, Any], str, int]:
    files, saw_dir = _expand_compress_inputs(args.inputs)
    if not files:
        raise InsufficientFilesError("No PDF files found to compress")

    target_bytes = _parse_target_size(args.target_size) if args.target_size else None
    preset = _PRESET_MAP[args.preset] if args.preset else CompressionPreset.MEDIUM
    output_arg = Path(args.output) if args.output else None

    if len(files) == 1 and not saw_dir:
        src = files[0]
        if output_arg is not None and output_arg.is_dir():
            out_path: Path | None = output_arg / f"{src.stem}_compressed.pdf"
        else:
            out_path = output_arg

        if target_bytes is not None:
            res = compress_to_target_size(src, target_bytes, output=out_path)
            payload = {
                "ok": True,
                "command": "compress",
                "mode": "target_size",
                **_to_jsonable(res),
            }
            if res.already_under_target:
                summary = f"Skipped {src.name}: already under target ({res.result.original_size} B)"
            elif res.result.output_path is None:
                summary = f"Skipped {src.name}: could not reduce further"
            else:
                summary = (
                    f"Compressed {src.name} -> {res.result.output_path.name} "
                    f"({res.result.original_size} -> {res.result.compressed_size} B, "
                    f"target_met={res.target_met})"
                )
            return payload, summary, EXIT_OK

        res = compress_pdf(src, preset=preset, output=out_path)
        payload = {"ok": True, "command": "compress", "mode": "preset", **_to_jsonable(res)}
        if res.already_optimized or res.output_path is None:
            summary = f"Skipped {src.name}: already optimized"
        else:
            summary = (
                f"Compressed {src.name} -> {res.output_path.name} "
                f"({res.original_size} -> {res.compressed_size} B, -{res.savings_percent}%)"
            )
        return payload, summary, EXIT_OK

    batch = compress_batch(
        files,
        preset=preset,
        target_bytes=target_bytes,
        output_dir=output_arg,
    )
    payload = {
        "ok": batch.failed_count == 0,
        "command": "compress",
        "mode": "batch",
        **_to_jsonable(batch),
    }
    summary = (
        f"Batch complete: succeeded={batch.succeeded_count}, "
        f"skipped={batch.skipped_count}, failed={batch.failed_count}"
    )
    return payload, summary, (EXIT_OK if batch.failed_count == 0 else EXIT_ERROR)


def _cmd_merge(args: argparse.Namespace) -> tuple[dict[str, Any], str, int]:
    sources = [Path(p) for p in args.inputs]
    output = Path(args.output) if args.output else None
    res = merge_pdfs(sources, output=output)
    payload = {"ok": True, "command": "merge", **_to_jsonable(res)}
    summary = f"Merged {res.input_count} files ({res.total_pages} pages) -> {res.output_path.name}"
    return payload, summary, EXIT_OK


def _cmd_split(args: argparse.Namespace) -> tuple[dict[str, Any], str, int]:
    source = Path(args.source)
    output_dir = Path(args.output_dir) if args.output_dir else None
    if args.ranges:
        mode = SplitMode.RANGES
        res = split_pdf(source, mode, output_dir=output_dir, page_ranges=args.ranges)
    elif args.every is not None:
        mode = SplitMode.EVERY_N_PAGES
        res = split_pdf(source, mode, output_dir=output_dir, every_n=args.every)
    else:
        mode = SplitMode.EVERY_PAGE
        res = split_pdf(source, mode, output_dir=output_dir)
    payload = {"ok": True, "command": "split", **_to_jsonable(res)}
    summary = f"Split {source.name} into {res.output_count} files in {res.output_dir}"
    return payload, summary, EXIT_OK


def _cmd_pages(args: argparse.Namespace) -> tuple[dict[str, Any], str, int]:
    source = Path(args.source)
    output = Path(args.output) if args.output else None
    info = get_pdf_info(source)
    specs = _build_page_specs(
        info.page_count,
        delete_spec=args.delete,
        rotate_spec=args.rotate,
        order_spec=args.order,
    )
    res = edit_pdf_pages(source, specs, output=output)
    payload = {"ok": True, "command": "pages", **_to_jsonable(res)}
    summary = (
        f"Edited {source.name} -> {res.output_path.name} "
        f"({res.output_pages} pages, removed={res.removed_count}, rotated={res.rotated_count})"
    )
    return payload, summary, EXIT_OK


def _cmd_convert_to_pdf(args: argparse.Namespace) -> tuple[dict[str, Any], str, int]:
    sources = [Path(p) for p in args.images]
    output = Path(args.output) if args.output else None
    res = images_to_pdf(
        sources,
        output=output,
        page_size=_PAGE_SIZE_MAP[args.page_size],
        jpeg_quality=args.jpeg_quality,
    )
    payload = {"ok": True, "command": "convert to-pdf", **_to_jsonable(res)}
    summary = f"Created {res.output_path.name} from {res.input_count} image(s)"
    return payload, summary, EXIT_OK


def _cmd_convert_to_images(args: argparse.Namespace) -> tuple[dict[str, Any], str, int]:
    source = Path(args.source)
    output_dir = Path(args.output_dir) if args.output_dir else None
    res = pdf_to_images(
        source,
        output_dir=output_dir,
        image_format=_IMAGE_FORMAT_MAP[args.format],
        dpi=args.dpi,
        jpeg_quality=args.jpeg_quality,
        page_ranges=args.ranges,
    )
    payload = {"ok": True, "command": "convert to-images", **_to_jsonable(res)}
    summary = f"Exported {res.exported_pages} image(s) from {source.name} to {res.output_dir}"
    return payload, summary, EXIT_OK


def _cmd_security_encrypt(
    args: argparse.Namespace, secrets: list[str]
) -> tuple[dict[str, Any], str, int]:
    source = Path(args.source)
    output = Path(args.output) if args.output else None
    user_pw = _read_password_stdin() if args.password_stdin else (args.user_password or "")
    owner_pw = args.owner_password or ""
    source_pw = args.source_password or ""
    secrets.extend((user_pw, owner_pw, source_pw))
    perms = EncryptionPermissions(
        allow_print=not args.no_print,
        allow_copy=not args.no_copy,
        allow_modify=bool(args.allow_modify),
    )
    res = encrypt_pdf(
        source,
        user_password=user_pw,
        owner_password=owner_pw,
        source_password=source_pw,
        permissions=perms,
        output=output,
    )
    payload = {"ok": True, "command": "security encrypt", **_to_jsonable(res)}
    summary = f"Encrypted {source.name} -> {res.output_path.name if res.output_path else ''}"
    return payload, summary, EXIT_OK


def _cmd_security_decrypt(
    args: argparse.Namespace, secrets: list[str]
) -> tuple[dict[str, Any], str, int]:
    source = Path(args.source)
    output = Path(args.output) if args.output else None
    pw = _read_password_stdin() if args.password_stdin else (args.password or "")
    secrets.append(pw)
    res = decrypt_pdf(source, password=pw, output=output)
    payload = {"ok": True, "command": "security decrypt", **_to_jsonable(res)}
    if res.skipped or res.output_path is None:
        summary = f"Skipped {source.name}: not encrypted"
    else:
        summary = f"Decrypted {source.name} -> {res.output_path.name}"
    return payload, summary, EXIT_OK


def _cmd_security_metadata(
    args: argparse.Namespace, secrets: list[str]
) -> tuple[dict[str, Any], str, int]:
    source = Path(args.source)
    pw = _read_password_stdin() if args.password_stdin else (args.password or "")
    secrets.append(pw)
    meta = read_pdf_metadata(source, password=pw)
    payload = {"ok": True, "command": "security metadata", **_to_jsonable(meta)}
    summary = f"Metadata for {source.name}: {meta.total_fields} field(s), xmp={meta.has_xmp}"
    return payload, summary, EXIT_OK


def _cmd_security_clean_metadata(
    args: argparse.Namespace, secrets: list[str]
) -> tuple[dict[str, Any], str, int]:
    source = Path(args.source)
    output = Path(args.output) if args.output else None
    pw = _read_password_stdin() if args.password_stdin else (args.password or "")
    secrets.append(pw)
    res = clean_pdf_metadata(source, password=pw, output=output)
    payload = {"ok": True, "command": "security clean-metadata", **_to_jsonable(res)}
    summary = (
        f"Cleaned metadata for {source.name} -> {res.output_path.name} "
        f"(removed={res.removed_fields}, xmp_removed={res.xmp_removed})"
    )
    return payload, summary, EXIT_OK


def _cmd_security_flatten(
    args: argparse.Namespace, secrets: list[str]
) -> tuple[dict[str, Any], str, int]:
    source = Path(args.source)
    output = Path(args.output) if args.output else None
    pw = _read_password_stdin() if args.password_stdin else (args.password or "")
    secrets.append(pw)
    res = flatten_pdf(
        source,
        flatten_forms=not args.no_forms,
        flatten_annotations=not args.no_annotations,
        password=pw,
        output=output,
    )
    payload = {"ok": True, "command": "security flatten", **_to_jsonable(res)}
    if res.skipped or res.output_path is None:
        summary = f"Skipped {source.name}: no matching form fields or annotations"
    else:
        summary = (
            f"Flattened {source.name} -> {res.output_path.name} "
            f"(pages={res.flattened_pages}, forms={res.flattened_forms}, "
            f"annotations={res.flattened_annotations})"
        )
    return payload, summary, EXIT_OK


def _cmd_watermark_text(args: argparse.Namespace) -> tuple[dict[str, Any], str, int]:
    source = Path(args.source)
    output = Path(args.output) if args.output else None
    res = add_text_watermark(
        source,
        args.text,
        opacity=args.opacity,
        angle=args.angle,
        font_size=args.font_size,
        color=_parse_color(args.color),
        position=_WM_POSITIONS[args.position],
        page_ranges=args.ranges,
        output=output,
    )
    payload = {"ok": True, "command": "watermark text", **_to_jsonable(res)}
    summary = f"Watermarked {res.modified_pages}/{res.total_pages} pages -> {res.output_path.name}"
    return payload, summary, EXIT_OK


def _cmd_watermark_image(args: argparse.Namespace) -> tuple[dict[str, Any], str, int]:
    source = Path(args.source)
    image = Path(args.image)
    output = Path(args.output) if args.output else None
    res = add_image_watermark(
        source,
        image,
        opacity=args.opacity,
        scale=args.scale,
        angle=args.angle,
        position=_WM_POSITIONS[args.position],
        page_ranges=args.ranges,
        output=output,
    )
    payload = {"ok": True, "command": "watermark image", **_to_jsonable(res)}
    summary = f"Watermarked {res.modified_pages}/{res.total_pages} pages -> {res.output_path.name}"
    return payload, summary, EXIT_OK


def _cmd_watermark_page_numbers(args: argparse.Namespace) -> tuple[dict[str, Any], str, int]:
    source = Path(args.source)
    output = Path(args.output) if args.output else None
    res = add_page_numbers(
        source,
        position=_PN_POSITIONS[args.position],
        number_format=_PN_FORMATS[args.format],
        start_number=args.start,
        font_size=args.font_size,
        margin_pt=args.margin,
        color=_parse_color(args.color),
        page_ranges=args.ranges,
        output=output,
    )
    payload = {"ok": True, "command": "watermark page-numbers", **_to_jsonable(res)}
    summary = f"Numbered {res.numbered_pages}/{res.total_pages} pages -> {res.output_path.name}"
    return payload, summary, EXIT_OK


# --- Parser construction ------------------------------------------------------------


def _make_common_parser(*, include_defaults: bool) -> argparse.ArgumentParser:
    default_val: Any = False if include_defaults else argparse.SUPPRESS
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--json",
        action="store_true",
        default=default_val,
        help="Emit a single JSON object to stdout (or stderr on error).",
    )
    common.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        default=default_val,
        help="Suppress human-readable output on success.",
    )
    return common


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level ``argparse.ArgumentParser`` for ``pdftoolkit-cli``."""
    root_common = _make_common_parser(include_defaults=True)
    sub_common = _make_common_parser(include_defaults=False)

    parser = argparse.ArgumentParser(
        prog="pdftoolkit-cli",
        description="Command-line interface for PDF Toolkit.",
        parents=[root_common],
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"pdftoolkit {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # info
    p_info = subparsers.add_parser("info", help="Show PDF metadata summary.", parents=[sub_common])
    p_info.add_argument("source", help="Input PDF path.")

    # compress
    p_comp = subparsers.add_parser("compress", help="Compress PDF(s).", parents=[sub_common])
    p_comp.add_argument("inputs", nargs="+", help="PDF files or directories.")
    mode_group = p_comp.add_mutually_exclusive_group()
    mode_group.add_argument("--preset", choices=("low", "medium", "high"), default=None)
    mode_group.add_argument("--target-size", default=None, help="Target size, e.g. 2MB or 500KB.")
    p_comp.add_argument("-o", "--output", default=None, help="Output file or folder.")

    # merge
    p_merge = subparsers.add_parser("merge", help="Merge two or more PDFs.", parents=[sub_common])
    p_merge.add_argument("inputs", nargs="+", help="Ordered input PDF files.")
    p_merge.add_argument("-o", "--output", default=None, help="Output PDF path.")

    # split
    p_split = subparsers.add_parser("split", help="Split a PDF.", parents=[sub_common])
    p_split.add_argument("source", help="Input PDF path.")
    split_mode = p_split.add_mutually_exclusive_group(required=True)
    split_mode.add_argument("--ranges", default=None, help="Page ranges, e.g. 1-3,5.")
    split_mode.add_argument("--every", type=int, default=None, help="Split every N pages.")
    split_mode.add_argument("--single", action="store_true", help="One PDF per page.")
    p_split.add_argument("-o", "--output-dir", default=None, help="Output directory.")

    # pages
    p_pages = subparsers.add_parser(
        "pages", help="Delete, rotate, or reorder pages.", parents=[sub_common]
    )
    p_pages.add_argument("source", help="Input PDF path.")
    p_pages.add_argument("--delete", default=None, help="Pages/ranges to delete (1-based).")
    p_pages.add_argument("--rotate", default=None, help="Rotations, e.g. 1:90,3:180.")
    p_pages.add_argument("--order", default=None, help="Explicit page order, e.g. 3,1,2.")
    p_pages.add_argument("-o", "--output", default=None, help="Output PDF path.")

    # convert
    p_conv = subparsers.add_parser("convert", help="Convert Images <-> PDF.", parents=[sub_common])
    conv_sub = p_conv.add_subparsers(dest="convert_cmd", required=True)

    p_to_pdf = conv_sub.add_parser("to-pdf", help="Images to PDF.", parents=[sub_common])
    p_to_pdf.add_argument("images", nargs="+", help="Ordered image files.")
    p_to_pdf.add_argument("--page-size", choices=("fit", "a4", "letter"), default="fit")
    p_to_pdf.add_argument("--jpeg-quality", type=int, default=85)
    p_to_pdf.add_argument("-o", "--output", default=None)

    p_to_img = conv_sub.add_parser("to-images", help="PDF to images.", parents=[sub_common])
    p_to_img.add_argument("source", help="Input PDF path.")
    p_to_img.add_argument("--format", choices=("png", "jpeg"), default="png")
    p_to_img.add_argument("--dpi", type=int, default=150)
    p_to_img.add_argument("--jpeg-quality", type=int, default=90)
    p_to_img.add_argument("--ranges", default=None)
    p_to_img.add_argument("-o", "--output-dir", default=None)

    # security
    p_sec = subparsers.add_parser(
        "security", help="Encrypt, decrypt, or clean PDF metadata.", parents=[sub_common]
    )
    sec_sub = p_sec.add_subparsers(dest="security_cmd", required=True)

    p_enc = sec_sub.add_parser("encrypt", help="Encrypt PDF with AES-256.", parents=[sub_common])
    p_enc.add_argument("source", help="Input PDF path.")
    p_enc.add_argument("--user-password", default="")
    p_enc.add_argument("--owner-password", default="")
    p_enc.add_argument("--password-stdin", action="store_true")
    p_enc.add_argument("--source-password", default="")
    p_enc.add_argument("--no-print", action="store_true")
    p_enc.add_argument("--no-copy", action="store_true")
    p_enc.add_argument("--allow-modify", action="store_true")
    p_enc.add_argument("-o", "--output", default=None)

    p_dec = sec_sub.add_parser("decrypt", help="Remove PDF encryption.", parents=[sub_common])
    p_dec.add_argument("source", help="Input PDF path.")
    p_dec.add_argument("--password", default="")
    p_dec.add_argument("--password-stdin", action="store_true")
    p_dec.add_argument("-o", "--output", default=None)

    p_meta = sec_sub.add_parser("metadata", help="Read PDF metadata.", parents=[sub_common])
    p_meta.add_argument("source", help="Input PDF path.")
    p_meta.add_argument("--password", default="")
    p_meta.add_argument("--password-stdin", action="store_true")

    p_clean = sec_sub.add_parser(
        "clean-metadata", help="Strip DocInfo and XMP metadata.", parents=[sub_common]
    )
    p_clean.add_argument("source", help="Input PDF path.")
    p_clean.add_argument("--password", default="")
    p_clean.add_argument("--password-stdin", action="store_true")
    p_clean.add_argument("-o", "--output", default=None)

    p_flat = sec_sub.add_parser(
        "flatten", help="Flatten interactive form fields and/or annotations.", parents=[sub_common]
    )
    p_flat.add_argument("source", help="Input PDF path.")
    p_flat.add_argument("--no-forms", action="store_true")
    p_flat.add_argument("--no-annotations", action="store_true")
    p_flat.add_argument("--password", default="")
    p_flat.add_argument("--password-stdin", action="store_true")
    p_flat.add_argument("-o", "--output", default=None)

    # watermark
    p_wm = subparsers.add_parser(
        "watermark", help="Add text/image watermarks or page numbers.", parents=[sub_common]
    )
    wm_sub = p_wm.add_subparsers(dest="watermark_cmd", required=True)

    p_wm_text = wm_sub.add_parser("text", help="Add text watermark.", parents=[sub_common])
    p_wm_text.add_argument("source", help="Input PDF path.")
    p_wm_text.add_argument("text", help="Watermark text.")
    p_wm_text.add_argument("--opacity", type=float, default=0.3)
    p_wm_text.add_argument("--angle", type=float, default=45.0)
    p_wm_text.add_argument("--font-size", type=int, default=48)
    p_wm_text.add_argument("--color", default="gray")
    p_wm_text.add_argument("--position", choices=tuple(_WM_POSITIONS), default="center")
    p_wm_text.add_argument("--ranges", default=None)
    p_wm_text.add_argument("-o", "--output", default=None)

    p_wm_img = wm_sub.add_parser("image", help="Add image watermark.", parents=[sub_common])
    p_wm_img.add_argument("source", help="Input PDF path.")
    p_wm_img.add_argument("image", help="Watermark image path.")
    p_wm_img.add_argument("--opacity", type=float, default=0.3)
    p_wm_img.add_argument("--scale", type=float, default=0.3)
    p_wm_img.add_argument("--angle", type=float, default=0.0)
    p_wm_img.add_argument("--position", choices=tuple(_WM_POSITIONS), default="center")
    p_wm_img.add_argument("--ranges", default=None)
    p_wm_img.add_argument("-o", "--output", default=None)

    p_wm_num = wm_sub.add_parser("page-numbers", help="Add page numbers.", parents=[sub_common])
    p_wm_num.add_argument("source", help="Input PDF path.")
    p_wm_num.add_argument("--position", choices=tuple(_PN_POSITIONS), default="bottom_center")
    p_wm_num.add_argument("--format", choices=tuple(_PN_FORMATS), default="page_of_total")
    p_wm_num.add_argument("--start", type=int, default=1)
    p_wm_num.add_argument("--font-size", type=int, default=12)
    p_wm_num.add_argument("--margin", type=float, default=24.0)
    p_wm_num.add_argument("--color", default="black")
    p_wm_num.add_argument("--ranges", default=None)
    p_wm_num.add_argument("-o", "--output", default=None)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Execute the PDF Toolkit CLI and return a POSIX-style exit code."""
    _configure_utf8_streams()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else EXIT_USAGE

    as_json = bool(getattr(args, "json", False))
    quiet = bool(getattr(args, "quiet", False))
    secrets: list[str] = []

    try:
        if args.command == "info":
            payload, summary, code = _cmd_info(args)
        elif args.command == "compress":
            payload, summary, code = _cmd_compress(args)
        elif args.command == "merge":
            payload, summary, code = _cmd_merge(args)
        elif args.command == "split":
            payload, summary, code = _cmd_split(args)
        elif args.command == "pages":
            payload, summary, code = _cmd_pages(args)
        elif args.command == "convert":
            if args.convert_cmd == "to-pdf":
                payload, summary, code = _cmd_convert_to_pdf(args)
            else:
                payload, summary, code = _cmd_convert_to_images(args)
        elif args.command == "security":
            if args.security_cmd == "encrypt":
                payload, summary, code = _cmd_security_encrypt(args, secrets)
            elif args.security_cmd == "decrypt":
                payload, summary, code = _cmd_security_decrypt(args, secrets)
            elif args.security_cmd == "metadata":
                payload, summary, code = _cmd_security_metadata(args, secrets)
            elif args.security_cmd == "flatten":
                payload, summary, code = _cmd_security_flatten(args, secrets)
            else:
                payload, summary, code = _cmd_security_clean_metadata(args, secrets)
        elif args.command == "watermark":
            if args.watermark_cmd == "text":
                payload, summary, code = _cmd_watermark_text(args)
            elif args.watermark_cmd == "image":
                payload, summary, code = _cmd_watermark_image(args)
            else:
                payload, summary, code = _cmd_watermark_page_numbers(args)
        else:
            _emit_error("UsageError", f"Unknown command: {args.command}", as_json=as_json)
            return EXIT_USAGE
    except (CancelledError, KeyboardInterrupt):
        _emit_error("Cancelled", "Operation cancelled.", as_json=as_json, secrets=secrets)
        return EXIT_CANCELLED
    except (PdfToolkitError, ValueError, OSError) as exc:
        _emit_error(type(exc).__name__, str(exc), as_json=as_json, secrets=secrets)
        return EXIT_ERROR

    _emit_success(payload, summary, as_json=as_json, quiet=quiet)
    return code


if __name__ == "__main__":
    raise SystemExit(main())

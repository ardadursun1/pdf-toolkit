"""Developer CLI tool to benchmark PDF compression across all three presets.

Usage:
    python scripts/try_compress.py path/to/file.pdf
"""

import argparse
import sys
import time
from pathlib import Path

import pikepdf

from pdftoolkit.core import (
    CompressionPreset,
    CompressionResult,
    PdfToolkitError,
    compress_pdf,
    get_pdf_info,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = REPO_ROOT / "out"


def _format_bytes(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.2f} MB"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run LOW, MEDIUM, and HIGH compression presets on a PDF file."
    )
    parser.add_argument("pdf", type=Path, help="Path to input PDF file")
    args = parser.parse_args(argv)

    source_path: Path = args.pdf
    try:
        orig_info = get_pdf_info(source_path)
    except PdfToolkitError as exc:
        print(f"Error reading input PDF: {exc}", file=sys.stderr)
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    headers = (
        "Preset",
        "Original",
        "Compressed",
        "Savings",
        "Proc/Skip/Unch",
        "Time (s)",
        "AlreadyOpt",
        "Output",
    )
    rows: list[tuple[str, ...]] = []
    results_by_preset: list[tuple[CompressionPreset, CompressionResult]] = []
    warnings: list[str] = []

    for preset in (CompressionPreset.LOW, CompressionPreset.MEDIUM, CompressionPreset.HIGH):
        desired_out = OUT_DIR / f"{source_path.stem}_{preset.name.lower()}.pdf"
        t0 = time.perf_counter()
        result = compress_pdf(source_path, preset=preset, output=desired_out)
        elapsed = time.perf_counter() - t0
        results_by_preset.append((preset, result))

        if result.output_path is not None:
            with pikepdf.open(result.output_path) as out_pdf:
                out_pages = len(out_pdf.pages)
            if out_pages != orig_info.page_count:
                warnings.append(
                    f"WARNING [{preset.name}]: Page count mismatch! "
                    f"Original={orig_info.page_count}, Output={out_pages}"
                )
            out_label = result.output_path.name
        else:
            out_label = "-"

        rows.append(
            (
                f"{preset.name} ({preset.target_dpi}dpi/Q{preset.jpeg_quality})",
                f"{_format_bytes(result.original_size)} ({result.original_size:,} B)",
                f"{_format_bytes(result.compressed_size)} ({result.compressed_size:,} B)",
                f"{result.savings_percent:.1f}%",
                f"{result.images_processed}/{result.images_skipped}/{result.images_unchanged}",
                f"{elapsed:.3f}s",
                str(result.already_optimized),
                out_label,
            )
        )

    col_widths = [max(len(headers[i]), *(len(row[i]) for row in rows)) for i in range(len(headers))]
    fmt = " | ".join(f"{{:<{w}}}" for w in col_widths)
    sep = "-+-".join("-" * w for w in col_widths)

    print(f"\nSource: {source_path} ({orig_info.page_count} pages, {orig_info.file_size:,} B)")
    print(f"Output directory: {OUT_DIR}\n")
    print(fmt.format(*headers))
    print(sep)
    for row in rows:
        print(fmt.format(*row))

    print("\nReason Breakdown by Preset:")
    for preset, result in results_by_preset:
        print(
            f"  {preset.name:<6} -> skip_reasons={result.skip_reasons}, "
            f"unchanged_reasons={result.unchanged_reasons}"
        )

    if warnings:
        print()
        for warning in warnings:
            print(warning, file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    sys.exit(main())

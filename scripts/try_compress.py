"""Developer CLI tool to benchmark PDF compression across all three presets.

Usage:
    python scripts/try_compress.py [--verify] [--verify-dpi 150] [--out-dir DIR] path/to/file.pdf
"""

import argparse
import sys
import time
from pathlib import Path

import pikepdf
import pypdfium2 as pdfium
from PIL import Image, ImageChops

from pdftoolkit.core import (
    CompressionPreset,
    CompressionResult,
    PdfToolkitError,
    compress_pdf,
    get_pdf_info,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = REPO_ROOT / "out"
POINTS_PER_INCH = 72.0


def _format_bytes(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.2f} MB"


def render_page_pil(pdf_path: Path, page_index: int = 0, scale: float = 1.0) -> Image.Image:
    """Render ``page_index`` of ``pdf_path`` at ``scale`` (1.0 = 72 DPI) as an RGB PIL image."""
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        page = doc[page_index]
        return page.render(scale=scale).to_pil().convert("RGB")
    finally:
        doc.close()


def render_all_pages_pil(pdf_path: Path, dpi: float = 72.0) -> list[Image.Image]:
    """Render all pages of ``pdf_path`` at ``dpi`` as RGB PIL images."""
    scale = dpi / POINTS_PER_INCH
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        return [doc[idx].render(scale=scale).to_pil().convert("RGB") for idx in range(len(doc))]
    finally:
        doc.close()


def mean_absolute_pixel_diff(img_a: Image.Image, img_b: Image.Image) -> float:
    """Compute mean absolute difference across all RGB channels (0..255 scale)."""
    if img_a.size != img_b.size:
        img_b = img_b.resize(img_a.size, Image.Resampling.BILINEAR)
    diff = ImageChops.difference(img_a, img_b)
    hist = diff.histogram()
    # histogram has 256 bins per channel (768 total for RGB)
    total_samples = img_a.width * img_a.height * 3
    if total_samples == 0:
        return 0.0
    weighted_sum = sum((idx % 256) * count for idx, count in enumerate(hist))
    return weighted_sum / total_samples


def max_page_render_diff(
    orig_pages: list[Image.Image], compressed_pdf: Path, dpi: float = 72.0
) -> float:
    """Return the highest mean absolute pixel difference across all pages."""
    if not orig_pages:
        return 0.0
    comp_pages = render_all_pages_pil(compressed_pdf, dpi=dpi)
    return max(
        mean_absolute_pixel_diff(orig_img, comp_img)
        for orig_img, comp_img in zip(orig_pages, comp_pages, strict=False)
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run LOW, MEDIUM, and HIGH compression presets on a PDF file."
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Render all pages of original and compressed PDFs and report max mean pixel diff.",
    )
    parser.add_argument(
        "--verify-dpi",
        type=float,
        default=72.0,
        help="DPI to use when --verify is enabled (default: 72).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=OUT_DIR,
        help=f"Directory for compressed benchmark outputs (default: {OUT_DIR}).",
    )
    parser.add_argument("pdf", type=Path, help="Path to input PDF file")
    args = parser.parse_args(argv)

    source_path: Path = args.pdf
    out_dir: Path = args.out_dir
    try:
        orig_info = get_pdf_info(source_path)
    except PdfToolkitError as exc:
        print(f"Error reading input PDF: {exc}", file=sys.stderr)
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)

    orig_pages: list[Image.Image] = []
    if args.verify and orig_info.page_count > 0:
        orig_pages = render_all_pages_pil(source_path, dpi=args.verify_dpi)

    base_headers = [
        "Preset",
        "Original",
        "Compressed",
        "Savings",
        "Proc/Skip/Unch",
        "Time (s)",
        "AlreadyOpt",
        "Output",
    ]
    if args.verify:
        base_headers.append(f"Max Diff (@{args.verify_dpi:g}dpi)")
    headers = tuple(base_headers)

    rows: list[tuple[str, ...]] = []
    results_by_preset: list[tuple[CompressionPreset, CompressionResult]] = []
    warnings: list[str] = []

    for preset in (CompressionPreset.LOW, CompressionPreset.MEDIUM, CompressionPreset.HIGH):
        desired_out = out_dir / f"{source_path.stem}_{preset.name.lower()}.pdf"
        t0 = time.perf_counter()
        result = compress_pdf(source_path, preset=preset, output=desired_out)
        elapsed = time.perf_counter() - t0
        results_by_preset.append((preset, result))

        diff_str = "-"
        if result.output_path is not None:
            with pikepdf.open(result.output_path) as out_pdf:
                out_pages = len(out_pdf.pages)
            if out_pages != orig_info.page_count:
                warnings.append(
                    f"WARNING [{preset.name}]: Page count mismatch! "
                    f"Original={orig_info.page_count}, Output={out_pages}"
                )
            out_label = result.output_path.name
            if orig_pages:
                mad = max_page_render_diff(orig_pages, result.output_path, dpi=args.verify_dpi)
                diff_str = f"{mad:.2f}"
        else:
            out_label = "-"
            if orig_pages:
                diff_str = "0.00"

        row_cells = [
            f"{preset.name} ({preset.target_dpi}dpi/Q{preset.jpeg_quality})",
            f"{_format_bytes(result.original_size)} ({result.original_size:,} B)",
            f"{_format_bytes(result.compressed_size)} ({result.compressed_size:,} B)",
            f"{result.savings_percent:.1f}%",
            f"{result.images_processed}/{result.images_skipped}/{result.images_unchanged}",
            f"{elapsed:.3f}s",
            str(result.already_optimized),
            out_label,
        ]
        if args.verify:
            row_cells.append(diff_str)
        rows.append(tuple(row_cells))

    col_widths = [max(len(headers[i]), *(len(row[i]) for row in rows)) for i in range(len(headers))]
    fmt = " | ".join(f"{{:<{w}}}" for w in col_widths)
    sep = "-+-".join("-" * w for w in col_widths)

    print(f"\nSource: {source_path} ({orig_info.page_count} pages, {orig_info.file_size:,} B)")
    print(f"Output directory: {out_dir}\n")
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

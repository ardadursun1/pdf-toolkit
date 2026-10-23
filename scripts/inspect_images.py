"""Developer diagnostic tool to inspect raster images in a PDF.

Prints a table with:
- Page number & page /Rotate attribute
- Image objgen
- Pixel dimensions (width x height)
- ColorSpace, Filter(s), BitsPerComponent
- SMask / Mask presence
- Raw stream size (bytes)
- Estimated DPI (as computed by pdftoolkit.core.compress: pixels / page_size)
- Actual on-page size (points) and actual DPI computed via the Content Stream
  Transformation Matrix (CTM), handling rotated and skewed matrices using
  width = hypot(a, b) and height = hypot(c, d).

Note: The CTM calculation here is strictly diagnostic and is NOT wired into
the compression module.

Usage:
    python scripts/inspect_images.py path/to/file.pdf
"""

import argparse
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import pikepdf

from pdftoolkit.core import PdfToolkitError
from pdftoolkit.core.compress import (
    POINTS_PER_INCH,
    _estimate_dpi,
    _filter_names,
    _inherited_value,
    _page_size_inches,
)
from pdftoolkit.core.reader import open_pdf

Matrix = tuple[float, float, float, float, float, float]
IDENTITY_MATRIX: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


@dataclass(frozen=True, slots=True)
class ImageInspectionRow:
    """Diagnostic record for an image XObject on a page."""

    page_number: int
    page_rotate: int
    objgen: tuple[int, int]
    width_px: int
    height_px: int
    color_space: str
    filters: str
    bits_per_component: int
    has_mask: str
    raw_bytes: int
    estimated_dpi: float | None
    placed_width_pt: float | None
    placed_height_pt: float | None
    actual_dpi_x: float | None
    actual_dpi_y: float | None


def multiply_ctm(m1: Matrix, m2: Matrix) -> Matrix:
    """Multiply two 3x3 PDF affine transformation matrices ``m1 x m2`` (pre-multiplication)."""
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


def ctm_placed_size_points(ctm: Matrix) -> tuple[float, float]:
    """Return ``(width_pt, height_pt)`` of the unit square under ``ctm``.

    Correctly handles rotation and skew:
        width  = hypot(a, b)
        height = hypot(c, d)
    """
    a, b, c, d, _, _ = ctm
    return math.hypot(a, b), math.hypot(c, d)


def ctm_actual_dpi(width_px: int, height_px: int, ctm: Matrix) -> tuple[float, float] | None:
    """Return ``(dpi_x, dpi_y)`` for an image of ``width_px x height_px`` drawn under ``ctm``."""
    width_pt, height_pt = ctm_placed_size_points(ctm)
    if width_pt <= 0 or height_pt <= 0:
        return None
    dpi_x = width_px / (width_pt / POINTS_PER_INCH)
    dpi_y = height_px / (height_pt / POINTS_PER_INCH)
    return dpi_x, dpi_y


def _page_rotation(page_obj: pikepdf.Dictionary) -> int:
    rot = _inherited_value(page_obj, "/Rotate")
    try:
        return int(rot) if rot is not None else 0
    except (TypeError, ValueError):
        return 0


def _format_color_space(cs: pikepdf.Object | None) -> str:
    if cs is None:
        return "-"
    if isinstance(cs, pikepdf.Name):
        return str(cs)
    if isinstance(cs, pikepdf.Array) and len(cs) > 0:
        return f"[{cs[0]}...]"
    return str(cs)


def _format_mask_flag(stream: pikepdf.Stream) -> str:
    flags: list[str] = []
    if "/SMask" in stream:
        flags.append("SMask")
    if "/SMaskInData" in stream:
        flags.append("SMaskInData")
    if "/Mask" in stream:
        flags.append("Mask")
    if bool(stream.get("/ImageMask", False)):
        flags.append("ImageMask")
    return ",".join(flags) if flags else "No"


def _collect_ctm_placements(
    content_owner: pikepdf.Page | pikepdf.Stream,
    resources: pikepdf.Object | None,
    initial_ctm: Matrix,
    visited_forms: set[tuple[int, int]],
) -> list[tuple[pikepdf.Stream, Matrix]]:
    """Parse a page or Form XObject content stream and return ``(image_stream, ctm)`` pairs."""
    if not isinstance(resources, pikepdf.Dictionary):
        return []
    xobjects = resources.get("/XObject")
    if not isinstance(xobjects, pikepdf.Dictionary):
        return []

    placements: list[tuple[pikepdf.Stream, Matrix]] = []
    ctm_stack: list[Matrix] = []
    current_ctm = initial_ctm

    try:
        instructions = pikepdf.parse_content_stream(content_owner)
    except pikepdf.PdfError:
        return []

    for operands, operator in instructions:
        op = str(operator)
        if op == "q":
            ctm_stack.append(current_ctm)
        elif op == "Q":
            if ctm_stack:
                current_ctm = ctm_stack.pop()
        elif op == "cm" and len(operands) == 6:
            try:
                m: Matrix = tuple(float(v) for v in operands)  # type: ignore[assignment]
                current_ctm = multiply_ctm(m, current_ctm)
            except (TypeError, ValueError):
                continue
        elif op == "Do" and len(operands) == 1:
            name = str(operands[0])
            target = xobjects.get(name)
            if not isinstance(target, pikepdf.Stream):
                continue
            subtype = target.get("/Subtype")
            if subtype == pikepdf.Name.Image:
                placements.append((target, current_ctm))
            elif subtype == pikepdf.Name.Form and target.objgen not in visited_forms:
                visited_forms.add(target.objgen)
                form_matrix = IDENTITY_MATRIX
                raw_matrix = target.get("/Matrix")
                if isinstance(raw_matrix, pikepdf.Array) and len(raw_matrix) == 6:
                    try:
                        form_matrix = tuple(float(v) for v in raw_matrix)  # type: ignore[assignment]
                    except (TypeError, ValueError):
                        form_matrix = IDENTITY_MATRIX
                combined_ctm = multiply_ctm(form_matrix, current_ctm)
                form_res = target.get("/Resources") or resources
                placements.extend(
                    _collect_ctm_placements(target, form_res, combined_ctm, visited_forms)
                )

    return placements


def inspect_pdf_images(path: Path | str) -> list[ImageInspectionRow]:
    """Return diagnostic rows for all images in ``path``."""
    pdf_path = Path(path)
    rows: list[ImageInspectionRow] = []
    with open_pdf(pdf_path) as pdf:
        for page_index, page in enumerate(pdf.pages, start=1):
            page_size = _page_size_inches(page.obj)
            page_rot = _page_rotation(page.obj)
            resources = _inherited_value(page.obj, "/Resources")
            placements = _collect_ctm_placements(
                page, resources, IDENTITY_MATRIX, visited_forms=set()
            )

            seen_on_page: set[tuple[int, int]] = set()
            for stream, ctm in placements:
                seen_on_page.add(stream.objgen)
                rows.append(_build_row(page_index, page_rot, page_size, stream, ctm))

            # Also include any resource XObject images not drawn via 'Do'
            for stream in _iter_resource_images(resources, visited_forms=set()):
                if stream.objgen not in seen_on_page:
                    rows.append(_build_row(page_index, page_rot, page_size, stream, None))

    return rows


def _iter_resource_images(
    resources: pikepdf.Object | None, visited_forms: set[tuple[int, int]]
) -> list[pikepdf.Stream]:
    if not isinstance(resources, pikepdf.Dictionary):
        return []
    xobjects = resources.get("/XObject")
    if not isinstance(xobjects, pikepdf.Dictionary):
        return []
    found: list[pikepdf.Stream] = []
    for _, xobj in xobjects.items():
        if not isinstance(xobj, pikepdf.Stream):
            continue
        subtype = xobj.get("/Subtype")
        if subtype == pikepdf.Name.Image:
            found.append(xobj)
        elif subtype == pikepdf.Name.Form and xobj.objgen not in visited_forms:
            visited_forms.add(xobj.objgen)
            found.extend(_iter_resource_images(xobj.get("/Resources"), visited_forms))
    return found


def _build_row(
    page_number: int,
    page_rotate: int,
    page_size: tuple[float, float] | None,
    stream: pikepdf.Stream,
    ctm: Matrix | None,
) -> ImageInspectionRow:
    width_px = int(stream.get("/Width", 0))
    height_px = int(stream.get("/Height", 0))
    bits = int(stream.get("/BitsPerComponent", 0))
    cs_str = _format_color_space(stream.get("/ColorSpace"))
    filters = ",".join(_filter_names(stream)) or "None"
    has_mask = _format_mask_flag(stream)
    raw_bytes = len(stream.read_raw_bytes())

    est_dpi: float | None = None
    if page_size is not None and width_px > 0 and height_px > 0:
        est_dpi = _estimate_dpi(width_px, height_px, {page_size})

    placed_w: float | None = None
    placed_h: float | None = None
    act_dpi_x: float | None = None
    act_dpi_y: float | None = None
    if ctm is not None:
        placed_w, placed_h = ctm_placed_size_points(ctm)
        actual = ctm_actual_dpi(width_px, height_px, ctm)
        if actual is not None:
            act_dpi_x, act_dpi_y = actual

    return ImageInspectionRow(
        page_number=page_number,
        page_rotate=page_rotate,
        objgen=stream.objgen,
        width_px=width_px,
        height_px=height_px,
        color_space=cs_str,
        filters=filters,
        bits_per_component=bits,
        has_mask=has_mask,
        raw_bytes=raw_bytes,
        estimated_dpi=est_dpi,
        placed_width_pt=placed_w,
        placed_height_pt=placed_h,
        actual_dpi_x=act_dpi_x,
        actual_dpi_y=act_dpi_y,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect raster images in a PDF file.")
    parser.add_argument("pdf", type=Path, help="Path to input PDF file")
    args = parser.parse_args(argv)

    try:
        rows = inspect_pdf_images(args.pdf)
    except PdfToolkitError as exc:
        print(f"Error reading PDF: {exc}", file=sys.stderr)
        return 1

    if not rows:
        print(f"No images found in {args.pdf}")
        return 0

    headers = (
        "Page",
        "/Rotate",
        "ObjGen",
        "Dimensions",
        "ColorSpace",
        "Filter",
        "BPC",
        "SMask/Mask",
        "Raw Bytes",
        "Est. DPI",
        "Placed Size (pt)",
        "Actual DPI (CTM)",
    )
    formatted_rows: list[tuple[str, ...]] = []
    for r in rows:
        est_str = f"{r.estimated_dpi:.1f}" if r.estimated_dpi is not None else "-"
        if r.placed_width_pt is not None and r.placed_height_pt is not None:
            placed_str = f"{r.placed_width_pt:.1f} x {r.placed_height_pt:.1f}"
        else:
            placed_str = "-"
        if r.actual_dpi_x is not None and r.actual_dpi_y is not None:
            act_str = f"{r.actual_dpi_x:.1f} x {r.actual_dpi_y:.1f}"
        else:
            act_str = "-"
        formatted_rows.append(
            (
                str(r.page_number),
                f"{r.page_rotate}°",
                f"{r.objgen[0]},{r.objgen[1]}",
                f"{r.width_px}x{r.height_px}",
                r.color_space,
                r.filters,
                str(r.bits_per_component),
                r.has_mask,
                f"{r.raw_bytes:,}",
                est_str,
                placed_str,
                act_str,
            )
        )

    col_widths = [
        max(len(headers[i]), *(len(row[i]) for row in formatted_rows)) for i in range(len(headers))
    ]
    fmt = " | ".join(f"{{:<{w}}}" for w in col_widths)
    sep = "-+-".join("-" * w for w in col_widths)

    print(f"\nFile: {args.pdf} ({len(rows)} image placement(s))\n")
    print(fmt.format(*headers))
    print(sep)
    for row in formatted_rows:
        print(fmt.format(*row))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Developer diagnostic tool to inspect raster images in a PDF.

Uses ``pdftoolkit.core.placement`` for all CTM and DPI calculations.
Prints a table with:
- Page number & page /Rotate attribute
- Image objgen
- Pixel dimensions (width x height)
- ColorSpace (including ICCBased /N), Filter(s), BitsPerComponent
- SMask / Mask presence & skip reason (if any)
- Raw stream size (bytes)
- Ref DPI (minimum DPI across all placements and both axes of that image)
- Actual on-page size (points) and actual DPI for each placement

Usage:
    python scripts/inspect_images.py path/to/file.pdf
"""

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

import pikepdf

from pdftoolkit.core import PdfToolkitError
from pdftoolkit.core.compress import _filter_names, _skip_reason
from pdftoolkit.core.placement import (
    ImagePlacement,
    collect_image_placements,
    compute_ref_dpi,
    inherited_page_value,
    page_rotation,
)
from pdftoolkit.core.reader import open_pdf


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
    skip_reason: str | None
    raw_bytes: int
    ref_dpi: float | None
    placed_width_pt: float | None
    placed_height_pt: float | None
    actual_dpi_x: float | None
    actual_dpi_y: float | None


def _format_color_space(cs: pikepdf.Object | None) -> str:
    if cs is None:
        return "-"
    if isinstance(cs, pikepdf.Name):
        return str(cs)
    if isinstance(cs, pikepdf.Array) and len(cs) > 0:
        first = str(cs[0])
        if first == "/ICCBased" and len(cs) >= 2:
            profile = cs[1]
            if isinstance(profile, (pikepdf.Stream, pikepdf.Dictionary)):
                n_val = profile.get("/N")
                if n_val is not None:
                    return f"[/ICCBased N={int(n_val)}]"
        return f"[{first}...]"
    return str(cs)


def _format_mask_flag(stream: pikepdf.Stream, skip_reason: str | None) -> str:
    flags: list[str] = []
    if "/SMask" in stream:
        flags.append("SMask")
    if "/SMaskInData" in stream:
        flags.append("SMaskInData")
    if "/Mask" in stream:
        flags.append("Mask")
    if bool(stream.get("/ImageMask", False)):
        flags.append("ImageMask")
    base = ",".join(flags) if flags else "No"
    if skip_reason is not None:
        return f"{base} (skip:{skip_reason})"
    return base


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


def inspect_pdf_images(path: Path | str) -> list[ImageInspectionRow]:
    """Return diagnostic rows for all images in ``path``."""
    pdf_path = Path(path)
    rows: list[ImageInspectionRow] = []
    with open_pdf(pdf_path) as pdf:
        placements_by_objgen = collect_image_placements(pdf)

        # Count SMask references across unique images in the document.
        unique_images: dict[tuple[int, int], pikepdf.Stream] = {}
        for page in pdf.pages:
            res = inherited_page_value(page.obj, "/Resources")
            for s in _iter_resource_images(res, visited_forms=set()):
                unique_images.setdefault(s.objgen, s)

        smask_counts: dict[tuple[int, int], int] = {}
        for s in unique_images.values():
            sm = s.get("/SMask")
            if isinstance(sm, pikepdf.Stream):
                smask_counts[sm.objgen] = smask_counts.get(sm.objgen, 0) + 1

        for page_index, page in enumerate(pdf.pages, start=1):
            page_rot = page_rotation(page.obj)
            resources = inherited_page_value(page.obj, "/Resources")
            streams_on_page: dict[tuple[int, int], pikepdf.Stream] = {
                s.objgen: s for s in _iter_resource_images(resources, visited_forms=set())
            }

            placed_on_this_page: set[tuple[int, int]] = set()
            for objgen, stream in streams_on_page.items():
                all_placements = placements_by_objgen.get(objgen, [])
                ref_dpi = compute_ref_dpi(all_placements)
                sm = stream.get("/SMask")
                smask_shared = isinstance(sm, pikepdf.Stream) and smask_counts.get(sm.objgen, 0) > 1
                page_placements = [p for p in all_placements if p.page_number == page_index]
                if page_placements:
                    placed_on_this_page.add(objgen)
                    for placement in page_placements:
                        rows.append(
                            _build_row(
                                page_index, page_rot, stream, ref_dpi, placement, smask_shared
                            )
                        )

            for objgen, stream in streams_on_page.items():
                if objgen not in placed_on_this_page:
                    ref_dpi = compute_ref_dpi(placements_by_objgen.get(objgen, []))
                    sm = stream.get("/SMask")
                    smask_shared = (
                        isinstance(sm, pikepdf.Stream) and smask_counts.get(sm.objgen, 0) > 1
                    )
                    rows.append(
                        _build_row(page_index, page_rot, stream, ref_dpi, None, smask_shared)
                    )

    return rows


def _build_row(
    page_number: int,
    page_rotate: int,
    stream: pikepdf.Stream,
    ref_dpi: float | None,
    placement: ImagePlacement | None,
    smask_shared: bool = False,
) -> ImageInspectionRow:
    width_px = int(stream.get("/Width", 0))
    height_px = int(stream.get("/Height", 0))
    bits = int(stream.get("/BitsPerComponent", 0))
    cs_str = _format_color_space(stream.get("/ColorSpace"))
    filters = ",".join(_filter_names(stream)) or "None"
    skip_reason = _skip_reason(stream, smask_shared=smask_shared)
    if skip_reason is None and (ref_dpi is None or ref_dpi <= 0):
        skip_reason = "placement_unknown"
    has_mask = _format_mask_flag(stream, skip_reason)
    raw_bytes = len(stream.read_raw_bytes())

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
        skip_reason=skip_reason,
        raw_bytes=raw_bytes,
        ref_dpi=ref_dpi,
        placed_width_pt=placement.width_pt if placement is not None else None,
        placed_height_pt=placement.height_pt if placement is not None else None,
        actual_dpi_x=placement.dpi_x if placement is not None else None,
        actual_dpi_y=placement.dpi_y if placement is not None else None,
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
        "Ref DPI",
        "Placed Size (pt)",
        "Actual DPI (CTM)",
    )
    formatted_rows: list[tuple[str, ...]] = []
    for r in rows:
        ref_str = f"{r.ref_dpi:.1f}" if r.ref_dpi is not None else "-"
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
                ref_str,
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

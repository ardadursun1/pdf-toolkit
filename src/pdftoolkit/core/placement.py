"""Content-stream CTM parser for finding actual on-page image placements and DPIs.

Pure Python + pikepdf; never imports UI code.
"""

import math
from dataclasses import dataclass

import pikepdf

POINTS_PER_INCH = 72.0
MAX_PAGE_TREE_DEPTH = 64
MAX_FORM_DEPTH = 32
MAX_CTM_STACK_DEPTH = 256

Matrix = tuple[float, float, float, float, float, float]
IDENTITY_MATRIX: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


@dataclass(frozen=True, slots=True)
class ImagePlacement:
    """A single on-page drawing (`Do`) of an image XObject."""

    page_number: int
    width_pt: float
    height_pt: float
    dpi_x: float
    dpi_y: float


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


def ctm_placed_size_points(ctm: Matrix, user_unit: float = 1.0) -> tuple[float, float]:
    """Return ``(width_pt, height_pt)`` of the unit square under ``ctm``.

    Correctly handles rotated and skewed matrices:
        width  = hypot(a, b)
        height = hypot(c, d)
    """
    a, b, c, d, _, _ = ctm
    return math.hypot(a, b) * user_unit, math.hypot(c, d) * user_unit


def ctm_actual_dpi(
    width_px: int, height_px: int, ctm: Matrix, user_unit: float = 1.0
) -> tuple[float, float] | None:
    """Return ``(dpi_x, dpi_y)`` for an image of ``width_px x height_px`` drawn under ``ctm``."""
    if width_px <= 0 or height_px <= 0:
        return None
    width_pt, height_pt = ctm_placed_size_points(ctm, user_unit)
    if width_pt <= 0 or height_pt <= 0:
        return None
    dpi_x = width_px / (width_pt / POINTS_PER_INCH)
    dpi_y = height_px / (height_pt / POINTS_PER_INCH)
    return dpi_x, dpi_y


def compute_ref_dpi(placements: list[ImagePlacement]) -> float | None:
    """Return the lowest DPI across all placements and both axes (or ``None`` if empty)."""
    if not placements:
        return None
    return min(min(p.dpi_x, p.dpi_y) for p in placements)


def inherited_page_value(page_obj: pikepdf.Dictionary, key: str) -> pikepdf.Object | None:
    """Look up an inheritable page attribute, walking up the page tree with depth protection."""
    node: pikepdf.Object | None = page_obj
    for _ in range(MAX_PAGE_TREE_DEPTH):
        if not isinstance(node, pikepdf.Dictionary):
            return None
        if key in node:
            return node[key]
        node = node.get("/Parent")
    return None


def page_rotation(page_obj: pikepdf.Dictionary) -> int:
    """Return the effective `/Rotate` value of a page (defaults to 0)."""
    rot = inherited_page_value(page_obj, "/Rotate")
    try:
        return int(rot) if rot is not None else 0
    except (TypeError, ValueError):
        return 0


def _page_user_unit(page_obj: pikepdf.Dictionary) -> float:
    try:
        unit = float(page_obj.get("/UserUnit", 1.0))
        return unit if unit > 0 else 1.0
    except (TypeError, ValueError):
        return 1.0


def collect_image_placements(
    pdf: pikepdf.Pdf,
) -> dict[tuple[int, int], list[ImagePlacement]]:
    """Scan all pages and nested Form XObjects and return placements keyed by image ``objgen``."""
    placements_by_objgen: dict[tuple[int, int], list[ImagePlacement]] = {}
    for page_number, page in enumerate(pdf.pages, start=1):
        resources = inherited_page_value(page.obj, "/Resources")
        user_unit = _page_user_unit(page.obj)
        _scan_content_owner(
            content_owner=page,
            resources=resources,
            initial_ctm=IDENTITY_MATRIX,
            page_number=page_number,
            user_unit=user_unit,
            placements_by_objgen=placements_by_objgen,
            active_forms=frozenset(),
            depth=0,
        )
    return placements_by_objgen


def _scan_content_owner(
    content_owner: pikepdf.Page | pikepdf.Stream,
    resources: pikepdf.Object | None,
    initial_ctm: Matrix,
    page_number: int,
    user_unit: float,
    placements_by_objgen: dict[tuple[int, int], list[ImagePlacement]],
    active_forms: frozenset[tuple[int, int]],
    depth: int,
) -> None:
    if depth > MAX_FORM_DEPTH or not isinstance(resources, pikepdf.Dictionary):
        return
    xobjects = resources.get("/XObject")
    if not isinstance(xobjects, pikepdf.Dictionary):
        return

    try:
        instructions = pikepdf.parse_content_stream(content_owner)
    except pikepdf.PdfError:
        return

    ctm_stack: list[Matrix] = []
    current_ctm = initial_ctm

    for operands, operator in instructions:
        op = str(operator)
        if op == "q":
            if len(ctm_stack) < MAX_CTM_STACK_DEPTH:
                ctm_stack.append(current_ctm)
        elif op == "Q":
            if ctm_stack:
                current_ctm = ctm_stack.pop()
        elif op == "cm" and len(operands) == 6:
            try:
                m: Matrix = (
                    float(operands[0]),
                    float(operands[1]),
                    float(operands[2]),
                    float(operands[3]),
                    float(operands[4]),
                    float(operands[5]),
                )
            except (TypeError, ValueError):
                continue
            current_ctm = multiply_ctm(m, current_ctm)
        elif op == "Do" and len(operands) == 1:
            name = str(operands[0])
            target = xobjects.get(name)
            if not isinstance(target, pikepdf.Stream):
                continue
            subtype = target.get("/Subtype")
            if subtype == pikepdf.Name.Image:
                placement = _build_image_placement(target, current_ctm, page_number, user_unit)
                if placement is not None:
                    placements_by_objgen.setdefault(target.objgen, []).append(placement)
            elif subtype == pikepdf.Name.Form and target.objgen not in active_forms:
                form_matrix = _parse_form_matrix(target.get("/Matrix"))
                combined_ctm = multiply_ctm(form_matrix, current_ctm)
                form_resources = target.get("/Resources") or resources
                _scan_content_owner(
                    content_owner=target,
                    resources=form_resources,
                    initial_ctm=combined_ctm,
                    page_number=page_number,
                    user_unit=user_unit,
                    placements_by_objgen=placements_by_objgen,
                    active_forms=active_forms | {target.objgen},
                    depth=depth + 1,
                )


def _parse_form_matrix(raw_matrix: pikepdf.Object | None) -> Matrix:
    if isinstance(raw_matrix, pikepdf.Array) and len(raw_matrix) == 6:
        try:
            return (
                float(raw_matrix[0]),
                float(raw_matrix[1]),
                float(raw_matrix[2]),
                float(raw_matrix[3]),
                float(raw_matrix[4]),
                float(raw_matrix[5]),
            )
        except (TypeError, ValueError):
            return IDENTITY_MATRIX
    return IDENTITY_MATRIX


def _build_image_placement(
    stream: pikepdf.Stream,
    ctm: Matrix,
    page_number: int,
    user_unit: float,
) -> ImagePlacement | None:
    try:
        width_px = int(stream.get("/Width", 0))
        height_px = int(stream.get("/Height", 0))
    except (TypeError, ValueError):
        return None
    dpis = ctm_actual_dpi(width_px, height_px, ctm, user_unit)
    if dpis is None:
        return None
    width_pt, height_pt = ctm_placed_size_points(ctm, user_unit)
    return ImagePlacement(
        page_number=page_number,
        width_pt=width_pt,
        height_pt=height_pt,
        dpi_x=dpis[0],
        dpi_y=dpis[1],
    )

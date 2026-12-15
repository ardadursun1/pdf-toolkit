"""Content-stream CTM parser for finding actual on-page image placements and DPIs.

Pure Python + pikepdf; never imports UI code.
"""

import math
from dataclasses import dataclass

import pikepdf

POINTS_PER_INCH = 72.0
MAX_PAGE_TREE_DEPTH = 64
MAX_FORM_DEPTH = 32
MAX_CTM_STACK_DEPTH = 1024
APPEARANCE_KEYS = ("/N", "/R", "/D")
DIRECT_OBJGEN = (0, 0)

Matrix = tuple[float, float, float, float, float, float]
ObjGen = tuple[int, int]
IDENTITY_MATRIX: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


class _UnreliableCtmError(Exception):
    """The CTM can no longer be tracked (``cm`` while the ``q`` stack overflowed)."""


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
) -> dict[ObjGen, list[ImagePlacement]]:
    """Scan all pages and nested Form XObjects and return placements keyed by image ``objgen``.

    If a page's CTM becomes untrackable (``cm`` after the ``q`` stack overflowed),
    every image reachable from that page's resources is dropped from the result
    (on all pages), so callers treat it as having an unknown placement.
    """
    placements_by_objgen: dict[ObjGen, list[ImagePlacement]] = {}
    unreliable: set[ObjGen] = set()
    for page_number, page in enumerate(pdf.pages, start=1):
        resources = inherited_page_value(page.obj, "/Resources")
        page_placements: dict[ObjGen, list[ImagePlacement]] = {}
        try:
            _scan_content_owner(
                content_owner=page,
                xobjects=_merge_xobjects(resources, {}),
                initial_ctm=IDENTITY_MATRIX,
                page_number=page_number,
                user_unit=_page_user_unit(page.obj),
                placements_by_objgen=page_placements,
                active_forms=frozenset(),
                depth=0,
            )
        except _UnreliableCtmError:
            unreliable.update(_all_reachable_images(resources))
            continue
        for key, placements in page_placements.items():
            placements_by_objgen.setdefault(key, []).extend(placements)
    for key in unreliable:
        placements_by_objgen.pop(key, None)
    return placements_by_objgen


def _merge_xobjects(
    resources: pikepdf.Object | None, inherited: dict[str, pikepdf.Object]
) -> dict[str, pikepdf.Object]:
    """Return ``inherited`` overlaid with the ``/XObject`` entries of ``resources``."""
    merged = dict(inherited)
    if isinstance(resources, pikepdf.Dictionary):
        own = resources.get("/XObject")
        if isinstance(own, pikepdf.Dictionary):
            merged.update(own.items())
    return merged


def _scan_content_owner(
    content_owner: pikepdf.Page | pikepdf.Stream,
    xobjects: dict[str, pikepdf.Object],
    initial_ctm: Matrix,
    page_number: int,
    user_unit: float,
    placements_by_objgen: dict[ObjGen, list[ImagePlacement]],
    active_forms: frozenset[ObjGen],
    depth: int,
) -> None:
    if depth > MAX_FORM_DEPTH or not xobjects:
        return

    try:
        instructions = pikepdf.parse_content_stream(content_owner)
    except pikepdf.PdfError:
        return

    ctm_stack: list[Matrix] = []
    overflow_depth = 0  # `q` operators that did not fit on ctm_stack
    current_ctm = initial_ctm

    for operands, operator in instructions:
        op = str(operator)
        if op == "q":
            if len(ctm_stack) < MAX_CTM_STACK_DEPTH:
                ctm_stack.append(current_ctm)
            else:
                overflow_depth += 1
        elif op == "Q":
            if overflow_depth:
                overflow_depth -= 1  # CTM unchanged since the overflow began
            elif ctm_stack:
                current_ctm = ctm_stack.pop()
        elif op == "cm" and len(operands) == 6:
            if overflow_depth:
                raise _UnreliableCtmError  # a later `Q` could not restore this CTM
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
                _scan_content_owner(
                    content_owner=target,
                    xobjects=_merge_xobjects(target.get("/Resources"), xobjects),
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


# --- images used outside page/Form content streams --------------------------------------


def collect_non_page_image_objgens(pdf: pikepdf.Pdf) -> set[ObjGen]:
    """Return ``objgen`` of every image XObject used outside page/Form content streams.

    Covered contexts: annotation appearance streams (``/AP`` ``/N``, ``/R``, ``/D``
    including appearance-state sub-dictionaries), tiling patterns, Type 3 font
    glyphs (own ``/Resources`` or names inherited from the containing resources)
    and soft-mask transparency groups (``/ExtGState`` ``/SMask`` ``/G``). Placements
    in these contexts are not tracked, so such images must never be resized.
    """
    walker = _NonPageImageWalker()
    for page in pdf.pages:
        resources = inherited_page_value(page.obj, "/Resources")
        walker.scan_drawn_resources(resources, depth=0)
        walker.scan_annotations(page.obj.get("/Annots"))
    return walker.found


def _all_reachable_images(resources: pikepdf.Object | None) -> set[ObjGen]:
    """Return every image ``objgen`` reachable from ``resources`` (any context)."""
    walker = _NonPageImageWalker()
    walker.collect_all(resources, depth=0)
    return walker.found


def _dict_values(obj: pikepdf.Object | None) -> list[pikepdf.Object]:
    if not isinstance(obj, pikepdf.Dictionary):
        return []
    return [value for _, value in obj.items()]


def _first_visit(obj: pikepdf.Object, visited: set[ObjGen]) -> bool:
    """Track indirect objects only; direct objects cannot form reference cycles."""
    key = obj.objgen
    if key == DIRECT_OBJGEN:
        return True
    if key in visited:
        return False
    visited.add(key)
    return True


class _NonPageImageWalker:
    """Collects images reachable from contexts whose placement is not tracked."""

    def __init__(self) -> None:
        self.found: set[ObjGen] = set()
        self._all_visited: set[ObjGen] = set()
        self._drawn_visited: set[ObjGen] = set()
        self._type3_names: dict[ObjGen, frozenset[str]] = {}

    def scan_drawn_resources(self, resources: pikepdf.Object | None, depth: int) -> None:
        """Scan page or page-drawn Form resources; only nested non-page contexts count."""
        if depth > MAX_FORM_DEPTH or not isinstance(resources, pikepdf.Dictionary):
            return
        self._scan_nested_contexts(resources, depth)
        for xobject in _dict_values(resources.get("/XObject")):
            if (
                isinstance(xobject, pikepdf.Stream)
                and xobject.get("/Subtype") == pikepdf.Name.Form
                and _first_visit(xobject, self._drawn_visited)
            ):
                self.scan_drawn_resources(xobject.get("/Resources"), depth + 1)

    def scan_annotations(self, annots: pikepdf.Object | None) -> None:
        """Collect all images used by annotation appearance streams."""
        if not isinstance(annots, pikepdf.Array):
            return
        for annot in annots:
            if not isinstance(annot, pikepdf.Dictionary):
                continue
            appearance = annot.get("/AP")
            if not isinstance(appearance, pikepdf.Dictionary):
                continue
            for key in APPEARANCE_KEYS:
                entry = appearance.get(key)
                if isinstance(entry, pikepdf.Stream):
                    self._collect_stream(entry, depth=0)
                    continue
                for state_stream in _dict_values(entry):
                    if isinstance(state_stream, pikepdf.Stream):
                        self._collect_stream(state_stream, depth=0)

    def collect_all(self, resources: pikepdf.Object | None, depth: int) -> None:
        """Collect every image reachable from ``resources``, including nested contexts."""
        if depth > MAX_FORM_DEPTH or not isinstance(resources, pikepdf.Dictionary):
            return
        for xobject in _dict_values(resources.get("/XObject")):
            self._collect_xobject(xobject, depth)
        self._scan_nested_contexts(resources, depth)

    def _collect_xobject(self, xobject: pikepdf.Object, depth: int) -> None:
        if not isinstance(xobject, pikepdf.Stream):
            return
        subtype = xobject.get("/Subtype")
        if subtype == pikepdf.Name.Image:
            self.found.add(xobject.objgen)
        elif subtype == pikepdf.Name.Form:
            self._collect_stream(xobject, depth)

    def _collect_stream(self, stream: pikepdf.Stream, depth: int) -> None:
        """Collect all images of a Form-like stream (appearance, pattern, group)."""
        if _first_visit(stream, self._all_visited):
            self.collect_all(stream.get("/Resources"), depth + 1)

    def _scan_nested_contexts(self, resources: pikepdf.Dictionary, depth: int) -> None:
        for pattern in _dict_values(resources.get("/Pattern")):
            if isinstance(pattern, pikepdf.Stream):  # tiling pattern; shadings have no images
                self._collect_stream(pattern, depth)
        for graphics_state in _dict_values(resources.get("/ExtGState")):
            if not isinstance(graphics_state, pikepdf.Dictionary):
                continue
            soft_mask = graphics_state.get("/SMask")
            if isinstance(soft_mask, pikepdf.Dictionary):
                group = soft_mask.get("/G")
                if isinstance(group, pikepdf.Stream):
                    self._collect_stream(group, depth)
        self._scan_type3_fonts(resources, depth)

    def _scan_type3_fonts(self, resources: pikepdf.Dictionary, depth: int) -> None:
        container_xobjects = resources.get("/XObject")
        for font in _dict_values(resources.get("/Font")):
            if not isinstance(font, pikepdf.Dictionary) or font.get("/Subtype") != pikepdf.Name(
                "/Type3"
            ):
                continue
            font_resources = font.get("/Resources")
            if isinstance(font_resources, pikepdf.Dictionary):
                if _first_visit(font, self._all_visited):
                    self.collect_all(font_resources, depth + 1)
                continue
            # No own /Resources: glyph names resolve against the containing resources.
            if not isinstance(container_xobjects, pikepdf.Dictionary):
                continue
            for name in self._type3_xobject_names(font):
                target = container_xobjects.get(name)
                if target is not None:
                    self._collect_xobject(target, depth)

    def _type3_xobject_names(self, font: pikepdf.Dictionary) -> frozenset[str]:
        """Return XObject names invoked (``Do``) by the font's glyph procedures (cached)."""
        key = font.objgen
        cached = self._type3_names.get(key) if key != DIRECT_OBJGEN else None
        if cached is not None:
            return cached
        names: set[str] = set()
        for glyph_proc in _dict_values(font.get("/CharProcs")):
            if not isinstance(glyph_proc, pikepdf.Stream):
                continue
            try:
                instructions = pikepdf.parse_content_stream(glyph_proc)
            except pikepdf.PdfError:
                continue
            for operands, operator in instructions:
                if str(operator) == "Do" and len(operands) == 1:
                    names.add(str(operands[0]))
        result = frozenset(names)
        if key != DIRECT_OBJGEN:
            self._type3_names[key] = result
        return result

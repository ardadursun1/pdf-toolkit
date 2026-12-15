"""Visual regression comparison helpers for rendered PDF pages."""

from dataclasses import dataclass

from PIL import Image, ImageChops

NONWHITE_CHANNEL_THRESHOLD = 250
DEFAULT_BLOCK_SIZE = 16
DEFAULT_MAX_ROI_MAD = 5.0
DEFAULT_MAX_BLOCK_MAD = 14.0


@dataclass(frozen=True, slots=True)
class RenderDiffMetrics:
    """ROI-scoped and block-level RGB difference metrics (0..255 scale)."""

    roi_box: tuple[int, int, int, int]
    roi_mad: float
    max_block_mad: float


def _mean_rgb_diff(diff_img: Image.Image) -> float:
    total_samples = diff_img.width * diff_img.height * 3
    if total_samples == 0:
        return 0.0
    hist = diff_img.histogram()
    weighted_sum = sum((idx % 256) * count for idx, count in enumerate(hist))
    return weighted_sum / total_samples


def _nonwhite_bbox(
    img: Image.Image, threshold: int = NONWHITE_CHANNEL_THRESHOLD
) -> tuple[int, int, int, int] | None:
    """Return bounding box of pixels where any RGB channel is ``< threshold``."""
    mask_rgb = img.point(lambda value: 255 if value < threshold else 0)
    r_ch, g_ch, b_ch = mask_rgb.split()
    combined = ImageChops.lighter(ImageChops.lighter(r_ch, g_ch), b_ch)
    return combined.getbbox()


def compute_render_diff(
    orig_img: Image.Image,
    comp_img: Image.Image,
    *,
    nonwhite_threshold: int = NONWHITE_CHANNEL_THRESHOLD,
    block_size: int = DEFAULT_BLOCK_SIZE,
) -> RenderDiffMetrics:
    """Compute union-ROI MAD and worst ``block_size x block_size`` block MAD."""
    orig_rgb = orig_img.convert("RGB")
    comp_rgb = comp_img.convert("RGB")
    if orig_rgb.size != comp_rgb.size:
        raise AssertionError(
            f"Rendered page dimensions differ: original={orig_rgb.size}, compressed={comp_rgb.size}"
        )

    boxes = [
        box
        for box in (
            _nonwhite_bbox(orig_rgb, nonwhite_threshold),
            _nonwhite_bbox(comp_rgb, nonwhite_threshold),
        )
        if box is not None
    ]
    if boxes:
        roi_box = (
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        )
    else:
        roi_box = (0, 0, orig_rgb.width, orig_rgb.height)

    diff_roi = ImageChops.difference(orig_rgb.crop(roi_box), comp_rgb.crop(roi_box))
    roi_mad = _mean_rgb_diff(diff_roi)

    width, height = diff_roi.size
    ys = list(range(0, max(1, height - block_size + 1), block_size))
    if ys[-1] + block_size < height:
        ys.append(max(0, height - block_size))
    xs = list(range(0, max(1, width - block_size + 1), block_size))
    if xs[-1] + block_size < width:
        xs.append(max(0, width - block_size))

    max_block_mad = 0.0
    for y0 in ys:
        y1 = min(height, y0 + block_size)
        for x0 in xs:
            x1 = min(width, x0 + block_size)
            block_mad = _mean_rgb_diff(diff_roi.crop((x0, y0, x1, y1)))
            if block_mad > max_block_mad:
                max_block_mad = block_mad

    return RenderDiffMetrics(
        roi_box=roi_box,
        roi_mad=roi_mad,
        max_block_mad=max_block_mad,
    )


def assert_renders_match(
    orig_img: Image.Image,
    comp_img: Image.Image,
    *,
    max_roi_mad: float = DEFAULT_MAX_ROI_MAD,
    max_block_mad: float = DEFAULT_MAX_BLOCK_MAD,
    block_size: int = DEFAULT_BLOCK_SIZE,
) -> RenderDiffMetrics:
    """Assert two rendered RGB page images match within ROI MAD and local block thresholds."""
    metrics = compute_render_diff(orig_img, comp_img, block_size=block_size)
    assert metrics.roi_mad <= max_roi_mad, (
        f"ROI MAD {metrics.roi_mad:.2f} exceeds {max_roi_mad:.2f} (roi={metrics.roi_box})"
    )
    assert metrics.max_block_mad <= max_block_mad, (
        f"Max {block_size}x{block_size} block MAD {metrics.max_block_mad:.2f} "
        f"exceeds {max_block_mad:.2f} (roi={metrics.roi_box})"
    )
    return metrics

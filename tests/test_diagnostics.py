import math
from pathlib import Path

import pytest
from scripts.inspect_images import inspect_pdf_images
from scripts.inspect_images import main as inspect_main
from scripts.try_compress import main as try_compress_main

from pdftoolkit.core.placement import (
    ctm_actual_dpi,
    ctm_placed_size_points,
    multiply_ctm,
)


def test_rotated_and_skewed_ctm_math() -> None:
    # Pure 90-degree rotation of a 200x100 pt box: a=0, b=200, c=-100, d=0
    w_pt, h_pt = ctm_placed_size_points((0.0, 200.0, -100.0, 0.0, 50.0, 50.0))
    assert w_pt == pytest.approx(200.0)
    assert h_pt == pytest.approx(100.0)

    # Skewed matrix: a=30, b=40 (hypot=50), c=50, d=120 (hypot=130)
    skew = (30.0, 40.0, 50.0, 120.0, 0.0, 0.0)
    w_skew, h_skew = ctm_placed_size_points(skew)
    assert w_skew == pytest.approx(50.0)
    assert h_skew == pytest.approx(130.0)

    dpi = ctm_actual_dpi(500, 1300, skew)
    assert dpi is not None
    assert dpi[0] == pytest.approx(500 / (50.0 / 72.0))
    assert dpi[1] == pytest.approx(1300 / (130.0 / 72.0))


def test_multiply_ctm_composition() -> None:
    # Scale by (2, 3) then rotate 90 degrees
    scale = (2.0, 0.0, 0.0, 3.0, 0.0, 0.0)
    rot90 = (0.0, 1.0, -1.0, 0.0, 10.0, 20.0)
    combined = multiply_ctm(scale, rot90)
    w_pt, h_pt = ctm_placed_size_points(combined)
    assert w_pt == pytest.approx(2.0)
    assert h_pt == pytest.approx(3.0)


def test_inspect_rotated_ctm_fixture(fixtures_dir: Path) -> None:
    rows = inspect_pdf_images(fixtures_dir / "image_rotated_ctm.pdf")

    assert len(rows) == 1
    row = rows[0]
    assert row.page_number == 1
    assert row.page_rotate == 90
    assert (row.width_px, row.height_px) == (600, 300)
    assert row.color_space == "/DeviceRGB"
    assert row.bits_per_component == 8
    assert row.has_mask == "No"
    assert row.raw_bytes > 0
    # hypot(120, 90) = 150 pt, hypot(-60, 80) = 100 pt
    assert row.placed_width_pt == pytest.approx(math.hypot(120, 90))
    assert row.placed_height_pt == pytest.approx(math.hypot(-60, 80))
    # Actual DPI: 600 / (150 / 72) = 288, 300 / (100 / 72) = 216
    assert row.actual_dpi_x == pytest.approx(288.0)
    assert row.actual_dpi_y == pytest.approx(216.0)
    # Ref DPI is the minimum across placements and axes: min(288, 216) = 216
    assert row.ref_dpi == pytest.approx(216.0)


def test_inspect_images_cli_output(fixtures_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = inspect_main([str(fixtures_dir / "image_rotated_ctm.pdf")])
    captured = capsys.readouterr().out

    assert exit_code == 0
    assert "Ref DPI" in captured
    assert "Est. DPI" not in captured
    assert "90°" in captured
    assert "600x300" in captured
    assert "216.0" in captured
    assert "150.0 x 100.0" in captured
    assert "288.0 x 216.0" in captured


def test_try_compress_cli_prints_reason_dicts_and_verify(
    fixtures_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = try_compress_main(
        [
            "--verify",
            "--verify-dpi",
            "150",
            "--out-dir",
            str(tmp_path),
            str(fixtures_dir / "image_alpha.pdf"),
        ]
    )
    captured = capsys.readouterr().out

    assert exit_code == 0
    assert "Max Diff (@150dpi)" in captured
    assert "skip_reasons={}" in captured
    assert "unchanged_reasons=" in captured

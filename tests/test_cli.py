"""End-to-end tests for the pure-Python ``pdftoolkit.cli`` interface."""

import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from pdftoolkit import __version__
from pdftoolkit.cli import main
from pdftoolkit.core import CancelledError, get_pdf_info


def _make_png(path: Path, color: tuple[int, int, int] = (40, 110, 200)) -> Path:
    img = Image.new("RGB", (200, 120), color)
    img.save(path, format="PNG")
    img.close()
    return path


def test_cli_does_not_import_pyside6_in_clean_subprocess() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, pdftoolkit.cli; assert 'PySide6' not in sys.modules",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_version_quiet_and_exit_codes(
    fixtures_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--version"]) == 0
    assert __version__ in capsys.readouterr().out

    # Quiet suppresses human-readable output on success
    src = fixtures_dir / "text_3_pages.pdf"
    assert main(["info", "-q", str(src)]) == 0
    assert capsys.readouterr().out == ""

    # Missing file -> exit 1
    assert main(["info", "--json", str(tmp_path / "missing.pdf")]) == 1
    err_data = json.loads(capsys.readouterr().err)
    assert err_data["ok"] is False

    # Corrupted file -> exit 1
    assert main(["info", str(fixtures_dir / "corrupted.pdf")]) == 1
    capsys.readouterr()

    # Invalid argument -> exit 2
    assert main(["split", str(src)]) == 2
    capsys.readouterr()


def test_cancelled_error_returns_130(
    fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _raise_cancelled(*_args, **_kwargs):
        raise CancelledError(Path("x.pdf"))

    monkeypatch.setattr("pdftoolkit.cli.get_pdf_info", _raise_cancelled)
    assert main(["info", "--json", str(fixtures_dir / "text_3_pages.pdf")]) == 130
    payload = json.loads(capsys.readouterr().err)
    assert payload["error"] == "Cancelled"


def test_info_and_compress_single_target_and_batch(
    fixtures_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # info --json
    assert main(["info", "--json", str(fixtures_dir / "text_3_pages.pdf")]) == 0
    info_data = json.loads(capsys.readouterr().out)
    assert info_data["ok"] is True
    assert info_data["page_count"] == 3

    # compress single with preset
    src = tmp_path / "big.pdf"
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", src)
    out_single = tmp_path / "big_out.pdf"
    assert main(["compress", "--preset", "high", "-o", str(out_single), "--json", str(src)]) == 0
    single_data = json.loads(capsys.readouterr().out)
    assert single_data["ok"] is True
    assert out_single.exists()

    # compress --target-size
    out_target = tmp_path / "big_target.pdf"
    assert (
        main(["compress", "--target-size", "2MB", "-o", str(out_target), "--json", str(src)]) == 0
    )
    target_data = json.loads(capsys.readouterr().out)
    assert target_data["ok"] is True
    assert target_data["mode"] == "target_size"
    assert target_data["already_under_target"] is True

    # compress directory batch
    batch_in = tmp_path / "batch_in"
    batch_out = tmp_path / "batch_out"
    batch_in.mkdir()
    batch_out.mkdir()
    shutil.copy2(fixtures_dir / "image_large_rgb.pdf", batch_in / "a.pdf")
    shutil.copy2(fixtures_dir / "text_3_pages.pdf", batch_in / "b.pdf")
    assert main(["compress", str(batch_in), "-o", str(batch_out), "--json"]) == 0
    batch_data = json.loads(capsys.readouterr().out)
    assert batch_data["mode"] == "batch"
    assert batch_data["failed_count"] == 0


def test_merge_split_and_pages_subcommands(
    fixtures_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    p1 = fixtures_dir / "text_3_pages.pdf"
    merged = tmp_path / "merged.pdf"
    assert main(["merge", str(p1), str(p1), "-o", str(merged), "--json"]) == 0
    merge_data = json.loads(capsys.readouterr().out)
    assert merge_data["total_pages"] == 6
    assert merged.exists()

    # split --ranges
    r_dir = tmp_path / "split_ranges"
    r_dir.mkdir()
    assert main(["split", str(p1), "--ranges", "1-2,3", "-o", str(r_dir), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["output_count"] == 2

    # split --every
    e_dir = tmp_path / "split_every"
    e_dir.mkdir()
    assert main(["split", str(p1), "--every", "2", "-o", str(e_dir), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["output_count"] == 2

    # split --single
    s_dir = tmp_path / "split_single"
    s_dir.mkdir()
    assert main(["split", str(p1), "--single", "-o", str(s_dir), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["output_count"] == 3

    # pages delete + rotate + order
    edited = tmp_path / "edited.pdf"
    assert (
        main(
            [
                "pages",
                str(p1),
                "--order",
                "3,1,2",
                "--delete",
                "2",
                "--rotate",
                "1:90",
                "-o",
                str(edited),
                "--json",
            ]
        )
        == 0
    )
    pages_data = json.loads(capsys.readouterr().out)
    assert pages_data["output_pages"] == 2
    assert pages_data["removed_count"] == 1
    assert pages_data["rotated_count"] == 1
    assert get_pdf_info(edited).page_count == 2


def test_convert_to_pdf_and_to_images(
    fixtures_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    img1 = _make_png(tmp_path / "one.png", (200, 40, 40))
    img2 = _make_png(tmp_path / "two.png", (40, 180, 70))
    out_pdf = tmp_path / "album.pdf"
    assert (
        main(
            [
                "convert",
                "to-pdf",
                str(img1),
                str(img2),
                "--page-size",
                "a4",
                "-o",
                str(out_pdf),
                "--json",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["total_pages"] == 2
    assert out_pdf.exists()

    exp_dir = tmp_path / "exported"
    exp_dir.mkdir()
    assert (
        main(
            [
                "convert",
                "to-images",
                str(fixtures_dir / "text_3_pages.pdf"),
                "--format",
                "png",
                "--dpi",
                "96",
                "--ranges",
                "1-2",
                "-o",
                str(exp_dir),
                "--json",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["exported_pages"] == 2


def test_security_password_stdin_and_no_leak(
    fixtures_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret = "S3cr3t-CLI-Pass!"
    src = fixtures_dir / "text_3_pages.pdf"
    locked = tmp_path / "locked.pdf"
    unlocked = tmp_path / "unlocked.pdf"
    cleaned = tmp_path / "cleaned.pdf"

    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{secret}\n"))
    assert (
        main(
            [
                "security",
                "encrypt",
                str(src),
                "--password-stdin",
                "-o",
                str(locked),
                "--json",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert secret not in captured.out
    assert secret not in captured.err
    assert json.loads(captured.out)["ok"] is True
    assert locked.exists()

    # Wrong password -> exit 1 and no secret leak
    wrong = "WrongPass-999!"
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{wrong}\n"))
    assert main(["security", "decrypt", str(locked), "--password-stdin", "--json"]) == 1
    captured = capsys.readouterr()
    assert wrong not in captured.out
    assert wrong not in captured.err
    assert secret not in captured.out
    assert secret not in captured.err

    # Read metadata with valid password
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{secret}\n"))
    assert main(["security", "metadata", str(locked), "--password-stdin", "--json"]) == 0
    captured = capsys.readouterr()
    assert secret not in captured.out
    assert json.loads(captured.out)["ok"] is True

    # Decrypt with valid password
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{secret}\n"))
    assert (
        main(
            [
                "security",
                "decrypt",
                str(locked),
                "--password-stdin",
                "-o",
                str(unlocked),
                "--json",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert secret not in captured.out
    assert unlocked.exists()

    # Clean metadata
    assert main(["security", "clean-metadata", str(unlocked), "-o", str(cleaned), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert cleaned.exists()


def test_watermark_text_image_and_page_numbers(
    fixtures_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = fixtures_dir / "text_3_pages.pdf"
    logo = _make_png(tmp_path / "logo.png")

    wm_text = tmp_path / "wm_text.pdf"
    assert (
        main(
            [
                "watermark",
                "text",
                str(src),
                "GİZLİ",
                "--color",
                "red",
                "--ranges",
                "1-2",
                "-o",
                str(wm_text),
                "--json",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["modified_pages"] == 2
    assert wm_text.exists()

    wm_img = tmp_path / "wm_img.pdf"
    assert (
        main(
            [
                "watermark",
                "image",
                str(src),
                str(logo),
                "--scale",
                "0.25",
                "-o",
                str(wm_img),
                "--json",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["modified_pages"] == 3
    assert wm_img.exists()

    wm_num = tmp_path / "wm_num.pdf"
    assert (
        main(
            [
                "watermark",
                "page-numbers",
                str(src),
                "--format",
                "dashed",
                "--start",
                "4",
                "--color",
                "30,30,30",
                "-o",
                str(wm_num),
                "--json",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["numbered_pages"] == 3
    assert wm_num.exists()


def test_security_flatten_cli_modes_skipped_and_password_stdin(
    fixtures_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import pikepdf

    src = tmp_path / "form_cli.pdf"
    with pikepdf.new() as pdf:
        pdf.add_blank_page(page_size=(400, 300))
        ap_form = pdf.make_stream(b"q 0 0 1 rg 0 0 120 24 re f Q")
        ap_form.Type, ap_form.Subtype = pikepdf.Name.XObject, pikepdf.Name.Form
        ap_form.BBox = pikepdf.Array([0, 0, 120, 24])
        widget = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Widget,
                FT=pikepdf.Name.Tx,
                T="Field1",
                Rect=pikepdf.Array([40, 200, 160, 224]),
                AP=pikepdf.Dictionary(N=pdf.make_indirect(ap_form)),
            )
        )
        stamp_ap = pdf.make_stream(b"q 1 0 0 rg 0 0 80 30 re f Q")
        stamp_ap.Type, stamp_ap.Subtype = pikepdf.Name.XObject, pikepdf.Name.Form
        stamp_ap.BBox = pikepdf.Array([0, 0, 80, 30])
        stamp = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Stamp,
                Rect=pikepdf.Array([40, 120, 120, 150]),
                AP=pikepdf.Dictionary(N=pdf.make_indirect(stamp_ap)),
            )
        )
        pdf.pages[0].obj.Annots = pikepdf.Array([widget, stamp])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([widget]))
        pdf.save(src)

    # Both disabled -> exit 1
    assert main(["security", "flatten", str(src), "--no-forms", "--no-annotations", "--json"]) == 1
    assert json.loads(capsys.readouterr().err)["ok"] is False

    # Default (forms + annotations)
    out_all = tmp_path / "all.pdf"
    assert main(["security", "flatten", str(src), "-o", str(out_all), "--json"]) == 0
    data_all = json.loads(capsys.readouterr().out)
    assert data_all["flattened_forms"] == 1
    assert data_all["flattened_annotations"] == 1
    assert out_all.exists()

    # Forms only (--no-annotations)
    out_forms = tmp_path / "forms_only.pdf"
    assert (
        main(["security", "flatten", str(src), "--no-annotations", "-o", str(out_forms), "--json"])
        == 0
    )
    data_forms = json.loads(capsys.readouterr().out)
    assert data_forms["flattened_forms"] == 1
    assert data_forms["flattened_annotations"] == 0

    # Annotations only (--no-forms)
    out_annots = tmp_path / "annots_only.pdf"
    assert (
        main(["security", "flatten", str(src), "--no-forms", "-o", str(out_annots), "--json"]) == 0
    )
    data_annots = json.loads(capsys.readouterr().out)
    assert data_annots["flattened_forms"] == 0
    assert data_annots["flattened_annotations"] == 1

    # Plain PDF -> skipped=True, exit 0
    assert main(["security", "flatten", str(fixtures_dir / "text_3_pages.pdf"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["skipped"] is True

    # Encrypted PDF via --password-stdin with no leak
    secret = "FlatSecret-42!"
    locked = tmp_path / "locked_cli.pdf"
    out_locked = tmp_path / "locked_flat.pdf"
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{secret}\n"))
    assert (
        main(["security", "encrypt", str(src), "--password-stdin", "-o", str(locked), "--json"])
        == 0
    )
    capsys.readouterr()

    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{secret}\n"))
    assert (
        main(
            [
                "security",
                "flatten",
                str(locked),
                "--password-stdin",
                "-o",
                str(out_locked),
                "--json",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert secret not in captured.out
    assert secret not in captured.err
    assert json.loads(captured.out)["ok"] is True
    assert out_locked.exists()

"""Lightweight packaging tests for pypdfium2 runtime dependency and PyInstaller pdfium checks."""

import re
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest
from scripts.build_exe import (
    REPO_ROOT,
    build_pyinstaller_args,
    expected_pdfium_library_name,
    main,
    verify_bundled_pdfium,
)

import pdftoolkit


def _extract_pkg_name(requirement: str) -> str:
    return re.split(r"[<>=!~;\[\s]", requirement.strip(), maxsplit=1)[0].lower()


def test_pypdfium2_is_runtime_dependency_and_not_duplicated_in_dev() -> None:
    pyproject_path = REPO_ROOT / "pyproject.toml"
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    project = data["project"]

    assert project["version"] == "0.4.0"
    assert pdftoolkit.__version__ == "0.4.0"

    runtime_deps: list[str] = project["dependencies"]
    runtime_names = [_extract_pkg_name(req) for req in runtime_deps]
    assert "pypdfium2" in runtime_names
    assert runtime_names.count("pypdfium2") == 1

    dev_deps: list[str] = project["optional-dependencies"]["dev"]
    dev_names = [_extract_pkg_name(req) for req in dev_deps]
    assert "pypdfium2" not in dev_names
    assert "pytest" in dev_names
    assert "ruff" in dev_names
    assert "pyinstaller" in dev_names


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_pyinstaller_args_collect_pypdfium2_and_pypdfium2_raw_on_all_targets(
    platform: str, tmp_path: Path
) -> None:
    args = build_pyinstaller_args(platform, dist_dir=tmp_path)

    assert "--hidden-import=pypdfium2" in args
    assert "--hidden-import=pypdfium2_raw" in args
    assert "--collect-data=pypdfium2" in args
    assert "--collect-all=pypdfium2_raw" in args
    assert "--exclude-module=pytest" in args


def test_verify_bundled_pdfium_onedir_macos_app_bundle_pass_and_fail(tmp_path: Path) -> None:
    assert expected_pdfium_library_name("darwin") == "libpdfium.dylib"

    app_bundle = tmp_path / "PDF-Toolkit.app"
    frameworks_dir = app_bundle / "Contents" / "Frameworks" / "pypdfium2_raw"
    frameworks_dir.mkdir(parents=True)

    # Empty bundle without libpdfium.dylib must fail loudly
    with pytest.raises(RuntimeError, match=r"libpdfium\.dylib"):
        verify_bundled_pdfium(app_bundle, platform="darwin")

    # Zero-byte placeholder file must also be rejected
    dylib_path = frameworks_dir / "libpdfium.dylib"
    dylib_path.write_bytes(b"")
    with pytest.raises(RuntimeError, match=r"libpdfium\.dylib"):
        verify_bundled_pdfium(app_bundle, platform="darwin")

    # Non-empty native dylib passes verification
    dylib_path.write_bytes(b"\xcf\xfa\xed\xfePDFiumMachOStub")
    matched = verify_bundled_pdfium(app_bundle, platform="darwin")
    assert "libpdfium.dylib" in matched


def test_verify_bundled_pdfium_onefile_windows_toc_pass_and_fail(tmp_path: Path) -> None:
    assert expected_pdfium_library_name("win32") == "pdfium.dll"

    missing_exe = tmp_path / "Missing.exe"
    with pytest.raises(FileNotFoundError):
        verify_bundled_pdfium(missing_exe, platform="win32")

    fake_exe = tmp_path / "PDF-Toolkit.exe"
    fake_exe.write_bytes(b"MZ-stub")

    # Missing pdfium.dll in archive TOC raises RuntimeError
    toc_without_pdfium = [
        "PYZ-00.pyz",
        r"pikepdf\_core.pyd",
        r"PySide6\Qt6Core.dll",
    ]
    with pytest.raises(RuntimeError, match=r"pdfium\.dll"):
        verify_bundled_pdfium(
            fake_exe,
            platform="win32",
            toc_reader=lambda _path: toc_without_pdfium,
        )

    # Archive TOC containing pypdfium2_raw\pdfium.dll passes cleanly
    toc_with_pdfium = [
        *toc_without_pdfium,
        r"pypdfium2_raw\pdfium.dll",
        r"pypdfium2_raw\version.json",
    ]
    matched = verify_bundled_pdfium(
        fake_exe,
        platform="win32",
        toc_reader=lambda _path: toc_with_pdfium,
    )
    assert matched == r"pypdfium2_raw\pdfium.dll"


def test_build_exe_main_returns_nonzero_exit_code_when_pdfium_verification_fails(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with patch(
        "scripts.build_exe.build_exe",
        side_effect=RuntimeError("Bundled PDFium native library (pdfium.dll) was not found"),
    ):
        exit_code = main(["--no-copy-root"])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "pdfium.dll" in captured.err


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_pyinstaller_cli_target_excludes_pyside6_and_uses_console_onefile(
    platform: str, tmp_path: Path
) -> None:
    from scripts.build_exe import (
        CLI_ENTRY_POINT,
        CLI_EXE_NAME,
        _parse_args,
        expected_artifact_path,
    )

    ns = _parse_args(["--target", "cli"])
    assert ns.target == "cli"

    args = build_pyinstaller_args(platform, target="cli", dist_dir=tmp_path)
    assert "--onefile" in args
    assert "--console" in args
    assert "--windowed" not in args
    assert "--exclude-module=PySide6" in args
    assert "--hidden-import=pypdfium2" in args
    assert "--collect-all=pypdfium2_raw" in args
    assert f"--name={CLI_EXE_NAME}" in args
    assert str(CLI_ENTRY_POINT) in args
    assert not any(a.startswith("--osx-bundle-identifier=") for a in args)

    expected = tmp_path / f"{CLI_EXE_NAME}.exe" if platform == "win32" else tmp_path / CLI_EXE_NAME
    assert expected_artifact_path(platform, target="cli", dist_dir=tmp_path) == expected

    # Default GUI target stays intact
    gui_args = build_pyinstaller_args(platform, dist_dir=tmp_path)
    assert "--windowed" in gui_args
    assert "--console" not in gui_args
    assert "--exclude-module=PySide6" not in gui_args


def test_release_workflow_includes_cli_artifacts() -> None:
    release_text = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    for token in (
        "python scripts/build_exe.py --target cli --no-copy-root",
        "PDF-Toolkit-CLI-Windows.exe",
        "PDF-Toolkit-CLI-macOS.zip",
    ):
        assert token in release_text


def test_release_workflow_uses_least_privilege_permissions() -> None:
    release_text = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "\npermissions:\n  contents: read\n" in release_text
    assert release_text.count("contents: write") == 1
    publish_section = release_text.split("\n  publish:\n", maxsplit=1)[1]
    assert "    permissions:\n      contents: write\n" in publish_section

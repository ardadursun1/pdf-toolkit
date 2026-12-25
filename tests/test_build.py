"""Tests for cross-platform PyInstaller build helpers, metadata, and CI/Release workflows."""

import tomllib
from pathlib import Path

import pytest
from scripts.build_exe import (
    EXE_NAME,
    OSX_BUNDLE_IDENTIFIER,
    REPO_ROOT,
    _parse_args,
    build_pyinstaller_args,
    expected_artifact_path,
)


def test_windows_pyinstaller_args_and_artifact_path(tmp_path: Path) -> None:
    args = build_pyinstaller_args("win32", dist_dir=tmp_path)

    assert "--onefile" in args
    assert "--windowed" in args
    assert "--onedir" not in args
    assert not any(a.startswith("--osx-bundle-identifier=") for a in args)
    assert expected_artifact_path("win32", dist_dir=tmp_path) == tmp_path / f"{EXE_NAME}.exe"

    onedir_args = build_pyinstaller_args("win32", onefile=False, dist_dir=tmp_path)
    assert "--onedir" in onedir_args
    assert "--onefile" not in onedir_args
    assert expected_artifact_path("win32", onefile=False, dist_dir=tmp_path) == tmp_path / EXE_NAME


def test_macos_pyinstaller_args_uses_onedir_app_bundle_and_bundle_id(tmp_path: Path) -> None:
    args = build_pyinstaller_args("darwin", dist_dir=tmp_path)

    assert "--onedir" in args
    assert "--windowed" in args
    assert f"--osx-bundle-identifier={OSX_BUNDLE_IDENTIFIER}" in args
    assert "--onefile" not in args
    assert expected_artifact_path("darwin", dist_dir=tmp_path) == tmp_path / f"{EXE_NAME}.app"


def test_macos_rejects_onefile_with_windowed() -> None:
    with pytest.raises(ValueError, match="--onefile"):
        build_pyinstaller_args("darwin", onefile=True)

    with pytest.raises(ValueError, match="--onefile"):
        expected_artifact_path("darwin", onefile=True)


def test_build_cli_flags_parsing() -> None:
    default_ns = _parse_args([])
    assert not default_ns.onefile
    assert not default_ns.onedir
    assert not default_ns.no_copy_root

    ci_ns = _parse_args(["--onedir", "--no-copy-root"])
    assert ci_ns.onedir
    assert ci_ns.no_copy_root


def test_pyproject_metadata_and_pyinstaller_version_cap() -> None:
    pyproject_path = REPO_ROOT / "pyproject.toml"
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    project = data["project"]

    assert project["requires-python"] == ">=3.11"
    assert project["license"] == {"text": "MIT"}

    classifiers = project["classifiers"]
    assert "Operating System :: Microsoft :: Windows" in classifiers
    assert "Operating System :: MacOS" in classifiers
    assert not any("X11" in item for item in classifiers)

    dev_deps = project["optional-dependencies"]["dev"]
    assert "pyinstaller>=6.0,<7.0" in dev_deps


def test_ci_and_release_workflows_contain_required_configuration() -> None:
    ci_file = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    release_file = REPO_ROOT / ".github" / "workflows" / "release.yml"

    assert ci_file.is_file()
    assert release_file.is_file()

    ci_text = ci_file.read_text(encoding="utf-8")
    for expected in (
        "master",
        "main",
        "windows-latest",
        "macos-latest",
        "actions/checkout@v7",
        "actions/setup-python@v7",
        "ruff format --check .",
        "ruff check .",
        "pytest",
    ):
        assert expected in ci_text, f"Missing {expected!r} in ci.yml"

    release_text = release_file.read_text(encoding="utf-8")
    for expected in (
        '"v*"',
        "workflow_dispatch",
        "contents: write",
        "windows-latest",
        "macos-latest",
        "actions/checkout@v7",
        "actions/setup-python@v7",
        "python scripts/build_exe.py --no-copy-root",
        "dist/PDF-Toolkit.app/Contents/MacOS/PDF-Toolkit",
        "ditto -c -k --sequesterRsrc --keepParent",
        "actions/upload-artifact@v7",
        "actions/download-artifact@v8",
        "softprops/action-gh-release@v3",
        "draft: true",
        "generate_release_notes: true",
        "refs/tags/v",
    ):
        assert expected in release_text, f"Missing {expected!r} in release.yml"

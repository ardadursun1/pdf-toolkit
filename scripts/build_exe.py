"""Build a standalone Windows executable or macOS ``.app`` bundle using PyInstaller.

Usage:
    python scripts/build_exe.py [--onedir] [--no-copy-root]
"""

import argparse
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ENTRY_POINT = REPO_ROOT / "src" / "pdftoolkit" / "main.py"
CLI_ENTRY_POINT = REPO_ROOT / "src" / "pdftoolkit" / "cli.py"
SRC_DIR = REPO_ROOT / "src"
DIST_DIR = REPO_ROOT / "dist"
BUILD_DIR = REPO_ROOT / "build"
EXE_NAME = "PDF-Toolkit"
CLI_EXE_NAME = "PDF-Toolkit-CLI"
OSX_BUNDLE_IDENTIFIER = "org.pdftoolkit.app"

PYPDFIUM_PYINSTALLER_FLAGS = (
    "--hidden-import=pypdfium2",
    "--hidden-import=pypdfium2_raw",
    "--collect-data=pypdfium2",
    "--collect-all=pypdfium2_raw",
)

EXCLUDED_MODULES = (
    "tkinter",
    "pytest",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtMultimedia",
    "PySide6.QtNetwork",
    "PySide6.QtSql",
    "PySide6.QtDesigner",
    "PySide6.QtXml",
    "PySide6.QtTest",
)

CLI_EXCLUDED_MODULES = (
    "tkinter",
    "pytest",
    "PySide6",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "shiboken6",
)


def _resolve_onefile(platform: str, onefile: bool | None, *, target: str = "gui") -> bool:
    if target == "cli":
        return True if onefile is None else onefile
    if platform == "darwin":
        if onefile is True:
            raise ValueError(
                "PyInstaller --onefile with --windowed is unsupported on macOS; use --onedir."
            )
        return False
    return True if onefile is None else onefile


def build_pyinstaller_args(
    platform: str = sys.platform,
    *,
    onefile: bool | None = None,
    target: str = "gui",
    name: str | None = None,
    entry_point: Path | None = None,
    src_dir: Path = SRC_DIR,
    dist_dir: Path = DIST_DIR,
    build_dir: Path = BUILD_DIR,
) -> list[str]:
    """Return platform-appropriate PyInstaller CLI flags (without Python prefix)."""
    if target not in ("gui", "cli"):
        raise ValueError(f"Unsupported build target: {target!r}")

    use_onefile = _resolve_onefile(platform, onefile, target=target)
    mode_flag = "--onefile" if use_onefile else "--onedir"
    is_cli = target == "cli"
    ui_flag = "--console" if is_cli else "--windowed"
    resolved_name = name if name is not None else (CLI_EXE_NAME if is_cli else EXE_NAME)
    resolved_entry = (
        entry_point if entry_point is not None else (CLI_ENTRY_POINT if is_cli else ENTRY_POINT)
    )
    excluded = CLI_EXCLUDED_MODULES if is_cli else EXCLUDED_MODULES

    args = [
        "--noconfirm",
        "--clean",
        mode_flag,
        ui_flag,
        f"--name={resolved_name}",
        f"--paths={src_dir}",
        f"--distpath={dist_dir}",
        f"--workpath={build_dir}",
        f"--specpath={build_dir}",
    ]
    if not is_cli and platform == "darwin":
        args.append(f"--osx-bundle-identifier={OSX_BUNDLE_IDENTIFIER}")
    args.extend(PYPDFIUM_PYINSTALLER_FLAGS)
    for mod in excluded:
        args.append(f"--exclude-module={mod}")
    args.append(str(resolved_entry))
    return args


def expected_artifact_path(
    platform: str = sys.platform,
    *,
    onefile: bool | None = None,
    target: str = "gui",
    name: str | None = None,
    dist_dir: Path = DIST_DIR,
) -> Path:
    """Return the output file or bundle path produced by PyInstaller in ``dist_dir``."""
    use_onefile = _resolve_onefile(platform, onefile, target=target)
    resolved_name = name if name is not None else (CLI_EXE_NAME if target == "cli" else EXE_NAME)
    if target == "gui" and platform == "darwin":
        return dist_dir / f"{resolved_name}.app"
    if platform == "win32" and use_onefile:
        return dist_dir / f"{resolved_name}.exe"
    return dist_dir / resolved_name


def expected_pdfium_library_name(platform: str = sys.platform) -> str:
    """Return the platform-specific native PDFium shared library filename."""
    if platform == "win32":
        return "pdfium.dll"
    if platform == "darwin":
        return "libpdfium.dylib"
    return "libpdfium.so"


def is_pdfium_library_filename(entry_name: str, platform: str = sys.platform) -> bool:
    """Return ``True`` if ``entry_name`` (path or archive TOC entry) names the PDFium binary."""
    basename = entry_name.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if not basename:
        return False
    expected = expected_pdfium_library_name(platform).lower()
    if basename == expected:
        return True
    return platform == "darwin" and "pdfium" in basename and basename.endswith(".dylib")


def find_pdfium_in_directory(bundle_dir: Path, platform: str = sys.platform) -> list[Path]:
    """Find non-empty bundled PDFium shared library files inside an ``--onedir`` / ``.app`` dir."""
    if not bundle_dir.is_dir():
        return []
    matches = [
        candidate
        for candidate in bundle_dir.rglob("*")
        if candidate.is_file()
        and is_pdfium_library_filename(candidate.name, platform)
        and candidate.stat().st_size > 0
    ]
    return sorted(matches)


def find_pdfium_in_toc(toc_names: Iterable[str], platform: str = sys.platform) -> list[str]:
    """Find PDFium shared library entries inside a PyInstaller ``--onefile`` archive TOC."""
    return [entry for entry in toc_names if is_pdfium_library_filename(entry, platform)]


def read_onefile_toc_names(archive_path: Path) -> list[str]:
    """Read top-level CArchive TOC entry names from a PyInstaller ``--onefile`` executable."""
    from PyInstaller.archive.readers import CArchiveReader

    reader = CArchiveReader(str(archive_path))
    return list(reader.toc.keys())


def verify_bundled_pdfium(
    artifact: Path,
    *,
    platform: str = sys.platform,
    toc_reader: Callable[[Path], Iterable[str]] | None = None,
) -> str:
    """Verify that the built PyInstaller artifact embeds the native PDFium shared library.

    Returns the matched relative path (for ``--onedir`` / ``.app``) or archive TOC entry
    name (for ``--onefile``). Raises ``FileNotFoundError`` if ``artifact`` is missing, or
    ``RuntimeError`` if no PDFium native binary is present.
    """
    if not artifact.exists():
        raise FileNotFoundError(f"PyInstaller artifact does not exist: {artifact}")

    expected_lib = expected_pdfium_library_name(platform)

    if artifact.is_dir():
        dir_matches = find_pdfium_in_directory(artifact, platform)
        if not dir_matches:
            raise RuntimeError(
                f"Bundled PDFium native library ({expected_lib}) was not found inside "
                f"directory bundle: {artifact}"
            )
        return str(dir_matches[0].relative_to(artifact))

    reader_fn = toc_reader if toc_reader is not None else read_onefile_toc_names
    try:
        toc_entries = list(reader_fn(artifact))
    except Exception as exc:
        raise RuntimeError(
            f"Failed to inspect PyInstaller archive TOC for {artifact}: {exc}"
        ) from exc

    toc_matches = find_pdfium_in_toc(toc_entries, platform)
    if not toc_matches:
        raise RuntimeError(
            f"Bundled PDFium native library ({expected_lib}) was not found inside "
            f"PyInstaller onefile archive: {artifact}"
        )
    return toc_matches[0]


def _artifact_size_bytes(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def build_exe(
    *,
    platform: str = sys.platform,
    onefile: bool | None = None,
    target: str = "gui",
    copy_to_root: bool = True,
) -> Path:
    """Run PyInstaller for ``platform``, verify bundled PDFium, and return final artifact path."""
    pyinstaller_args = build_pyinstaller_args(platform, onefile=onefile, target=target)
    cmd = [sys.executable, "-m", "PyInstaller", *pyinstaller_args]

    print("Running PyInstaller:", " ".join(cmd))
    subprocess.run(cmd, cwd=REPO_ROOT, check=True)

    artifact = expected_artifact_path(platform, onefile=onefile, target=target)
    if not artifact.exists():
        raise FileNotFoundError(f"Expected PyInstaller output was not created: {artifact}")

    bundled_pdfium = verify_bundled_pdfium(artifact, platform=platform)
    print(f"Verified bundled PDFium native library: {bundled_pdfium}")

    if target == "cli" and artifact.is_file():
        smoke = subprocess.run(
            [str(artifact), "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        print(f"CLI smoke test passed: {smoke.stdout.strip()}")

    if platform == "win32" and artifact.is_file() and copy_to_root:
        target_exe = REPO_ROOT / artifact.name
        shutil.copy2(artifact, target_exe)
        artifact = target_exe

    size_mb = _artifact_size_bytes(artifact) / (1024 * 1024)
    print(f"Built standalone artifact: {artifact} ({size_mb:.1f} MB)")
    return artifact


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build PDF Toolkit desktop executable / app bundle or CLI binary."
    )
    parser.add_argument(
        "--target",
        choices=("gui", "cli"),
        default="gui",
        help="Build target: 'gui' (default) or lightweight PySide6-free 'cli'.",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--onefile",
        action="store_true",
        help="Build a single-file executable (Windows/CLI default; unsupported for macOS GUI).",
    )
    mode_group.add_argument(
        "--onedir",
        action="store_true",
        help="Build a directory / .app bundle (macOS GUI default).",
    )
    parser.add_argument(
        "--no-copy-root",
        action="store_true",
        help="Do not copy the built Windows .exe into the repository root.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    onefile: bool | None = None
    if args.onefile:
        onefile = True
    elif args.onedir:
        onefile = False

    try:
        build_exe(onefile=onefile, target=args.target, copy_to_root=not args.no_copy_root)
    except (
        FileNotFoundError,
        RuntimeError,
        ValueError,
        subprocess.CalledProcessError,
    ) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

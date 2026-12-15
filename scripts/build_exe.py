"""Build a standalone Windows executable or macOS ``.app`` bundle using PyInstaller.

Usage:
    python scripts/build_exe.py [--onedir] [--no-copy-root]
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ENTRY_POINT = REPO_ROOT / "src" / "pdftoolkit" / "main.py"
SRC_DIR = REPO_ROOT / "src"
DIST_DIR = REPO_ROOT / "dist"
BUILD_DIR = REPO_ROOT / "build"
EXE_NAME = "PDF-Toolkit"
OSX_BUNDLE_IDENTIFIER = "org.pdftoolkit.app"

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


def _resolve_onefile(platform: str, onefile: bool | None) -> bool:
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
    name: str = EXE_NAME,
    entry_point: Path = ENTRY_POINT,
    src_dir: Path = SRC_DIR,
    dist_dir: Path = DIST_DIR,
    build_dir: Path = BUILD_DIR,
) -> list[str]:
    """Return platform-appropriate PyInstaller CLI flags (without Python prefix)."""
    use_onefile = _resolve_onefile(platform, onefile)
    mode_flag = "--onefile" if use_onefile else "--onedir"

    args = [
        "--noconfirm",
        "--clean",
        mode_flag,
        "--windowed",
        f"--name={name}",
        f"--paths={src_dir}",
        f"--distpath={dist_dir}",
        f"--workpath={build_dir}",
        f"--specpath={build_dir}",
    ]
    if platform == "darwin":
        args.append(f"--osx-bundle-identifier={OSX_BUNDLE_IDENTIFIER}")
    for mod in EXCLUDED_MODULES:
        args.append(f"--exclude-module={mod}")
    args.append(str(entry_point))
    return args


def expected_artifact_path(
    platform: str = sys.platform,
    *,
    onefile: bool | None = None,
    name: str = EXE_NAME,
    dist_dir: Path = DIST_DIR,
) -> Path:
    """Return the output file or bundle path produced by PyInstaller in ``dist_dir``."""
    use_onefile = _resolve_onefile(platform, onefile)
    if platform == "darwin":
        return dist_dir / f"{name}.app"
    if platform == "win32" and use_onefile:
        return dist_dir / f"{name}.exe"
    return dist_dir / name


def _artifact_size_bytes(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def build_exe(
    *,
    platform: str = sys.platform,
    onefile: bool | None = None,
    copy_to_root: bool = True,
) -> Path:
    """Run PyInstaller for ``platform`` and return the final artifact path."""
    pyinstaller_args = build_pyinstaller_args(platform, onefile=onefile)
    cmd = [sys.executable, "-m", "PyInstaller", *pyinstaller_args]

    print("Running PyInstaller:", " ".join(cmd))
    subprocess.run(cmd, cwd=REPO_ROOT, check=True)

    artifact = expected_artifact_path(platform, onefile=onefile)
    if not artifact.exists():
        raise FileNotFoundError(f"Expected PyInstaller output was not created: {artifact}")

    if platform == "win32" and artifact.is_file() and copy_to_root:
        target_exe = REPO_ROOT / artifact.name
        shutil.copy2(artifact, target_exe)
        artifact = target_exe

    size_mb = _artifact_size_bytes(artifact) / (1024 * 1024)
    print(f"Built standalone artifact: {artifact} ({size_mb:.1f} MB)")
    return artifact


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build PDF Toolkit desktop executable / app bundle."
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--onefile",
        action="store_true",
        help="Build a single-file executable (Windows default; unsupported on macOS).",
    )
    mode_group.add_argument(
        "--onedir",
        action="store_true",
        help="Build a directory / .app bundle (macOS default).",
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

    build_exe(onefile=onefile, copy_to_root=not args.no_copy_root)
    return 0


if __name__ == "__main__":
    sys.exit(main())

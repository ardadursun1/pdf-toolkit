"""Build a standalone ``PDF-Toolkit.exe`` in the repository root using PyInstaller.

Usage:
    python scripts/build_exe.py
"""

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


def build_exe() -> Path:
    """Run PyInstaller ``--onefile --windowed`` and copy the resulting executable to repo root."""
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        f"--name={EXE_NAME}",
        f"--paths={SRC_DIR}",
        f"--distpath={DIST_DIR}",
        f"--workpath={BUILD_DIR}",
        f"--specpath={BUILD_DIR}",
    ]
    for mod in EXCLUDED_MODULES:
        cmd.append(f"--exclude-module={mod}")
    cmd.append(str(ENTRY_POINT))

    print("Running PyInstaller:", " ".join(cmd))
    subprocess.run(cmd, cwd=REPO_ROOT, check=True)

    built_exe = DIST_DIR / f"{EXE_NAME}.exe"
    target_exe = REPO_ROOT / f"{EXE_NAME}.exe"
    shutil.copy2(built_exe, target_exe)

    size_mb = target_exe.stat().st_size / (1024 * 1024)
    print(f"Built standalone executable: {target_exe} ({size_mb:.1f} MB)")
    return target_exe


if __name__ == "__main__":
    build_exe()

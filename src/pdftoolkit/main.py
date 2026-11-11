"""Application entry point: ``python -m pdftoolkit.main``."""

import argparse
import json
import logging
import sys
from pathlib import Path

from PySide6.QtCore import QLocale, QTimer
from PySide6.QtWidgets import QApplication

from pdftoolkit import strings
from pdftoolkit.core import CompressionPreset
from pdftoolkit.ui.main_window import MainWindow


def _parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("pdf_path", nargs="?", default=None)
    parser.add_argument("--auto-compress", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--report-file", type=Path, default=None)
    return parser.parse_known_args(argv[1:])


def main() -> int:
    """Start the Qt application and return its exit code."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    args, qt_args = _parse_args(sys.argv)
    app = QApplication([sys.argv[0], *qt_args])
    strings.set_language(QLocale.system().name())
    app.setApplicationName(strings.get("app_title"))

    window = MainWindow()
    window.show()

    if args.pdf_path:
        window.load_pdf(Path(args.pdf_path))
        if args.output_dir is not None:
            window.set_output_directory(args.output_dir)

    if args.auto_compress and window.current_pdf is not None:
        window.set_selected_preset(CompressionPreset.MEDIUM)

        def write_report_and_quit() -> None:
            res = window._last_result
            if args.report_file is not None and res is not None:
                payload = {
                    "source_path": str(res.source_path),
                    "output_path": str(res.output_path) if res.output_path else None,
                    "original_size": res.original_size,
                    "compressed_size": res.compressed_size,
                    "savings_percent": res.savings_percent,
                    "images_processed": res.images_processed,
                    "images_skipped": res.images_skipped,
                    "images_unchanged": res.images_unchanged,
                    "already_optimized": res.already_optimized,
                    "skip_reasons": res.skip_reasons,
                    "unchanged_reasons": res.unchanged_reasons,
                }
                args.report_file.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            # Keep window alive for 5 seconds total so caller can verify it stays open
            QTimer.singleShot(4000, window.close)

        window.start_compression()
        if window._thread is not None:
            window._thread.finished.connect(write_report_and_quit)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

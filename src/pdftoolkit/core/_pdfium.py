"""Shared process-wide lock guarding non-thread-safe PDFium native calls."""

import threading

PDFIUM_LOCK = threading.Lock()

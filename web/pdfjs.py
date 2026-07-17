"""Optional local PDF.js vendoring lookup for enhanced (zoom/page-nav) PDF viewing.

PDF.js is not bundled by default: this repo does not fetch third-party binaries as
part of routine app changes. Operators who want the enhanced viewer can vendor it
manually per ``web/static/vendor/pdfjs/README.md``. Every PDF surface always renders
a working ``<object>``/``<embed>`` fallback first, so the app functions identically
with or without PDF.js present.
"""

from __future__ import annotations

from pathlib import Path

PDFJS_VENDOR_DIR = Path("web/static/vendor/pdfjs")
PDFJS_ENTRY_FILENAME = "pdf.min.js"
PDFJS_WORKER_FILENAME = "pdf.worker.min.js"


def pdfjs_available() -> bool:
    """True when a manually vendored PDF.js build is present under the vendor path."""

    entry = PDFJS_VENDOR_DIR / PDFJS_ENTRY_FILENAME
    worker = PDFJS_VENDOR_DIR / PDFJS_WORKER_FILENAME
    return entry.is_file() and worker.is_file()

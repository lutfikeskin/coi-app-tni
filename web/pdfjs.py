"""Optional local PDF.js vendoring lookup for legacy PDF viewing.

PDF.js is not bundled by default: this repo does not fetch third-party binaries as
part of routine app changes. The native browser PDF viewer is the default for the
Create COI and extraction-review surfaces. This lookup remains for any explicitly
opted-in legacy surface.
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

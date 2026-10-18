"""Render only the local comparison preview under bounded child-process limits."""

import os
import sys
import warnings
from pathlib import Path

os.umask(0o077)
warnings.simplefilter("ignore")
try:
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (45, 45))
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))
except (ImportError, OSError, ValueError):
    pass
import pymupdf

pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)
with pymupdf.open(sys.argv[1]) as document:
    if document.is_encrypted or not 1 <= len(document) <= 10:
        raise SystemExit(2)
    destination = Path(sys.argv[2])
    for i, page in enumerate(document, 1):
        scale = min(2, 1600 / max(page.rect.width, page.rect.height))
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        pixmap.save(destination / f"page-{i:03}.png")

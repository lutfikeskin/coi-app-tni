"""Shared helpers for filled AcroForm PDF post-processing."""

from __future__ import annotations

import io

from core.logger import logger


def flatten_filled_pdf(pdf_bytes: bytes) -> bytes:
    """Bake form fields into page content via PyMuPDF; fall back to filled bytes."""
    try:
        import fitz

        doc = fitz.open("pdf", pdf_bytes)
        # Refresh appearances so prefilled (untouched) fields survive bake.
        for page in doc:
            for widget in page.widgets() or []:
                widget.update()
        doc.bake()
        flattened_buffer = io.BytesIO()
        doc.save(flattened_buffer)
        doc.close()
        return flattened_buffer.getvalue()
    except ImportError:
        logger.warning("PyMuPDF (fitz) not found. PDF will not be flattened/baked.")
        return pdf_bytes
    except Exception as exc:
        logger.error(f"Error flattening PDF: {exc}")
        return pdf_bytes

"""Optional lightweight OCR used only to locate identifiers on raster content.

RapidOCR (ONNX runtime, CPU) is an optional dependency.  It is never used to
extract policy data; it only supplies text rows with positions so that
identifiers printed inside images can be redacted before upload.  When the
package is missing, ``ocr_available()`` is ``False`` and callers withhold the
raster content instead.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import pymupdf

from .identifier_detection import Box, TextRow, assemble_rows

try:
    from rapidocr_onnxruntime import RapidOCR
except ImportError:  # optional dependency
    RapidOCR = None

OCR_DPI = 200
_SCALE = 72.0 / OCR_DPI


def ocr_available() -> bool:
    return RapidOCR is not None


@lru_cache(maxsize=1)
def _engine():
    return RapidOCR()


def ocr_rows(page, clip, page_index: int) -> list[TextRow]:
    """Recognise text inside ``clip`` and return rows in page coordinates."""
    if RapidOCR is None:
        raise RuntimeError("OCR engine is not installed")
    clip = pymupdf.Rect(clip) & page.rect
    if clip.is_empty:
        return []
    pixmap = page.get_pixmap(dpi=OCR_DPI, clip=clip, colorspace=pymupdf.csRGB, alpha=False)
    image = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
        pixmap.height, pixmap.width, pixmap.n
    )
    result, _elapsed = _engine()(image)
    fragments: list[tuple[str, tuple[Box, ...]]] = []
    for quad, text, _score in result or []:
        text = str(text).strip()
        if not text:
            continue
        xs = [point[0] for point in quad]
        ys = [point[1] for point in quad]
        x0 = clip.x0 + min(xs) * _SCALE
        x1 = clip.x0 + max(xs) * _SCALE
        y0 = clip.y0 + min(ys) * _SCALE
        y1 = clip.y0 + max(ys) * _SCALE
        # Per-character boxes are approximated by even division; redaction
        # rectangles are padded to absorb the approximation.
        width = (x1 - x0) / len(text)
        boxes = tuple(
            (x0 + index * width, y0, x0 + (index + 1) * width, y1)
            for index in range(len(text))
        )
        fragments.append((text, boxes))
    return assemble_rows(page_index, fragments, source="ocr")


__all__ = ["OCR_DPI", "ocr_available", "ocr_rows"]

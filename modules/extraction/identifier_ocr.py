"""Optional lightweight OCR used only to locate identifiers on raster content.

RapidOCR (ONNX runtime, CPU) is an optional dependency.  It is never used to
extract policy data; it only supplies text rows with positions so that
identifiers printed inside images can be redacted before upload.  When the
package is missing, ``ocr_available()`` is ``False`` and callers withhold the
raster content instead.

Rendering is split from recognition: ``render_region`` runs on the calling
thread (PyMuPDF is not thread-safe) while ``recognize`` / ``recognize_many``
run the ONNX engine on a thread pool, one engine per worker thread.
"""

from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
import pymupdf

from .identifier_detection import Box, TextRow, assemble_rows

try:
    from rapidocr_onnxruntime import RapidOCR
except ImportError:  # optional dependency
    RapidOCR = None

OCR_DPI = 200
_SCALE = 72.0 / OCR_DPI
OCR_WORKERS_ENV = "IDENTIFIER_PROTECTION_OCR_WORKERS"


@dataclass
class OcrJob:
    """A rendered page region ready for recognition on a worker thread."""

    image: np.ndarray
    clip: pymupdf.Rect
    page_index: int


def ocr_available() -> bool:
    return RapidOCR is not None


def ocr_workers() -> int:
    configured = os.environ.get(OCR_WORKERS_ENV)
    if configured:
        try:
            return max(1, int(configured))
        except ValueError:
            pass
    return min(4, os.cpu_count() or 1)


_thread_state = threading.local()
# Engine construction monkeypatches rapidocr's SessionOptions; concurrent
# workers must not capture each other's patch as "original".
_engine_lock = threading.Lock()


def _thread_engine():
    """One RapidOCR engine per worker thread (engines are not shareable)."""
    engine = getattr(_thread_state, "engine", None)
    if engine is None:
        # rapidocr-onnxruntime 1.2.3 exposes no intra-op thread setting, but its
        # sessions default to all cores; with a worker pool that oversubscribes
        # the CPU.  Cap each session's intra-op threads to cpu/workers.
        from rapidocr_onnxruntime import utils as _ort_utils

        threads = max(1, (os.cpu_count() or 1) // ocr_workers())
        with _engine_lock:
            original_options = _ort_utils.SessionOptions

            def limited_options():
                options = original_options()
                options.intra_op_num_threads = threads
                options.inter_op_num_threads = 1
                return options

            try:
                _ort_utils.SessionOptions = limited_options
                engine = RapidOCR()
            finally:
                _ort_utils.SessionOptions = original_options
        _thread_state.engine = engine
    return engine


def render_region(page, clip, page_index: int) -> OcrJob | None:
    """Rasterise ``clip`` on the calling thread; returns None when empty."""
    if RapidOCR is None:
        raise RuntimeError("OCR engine is not installed")
    clip = pymupdf.Rect(clip) & page.rect
    if clip.is_empty:
        return None
    pixmap = page.get_pixmap(dpi=OCR_DPI, clip=clip, colorspace=pymupdf.csRGB, alpha=False)
    image = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
        pixmap.height, pixmap.width, pixmap.n
    )
    return OcrJob(image=image, clip=clip, page_index=page_index)


def _ink_bbox(image: np.ndarray, quad) -> tuple[float, float, float, float] | None:
    """Shrink a detector quad to the pixels that actually contain ink.

    Detector boxes can include wide margins of whitespace; character boxes
    divided over that width land nowhere near the true glyphs.  Returns the
    dark-pixel bounding box inside the quad, or None when nothing reads as ink.
    """
    height, width = image.shape[:2]
    xs = [point[0] for point in quad]
    ys = [point[1] for point in quad]
    x0, x1 = max(0, int(min(xs))), min(width, int(max(xs)) + 1)
    y0, y1 = max(0, int(min(ys))), min(height, int(max(ys)) + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    crop = image[y0:y1, x0:x1]
    ink = (crop < 200).any(axis=-1) if crop.ndim == 3 else crop < 200
    rows = np.any(ink, axis=1)
    cols = np.any(ink, axis=0)
    if not rows.any() or not cols.any():
        return None
    r0, r1 = int(np.argmax(rows)), len(rows) - int(np.argmax(rows[::-1]))
    c0, c1 = int(np.argmax(cols)), len(cols) - int(np.argmax(cols[::-1]))
    return x0 + c0, y0 + r0, x0 + c1, y0 + r1


def _rows_from_result(
    result, clip: pymupdf.Rect, page_index: int, image: np.ndarray | None = None, flipped=()
) -> list[TextRow]:
    fragments: list[tuple[str, tuple[Box, ...], bool]] = []
    for result_index, (quad, text, _score) in enumerate(result or []):
        text = str(text).strip()
        if not text:
            continue
        xs = [point[0] for point in quad]
        ys = [point[1] for point in quad]
        px0, py0, px1, py1 = min(xs), min(ys), max(xs), max(ys)
        if image is not None:
            ink = _ink_bbox(image, quad)
            if ink is not None:
                px0, py0, px1, py1 = ink
        x0 = clip.x0 + px0 * _SCALE
        x1 = clip.x0 + px1 * _SCALE
        y0 = clip.y0 + py0 * _SCALE
        y1 = clip.y0 + py1 * _SCALE
        # Per-character boxes are approximated by even division over the ink
        # bounding box; redaction rectangles are padded to absorb the rest.
        width = (x1 - x0) / len(text)
        vertical = y1 - y0 > 1.5 * (x1 - x0)
        reversed_text = result_index < len(flipped) and flipped[result_index]
        # The recognizer rotates tall crops internally but does not return its
        # chosen reading direction. Horizontal character estimates would leave
        # most of a vertical identifier visible. Protect the entire fragment;
        # its replacement token is placed vertically by the PDF layer.
        boxes = (
            ((x0, y0, x1, y1),) * len(text)
            if vertical or reversed_text
            else tuple(
                (x0 + index * width, y0, x0 + (index + 1) * width, y1) for index in range(len(text))
            )
        )
        fragments.append((text, boxes, not (vertical or reversed_text)))
    return assemble_rows(page_index, fragments, source="ocr")


def recognize(job: OcrJob) -> list[TextRow]:
    """Recognise one rendered job on the current thread's engine."""
    engine = _thread_engine()
    result, _elapsed = engine(job.image)
    flipped = []
    if result and getattr(engine, "use_angle_cls", False):
        # RapidOCR 1.2.3 discards its orientation decisions in the public
        # result. Reuse its existing angle classifier on the surviving crops
        # so upside-down text cannot be redacted at a mirrored location.
        crops = engine.get_crop_img_list(
            job.image, np.asarray([r[0] for r in result], dtype=np.float32)
        )
        _images, angles, _elapsed = engine.text_cls(crops)
        flipped = ["180" in label and score > engine.text_cls.cls_thresh for label, score in angles]
    return _rows_from_result(result, job.clip, job.page_index, job.image, flipped)


_pool_lock = threading.Lock()
_pool = None
_pool_workers = 0


def _worker_pool() -> ThreadPoolExecutor:
    """One long-lived pool so the per-thread engines survive between calls."""
    global _pool, _pool_workers
    workers = ocr_workers()
    with _pool_lock:
        if _pool is None or _pool_workers != workers:
            if _pool is not None:
                _pool.shutdown(wait=False)
            _pool = ThreadPoolExecutor(max_workers=workers)
            _pool_workers = workers
        return _pool


def recognize_many(jobs: list[OcrJob]) -> list[list[TextRow]]:
    """Recognise jobs on the worker pool; output order matches input order."""
    if not jobs:
        return []
    return list(_worker_pool().map(recognize, jobs))


def ocr_rows(page, clip, page_index: int) -> list[TextRow]:
    """Recognise text inside ``clip`` and return rows in page coordinates."""
    job = render_region(page, clip, page_index)
    return recognize(job) if job is not None else []


__all__ = [
    "OCR_DPI",
    "OcrJob",
    "ocr_available",
    "ocr_rows",
    "ocr_workers",
    "recognize",
    "recognize_many",
    "render_region",
]

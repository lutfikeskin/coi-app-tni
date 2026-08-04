"""Local, ephemeral PDF representation for disabled-by-default shadow work."""
from __future__ import annotations

import hashlib
import importlib.metadata

from core.document_intelligence_contracts import (
    DocumentPage,
    DocumentRegion,
    DocumentRepresentation,
    PageTextQuality,
    ProcessorIdentity,
    SourceDocumentInput,
)


class DocumentCoreProcessorError(RuntimeError):
    """A local parsing failure which callers must contain in shadow mode."""


def _normalized(bounds: tuple[float, float, float, float], width: float, height: float) -> tuple[float, float, float, float]:
    if width <= 0 or height <= 0:
        raise DocumentCoreProcessorError("page has invalid dimensions")
    left, top, right, bottom = bounds
    return tuple(max(0.0, min(1.0, value)) for value in (left / width, top / height, right / width, bottom / height))


def process_document_core(source_input: SourceDocumentInput) -> DocumentRepresentation:
    """Extract native PDF text and geometry; does not persist or log document data."""
    try:
        import fitz
    except ImportError as exc:  # pragma: no cover - exercised by import patching
        raise DocumentCoreProcessorError("PyMuPDF is unavailable") from exc

    try:
        document = fitz.open(stream=source_input.content, filetype="pdf")
    except Exception as exc:
        raise DocumentCoreProcessorError("unsupported or malformed PDF") from exc
    try:
        pages = []
        for page_number, page in enumerate(document, start=1):
            width, height = float(page.rect.width), float(page.rect.height)
            native_text = page.get_text("text")
            regions = []
            for order, word in enumerate(page.get_text("words")):
                left, top, right, bottom, text, *_ = word
                regions.append(DocumentRegion(page_number, "word", _normalized((left, top, right, bottom), width, height), text, order))
            word_count = len(regions)
            block_count = len(page.get_text("blocks"))
            pages.append(DocumentPage(page_number, width, height, tuple(regions), native_text, PageTextQuality(len(native_text), word_count, block_count, word_count < 5)))
        version = importlib.metadata.version("PyMuPDF")
        fingerprint = hashlib.sha256(b"native-text|words|five-word-text-poor-v1").hexdigest()
        return DocumentRepresentation(source_input.source, tuple(pages), ProcessorIdentity("pymupdf", version, fingerprint))
    except DocumentCoreProcessorError:
        raise
    except Exception as exc:
        raise DocumentCoreProcessorError("native PDF processing failed") from exc
    finally:
        document.close()

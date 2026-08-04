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


# These shadow-only limits align input and page count with the existing secure
# upload gates. The lower representation limits prevent a text-dense but valid
# upload from duplicating unbounded text or geometry in memory after Gemini
# succeeds. They are deliberately constants rather than user-controlled knobs.
MAX_DOCUMENT_CORE_INPUT_BYTES = 25 * 1024 * 1024
MAX_DOCUMENT_CORE_PAGES = 500
MAX_DOCUMENT_CORE_NATIVE_TEXT_CHARACTERS = 1_000_000
MAX_DOCUMENT_CORE_NATIVE_TEXT_CHARACTERS_PER_PAGE = 100_000
MAX_DOCUMENT_CORE_REGION_TEXT_CHARACTERS = 1_000_000
MAX_DOCUMENT_CORE_REGION_TEXT_CHARACTERS_PER_PAGE = 100_000
MAX_DOCUMENT_CORE_WORD_REGIONS = 50_000
MAX_DOCUMENT_CORE_WORD_REGIONS_PER_PAGE = 10_000
MAX_DOCUMENT_CORE_BLOCKS = 10_000
MAX_DOCUMENT_CORE_BLOCKS_PER_PAGE = 2_000

_CONFIGURATION_DESCRIPTION = (
    "native-text|words|blocks|five-word-text-poor-v1"
    f"|input-bytes={MAX_DOCUMENT_CORE_INPUT_BYTES}"
    f"|pages={MAX_DOCUMENT_CORE_PAGES}"
    f"|native-text={MAX_DOCUMENT_CORE_NATIVE_TEXT_CHARACTERS}"
    f"|native-text-page={MAX_DOCUMENT_CORE_NATIVE_TEXT_CHARACTERS_PER_PAGE}"
    f"|region-text={MAX_DOCUMENT_CORE_REGION_TEXT_CHARACTERS}"
    f"|region-text-page={MAX_DOCUMENT_CORE_REGION_TEXT_CHARACTERS_PER_PAGE}"
    f"|words={MAX_DOCUMENT_CORE_WORD_REGIONS}"
    f"|words-page={MAX_DOCUMENT_CORE_WORD_REGIONS_PER_PAGE}"
    f"|blocks={MAX_DOCUMENT_CORE_BLOCKS}"
    f"|blocks-page={MAX_DOCUMENT_CORE_BLOCKS_PER_PAGE}"
)
CONFIGURATION_FINGERPRINT = hashlib.sha256(_CONFIGURATION_DESCRIPTION.encode("ascii")).hexdigest()


def _normalized(bounds: tuple[float, float, float, float], width: float, height: float) -> tuple[float, float, float, float]:
    if width <= 0 or height <= 0:
        raise DocumentCoreProcessorError("page has invalid dimensions")
    left, top, right, bottom = bounds
    return tuple(max(0.0, min(1.0, value)) for value in (left / width, top / height, right / width, bottom / height))


def process_document_core(source_input: SourceDocumentInput) -> DocumentRepresentation:
    """Extract native PDF text and geometry; does not persist or log document data."""
    if len(source_input.content) > MAX_DOCUMENT_CORE_INPUT_BYTES:
        raise DocumentCoreProcessorError("document exceeds configured byte limit")

    try:
        import fitz
    except ImportError as exc:  # pragma: no cover - exercised by import patching
        raise DocumentCoreProcessorError("PyMuPDF is unavailable") from exc

    try:
        document = fitz.open(stream=source_input.content, filetype="pdf")
    except Exception as exc:
        raise DocumentCoreProcessorError("unsupported or malformed PDF") from exc
    try:
        page_count = int(document.page_count)
        if page_count < 0:
            raise DocumentCoreProcessorError("PDF has an invalid page count")
        if page_count > MAX_DOCUMENT_CORE_PAGES:
            raise DocumentCoreProcessorError("document exceeds configured page limit")

        pages = []
        native_text_characters = 0
        region_text_characters = 0
        word_regions = 0
        blocks = 0
        for page_index in range(page_count):
            page_number = page_index + 1
            page = document.load_page(page_index)
            width, height = float(page.rect.width), float(page.rect.height)
            native_text = page.get_text("text")
            native_text_length = len(native_text)
            if native_text_length > min(
                MAX_DOCUMENT_CORE_NATIVE_TEXT_CHARACTERS_PER_PAGE,
                MAX_DOCUMENT_CORE_NATIVE_TEXT_CHARACTERS - native_text_characters,
            ):
                raise DocumentCoreProcessorError("document exceeds configured native text limit")

            words = page.get_text("words")
            word_count = len(words)
            if word_count > min(
                MAX_DOCUMENT_CORE_WORD_REGIONS_PER_PAGE,
                MAX_DOCUMENT_CORE_WORD_REGIONS - word_regions,
            ):
                raise DocumentCoreProcessorError("document exceeds configured word region limit")
            page_region_text_characters = sum(len(word[4]) for word in words)
            if page_region_text_characters > min(
                MAX_DOCUMENT_CORE_REGION_TEXT_CHARACTERS_PER_PAGE,
                MAX_DOCUMENT_CORE_REGION_TEXT_CHARACTERS - region_text_characters,
            ):
                raise DocumentCoreProcessorError("document exceeds configured region text limit")

            page_blocks = page.get_text("blocks")
            block_count = len(page_blocks)
            if block_count > min(
                MAX_DOCUMENT_CORE_BLOCKS_PER_PAGE, MAX_DOCUMENT_CORE_BLOCKS - blocks):
                raise DocumentCoreProcessorError("document exceeds configured block limit")

            regions = []
            for order, word in enumerate(words):
                left, top, right, bottom, text, *_ = word
                regions.append(DocumentRegion(page_number, "word", _normalized((left, top, right, bottom), width, height), text, order))
            pages.append(DocumentPage(page_number, width, height, tuple(regions), native_text, PageTextQuality(len(native_text), word_count, block_count, word_count < 5)))
            native_text_characters += native_text_length
            region_text_characters += page_region_text_characters
            word_regions += word_count
            blocks += block_count
        version = importlib.metadata.version("PyMuPDF")
        return DocumentRepresentation(
            source_input.source,
            tuple(pages),
            ProcessorIdentity("pymupdf", version, CONFIGURATION_FINGERPRINT),
        )
    except DocumentCoreProcessorError:
        raise
    except Exception as exc:
        raise DocumentCoreProcessorError("native PDF processing failed") from exc
    finally:
        try:
            document.close()
        except Exception:
            # Closing is best-effort and must not leak a provider/library error
            # from this shadow-only processor.
            pass

import hashlib
import json
import re

from policyextract._logging import logger
from policyextract.config import ExtractorConfig
from policyextract.errors import ExtractionError, UnsafePdfError
from policyextract.pdf.sandbox import PAGE_TEXT_CHAR_BUDGET, SandboxedPdf, read_pdf, slice_pdf

__all__ = ["EXTRACTED_TEXT_CHAR_BUDGET", "PdfProcessor", "count_pdf_pages"]


def count_pdf_pages(file_bytes: bytes) -> int:
    """Count pages without decoding page text or opening the PDF in the caller."""
    return read_pdf(file_bytes, max_pages=None, text_pages=0).page_count


# Stop decoding page text past this many characters. Real policy pages are a
# few thousand characters each; a crafted stream cannot grow the string
# without bound.
EXTRACTED_TEXT_CHAR_BUDGET = PAGE_TEXT_CHAR_BUDGET


class PdfProcessor:
    """
    Handles all PDF manipulation logic: hashing, dimension reading, and slicing.
    Both reading and slicing run in the sandbox. A host can supply an
    existing sandbox read and override _read_document and _slice_document
    to use its own resource limits and error types.
    """

    def __init__(
        self,
        file_bytes: bytes,
        *,
        document: SandboxedPdf | None = None,
        config: ExtractorConfig | None = None,
    ):
        self.file_bytes = file_bytes
        self._document = document
        self._config = config if config is not None else ExtractorConfig()
        self._early_page_text: str | None = None

    def _read_document(self) -> SandboxedPdf:
        """Read ``file_bytes`` in the sandbox with the limits of ``config``."""
        return read_pdf(
            self.file_bytes,
            max_pages=self._config.max_pages,
            page_char_budget=EXTRACTED_TEXT_CHAR_BUDGET,
            timeout_seconds=self._config.pdf_sandbox_timeout_seconds,
            max_memory_mb=self._config.pdf_sandbox_max_memory_mb,
        )

    @property
    def document(self) -> SandboxedPdf:
        """The sandbox read. Raises ``UnsupportedMediaError`` for a refused PDF."""
        if self._document is None:
            self._document = self._read_document()
        return self._document

    def _slice_document(self, page_indices: list[int]) -> tuple[bytes, int]:
        return slice_pdf(
            self.file_bytes,
            page_indices,
            max_file_bytes=self._config.max_file_bytes,
            timeout_seconds=self._config.pdf_sandbox_timeout_seconds,
            max_memory_mb=self._config.pdf_sandbox_max_memory_mb,
        )

    def get_hash(self) -> str:
        """Returns SHA256 hash of the file bytes."""
        return hashlib.sha256(self.file_bytes).hexdigest()

    def layout_fingerprint(self) -> str:
        """Hash a PDF's early-page text shape without using customer content.

        This deliberately retains page and line structure but maps words and
        identifiers to token classes, so two documents on the same carrier
        layout can be recognized as one variant.
        """
        try:
            pages = []
            for index, page in enumerate(self.document.pages[:2]):
                text = page.text
                lines = []
                for line in text.splitlines()[:120]:
                    tokens = re.findall(r"[A-Za-z]+|\d+|[^\w\s]", line)
                    shape = []
                    for token in tokens[:80]:
                        if token.isdigit():
                            shape.append("N")
                        elif token.isalpha() and token.isupper():
                            shape.append("U")
                        elif token.isalpha():
                            shape.append("W")
                        else:
                            shape.append("P")
                    if shape:
                        lines.append("".join(shape))
                pages.append(
                    {
                        "page": index,
                        "width": round(page.width, 1),
                        "height": round(page.height, 1),
                        "lines": lines,
                    }
                )
            payload = {"page_count": self.get_page_count(), "pages": pages}
            return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
        except Exception as exc:
            logger.warning("Layout fingerprint fallback: %s", exc)
            return hashlib.sha256(b"unreadable-layout").hexdigest()

    def get_dimensions(self) -> list[dict]:
        """Returns list of {width, height} for each page."""
        try:
            return [{"width": page.width, "height": page.height} for page in self.document.pages]
        except Exception as e:
            logger.error("Error getting dimensions: %s", e)
            return []

    def create_slice(self, page_indices: list[int], *, strict: bool = False) -> bytes:
        """
        Creates a new PDF bytes object containing only the specified pages.
        Pages are 0-indexed. When ``strict=True``, raises ``ExtractionError``
        instead of falling back to the full document or page 0.
        """
        try:
            total_pages = self.get_page_count()
            valid_pages = [p for p in page_indices if type(p) is int and 0 <= p < total_pages]
            if strict and (not valid_pages or len(valid_pages) != len(page_indices)):
                raise ExtractionError(
                    "Failed to slice PDF packet: selected pages are out of range."
                )
            selected = valid_pages or [0]
            sliced_bytes, page_count = self._slice_document(selected)
            if page_count != len(selected):
                raise ExtractionError("Failed to slice PDF packet: sliced page count mismatch.")
            return sliced_bytes
        except UnsafePdfError:
            raise
        except Exception as e:
            logger.error("PdfProcessor Error: %s", type(e).__name__)
            if strict:
                if isinstance(e, ExtractionError):
                    raise
                raise ExtractionError("Failed to slice PDF packet.") from e
            # Fallback to full document on critical slicing error
            return self.file_bytes

    def get_page_count(self) -> int:
        return self.document.page_count

    def early_page_text(self) -> str:
        """Cached text from pages 0-1 for routing hints and carrier matching."""
        if self._early_page_text is None:
            self._early_page_text = self.extract_text([0, 1])
        return self._early_page_text

    def early_page_text_lower(self) -> str:
        return self.early_page_text().lower()

    def extract_text(self, page_indices: list[int]) -> str:
        """
        Extracts raw text from specific pages.
        Returns empty string if no text found (scanned).
        """
        try:
            full_text = []
            remaining = EXTRACTED_TEXT_CHAR_BUDGET
            pages = self.document.pages
            valid_pages = [p for p in page_indices if 0 <= p < len(pages)]

            for p_idx in valid_pages:
                if remaining <= 0:
                    break
                text = pages[p_idx].text
                if text:
                    full_text.append(text[:remaining])
                    remaining -= len(text) + 2

            return "\n\n".join(full_text)
        except Exception as e:
            logger.error("Text Extraction Error: %s", e)
            return ""

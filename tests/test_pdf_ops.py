import io
from unittest.mock import MagicMock

from pypdf import PdfWriter

from modules.extraction.pdf_ops import PdfProcessor


def test_layout_fingerprint_is_stable_for_the_same_pdf():
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    payload = io.BytesIO()
    writer.write(payload)

    assert (
        PdfProcessor(payload.getvalue()).layout_fingerprint()
        == PdfProcessor(payload.getvalue()).layout_fingerprint()
    )


class _EarlyTextStub:
    def __init__(self, text: str):
        self._early_page_text = None
        self._text = text
        self.extract_text = MagicMock(return_value=text)

    def early_page_text(self) -> str:
        if self._early_page_text is None:
            self._early_page_text = self.extract_text([0, 1])
        return self._early_page_text


def test_early_page_text_caches_extract_text():
    stub = _EarlyTextStub("Page one text")

    first = PdfProcessor.early_page_text(stub)
    second = PdfProcessor.early_page_text(stub)

    assert first == "Page one text"
    assert second == "Page one text"
    stub.extract_text.assert_called_once_with([0, 1])


def test_early_page_text_lower_uses_cache():
    stub = _EarlyTextStub("Hello WORLD")
    stub._early_page_text = "Hello WORLD"

    assert PdfProcessor.early_page_text_lower(stub) == "hello world"
    stub.extract_text.assert_not_called()


def test_extract_text_stops_at_the_character_budget():
    from core.platform.pdf_sandbox import PdfPage, SandboxedPdf
    from modules.extraction.pdf_ops import EXTRACTED_TEXT_CHAR_BUDGET

    # Page text comes from the sandbox read (each page already capped there).
    pages = (PdfPage("x" * 150_000, 612.0, 792.0), PdfPage("y" * 150_000, 612.0, 792.0)) + (
        PdfPage("z" * 150_000, 612.0, 792.0),
    )
    processor = PdfProcessor(b"", document=SandboxedPdf(page_count=3, pages=pages, metadata={}))

    text = processor.extract_text([0, 1, 2])

    assert len(text) <= EXTRACTED_TEXT_CHAR_BUDGET
    assert text.startswith("x" * 150_000 + "\n\n")
    assert "z" not in text

import io
from unittest.mock import MagicMock

from pypdf import PdfWriter

from modules.extraction.pdf_ops import PdfProcessor


def test_layout_fingerprint_is_stable_for_the_same_pdf():
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    payload = io.BytesIO()
    writer.write(payload)

    assert PdfProcessor(payload.getvalue()).layout_fingerprint() == PdfProcessor(payload.getvalue()).layout_fingerprint()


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

"""Use the application's sandbox limits, child environment and errors for reads and slices."""

from core.platform.pdf_sandbox import read_pdf, slice_pdf
from policyextract.pdf import ops as _library_ops
from policyextract.pdf.ops import EXTRACTED_TEXT_CHAR_BUDGET
from policyextract.pdf.sandbox import SandboxedPdf

__all__ = ["PdfProcessor"]


class PdfProcessor(_library_ops.PdfProcessor):
    __doc__ = _library_ops.PdfProcessor.__doc__

    def _read_document(self) -> SandboxedPdf:
        return read_pdf(self.file_bytes, page_char_budget=EXTRACTED_TEXT_CHAR_BUDGET)

    def _slice_document(self, page_indices: list[int]) -> tuple[bytes, int]:
        return slice_pdf(self.file_bytes, page_indices, max_file_bytes=self._config.max_file_bytes)

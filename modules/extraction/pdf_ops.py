"""The application's PdfProcessor: the library's, reading through the app's PDF sandbox.

The implementation lives in policyextract.pdf.ops; EXTRACTED_TEXT_CHAR_BUDGET is re-exported.
Remove in Milestone 9 of the extraction library ExecPlan.

``PdfProcessor`` here subclasses the library class only to make its first read through
``core.platform.pdf_sandbox.read_pdf``, which applies the ``PDF_SANDBOX_*`` limits and
raises the application's errors, the ones the pipeline catches. ``read_pdf`` is looked
up in this module on every read, so tests can patch ``modules.extraction.pdf_ops.read_pdf``.

So this is a partial shim: ``PdfProcessor`` here is not the library's class. When the
pipeline moves into the library (Milestone 3b), it must not build the library's
``PdfProcessor`` with its default reader, which uses ``ExtractorConfig`` limits instead of
``PDF_SANDBOX_*``, gives the child only ``LANG`` and raises the library's errors, so the
job runner's ``unsafe_pdf`` mapping would stop matching. The application must hand the
moved pipeline its reader (or its limits, child environment and error translation).
"""

from core.platform.pdf_sandbox import SandboxedPdf, read_pdf
from policyextract.pdf import ops as _library_ops
from policyextract.pdf.ops import EXTRACTED_TEXT_CHAR_BUDGET

__all__ = ["EXTRACTED_TEXT_CHAR_BUDGET", "PdfProcessor"]


class PdfProcessor(_library_ops.PdfProcessor):
    __doc__ = _library_ops.PdfProcessor.__doc__

    def _read_document(self) -> SandboxedPdf:
        return read_pdf(self.file_bytes, page_char_budget=EXTRACTED_TEXT_CHAR_BUDGET)

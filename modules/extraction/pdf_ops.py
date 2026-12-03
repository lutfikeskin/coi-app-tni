"""The application's PdfProcessor: the library's, reading through the app's PDF sandbox.

The implementation lives in policyextract.pdf.ops; EXTRACTED_TEXT_CHAR_BUDGET is re-exported.
Remove in Milestone 9 of the extraction library ExecPlan.

``PdfProcessor`` here subclasses the library class only to make its first read through
``core.platform.pdf_sandbox.read_pdf``, which applies the ``PDF_SANDBOX_*`` limits and
raises the application's errors, the ones the pipeline catches. ``read_pdf`` is looked
up in this module on every read, so tests can patch ``modules.extraction.pdf_ops.read_pdf``.

So this is a partial shim: ``PdfProcessor`` here is not the library's class. Since the
pipeline moved into the library (Milestone 3b), the application's pipeline
(``modules.extraction.pipeline.ExtractionPipeline``) builds this class in its
``_open_pdf`` seam, so uploads keep the ``PDF_SANDBOX_*`` limits, the whitelisted child
environment and the application's errors, which the job runner's ``invalid_pdf`` and
``unsafe_pdf`` mapping and the 415 handler catch. The library runner on its own reads
with the library's ``PdfProcessor`` and default reader, which take the runner's
``ExtractorConfig`` limits (page cap, deadline, memory cap), give the child only
``LANG`` and raise the library's errors. This subclass ignores that config: the
application's reader applies the ``PDF_SANDBOX_*`` limits and ``DEFAULT_MAX_PDF_PAGES``.
"""

from core.platform.pdf_sandbox import SandboxedPdf, read_pdf
from policyextract.pdf import ops as _library_ops
from policyextract.pdf.ops import EXTRACTED_TEXT_CHAR_BUDGET

__all__ = ["EXTRACTED_TEXT_CHAR_BUDGET", "PdfProcessor"]


class PdfProcessor(_library_ops.PdfProcessor):
    __doc__ = _library_ops.PdfProcessor.__doc__

    def _read_document(self) -> SandboxedPdf:
        return read_pdf(self.file_bytes, page_char_budget=EXTRACTED_TEXT_CHAR_BUDGET)

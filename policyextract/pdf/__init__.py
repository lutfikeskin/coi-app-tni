"""PDF reading: the sandboxed reader (``sandbox``) and the pipeline's view of one PDF (``ops``).

``_sandbox_child.py`` is the child program the sandbox starts by file path; it imports
only the standard library and pypdf.
"""

from policyextract.pdf.ops import EXTRACTED_TEXT_CHAR_BUDGET, PdfProcessor
from policyextract.pdf.sandbox import (
    PAGE_TEXT_CHAR_BUDGET,
    UNSAFE_PDF_MESSAGE,
    PdfPage,
    SandboxedPdf,
    child_environment,
    read_pdf,
    slice_pdf,
    validate_page_count,
)

__all__ = [
    "EXTRACTED_TEXT_CHAR_BUDGET",
    "PAGE_TEXT_CHAR_BUDGET",
    "UNSAFE_PDF_MESSAGE",
    "PdfPage",
    "PdfProcessor",
    "SandboxedPdf",
    "child_environment",
    "read_pdf",
    "slice_pdf",
    "validate_page_count",
]

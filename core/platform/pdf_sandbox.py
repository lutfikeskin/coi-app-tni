"""The application's settings and errors around the library's PDF sandbox.

The reader, its child program and the data types live in policyextract.pdf.sandbox.
This module keeps what belongs to the application:

- Limits from the environment, read per call by :class:`PdfSandboxLimits`:
  ``PDF_SANDBOX_TIMEOUT_SECONDS`` (default 60, 5 to 300) is the wall-clock
  deadline everywhere and the child's ``RLIMIT_CPU`` where the ``resource``
  module exists; ``PDF_SANDBOX_MAX_MEMORY_MB`` (default 1024, 256 to 16384) is
  the child's ``RLIMIT_AS``, on Linux only (macOS ignores it; Windows has no
  ``resource``).
- The child's environment, taken from this process's: only what an interpreter
  needs to start (``policyextract.pdf.sandbox.CHILD_ENV_KEYS``), never secrets.
- The application's error classes. :func:`read_pdf` turns the library's
  ``UnsafePdfError`` into this module's :class:`UnsafePdfError` and the library's
  other ``UnsupportedMediaError`` (including ``PageLimitExceeded``) into
  ``core.application.errors.UnsupportedMediaError``, with the same message, so
  the HTTP error handler (415), the extraction job runner (``invalid_pdf`` or
  ``unsafe_pdf``) and the pipeline's ``except`` clauses catch them as before.

:func:`read_pdf` and :class:`UnsafePdfError` are the application's, not the
library's, and the library cannot reach them. Library code
that calls ``policyextract.pdf.sandbox.read_pdf`` itself reads with library defaults
and raises library errors. Since the pipeline moved into the library (Milestone 3b),
the application's pipeline reads through ``modules.extraction.pdf_ops.PdfProcessor``,
which calls this module's reader, so these limits, the child environment and the error
translation still apply to every upload.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

# Installs the loguru sinks and the bridge that the library's refusal line goes through.
import core.logger  # noqa: F401
from core.application.errors import ApplicationError, UnsupportedMediaError
from core.application.pdf_upload import DEFAULT_MAX_PDF_BYTES, DEFAULT_MAX_PDF_PAGES
from policyextract import errors as library_errors
from policyextract.pdf import sandbox as _library_sandbox
from policyextract.pdf.sandbox import PAGE_TEXT_CHAR_BUDGET, SandboxedPdf, child_environment

__all__ = [
    "DEFAULT_MAX_MEMORY_MB",
    "DEFAULT_TIMEOUT_SECONDS",
    "PdfSandboxLimits",
    "UnsafePdfError",
    "read_pdf",
    "slice_pdf",
]

DEFAULT_TIMEOUT_SECONDS = 60
DEFAULT_MAX_MEMORY_MB = 1024
# The child program read_pdf starts. Tests replace it here; read_pdf reads this
# module attribute on every call and hands it to the library.
_CHILD_SCRIPT = _library_sandbox._CHILD_SCRIPT


class UnsafePdfError(UnsupportedMediaError, library_errors.UnsafePdfError):
    """The PDF ran past the sandbox deadline or limits, or crashed its reader."""

    default_error_code = "upload.unsafe_pdf"


def _bounded_int(value: str | None, default: int, *, minimum: int, maximum: int) -> int:
    try:
        parsed = int(str(value or "").strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, parsed))


@dataclass(frozen=True)
class PdfSandboxLimits:
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    max_memory_mb: int = DEFAULT_MAX_MEMORY_MB

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> PdfSandboxLimits:
        source = env if env is not None else os.environ
        return cls(
            # Well under the Celery soft limit, which also covers Gemini calls.
            timeout_seconds=_bounded_int(
                source.get("PDF_SANDBOX_TIMEOUT_SECONDS"),
                DEFAULT_TIMEOUT_SECONDS,
                minimum=5,
                maximum=300,
            ),
            max_memory_mb=_bounded_int(
                source.get("PDF_SANDBOX_MAX_MEMORY_MB"),
                DEFAULT_MAX_MEMORY_MB,
                minimum=256,
                maximum=16_384,
            ),
        )


def _child_env() -> dict[str, str]:
    return child_environment(os.environ)


def _application_error(exc: library_errors.UnsupportedMediaError) -> ApplicationError:
    if isinstance(exc, ApplicationError):
        return exc
    if isinstance(exc, library_errors.UnsafePdfError):
        return UnsafePdfError(str(exc))
    return UnsupportedMediaError(str(exc))


def read_pdf(
    content: bytes,
    *,
    max_pages: int | None = DEFAULT_MAX_PDF_PAGES,
    text_pages: int | None = None,
    page_char_budget: int = PAGE_TEXT_CHAR_BUDGET,
    limits: PdfSandboxLimits | None = None,
) -> SandboxedPdf:
    """Validate and read ``content`` in the sandbox.

    ``max_pages`` refuses longer documents before any page text is decoded
    (``None`` accepts any count, as a verification lookup would); ``text_pages``
    reads only the leading pages. Raises :class:`UnsupportedMediaError` for an
    unparseable, encrypted or over-long PDF, and :class:`UnsafePdfError` when
    the reader overran its deadline or limits. Failing to start the child at
    all is the server's problem, not the PDF's, and raises ``OSError``.
    """
    limits = limits or PdfSandboxLimits.from_env()
    try:
        return _library_sandbox.read_pdf(
            content,
            max_pages=max_pages,
            text_pages=text_pages,
            page_char_budget=page_char_budget,
            timeout_seconds=limits.timeout_seconds,
            max_memory_mb=limits.max_memory_mb,
            child_env=_child_env(),
            _child_script=_CHILD_SCRIPT,
        )
    except library_errors.UnsupportedMediaError as exc:
        refused = exc
    # Raised outside the except block, so the application error carries no chained
    # library error, as the errors raised here before the move did not.
    raise _application_error(refused)


def slice_pdf(
    content: bytes,
    page_indices: list[int],
    *,
    max_file_bytes: int = DEFAULT_MAX_PDF_BYTES,
    limits: PdfSandboxLimits | None = None,
) -> tuple[bytes, int]:
    """Use the same host limits, child environment and error mapping as read_pdf."""
    limits = limits or PdfSandboxLimits.from_env()
    try:
        return _library_sandbox.slice_pdf(
            content,
            page_indices,
            max_file_bytes=max_file_bytes,
            timeout_seconds=limits.timeout_seconds,
            max_memory_mb=limits.max_memory_mb,
            child_env=_child_env(),
            _child_script=_CHILD_SCRIPT,
        )
    except library_errors.UnsupportedMediaError as exc:
        refused = exc
    raise _application_error(refused)

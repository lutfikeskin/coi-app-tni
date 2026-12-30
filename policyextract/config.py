"""Extractor configuration.

The library reads no environment variables. A host builds an ``ExtractorConfig`` from
its own settings and passes it in; the defaults below are the application's current
values (``tests/test_library_host_seams.py`` keeps them in step).
"""

from __future__ import annotations

from dataclasses import dataclass

from policyextract.contract import DEFAULT_MAX_OUTPUT_TOKENS

__all__ = ["ExtractorConfig"]


@dataclass(frozen=True)
class ExtractorConfig:
    """Limits and switches for one extractor.

    ``reraise`` lists exception types that best-effort bookkeeping must never swallow,
    such as a task runner's soft time limit; the application passes Celery's
    ``SoftTimeLimitExceeded``. The library itself imports no task runner.
    """

    # Pages accepted per PDF (core/application/pdf_upload.py DEFAULT_MAX_PDF_PAGES).
    max_pages: int = 50
    # Maximum pages sent to the model in one extraction call. PDFs between
    # max_model_pages and max_pages are deterministically triaged/sliced and
    # flagged with TRUNCATED_PACKET_REVIEW so omitted pages never silently PASS.
    max_model_pages: int = 10
    # Bytes accepted per PDF (core/application/pdf_upload.py DEFAULT_MAX_PDF_BYTES).
    max_file_bytes: int = 25 * 1024 * 1024
    # Wall-clock deadline and memory cap of the PDF reader child process
    # (core/platform/pdf_sandbox.py DEFAULT_TIMEOUT_SECONDS, DEFAULT_MAX_MEMORY_MB).
    # The memory cap is a resource limit applied on Linux only; on Windows the
    # deadline is the only bound.
    pdf_sandbox_timeout_seconds: int = 60
    pdf_sandbox_max_memory_mb: int = 1024
    # Per-request provider deadline
    # (core/platform/config.py DEFAULT_GEMINI_REQUEST_TIMEOUT_SECONDS). Only the
    # default of GeminiProvider(request_timeout_seconds=...): the Extractor does not
    # pass it to a provider the caller built.
    request_timeout_seconds: int = 120
    # Ceiling on structured output (core/constants.py GEMINI_MAX_OUTPUT_TOKENS).
    # Only the default of GeminiProvider(max_output_tokens=...), like the deadline.
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    # Classify with closed questions (policyextract.decision_routing) before asking the
    # routing model. Needs a provider with ``decide``; without one nothing changes.
    decision_routing: bool = False
    # Carrier hints file; None means the packaged copy.
    carrier_hints_path: str | None = None
    # Used from Milestone 5 of the extraction library ExecPlan.
    allow_unevaluated_routes: bool = False
    reraise: tuple[type[BaseException], ...] = ()

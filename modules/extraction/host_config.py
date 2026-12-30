"""The application's ``ExtractorConfig``, built from its environment and constants.

The library reads no environment variables, so the application reads them here, with
the same parsing and bounds the sandbox and the Gemini transport use today.
"""

from __future__ import annotations

from collections.abc import Mapping

try:
    from celery.exceptions import SoftTimeLimitExceeded
except ImportError:  # pragma: no cover - celery is a runtime dependency of the worker only

    class SoftTimeLimitExceeded(Exception):  # type: ignore[no-redef]
        """Placeholder so the pipeline imports without Celery."""


from core.application.pdf_upload import (
    DEFAULT_MAX_MODEL_PAGES,
    DEFAULT_MAX_PDF_BYTES,
    DEFAULT_MAX_PDF_PAGES,
)
from core.constants import GEMINI_MAX_OUTPUT_TOKENS
from core.platform.config import (
    extraction_decision_routing_enabled,
    gemini_request_timeout_seconds,
)
from core.platform.pdf_sandbox import PdfSandboxLimits
from policyextract.config import ExtractorConfig

__all__ = ["SoftTimeLimitExceeded", "app_extractor_config"]


def app_extractor_config(env: Mapping[str, str] | None = None) -> ExtractorConfig:
    """Return the configuration the application runs the library with.

    ``env`` defaults to the process environment. The Celery soft time limit is the
    one exception best-effort steps must re-raise, as the pipeline does today.
    """
    limits = PdfSandboxLimits.from_env(env)
    return ExtractorConfig(
        max_pages=DEFAULT_MAX_PDF_PAGES,
        max_model_pages=DEFAULT_MAX_MODEL_PAGES,
        max_file_bytes=DEFAULT_MAX_PDF_BYTES,
        pdf_sandbox_timeout_seconds=limits.timeout_seconds,
        pdf_sandbox_max_memory_mb=limits.max_memory_mb,
        request_timeout_seconds=gemini_request_timeout_seconds(env),
        max_output_tokens=GEMINI_MAX_OUTPUT_TOKENS,
        decision_routing=extraction_decision_routing_enabled(env),
        reraise=(SoftTimeLimitExceeded,),
    )

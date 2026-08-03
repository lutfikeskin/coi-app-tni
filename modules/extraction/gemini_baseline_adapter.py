"""Non-authoritative adapter around the existing Gemini extraction pipeline."""
from __future__ import annotations

from typing import Any, Callable

from core.document_intelligence_contracts import BaselineAttempt, ExtractionContext


class GeminiBaselineAdapter:
    """Delegates exactly once to an injected legacy pipeline factory.

    The adapter is intentionally unwired.  It introduces no persistence, field
    resolution, or production routing behavior.
    """

    def __init__(self, pipeline_factory: Callable[[], Any]):
        self._pipeline_factory = pipeline_factory

    def attempt(self, file_bytes: bytes, context: ExtractionContext, status_callback=None) -> BaselineAttempt:
        pipeline = self._pipeline_factory()
        data, usage_metadata, error_message = pipeline.run(
            file_bytes,
            status_callback,
            force_refresh=context.options.force_refresh,
            user_policy_type=context.options.requested_policy_type,
            correlation_id=context.correlation_id,
        )
        return BaselineAttempt(data=data, usage_metadata=usage_metadata, error_message=error_message)

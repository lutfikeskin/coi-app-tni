"""The application's Gemini adapter, over the library provider.

The adapter moved to ``policyextract.providers.gemini`` (``GeminiProvider``) in
Milestone 3c of the extraction library ExecPlan. This is a partial shim:
``GeminiTransport`` keeps the application's constructor and builds the provider with a
``DatabaseUsageMeter`` over the caller's ``UsageService`` and ``session_factory``, the
application's request deadline (``GEMINI_REQUEST_TIMEOUT_SECONDS``, read only when
neither a client nor a deadline is given), ``GEMINI_MAX_OUTPUT_TOKENS`` and the daily
budget amount. It also writes retry telemetry to ``app_events`` on a fresh accounting
session, which the library leaves to its host. ``GeminiTransportError``,
``SYSTEM_INSTRUCTION`` and ``new_correlation_id`` are re-exports. Milestone 9 removes
the re-exports and moves ``GeminiTransport`` into the adapter layer; it never deletes
this file mechanically.
Remove in Milestone 9 of the extraction library ExecPlan.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from core.application.usage_service import UsageService
from core.constants import GEMINI_MAX_OUTPUT_TOKENS
from core.logger import logger
from core.platform.config import extraction_inline_pdf_enabled, gemini_request_timeout_seconds
from core.telemetry import TelemetryService
from policyextract._util.ids import new_correlation_id  # noqa: F401 - re-export
from policyextract.providers.gemini import (  # noqa: F401 - re-exports
    SYSTEM_INSTRUCTION,
    GeminiProvider,
    GeminiTransportError,
)

from .host_hooks import DatabaseUsageMeter


class GeminiTransport(GeminiProvider):
    """``GeminiProvider`` with the application's accounting, deadline and telemetry.

    ``client`` is an injection seam for offline tests.  Production callers
    provide ``api_key`` and the adapter constructs the SDK client itself.
    """

    def __init__(
        self,
        client=None,
        usage_service: UsageService | None = None,
        *,
        api_key: str | None = None,
        session_factory: Callable[[], Any] | None = None,
        request_timeout_seconds: int | None = None,
    ):
        if usage_service is None:
            raise TypeError("usage_service is required")
        if client is None:
            if api_key is None:
                raise TypeError("api_key is required when client is not injected")
            if request_timeout_seconds is None:
                request_timeout_seconds = gemini_request_timeout_seconds()
        meter = DatabaseUsageMeter(usage_service, session_factory=session_factory)
        deadline = {}
        if request_timeout_seconds is not None:
            deadline["request_timeout_seconds"] = request_timeout_seconds
        super().__init__(
            api_key,
            usage_meter=meter,
            max_output_tokens=GEMINI_MAX_OUTPUT_TOKENS,
            client=client,
            daily_budget_usd=meter.daily_limit,
            inline_documents=extraction_inline_pdf_enabled(),
            **deadline,
        )
        self.usage_service = usage_service
        self._database_meter = meter

    def _record_telemetry(self, event_name: str, **kwargs) -> None:
        try:
            with self._database_meter._accounting_session() as session:
                TelemetryService(session).record_event(event_name, **kwargs)
        except Exception as exc:
            # Retry telemetry is best effort; a temporary accounting-session
            # failure must not disable the provider retry/backoff path.
            logger.warning(f"Telemetry event write failed: {type(exc).__name__}")


__all__ = ["GeminiTransport"]

"""The application's implementations of the library hooks.

``DatabaseUsageMeter`` keeps budget and usage in the ``api_usage`` table through
``UsageService``, each call in its own short accounting session, as the Gemini
adapter did before it moved into the library. ``DatabaseRunObserver`` records runs,
steps and events through ``ExtractionRunService`` and ``persist_event`` with the
pipeline's rollback and warning behaviour. Since Milestone 3b of the extraction
library ExecPlan the application's pipeline
(``modules.extraction.pipeline.ExtractionPipeline``, the library runner wired to these
hooks) writes its runs, steps and events through ``DatabaseRunObserver`` and reads
prices from ``DatabaseUsageMeter``. Since Milestone 3c the Gemini provider
(``policyextract.providers.gemini``, built by ``GeminiTransport`` in
``modules/extraction/gemini_transport.py``) reserves, settles, releases and records
budget refusals through ``DatabaseUsageMeter``; ``tests/library/test_gemini_rows.py``
pins the rows it writes to literal values taken before the move.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from sqlalchemy.engine import Engine

from core import constants
from core.application.extraction_runs import ExtractionRunService
from core.application.usage_service import UsageService
from core.database import get_session
from core.logger import logger
from core.telemetry import error_summary, persist_event
from modules.extraction.host_config import SoftTimeLimitExceeded
from policyextract.hooks import RunInfo
from policyextract.providers.base import TokenUsage

__all__ = ["DatabaseRun", "DatabaseRunObserver", "DatabaseUsageMeter"]


class DatabaseUsageMeter:
    """``UsageMeter`` over ``UsageService`` and the ``api_usage`` table.

    ``daily_limit`` and ``reserved_cost`` default to ``DEFAULT_DAILY_BUDGET`` and
    ``GEMINI_RESERVED_COST_PER_CALL``. A reservation is the reserved row's id.
    """

    def __init__(
        self,
        usage_service: UsageService,
        *,
        session_factory: Callable[[], Any] | None = None,
        daily_limit: float | None = None,
        reserved_cost: float | None = None,
    ) -> None:
        self.usage_service = usage_service
        self._session_factory = session_factory or self._default_session_factory()
        self.daily_limit = constants.DEFAULT_DAILY_BUDGET if daily_limit is None else daily_limit
        self.reserved_cost = (
            constants.GEMINI_RESERVED_COST_PER_CALL if reserved_cost is None else reserved_cost
        )

    def _default_session_factory(self) -> Callable[[], Any] | None:
        source_session = getattr(self.usage_service, "session", None)
        try:
            bind = source_session.get_bind()
        except Exception:
            return None
        if not isinstance(bind, Engine):
            return None
        return lambda: get_session(bind)

    @contextmanager
    def _accounting_session(self) -> Iterator[Any]:
        """Yield a short-lived accounting session and always end its transaction."""
        source_session = getattr(self.usage_service, "session", None)
        session = self._session_factory() if self._session_factory else source_session
        if session is None:
            raise RuntimeError("A database session is required for usage accounting")
        try:
            yield session
        except BaseException:
            try:
                session.rollback()
            finally:
                if session is not source_session:
                    session.close()
            raise
        else:
            try:
                session.rollback()
            finally:
                if session is not source_session:
                    session.close()

    def _service_for(self, session: Any) -> Any:
        if (
            isinstance(self.usage_service, UsageService)
            and session is not self.usage_service.session
        ):
            return UsageService(session)
        return self.usage_service

    def reserve(self, *, model: str, request_type: str, correlation_id: str | None) -> int | None:
        with self._accounting_session() as session:
            reserved = self._service_for(session).reserve_usage(
                model_name=model,
                request_type=request_type,
                correlation_id=correlation_id,
                daily_limit=self.daily_limit,
                reserved_cost=self.reserved_cost,
            )
            return None if reserved is None else int(reserved.id)

    def settle(
        self,
        reservation: object,
        *,
        model: str,
        usage: TokenUsage | None,
        request_type: str,
        correlation_id: str | None,
        status: str,
        error_message: str | None = None,
        latency_ms: int | None = None,
    ) -> None:
        # Fold Gemini thinking tokens into output_tokens persisted on ApiUsage
        # (billed at the output rate, zero Alembic migration).
        if usage is not None:
            thoughts = max(0, getattr(usage, "thoughts_tokens", 0) or 0)
            billable_output = usage.output_tokens + thoughts
            total_tokens: int | None = (
                usage.total_tokens if usage.total_tokens else usage.input_tokens + billable_output
            )
            input_tokens = usage.input_tokens
            cached_input_tokens = usage.cached_input_tokens
        else:
            input_tokens = 0
            billable_output = 0
            cached_input_tokens = 0
            total_tokens = None
        with self._accounting_session() as session:
            service = self._service_for(session)
            settle_kwargs: dict[str, Any] = {
                "model_name": model,
                "input_tokens": input_tokens,
                "output_tokens": billable_output,
                "request_type": request_type,
                "cached_input_tokens": cached_input_tokens,
                "total_tokens": total_tokens,
                "status": status,
                "correlation_id": correlation_id,
                "error_message": error_message,
                "latency_ms": latency_ms,
            }
            if isinstance(service, UsageService):
                settle_kwargs["reserved_cost"] = self.reserved_cost
            service.settle_usage(int(reservation), **settle_kwargs)

    def release(self, reservation: object) -> None:
        with self._accounting_session() as session:
            self._service_for(session).release_usage(int(reservation))

    def refused(
        self, *, model: str, request_type: str, correlation_id: str | None, message: str
    ) -> None:
        """Write the ``budget_blocked`` row: no tokens, no latency, the refusal message."""
        with self._accounting_session() as session:
            self._service_for(session).log_usage(
                model_name=model,
                input_tokens=0,
                output_tokens=0,
                request_type=request_type,
                cached_input_tokens=0,
                status="budget_blocked",
                correlation_id=correlation_id,
                error_message=message,
                latency_ms=0,
            )

    def pricing(self, model: str) -> Mapping[str, float]:
        pricing_for = getattr(self.usage_service, "pricing_for", None)
        if callable(pricing_for):
            return pricing_for(model)
        table = self.usage_service.PRICING
        return table.get(model, table["default"])


@dataclass(frozen=True)
class DatabaseRun:
    """The run handle: the ``extraction_runs`` row id (None when it could not be
    written) and the correlation id every event of the run carries."""

    run_id: int | None
    correlation_id: str


class DatabaseRunObserver:
    """``RunObserver`` over ``ExtractionRunService`` and ``persist_event``.

    Recording a run is best effort, as in the pipeline: a failure rolls the session
    back and logs a warning, except for the exception types in ``reraise`` (the
    Celery soft time limit by default), which propagate. Events always reach
    ``persist_event`` with category ``extraction``, even when the run row is missing.
    """

    def __init__(
        self,
        session: Any,
        *,
        run_service: ExtractionRunService | None = None,
        reraise: tuple[type[BaseException], ...] = (SoftTimeLimitExceeded,),
    ) -> None:
        self.session = session
        self.run_service = run_service or ExtractionRunService(session)
        self.reraise = tuple(reraise)

    def _rollback(self) -> None:
        with contextlib.suppress(Exception):
            self.session.rollback()

    def run_started(self, info: RunInfo) -> DatabaseRun:
        run_id = None
        try:
            start_kwargs: dict[str, Any] = {
                "correlation_id": info.correlation_id,
                "document_sha256": info.file_sha256,
                "requested_policy_type": info.user_product,
                "actor_user_id": int(info.actor_ref) if info.actor_ref is not None else None,
            }
            if info.provider is not None:
                start_kwargs["provider"] = info.provider
            if info.cache_version is not None:
                start_kwargs["cache_version"] = info.cache_version
            run = self.run_service.start_pipeline_run(**start_kwargs)
            run_id = run.id
        except self.reraise:
            raise
        except Exception as exc:
            self._rollback()
            logger.warning(f"Extraction run persistence unavailable: {error_summary(exc)}")
        return DatabaseRun(run_id=run_id, correlation_id=info.correlation_id)

    def run_reference(self, run: object) -> int | None:
        return run.run_id if isinstance(run, DatabaseRun) else None

    def step(
        self,
        run: object,
        name: str,
        status: str,
        *,
        metadata: Mapping[str, Any] | None = None,
        duration_ms: int | None = None,
    ) -> None:
        run_id = self.run_reference(run)
        if not run_id:
            return
        try:
            self.run_service.record_pipeline_step(
                run_id,
                name,
                status,
                duration_ms=duration_ms,
                metadata=metadata,
            )
        except self.reraise:
            raise
        except Exception as exc:
            self._rollback()
            logger.warning(f"Extraction run step unavailable: {error_summary(exc)}")

    def event(
        self,
        run: object,
        name: str,
        *,
        status: str,
        level: str = "info",
        duration_ms: int | None = None,
        metadata: Mapping[str, Any] | None = None,
        message: str | None = None,
    ) -> None:
        persist_event(
            self.session,
            name,
            category="extraction",
            level=level,
            correlation_id=run.correlation_id if isinstance(run, DatabaseRun) else None,
            status=status,
            message=message,
            duration_ms=duration_ms,
            metadata=metadata,
        )

    def run_finished(
        self,
        run: object,
        outcome: str,
        *,
        usage: Mapping[str, Any] | None,
        summary: Mapping[str, Any],
    ) -> None:
        run_id = self.run_reference(run)
        if not run_id:
            return
        try:
            self.run_service.record_pipeline_step(run_id, "completed", outcome)
            self.run_service.finish_pipeline_run(
                run_id,
                outcome,
                usage,
                result_summary=summary,
            )
        except self.reraise:
            raise
        except Exception as exc:
            self._rollback()
            logger.warning(f"Extraction run finish unavailable: {error_summary(exc)}")

    def run_failed(self, run: object, error_class: str, usage: Mapping[str, Any] | None) -> None:
        run_id = self.run_reference(run)
        if not run_id:
            return
        try:
            self.run_service.record_pipeline_step(
                run_id, "completed", "failed", metadata={"error_class": error_class}
            )
            self.run_service.fail_pipeline_run(run_id, error_class, usage)
        except self.reraise:
            raise
        except Exception as exc:
            self._rollback()
            logger.warning(f"Extraction run failure persistence unavailable: {error_summary(exc)}")

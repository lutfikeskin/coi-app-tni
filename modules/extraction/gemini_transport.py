"""Gemini adapter for extraction structured generation and context lifecycle.

All Gemini SDK request/response objects are deliberately confined to this
module.  Extraction orchestration receives only the neutral contracts from
``provider.py`` and opaque references for uploaded documents and caches.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from google import genai
from google.genai import types
from sqlalchemy.engine import Engine

from core.application.usage_service import UsageService
from core.constants import (
    DEFAULT_DAILY_BUDGET,
    GEMINI_MAX_OUTPUT_TOKENS,
    GEMINI_RESERVED_COST_PER_CALL,
)
from core.database import get_session
from core.logger import logger
from core.platform.config import gemini_request_timeout_seconds
from core.telemetry import TelemetryService, error_summary, log_event, new_correlation_id

from .gemini_prompt_cache import (
    CACHE_TTL_SECONDS,
    PromptCacheCallbacks,
    get_or_create,
    invalidate,
)
from .provider import (
    DocumentReference,
    OpaqueDocumentReference,
    StructuredGenerationRequest,
    StructuredGenerationResult,
    TokenUsage,
)

SYSTEM_INSTRUCTION = "You are an expert insurance underwriter and data extraction specialist."


_DELETE_MAX_RETRIES = 2
_DELETE_RETRY_BACKOFF_SECONDS = 0.5
_INLINE_PDF_MAX_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class _StoredDocument:
    """Adapter-owned document value with no SDK object crossing the boundary."""

    kind: str
    value: Any
    cache_mode: str


class GeminiTransportError(Exception):
    """A Gemini request was refused by the budget guard or ran out of retries."""


class GeminiTransport:
    """Translate the neutral extraction boundary to the Gemini SDK.

    ``client`` is an injection seam for offline tests.  Production callers
    provide ``api_key`` and the adapter constructs the SDK client itself.
    Native file objects remain in an adapter-owned map and are addressed by
    opaque references everywhere else in the extraction runtime.
    """

    def __init__(
        self,
        client=None,
        usage_service: UsageService | None = None,
        *,
        api_key: str | None = None,
        session_factory: Callable[[], Any] | None = None,
        request_timeout_seconds: int | None = None,
        cache_mode: str = "off",
    ):
        if usage_service is None:
            raise TypeError("usage_service is required")
        if cache_mode not in {"off", "implicit", "prefix", "explicit"}:
            raise ValueError("cache_mode must be off, implicit, prefix or explicit")
        self.cache_mode = cache_mode
        self._owns_client = client is None
        if client is None:
            if api_key is None:
                raise TypeError("api_key is required when client is not injected")
            timeout_seconds = (
                request_timeout_seconds
                if request_timeout_seconds is not None
                else gemini_request_timeout_seconds()
            )
            # Every upload/generate/delete call inherits this deadline, so a
            # stalled provider cannot hold a worker past the task time limit.
            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(timeout=int(timeout_seconds * 1000)),
            )

        self._client = client
        self._cache_identity = hashlib.sha256(
            (api_key or f"injected:{id(client)}").encode("utf-8")
        ).hexdigest()
        self.usage_service = usage_service
        self._session_factory = session_factory or self._default_session_factory()
        self._documents: dict[str, _StoredDocument] = {}
        self._last_call_retries = 0
        self._retries_by_correlation: dict[str, int] = {}

    def retries_for(self, correlation_id: str) -> int:
        """Return retries across every provider call belonging to one run."""
        return self._retries_by_correlation.get(correlation_id, 0)

    def last_call_retries(self) -> int:
        """Return the retry count for the most recent provider call."""
        return self._last_call_retries

    def _default_session_factory(self) -> Callable[[], Any] | None:
        """Derive an independent session factory for real SQLAlchemy callers.

        A few adapter-only tests inject a non-SQLAlchemy usage double.  Those
        callers retain the old in-memory seam; the production composition root
        passes a real engine-backed factory from ``entry.py``.
        """
        source_session = getattr(self.usage_service, "session", None)
        try:
            bind = source_session.get_bind()
        except Exception:
            return None
        if not isinstance(bind, Engine):
            return None
        return lambda: get_session(bind)

    @contextmanager
    def _database_session_scope(self) -> Iterator[Any]:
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
            # Reads start transactions too.  Roll back even after a successful
            # commit so the scope is inert before the provider is invoked or
            # before the session is returned to the pool.
            try:
                session.rollback()
            finally:
                if session is not source_session:
                    session.close()

    def _usage_service_for(self, session: Any):
        if (
            isinstance(self.usage_service, UsageService)
            and session is not self.usage_service.session
        ):
            return UsageService(session)
        return self.usage_service

    def _reserve_usage(
        self, request: StructuredGenerationRequest, correlation_id: str
    ) -> int | None:
        """Reserve budget for one call; None means the daily budget is spent."""
        with self._database_session_scope() as session:
            reserved = self._usage_service_for(session).reserve_usage(
                model_name=request.model,
                request_type=request.request_type,
                correlation_id=correlation_id,
                daily_limit=DEFAULT_DAILY_BUDGET,
                reserved_cost=GEMINI_RESERVED_COST_PER_CALL,
            )
            return None if reserved is None else int(reserved.id)

    def _settle_usage(self, reservation_id: int, **kwargs) -> None:
        with self._database_session_scope() as session:
            self._usage_service_for(session).settle_usage(reservation_id, **kwargs)

    def _release_usage(self, reservation_id: int) -> None:
        with self._database_session_scope() as session:
            self._usage_service_for(session).release_usage(reservation_id)

    def _record_usage(self, **kwargs) -> None:
        with self._database_session_scope() as session:
            self._usage_service_for(session).log_usage(**kwargs)

    def _record_telemetry(self, event_name: str, **kwargs) -> None:
        try:
            with self._database_session_scope() as session:
                TelemetryService(session).record_event(event_name, **kwargs)
        except Exception as exc:
            # Retry telemetry is best effort; a temporary accounting-session
            # failure must not disable the provider retry/backoff path.
            logger.warning(f"Telemetry event write failed: {type(exc).__name__}")

    @staticmethod
    def _new_reference(prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex}"

    def upload_document(self, file_bytes: bytes) -> OpaqueDocumentReference:
        """Upload bytes and return an opaque adapter-owned document reference."""
        if self.cache_mode != "off" and len(file_bytes) <= _INLINE_PDF_MAX_BYTES:
            inline_part = types.Part.from_bytes(data=bytes(file_bytes), mime_type="application/pdf")
            reference = OpaqueDocumentReference(self._new_reference("document"))
            self._documents[reference.token] = _StoredDocument(
                kind="inline", value=inline_part, cache_mode=self.cache_mode
            )
            return reference

        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            tmp.write(file_bytes)
            tmp_path = tmp.name
        try:
            uploaded_file = self._client.files.upload(file=tmp_path)
        finally:
            os.remove(tmp_path)

        reference = OpaqueDocumentReference(self._new_reference("document"))
        self._documents[reference.token] = _StoredDocument(
            kind="remote", value=uploaded_file, cache_mode=self.cache_mode
        )
        return reference

    def delete_document(self, document: DocumentReference) -> None:
        """Delete a temporary remote file, then discard its adapter reference.

        The reference is dropped only after the provider confirms deletion so a
        failed cleanup keeps the file id available for a later sweep. Retryable
        provider errors get two more attempts with a short backoff.
        """
        stored = self._documents.get(document.token)
        if stored is None:
            return
        if stored.kind == "inline":
            self._documents.pop(document.token, None)
            return
        attempt = 0
        while True:
            try:
                self._client.files.delete(name=stored.value.name)
                break
            except Exception as exc:
                if attempt >= _DELETE_MAX_RETRIES or not self._is_retryable_error(exc):
                    raise
                time.sleep(_DELETE_RETRY_BACKOFF_SECONDS * (attempt + 1))
                attempt += 1
        self._documents.pop(document.token, None)

    def provider_file_name(self, document: DocumentReference) -> str | None:
        """Return the provider's file id for a still-held reference, or None.

        This is the SDK resource name (``files/...``), never document content;
        the pipeline logs it when cleanup fails so the file can be swept.
        """
        stored = self._documents.get(document.token)
        if stored is None or stored.kind == "inline":
            return None
        name = getattr(stored.value, "name", None)
        return str(name)[:120] if name else None

    def close(self) -> None:
        """Release adapter-owned handles and an adapter-created SDK client."""
        self._documents.clear()
        if self._owns_client:
            close = getattr(self._client, "close", None)
            if callable(close):
                close()

    @staticmethod
    def _error_summary(exc: Exception) -> str:
        """Raw SDK error text can echo request details; keep class and code only."""
        return error_summary(exc)

    def _is_retryable_error(self, exc: Exception) -> bool:
        # The SDK surfaces the HTTP client's deadline as e.g. httpx.ReadTimeout
        # whose text may not contain "timeout"; match the class name as well.
        msg = f"{type(exc).__name__} {exc}".lower()
        markers = [
            "429",
            "rate limit",
            "resource exhausted",
            "timeout",
            "timed out",
            "temporarily unavailable",
            "internal error",
            "503",
            "500",
        ]
        return any(m in msg for m in markers)

    @staticmethod
    def _thaw(value: Any) -> Any:
        """Convert neutral immutable mappings back to SDK input containers."""
        if isinstance(value, Mapping):
            return {key: GeminiTransport._thaw(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [GeminiTransport._thaw(item) for item in value]
        if isinstance(value, (frozenset, set)):
            return [GeminiTransport._thaw(item) for item in value]
        return value

    def _prompt_cache_name(self, request: StructuredGenerationRequest) -> str | None:
        if self.cache_mode != "explicit":
            return None
        try:
            storage_rate = UsageService.gemini_cache_storage_rate(request.model)
        except ValueError:
            # Unknown tariffs cannot produce unmetered storage charges.
            return None
        started = time.perf_counter()

        def before_create(tokens: int) -> int | None:
            cost = tokens * (
                UsageService.pricing_for(request.model)["input"]
                + storage_rate * CACHE_TTL_SECONDS / 3600
            )
            with self._database_session_scope() as session:
                reservation = self._usage_service_for(session).reserve_usage(
                    model_name=request.model,
                    request_type="gemini_cache_create_and_storage",
                    correlation_id=request.correlation_id,
                    daily_limit=DEFAULT_DAILY_BUDGET,
                    reserved_cost=cost,
                )
                return None if reservation is None else int(reservation.id)

        def created(reservation_id: int, tokens: int, ttl: float) -> None:
            try:
                with self._database_session_scope() as session:
                    self._usage_service_for(session).settle_gemini_cache_usage(
                        reservation_id,
                        model_name=request.model,
                        input_tokens=tokens,
                        ttl_seconds=ttl,
                        correlation_id=request.correlation_id,
                        latency_ms=int((time.perf_counter() - started) * 1000),
                    )
            except Exception as exc:
                # The provider cache already exists; preserve the reservation
                # and surface only sanitized accounting telemetry.
                try:
                    log_event(
                        "gemini_cache_accounting_failed",
                        level="error",
                        correlation_id=request.correlation_id,
                        status="accounting_failed",
                        metadata={
                            "model": request.model,
                            "error_class": type(exc).__name__,
                        },
                    )
                except Exception as telemetry_error:
                    logger.warning(
                        "Gemini cache accounting telemetry failed: %s",
                        type(telemetry_error).__name__,
                    )
                raise

        def failed(reservation_id: int) -> None:
            self._release_usage(reservation_id)
            log_event(
                "gemini_cache_unavailable",
                correlation_id=request.correlation_id,
                status="fallback",
                metadata={"model": request.model},
            )

        return get_or_create(
            self._client,
            self._cache_identity,
            request,
            SYSTEM_INSTRUCTION,
            PromptCacheCallbacks(before_create=before_create, created=created, failed=failed),
        )

    def _sdk_request_parts(
        self, request: StructuredGenerationRequest, *, allow_explicit: bool = True
    ) -> tuple[list[Any], types.GenerateContentConfig]:
        config = types.GenerateContentConfig(
            response_mime_type=request.response_mime_type,
            response_schema=self._thaw(request.response_schema),
            thinking_config=types.ThinkingConfig(thinking_level=request.thinking_level),
            max_output_tokens=GEMINI_MAX_OUTPUT_TOKENS,
        )
        # The baseline deliberately forces deterministic generation in the
        # adapter, regardless of any caller-facing request construction.
        config.temperature = 0.0
        # Same instruction the former per-document context cache carried, so
        # removing that cache does not change what the model is told.
        config.system_instruction = SYSTEM_INSTRUCTION

        cache_name = self._prompt_cache_name(request) if allow_explicit else None
        if cache_name:
            config.cached_content = cache_name
            # The service forbids resending the cached system instruction.
            config.system_instruction = None
            return (
                [self._documents[request.document.token].value]
                if request.document is not None
                else ["Apply the cached instructions."],
                config,
            )

        contents: list[Any] = []
        if request.document is not None:
            stored = self._documents[request.document.token]
            if stored.cache_mode in {"prefix", "explicit"}:
                contents.extend([request.prompt, stored.value])
            else:
                contents.extend([stored.value, request.prompt])
        else:
            contents.append(request.prompt)
        return contents, config

    @staticmethod
    def _neutral_usage(usage_metadata: Any) -> TokenUsage | None:
        if not usage_metadata:
            return None
        candidates_tokens = getattr(usage_metadata, "candidates_token_count", 0) or 0
        thoughts_tokens = getattr(usage_metadata, "thoughts_token_count", 0) or 0
        return TokenUsage(
            input_tokens=getattr(usage_metadata, "prompt_token_count", 0) or 0,
            cached_input_tokens=getattr(usage_metadata, "cached_content_token_count", 0) or 0,
            output_tokens=candidates_tokens + thoughts_tokens,
            total_tokens=getattr(usage_metadata, "total_token_count", 0) or 0,
        )

    def generate_structured(
        self, request: StructuredGenerationRequest
    ) -> StructuredGenerationResult:
        """Execute one neutral request while preserving baseline accounting."""
        correlation_id = request.correlation_id or new_correlation_id("llm")
        # Check-and-reserve in one transaction so concurrent workers cannot all
        # pass the budget check; the provider call itself runs with no
        # accounting transaction open.
        reservation_id = self._reserve_usage(request, correlation_id)
        if reservation_id is None:
            message = (
                f"STOPS: API Daily Quota Exceeded (${DEFAULT_DAILY_BUDGET}). "
                "Processing halted to prevent billing."
            )
            self._record_usage(
                model_name=request.model,
                input_tokens=0,
                output_tokens=0,
                request_type=request.request_type,
                cached_input_tokens=0,
                status="budget_blocked",
                correlation_id=correlation_id,
                error_message=message,
                latency_ms=0,
            )
            log_event(
                "llm_budget_blocked",
                level="warning",
                correlation_id=correlation_id,
                status="budget_blocked",
                metadata={
                    "model": request.model,
                    "request_type": request.request_type,
                    "budget": DEFAULT_DAILY_BUDGET,
                },
                message=message,
            )
            raise GeminiTransportError(message)

        try:
            contents, config = self._sdk_request_parts(request)
        except Exception:
            # Nothing was sent to the provider; give the budget back.
            self._release_usage(reservation_id)
            raise
        max_retries = 2
        attempt = 0
        response = None
        started_at = time.perf_counter()
        last_error: Exception | None = None
        while attempt <= max_retries:
            try:
                response = self._client.models.generate_content(
                    model=request.model,
                    contents=contents,
                    config=config,
                )
                break
            except Exception as e:
                last_error = e
                if config.cached_content and getattr(e, "code", None) in {400, 404}:
                    # Expiry or an unavailable cache must not break extraction.
                    # Retry once with the exact original instructions/document.
                    invalidate(request, self._cache_identity, SYSTEM_INSTRUCTION)
                    contents, config = self._sdk_request_parts(request, allow_explicit=False)
                    attempt += 1
                    continue
                if attempt >= max_retries or not self._is_retryable_error(e):
                    break
                sleep_s = 1.5**attempt
                retry_metadata = {
                    "model": request.model,
                    "request_type": request.request_type,
                    "attempt": attempt + 1,
                    "error_class": type(e).__name__,
                }
                self._record_telemetry(
                    "llm_retry",
                    category="llm",
                    status="retrying",
                    correlation_id=correlation_id,
                    count_value=1,
                    metadata=retry_metadata,
                )
                log_event(
                    "llm_retry",
                    level="warning",
                    correlation_id=correlation_id,
                    status="retrying",
                    metadata=retry_metadata,
                )
                time.sleep(sleep_s)
                attempt += 1

        elapsed_ms = int((time.perf_counter() - started_at) * 1000)
        self._retries_by_correlation[correlation_id] = (
            self._retries_by_correlation.get(correlation_id, 0) + attempt
        )

        if response is None:
            error_message = self._error_summary(last_error) if last_error else "LLM call failed"
            self._settle_usage(
                reservation_id,
                model_name=request.model,
                input_tokens=0,
                output_tokens=0,
                request_type=request.request_type,
                cached_input_tokens=0,
                status="failure",
                correlation_id=correlation_id,
                error_message=error_message,
                latency_ms=elapsed_ms,
            )
            log_event(
                "llm_failed",
                level="error",
                correlation_id=correlation_id,
                status="failure",
                duration_ms=elapsed_ms,
                metadata={
                    "model": request.model,
                    "request_type": request.request_type,
                    "retries": attempt,
                    "error": error_message,
                },
            )
            self._last_call_retries = attempt
            if last_error is not None:
                raise last_error
            raise GeminiTransportError(error_message)

        usage = self._neutral_usage(getattr(response, "usage_metadata", None))
        if usage is not None:
            log_event(
                "llm_usage",
                correlation_id=correlation_id,
                status="success",
                duration_ms=elapsed_ms,
                metadata={
                    "model": request.model,
                    "request_type": request.request_type,
                    "input_tokens": usage.input_tokens,
                    "cached_tokens": usage.cached_input_tokens,
                    "output_tokens": usage.output_tokens,
                    "retries": attempt,
                },
            )
            self._settle_usage(
                reservation_id,
                model_name=request.model,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                request_type=request.request_type,
                cached_input_tokens=usage.cached_input_tokens,
                total_tokens=usage.total_tokens,
                status="success",
                correlation_id=correlation_id,
                latency_ms=elapsed_ms,
            )
        else:
            self._settle_usage(
                reservation_id,
                model_name=request.model,
                input_tokens=0,
                output_tokens=0,
                request_type=request.request_type,
                status="usage_unavailable",
                correlation_id=correlation_id,
                latency_ms=elapsed_ms,
                error_message="Provider omitted usage metadata; cost remains a reservation estimate",
            )
        self._last_call_retries = attempt

        provider_request_id = getattr(response, "response_id", None)
        if not isinstance(provider_request_id, str):
            provider_request_id = None
        return StructuredGenerationResult(
            text=getattr(response, "text", "") or "",
            usage=usage,
            provider_request_id=provider_request_id,
            model=request.model,
            latency_ms=elapsed_ms,
        )


__all__ = ["GeminiTransport"]

"""Gemini adapter for extraction structured generation and context lifecycle.

All Gemini SDK request/response objects are deliberately confined to this
module.  Extraction orchestration receives only the neutral contracts from
``policyextract.providers.base`` and opaque references for uploaded documents and
caches.

Budget and usage go through a ``UsageMeter`` (``policyextract.hooks``); the provider
keeps no records of its own. ``google-genai`` is an optional dependency (the
``gemini`` extra): importing this module without it raises ``ModuleNotFoundError``,
and ``policyextract.providers`` never imports this module.
"""

from __future__ import annotations

import base64
import math
import os
import tempfile
import threading
import time
import uuid
from collections.abc import Mapping
from typing import Any

try:
    from google import genai
    from google.genai import types
except ImportError as exc:
    raise ModuleNotFoundError(
        "policyextract.providers.gemini needs the google-genai package (the 'gemini' extra)",
        name=exc.name or "google.genai",
    ) from exc

from policyextract._logging import log_event, logger
from policyextract._redaction import error_summary
from policyextract._util.ids import new_correlation_id
from policyextract.config import ExtractorConfig
from policyextract.errors import ProviderBudgetExceeded
from policyextract.hooks import UnlimitedUsageMeter, UsageMeter
from policyextract.providers.base import (
    ChoiceAnswer,
    DecisionRequest,
    DecisionResult,
    DocumentReference,
    OpaqueDocumentReference,
    StructuredGenerationRequest,
    StructuredGenerationResult,
    TokenUsage,
)

SYSTEM_INSTRUCTION = "You are an expert insurance underwriter and data extraction specialist."

_DEFAULT_CONFIG = ExtractorConfig()

_DELETE_MAX_RETRIES = 2
_DELETE_RETRY_BACKOFF_SECONDS = 0.5

# The API accepts 50 MB of PDF in a request, base64 included in the 100 MB request cap.
# Larger documents go through the Files API.
INLINE_DOCUMENT_MAX_BYTES = 20 * 1024 * 1024

# A decision answers in about a second and its caller has a fallback, so a stalled
# one is abandoned long before the extraction deadline.
_DECISION_TIMEOUT_SECONDS = 10.0

_API_VERSION = "v1beta"

_SDK_TYPES_LOCK = threading.Lock()
_sdk_types_built = False


def _build_sdk_types() -> None:
    """Build the schema of every google-genai type once per process, under a lock.

    The SDK defers each pydantic type's schema to its first use, and two threads that
    build the same one at once can fail with ``AttributeError`` (no
    ``__pydantic_core_schema__``). Building them all before the first client or request
    lets threads share a provider from its first call. It is best effort: a type that
    cannot be built now is left to build on first use, as before.
    """
    global _sdk_types_built
    if _sdk_types_built:
        return
    with _SDK_TYPES_LOCK:
        if _sdk_types_built:
            return
        for value in list(vars(types).values()):
            if isinstance(value, type) and getattr(value, "__pydantic_complete__", True) is False:
                try:
                    value.model_rebuild(raise_errors=False)
                except Exception as exc:
                    logger.debug(
                        "gemini.sdk_type_build_deferred type=%s error_class=%s",
                        value.__name__,
                        type(exc).__name__,
                    )
        _sdk_types_built = True


class GeminiTransportError(ProviderBudgetExceeded):
    """A Gemini request was refused by the budget guard or ran out of retries.

    The name is the application adapter's: run records and job logs store the class
    name, so it stays ``GeminiTransportError``.
    """


class GeminiProvider:
    """Translate the neutral extraction boundary to the Gemini SDK.

    ``client`` is an injection seam for offline tests.  Production callers
    provide ``api_key`` and the adapter constructs the SDK client itself.
    Native file objects remain in an adapter-owned map and are addressed by
    opaque references everywhere else in the extraction runtime.

    ``usage_meter`` reserves budget before each call and settles or releases it
    after; it defaults to ``UnlimitedUsageMeter``. A refused call is reported to the
    meter's ``refused`` when it has one. ``daily_budget_usd`` is only the amount the
    budget-refusal message and event report.

    With ``inline_documents`` a PDF up to ``INLINE_DOCUMENT_MAX_BYTES`` is sent inside
    each request instead of through the Files API. That saves the upload and delete
    round trips and leaves no remote file to clean up.

    One provider may be shared across threads: the SDK's types are built once before
    the first client or request, the per-correlation retry totals are guarded by a
    lock, and ``last_call_retries`` reports the most recent call made by the calling
    thread.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        usage_meter: UsageMeter | None = None,
        request_timeout_seconds: float = _DEFAULT_CONFIG.request_timeout_seconds,
        max_output_tokens: int = _DEFAULT_CONFIG.max_output_tokens,
        client=None,
        daily_budget_usd: float | None = None,
        inline_documents: bool = False,
    ):
        # The SDK reads a zero timeout as "no deadline", so a value that rounds to
        # 0 ms (or is negative, NaN or infinite) is refused rather than sent.
        if not math.isfinite(request_timeout_seconds) or int(request_timeout_seconds * 1000) < 1:
            raise ValueError("request_timeout_seconds must be finite and at least 0.001")
        _build_sdk_types()
        if client is None:
            if api_key is None:
                raise TypeError("api_key is required when client is not injected")
            # Every upload/generate/delete call inherits this deadline, so a
            # stalled provider cannot hold a worker past the task time limit.
            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(
                    # google-genai 3 moved its default to v1. Extraction was measured on
                    # v1beta, and only v1beta serves decisions.
                    api_version=_API_VERSION,
                    timeout=int(request_timeout_seconds * 1000),
                    # This adapter owns retries. Unset, the SDK makes one attempt at
                    # generate_content but up to five at decisions.create.
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )

        self._client = client
        self._usage_meter = usage_meter if usage_meter is not None else UnlimitedUsageMeter()
        self._max_output_tokens = max_output_tokens
        self._daily_budget_usd = daily_budget_usd
        self._decision_timeout_seconds = min(request_timeout_seconds, _DECISION_TIMEOUT_SECONDS)
        self._inline_documents = inline_documents
        # A token maps to an SDK file, or to the PDF bytes of an inline document.
        self._documents: dict[str, Any] = {}
        self._call_state = threading.local()
        self._retries_lock = threading.Lock()
        self._retries_by_correlation: dict[str, int] = {}

    def retries_for(self, correlation_id: str) -> int:
        """Return retries across every provider call belonging to one run."""
        with self._retries_lock:
            return self._retries_by_correlation.get(correlation_id, 0)

    def last_call_retries(self) -> int:
        """Return the retry count for this thread's most recent provider call."""
        return getattr(self._call_state, "retries", 0)

    def _budget_refusal_message(self) -> str:
        if self._daily_budget_usd is None:
            return "STOPS: API Daily Quota Exceeded. Processing halted to prevent billing."
        return (
            f"STOPS: API Daily Quota Exceeded (${self._daily_budget_usd}). "
            "Processing halted to prevent billing."
        )

    def _record_telemetry(self, event_name: str, **kwargs) -> None:
        """Record a counted retry event; the library records nothing.

        A host overrides this to keep the event (the application writes it to
        ``app_events``). It is best effort and must not raise.
        """
        return

    @staticmethod
    def _new_reference(prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex}"

    def upload_document(self, file_bytes: bytes) -> OpaqueDocumentReference:
        """Hold the PDF for this run's requests and return an opaque reference to it.

        An inline document stays in this process; any other is uploaded.
        """
        if self._inline_documents and len(file_bytes) <= INLINE_DOCUMENT_MAX_BYTES:
            reference = OpaqueDocumentReference(self._new_reference("document"))
            self._documents[reference.token] = bytes(file_bytes)
            return reference
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            tmp.write(file_bytes)
            tmp_path = tmp.name
        try:
            uploaded_file = self._client.files.upload(file=tmp_path)
        finally:
            os.remove(tmp_path)

        reference = OpaqueDocumentReference(self._new_reference("document"))
        self._documents[reference.token] = uploaded_file
        return reference

    def delete_document(self, document: DocumentReference) -> None:
        """Delete a temporary remote file, then discard its adapter reference.

        The reference is dropped only after the provider confirms deletion so a
        failed cleanup keeps the file id available for a later sweep. Retryable
        provider errors get two more attempts with a short backoff.
        """
        sdk_file = self._documents.get(document.token)
        if sdk_file is None:
            return
        if isinstance(sdk_file, bytes):
            self._documents.pop(document.token, None)
            return
        attempt = 0
        while True:
            try:
                self._client.files.delete(name=sdk_file.name)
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
        sdk_file = self._documents.get(document.token)
        if sdk_file is None or isinstance(sdk_file, bytes):
            return None
        name = getattr(sdk_file, "name", None)
        return str(name)[:120] if name else None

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
            return {key: GeminiProvider._thaw(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [GeminiProvider._thaw(item) for item in value]
        if isinstance(value, (frozenset, set)):
            return [GeminiProvider._thaw(item) for item in value]
        return value

    def _sdk_request_parts(
        self, request: StructuredGenerationRequest
    ) -> tuple[list[Any], types.GenerateContentConfig]:
        config = types.GenerateContentConfig(
            response_mime_type=request.response_mime_type,
            response_schema=self._thaw(request.response_schema),
            thinking_config=types.ThinkingConfig(thinking_level=request.thinking_level),
            max_output_tokens=self._max_output_tokens,
        )
        # The baseline deliberately forces deterministic generation in the
        # adapter, regardless of any caller-facing request construction.
        config.temperature = 0.0
        # Same instruction the former per-document context cache carried, so
        # removing that cache does not change what the model is told.
        config.system_instruction = SYSTEM_INSTRUCTION

        contents: list[Any] = []
        if request.document is not None:
            document = self._documents[request.document.token]
            if isinstance(document, bytes):
                document = types.Part.from_bytes(data=document, mime_type="application/pdf")
            contents.append(document)
        contents.append(request.prompt)
        return contents, config

    @staticmethod
    def _neutral_usage(usage_metadata: Any) -> TokenUsage | None:
        if not usage_metadata:
            return None
        return TokenUsage(
            input_tokens=getattr(usage_metadata, "prompt_token_count", 0) or 0,
            cached_input_tokens=getattr(usage_metadata, "cached_content_token_count", 0) or 0,
            output_tokens=getattr(usage_metadata, "candidates_token_count", 0) or 0,
            total_tokens=getattr(usage_metadata, "total_token_count", 0) or 0,
        )

    def _reserve(self, model: str, request_type: str, correlation_id: str) -> object:
        """Reserve budget for one call, or report the refusal and raise."""
        # Check-and-reserve in one transaction so concurrent workers cannot all
        # pass the budget check; the provider call itself runs with no
        # accounting transaction open.
        reservation_id = self._usage_meter.reserve(
            model=model,
            request_type=request_type,
            correlation_id=correlation_id,
        )
        if reservation_id is None:
            message = self._budget_refusal_message()
            # ``refused`` arrived with Milestone 3c; a meter written to the earlier
            # four-method protocol still refuses, it just gets no report.
            refused = getattr(self._usage_meter, "refused", None)
            if refused is not None:
                refused(
                    model=model,
                    request_type=request_type,
                    correlation_id=correlation_id,
                    message=message,
                )
            log_event(
                "llm_budget_blocked",
                level="warning",
                correlation_id=correlation_id,
                status="budget_blocked",
                metadata={
                    "model": model,
                    "request_type": request_type,
                    "budget": self._daily_budget_usd,
                },
                message=message,
            )
            raise GeminiTransportError(message)
        return reservation_id

    def generate_structured(
        self, request: StructuredGenerationRequest
    ) -> StructuredGenerationResult:
        """Execute one neutral request while preserving baseline accounting."""
        correlation_id = request.correlation_id or new_correlation_id("llm")
        reservation_id = self._reserve(request.model, request.request_type, correlation_id)

        try:
            contents, config = self._sdk_request_parts(request)
        except Exception:
            # Nothing was sent to the provider; give the budget back.
            self._usage_meter.release(reservation_id)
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
        with self._retries_lock:
            self._retries_by_correlation[correlation_id] = (
                self._retries_by_correlation.get(correlation_id, 0) + attempt
            )

        if response is None:
            error_message = self._error_summary(last_error) if last_error else "LLM call failed"
            self._usage_meter.settle(
                reservation_id,
                model=request.model,
                usage=None,
                request_type=request.request_type,
                correlation_id=correlation_id,
                status="failure",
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
            self._call_state.retries = attempt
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
            self._usage_meter.settle(
                reservation_id,
                model=request.model,
                usage=usage,
                request_type=request.request_type,
                correlation_id=correlation_id,
                status="success",
                latency_ms=elapsed_ms,
            )
        else:
            # No usage metadata means no cost can be attributed; the baseline
            # recorded nothing for such calls, so the reservation is released.
            self._usage_meter.release(reservation_id)
        self._call_state.retries = attempt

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

    def _decision_body(self, request: DecisionRequest) -> dict[str, Any]:
        document = self._documents[request.document.token]
        block: dict[str, Any] = {"type": "document", "mime_type": "application/pdf"}
        if isinstance(document, bytes):
            block["data"] = base64.b64encode(document).decode("ascii")
        else:
            block["uri"] = document.uri
        if request.last_page is not None:
            # Setting ``processing`` alone would drop the text layer, so name both.
            block["processing"] = {
                "page_options": {
                    "start_page": 1,
                    "end_page": request.last_page,
                    "content_layers": ["page_image", "page_text"],
                }
            }
        return {
            "model": request.model,
            "input": [block],
            "questions": {
                key: {
                    "type": "choice",
                    "instructions": question.instructions,
                    "criteria": dict(question.options),
                }
                for key, question in request.questions.items()
            },
        }

    def decide(self, request: DecisionRequest) -> DecisionResult:
        """Answer closed questions with the Decisions API, in one attempt.

        There is no retry: every caller has another way to get its answer, which
        costs less time than waiting for a second attempt.
        """
        correlation_id = request.correlation_id or new_correlation_id("llm")
        self._call_state.retries = 0
        reservation_id = self._reserve(request.model, request.request_type, correlation_id)
        try:
            body = self._decision_body(request)
        except Exception:
            # Nothing was sent to the provider; give the budget back.
            self._usage_meter.release(reservation_id)
            raise
        started_at = time.perf_counter()
        try:
            response = self._client.decisions.create(
                **body,
                # Named here too: an injected client may default to v1, which answers 404.
                api_version=_API_VERSION,
                timeout=self._decision_timeout_seconds,
            )
            answers = {
                key: ChoiceAnswer(
                    choice=response.answers[key].choice,
                    confidence=float(response.answers[key].confidence),
                )
                for key in request.questions
            }
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - started_at) * 1000)
            self._usage_meter.settle(
                reservation_id,
                model=request.model,
                usage=None,
                request_type=request.request_type,
                correlation_id=correlation_id,
                status="failure",
                error_message=self._error_summary(exc),
                latency_ms=elapsed_ms,
            )
            raise
        elapsed_ms = int((time.perf_counter() - started_at) * 1000)
        counted = getattr(response, "usage", None)
        input_tokens = getattr(counted, "total_input_tokens", 0) or 0
        usage = TokenUsage(input_tokens=input_tokens, total_tokens=input_tokens)
        self._usage_meter.settle(
            reservation_id,
            model=request.model,
            usage=usage,
            request_type=request.request_type,
            correlation_id=correlation_id,
            status="success",
            latency_ms=elapsed_ms,
        )
        log_event(
            "llm_usage",
            correlation_id=correlation_id,
            status="success",
            duration_ms=elapsed_ms,
            metadata={
                "model": request.model,
                "request_type": request.request_type,
                "input_tokens": usage.input_tokens,
                "cached_tokens": 0,
                "output_tokens": 0,
                "retries": 0,
            },
        )
        return DecisionResult(
            answers=answers, usage=usage, model=request.model, latency_ms=elapsed_ms
        )


__all__ = ["SYSTEM_INSTRUCTION", "GeminiProvider", "GeminiTransportError"]

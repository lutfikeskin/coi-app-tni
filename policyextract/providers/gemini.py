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
import io
import math
import random
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any

try:
    from google import genai
    from google.genai import errors as genai_errors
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
from policyextract.contract import SYSTEM_INSTRUCTION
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

_DEFAULT_CONFIG = ExtractorConfig()

_DELETE_MAX_RETRIES = 2
_DELETE_RETRY_BACKOFF_SECONDS = 0.5

# The API accepts 50 MB of PDF in a request, base64 included in the 100 MB request cap.
# Larger documents go through the Files API.
INLINE_DOCUMENT_MAX_BYTES = 20 * 1024 * 1024

# A decision answers in about a second and its caller has a fallback, so a stalled
# one is abandoned long before the extraction deadline.
# Note: ``types.HttpOptions(timeout=...)`` is in milliseconds, whereas
# ``client.decisions.create(timeout=...)`` takes seconds (Stainless/httpx signature).
_DECISION_TIMEOUT_SECONDS = 10.0

_API_VERSION = "v1beta"
_RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
_UPLOAD_MAX_RETRIES = 2
_MAX_RETRIES_BY_CORRELATION = 10_000

_SDK_TYPES_LOCK = threading.Lock()
_sdk_types_built = False
_INVALID_COUNT = object()


def _optional_nonnegative_int(source: Any, attr: str) -> int | None | object:
    """Return a non-negative integer count, None when absent, or ``_INVALID_COUNT``."""
    raw = getattr(source, attr, None)
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return _INVALID_COUNT
    return raw


def _extract_usable_usage(usage_metadata: Any) -> TokenUsage | None:
    """Return neutral usage only when ``generate_content`` billable counts are present.

    ``google.genai.types.GenerateContentResponseUsageMetadata()`` is a truthy Pydantic
    model even when every count field is ``None``. Coercing missing counts to 0 would
    settle a billable call at ``$0`` and erase its budget reservation, so absent,
    empty, partial, negative, or inconsistent metadata returns ``None`` and settles as
    ``usage_unavailable``.

    Per ``GenerateContentResponseUsageMetadata``, ``prompt_token_count`` includes
    ``cached_content_token_count`` and ``total_token_count`` is the sum of
    ``prompt_token_count``, ``candidates_token_count``, ``tool_use_prompt_token_count``,
    and ``thoughts_token_count``.
    """
    if usage_metadata is None:
        return None

    prompt = _optional_nonnegative_int(usage_metadata, "prompt_token_count")
    cached = _optional_nonnegative_int(usage_metadata, "cached_content_token_count")
    candidates = _optional_nonnegative_int(usage_metadata, "candidates_token_count")
    thoughts = _optional_nonnegative_int(usage_metadata, "thoughts_token_count")
    tool_use = _optional_nonnegative_int(usage_metadata, "tool_use_prompt_token_count")
    total = _optional_nonnegative_int(usage_metadata, "total_token_count")

    if _INVALID_COUNT in (prompt, cached, candidates, thoughts, tool_use, total):
        return None

    if not prompt or (candidates is None and thoughts is None):
        return None

    input_tokens = int(prompt)
    cached_input_tokens = 0 if cached is None else int(cached)
    output_tokens = 0 if candidates is None else int(candidates)
    thoughts_tokens = 0 if thoughts is None else int(thoughts)
    tool_use_tokens = 0 if tool_use is None else int(tool_use)

    # Cached tokens are a subset of prompt tokens; never settle impossible counts.
    if cached_input_tokens > input_tokens:
        return None

    # Neutral TokenUsage does not bill tool_use_prompt_token_count separately;
    # fail closed to usage_unavailable rather than under-billing it.
    if tool_use_tokens > 0:
        return None

    component_sum = input_tokens + output_tokens + thoughts_tokens

    # Reject zeroed metadata (including positive total_token_count with zero components).
    if component_sum == 0:
        return None

    # Reconcile reported total_token_count against accounted billable components.
    if total is not None and int(total) != component_sum:
        return None

    return TokenUsage(
        input_tokens=input_tokens,
        cached_input_tokens=cached_input_tokens,
        output_tokens=output_tokens,
        total_tokens=component_sum,
        thoughts_tokens=thoughts_tokens,
    )


def _extract_usable_decision_usage(usage_metadata: Any) -> TokenUsage | None:
    """Return neutral usage only when ``decisions.create`` reports a usable input count.

    Decision models bill on input tokens (0 output tokens) and return a truthy SDK
    ``Usage`` model whose fields all default to ``None``. Absent, empty, zero,
    negative, or inconsistent metadata returns ``None`` so the call settles as
    ``usage_unavailable`` and retains its budget reservation.
    """
    if usage_metadata is None:
        return None

    input_count = _optional_nonnegative_int(usage_metadata, "total_input_tokens")
    cached_count = _optional_nonnegative_int(usage_metadata, "total_cached_tokens")
    output_count = _optional_nonnegative_int(usage_metadata, "total_output_tokens")
    thoughts_count = _optional_nonnegative_int(usage_metadata, "total_thought_tokens")
    tool_use_count = _optional_nonnegative_int(usage_metadata, "total_tool_use_tokens")
    total_count = _optional_nonnegative_int(usage_metadata, "total_tokens")

    if _INVALID_COUNT in (
        input_count,
        cached_count,
        output_count,
        thoughts_count,
        tool_use_count,
        total_count,
    ):
        return None

    if input_count is None or int(input_count) == 0:
        return None

    input_tokens = int(input_count)
    cached_input_tokens = 0 if cached_count is None else int(cached_count)
    output_tokens = 0 if output_count is None else int(output_count)
    thoughts_tokens = 0 if thoughts_count is None else int(thoughts_count)
    tool_use_tokens = 0 if tool_use_count is None else int(tool_use_count)

    if cached_input_tokens > input_tokens:
        return None
    if tool_use_tokens > 0:
        return None

    component_sum = input_tokens + output_tokens + thoughts_tokens
    if total_count is not None and int(total_count) != component_sum:
        return None

    return TokenUsage(
        input_tokens=input_tokens,
        cached_input_tokens=cached_input_tokens,
        output_tokens=output_tokens,
        total_tokens=component_sum,
        thoughts_tokens=thoughts_tokens,
    )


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
        self._retries_by_correlation: OrderedDict[str, int] = OrderedDict()

    def _record_correlation_retries(self, correlation_id: str, attempt: int) -> None:
        with self._retries_lock:
            retries = self._retries_by_correlation
            retries[correlation_id] = retries.get(correlation_id, 0) + attempt
            # Preserve dict-subclass compatibility for concurrency test doubles.
            if isinstance(retries, OrderedDict):
                retries.move_to_end(correlation_id)
                while len(retries) > _MAX_RETRIES_BY_CORRELATION:
                    retries.popitem(last=False)
            else:
                while len(retries) > _MAX_RETRIES_BY_CORRELATION:
                    retries.pop(next(iter(retries)), None)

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

    provider_name = "gemini"

    def upload_document(self, file_bytes: bytes) -> OpaqueDocumentReference:
        """Hold the PDF for this run's requests and return an opaque reference to it.

        An inline document stays in this process; any other is uploaded directly
        from memory via ``io.BytesIO`` with retry/backoff (no temp file on disk).
        """
        if self._inline_documents and len(file_bytes) <= INLINE_DOCUMENT_MAX_BYTES:
            reference = OpaqueDocumentReference(self._new_reference("document"))
            self._documents[reference.token] = bytes(file_bytes)
            return reference

        upload_config = types.UploadFileConfig(mime_type="application/pdf")
        attempt = 0
        while True:
            try:
                uploaded_file = self._client.files.upload(
                    file=io.BytesIO(file_bytes),
                    config=upload_config,
                )
                break
            except Exception as exc:
                if attempt >= _UPLOAD_MAX_RETRIES or not self._is_retryable_error(exc):
                    raise
                sleep_s = self._retry_backoff_seconds(attempt)
                retry_metadata = {
                    "request_type": "file_upload",
                    "attempt": attempt + 1,
                    "error_class": type(exc).__name__,
                }
                self._record_telemetry(
                    "llm_retry",
                    category="llm",
                    status="retrying",
                    count_value=1,
                    metadata=retry_metadata,
                )
                log_event(
                    "llm_retry",
                    level="warning",
                    status="retrying",
                    metadata=retry_metadata,
                )
                time.sleep(sleep_s)
                attempt += 1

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

    @staticmethod
    def _retry_backoff_seconds(attempt: int) -> float:
        """Exponential backoff with bounded positive jitter in [0, 0.5 * base_delay]."""
        base_delay = 1.5**attempt
        return base_delay + random.uniform(0.0, base_delay * 0.5)

    def _is_retryable_error(self, exc: Exception) -> bool:
        if isinstance(exc, genai_errors.APIError):
            code = getattr(exc, "code", None)
            if code in _RETRYABLE_STATUS_CODES:
                return True
            if isinstance(code, int) and 400 <= code < 500:
                return False

        # google-genai 3.x uses httpx2 (and older stacks httpx); inspect MRO so
        # this module keeps google.genai as its sole third-party import.
        for base in type(exc).__mro__:
            if base.__name__ == "TransportError" and (
                base.__module__ in {"httpx", "httpx2"}
                or base.__module__.startswith(("httpx.", "httpx2."))
            ):
                return True

        if isinstance(exc, (TimeoutError, ConnectionError)):
            return True

        # Fallback for wrapped or synthetic errors: match class name and message.
        msg = f"{type(exc).__name__} {exc}".lower()
        markers = (
            "408",
            "429",
            "rate limit",
            "resource exhausted",
            "timeout",
            "timed out",
            "temporarily unavailable",
            "internal error",
            "500",
            "502",
            "503",
            "504",
        )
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
    def _extract_usable_usage(usage_metadata: Any) -> TokenUsage | None:
        return _extract_usable_usage(usage_metadata)

    @staticmethod
    def _extract_usable_decision_usage(usage_metadata: Any) -> TokenUsage | None:
        return _extract_usable_decision_usage(usage_metadata)

    @staticmethod
    def _neutral_usage(usage_metadata: Any) -> TokenUsage | None:
        return _extract_usable_usage(usage_metadata)

    @staticmethod
    def _reason_name(value: Any) -> str | None:
        if value is None:
            return None
        name = getattr(value, "name", None)
        if isinstance(name, str) and name.strip():
            return name.strip().upper()
        if isinstance(value, str) and value.strip():
            return value.strip().upper()
        return None

    @classmethod
    def _extract_response_metadata(cls, response: Any) -> tuple[str | None, str | None, str | None]:
        """Extract provider-neutral finish_reason, block_reason, and model_version."""
        finish_reason = None
        candidates = getattr(response, "candidates", None)
        if isinstance(candidates, (list, tuple)) and candidates:
            finish_reason = cls._reason_name(getattr(candidates[0], "finish_reason", None))

        prompt_feedback = getattr(response, "prompt_feedback", None)
        block_reason = cls._reason_name(getattr(prompt_feedback, "block_reason", None))
        if block_reason == "BLOCKED_REASON_UNSPECIFIED":
            block_reason = None

        raw_model_version = getattr(response, "model_version", None)
        model_version = (
            raw_model_version.strip()
            if isinstance(raw_model_version, str) and raw_model_version.strip()
            else None
        )
        return finish_reason, block_reason, model_version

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
                sleep_s = self._retry_backoff_seconds(attempt)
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
        self._record_correlation_retries(correlation_id, attempt)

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

        usage = self._extract_usable_usage(getattr(response, "usage_metadata", None))
        response_text = getattr(response, "text", "") or ""
        if response_text and usage is not None and usage.output_tokens == 0:
            # A nonempty structured answer cannot have zero billed output.
            usage = None
        finish_reason, block_reason, model_version = self._extract_response_metadata(response)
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
                    "thoughts_tokens": usage.thoughts_tokens,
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
            # A billable call returned a response without usage_metadata; keep the
            # reserved cost instead of releasing to $0.
            log_event(
                "llm_usage",
                level="warning",
                correlation_id=correlation_id,
                status="usage_unavailable",
                duration_ms=elapsed_ms,
                metadata={
                    "model": request.model,
                    "request_type": request.request_type,
                    "retries": attempt,
                },
            )
            self._usage_meter.settle(
                reservation_id,
                model=request.model,
                usage=None,
                request_type=request.request_type,
                correlation_id=correlation_id,
                status="usage_unavailable",
                latency_ms=elapsed_ms,
            )
        self._call_state.retries = attempt

        provider_request_id = getattr(response, "response_id", None)
        if not isinstance(provider_request_id, str):
            provider_request_id = None
        return StructuredGenerationResult(
            text=response_text,
            usage=usage,
            provider_request_id=provider_request_id,
            model=request.model,
            latency_ms=elapsed_ms,
            finish_reason=finish_reason,
            block_reason=block_reason,
            model_version=model_version,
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
                # decisions.create takes timeout in seconds (unlike HttpOptions.timeout in ms).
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
        usage = self._extract_usable_decision_usage(getattr(response, "usage", None))
        settle_status = "success" if usage is not None else "usage_unavailable"
        self._usage_meter.settle(
            reservation_id,
            model=request.model,
            usage=usage,
            request_type=request.request_type,
            correlation_id=correlation_id,
            status=settle_status,
            latency_ms=elapsed_ms,
        )
        log_event(
            "llm_usage",
            level="info" if settle_status == "success" else "warning",
            correlation_id=correlation_id,
            status=settle_status,
            duration_ms=elapsed_ms,
            metadata={
                "model": request.model,
                "request_type": request.request_type,
                "input_tokens": usage.input_tokens if usage is not None else 0,
                "cached_tokens": usage.cached_input_tokens if usage is not None else 0,
                "output_tokens": usage.output_tokens if usage is not None else 0,
                "thoughts_tokens": usage.thoughts_tokens if usage is not None else 0,
                "retries": 0,
            },
        )
        return DecisionResult(
            answers=answers, usage=usage, model=request.model, latency_ms=elapsed_ms
        )


__all__ = ["SYSTEM_INSTRUCTION", "GeminiProvider", "GeminiTransportError"]

"""``Extractor``: the public entry point that runs the extraction pipeline.

``Extractor.extract`` runs ``policyextract.pipeline.runner.ExtractionPipeline``
unchanged and turns its ``(data, usage, error)`` return into an ``ExtractionResult``
or a library error. Each call builds its own pipeline, provider wrapper and run
record, so an ``Extractor`` holds only what the caller gave it and one instance may
serve concurrent calls from several threads. The provider, usage meter, observer and
cache it was given are shared by those calls and must be thread-safe themselves
(``GeminiProvider``, ``UnlimitedUsageMeter``, ``InMemoryBudgetMeter``,
``NullObserver`` and ``FileResultCache`` are).

Failure mapping. The runner reports failures as strings; ``extract`` raises a library
error instead, whose ``str()`` is exactly the runner's string, except for the
outcomes that are expected for some documents, which return a result with
``extractable=False`` and ``disposition=REVIEW``:

============================================  =========================================
runner ``error`` (or data)                    ``extract`` outcome
============================================  =========================================
"Invalid policy type"                         raises ``InvalidRequestError``
"Invalid document type"                       raises ``InvalidRequestError``
"The PDF has no readable pages."              raises ``UnsupportedMediaError``
"The PDF could not be parsed."                raises ``UnsupportedMediaError``
"Encrypted PDFs are not accepted."            raises ``UnsupportedMediaError``
"This PDF contains N pages. The maximum ..."  raises ``PageLimitExceeded``
``UNSAFE_PDF_MESSAGE``                        raises ``UnsafePdfError``
"Extraction Error: <class>[ <code>]"          raises ``ProviderBudgetExceeded`` when the
                                              provider raised a ``ProviderBudgetExceeded``
                                              (``GeminiTransportError``), ``ProviderError``
                                              for any other provider exception, else
                                              ``ExtractionError``; the original exception
                                              is ``__cause__`` when the provider raised it
"Extraction Parse Error"                      REVIEW, reason ``EXTRACTION_PARSE_ERROR``
"Unknown Policy Type"                         REVIEW, reason ``UNKNOWN_POLICY_TYPE``
no error, data ``extractable: False``         REVIEW, reason ``NON_EXTRACTABLE``
(a quote, or another skipped document type)   (payload is the runner's data)
any other string                              raises ``ExtractionError``
============================================  =========================================

Exceptions the runner raises instead of returning (the configured ``reraise``
types, an observer that fails in ``run_started``, ``OSError`` when the PDF reader
cannot start) propagate unchanged.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from policyextract._redaction import error_summary
from policyextract.config import ExtractorConfig
from policyextract.errors import (
    ExtractionError,
    InvalidRequestError,
    PageLimitExceeded,
    ProviderBudgetExceeded,
    ProviderError,
    UnsafePdfError,
    UnsupportedMediaError,
)
from policyextract.hooks import ResultCache, RunObserver, UsageMeter
from policyextract.pdf.sandbox import UNSAFE_PDF_MESSAGE
from policyextract.pipeline.runner import ExtractionPipeline
from policyextract.providers.base import (
    ExtractionProvider,
    OpaqueDocumentReference,
    StructuredGenerationRequest,
    StructuredGenerationResult,
)
from policyextract.result import (
    EXTRACTION_PARSE_ERROR_REASON_CODE,
    NON_EXTRACTABLE_REASON_CODE,
    OUTPUT_TRUNCATED_REASON_CODE,
    PROVIDER_REFUSED_REASON_CODE,
    UNKNOWN_POLICY_TYPE_REASON_CODE,
    Disposition,
    ExtractionResult,
    Finding,
    RoutingInfo,
    Usage,
    contract_identity,
    policy_from_payload,
    product_data_from_payload,
)
from policyextract.taxonomy import DOCUMENT_TYPES
from policyextract.validation import (
    VALIDATION_METADATA_MALFORMED_REASON_CODE,
    VALIDATION_METADATA_UNAVAILABLE_REASON_CODE,
    derive_system_review_from_payload,
)

__all__ = ["Extractor", "PipelineOutcome", "classify_pipeline_error"]

# --- the runner's error strings -----------------------------------------------------

INVALID_POLICY_TYPE_ERROR = "Invalid policy type"
INVALID_DOCUMENT_TYPE_ERROR = "Invalid document type"
PARSE_ERROR = "Extraction Parse Error"
UNKNOWN_POLICY_TYPE_ERROR = "Unknown Policy Type"
OUTPUT_TRUNCATED_ERROR = "Extraction Output Truncated"
PROVIDER_REFUSED_ERROR = "Extraction Refused by Provider"
EXCEPTION_ERROR_PREFIX = "Extraction Error: "
_MEDIA_ERRORS: Mapping[str, type[UnsupportedMediaError]] = {
    "The PDF has no readable pages.": UnsupportedMediaError,
    "The PDF could not be parsed.": UnsupportedMediaError,
    "Encrypted PDFs are not accepted.": UnsupportedMediaError,
    UNSAFE_PDF_MESSAGE: UnsafePdfError,
}
_PAGE_LIMIT_RE = re.compile(
    r"This PDF contains \d+ pages\. The maximum is \d+ pages\. Please upload the "
    r"declarations and relevant coverage schedules, including any endorsements that "
    r"change the limits\."
)
_REVIEW_ERRORS: Mapping[str, str] = {
    PARSE_ERROR: EXTRACTION_PARSE_ERROR_REASON_CODE,
    UNKNOWN_POLICY_TYPE_ERROR: UNKNOWN_POLICY_TYPE_REASON_CODE,
}
_BLOCK_ERRORS: Mapping[str, str] = {
    OUTPUT_TRUNCATED_ERROR: OUTPUT_TRUNCATED_REASON_CODE,
    PROVIDER_REFUSED_ERROR: PROVIDER_REFUSED_REASON_CODE,
}

_REASON_MESSAGES: Mapping[str, str] = {
    NON_EXTRACTABLE_REASON_CODE: "The document type is not extractable.",
    EXTRACTION_PARSE_ERROR_REASON_CODE: "The provider response could not be parsed.",
    UNKNOWN_POLICY_TYPE_REASON_CODE: "The policy type could not be determined.",
    OUTPUT_TRUNCATED_REASON_CODE: "The provider response was truncated before completion.",
    PROVIDER_REFUSED_REASON_CODE: "The provider refused to process the document.",
    VALIDATION_METADATA_UNAVAILABLE_REASON_CODE: (
        "The result carries no validation metadata; no product validator ran."
    ),
    VALIDATION_METADATA_MALFORMED_REASON_CODE: "The result's validation metadata is malformed.",
}


@dataclass(frozen=True)
class PipelineOutcome:
    """What one runner error string becomes: an error class, or a REVIEW reason code."""

    error_class: type[ExtractionError] | None = None
    reason_code: str | None = None


def classify_pipeline_error(error: str) -> PipelineOutcome:
    """Map one ``PipelineReturn.error`` string to its public outcome (table above).

    ``"Extraction Error: ..."`` maps to ``ExtractionError`` here; ``extract`` narrows
    it to ``ProviderError`` or ``ProviderBudgetExceeded`` when the provider raised.
    """
    if error in (INVALID_POLICY_TYPE_ERROR, INVALID_DOCUMENT_TYPE_ERROR):
        return PipelineOutcome(error_class=InvalidRequestError)
    if error in _MEDIA_ERRORS:
        return PipelineOutcome(error_class=_MEDIA_ERRORS[error])
    if _PAGE_LIMIT_RE.fullmatch(error):
        return PipelineOutcome(error_class=PageLimitExceeded)
    if error in _REVIEW_ERRORS:
        return PipelineOutcome(reason_code=_REVIEW_ERRORS[error])
    if error in _BLOCK_ERRORS:
        return PipelineOutcome(reason_code=_BLOCK_ERRORS[error])
    return PipelineOutcome(error_class=ExtractionError)


# --- per-call wrappers ----------------------------------------------------------------


@dataclass
class _CallRecord:
    """What one ``extract`` call learns while the runner runs; never shared."""

    ctx: Any = None
    routing_source: str | None = None
    # The classification routing chose, before the extraction model's own answer
    # replaces it: its policy type and its signals.
    routed_product: Any = None
    routed_signals: tuple[str, ...] = ()
    goal: str | None = None
    # The product source a cached result was stored with (see _record_cache).
    cached_product_source: str | None = None
    provider_calls: int = 0
    provider_exception: BaseException | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)


class _CallProvider:
    """Forwards to the caller's provider and records this call's requests.

    Every attribute the runner reads (``retries_for``, ``last_call_retries``,
    ``delete_document``, an optional ``provider_file_name``) is the provider's own;
    only ``upload_document``, ``generate_structured`` and an optional ``decide`` are
    observed. Retries are
    not counted here: the runner adds ``last_call_retries`` to its usage after each
    response it receives, and ``Usage.retries`` is that count. Reading the
    provider here as well would count a request refused before it reached the
    provider with the previous request's retries, and would call the provider's
    accounting methods more often than the runner does.
    """

    def __init__(self, provider: ExtractionProvider, record: _CallRecord):
        self._inner = provider
        self._record = record

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._inner, name)
        return self._counted(attribute) if name == "decide" else attribute

    def _counted(self, decide):
        """``decide`` is optional, so it is wrapped only when the provider has it."""

        def counted(request):
            with self._record.lock:
                self._record.provider_calls += 1
            try:
                return decide(request)
            except Exception as exc:
                self._record.provider_exception = exc
                raise

        return counted

    def upload_document(self, file_bytes: bytes) -> OpaqueDocumentReference:
        try:
            return self._inner.upload_document(file_bytes)
        except Exception as exc:
            self._record.provider_exception = exc
            raise

    def generate_structured(
        self, request: StructuredGenerationRequest
    ) -> StructuredGenerationResult:
        with self._record.lock:
            self._record.provider_calls += 1
        try:
            return self._inner.generate_structured(request)
        except Exception as exc:
            self._record.provider_exception = exc
            raise


def _record_steps(pipeline: Any, record: _CallRecord) -> None:
    """Make one call's runner record its run context and routing step in ``record``.

    The runner instance is built for this call only (``Extractor._new_pipeline``), so
    wrapping its bound ``_record_run_step`` touches nothing shared, and it works for a
    host's runner subclass as well as for the library runner.
    """
    record_run_step = pipeline._record_run_step

    def _recording(ctx, name, status, *, metadata=None, duration_ms=None):
        if record.ctx is None:
            record.ctx = ctx
        if name == "routing" and isinstance(metadata, Mapping):
            record.routing_source = metadata.get("routing_source")
            record.goal = metadata.get("goal")
            classification = getattr(ctx, "classification", None)
            if isinstance(classification, Mapping):
                record.routed_product = classification.get("policy_type")
                record.routed_signals = tuple(_signals(classification))
        return record_run_step(ctx, name, status, metadata=metadata, duration_ms=duration_ms)

    pipeline._record_run_step = _recording


# Stored beside a cached result, never in the payload: a cache hit runs no routing
# step, and the payload alone cannot tell a text-hint route from a classifier route.
_CACHED_PRODUCT_SOURCE_KEY = "_policyextract_product_source"


def _record_cache(pipeline: Any, record: _CallRecord, user_product: str | None) -> None:
    """Make one call's runner store and read the product source with a cached result.

    Only for the extractor's own ``cache``. The runner never sees the extra key: a
    write stores a copy of the result with it, and a read removes it before the
    runner gets the result. Wrapped like ``_record_steps``, on this call's runner.
    """
    cache_get = pipeline._cache_get
    cache_put = pipeline._cache_put

    def _get(cache, file_hash, scope):
        value = cache_get(cache, file_hash, scope)
        if isinstance(value, dict) and _CACHED_PRODUCT_SOURCE_KEY in value:
            value = dict(value)
            source = value.pop(_CACHED_PRODUCT_SOURCE_KEY)
            if source in _PRODUCT_SOURCES:
                record.cached_product_source = source
        return value

    def _put(cache, file_hash, scope, result):
        if isinstance(result, dict):
            classification = result.get("classification")
            if not isinstance(classification, Mapping):
                classification = {}
            source = _product_source(
                _signals(classification), classification.get("policy_type"), record, user_product
            )
            result = {**result, _CACHED_PRODUCT_SOURCE_KEY: source}
        return cache_put(cache, file_hash, scope, result)

    pipeline._cache_get = _get
    pipeline._cache_put = _put


# --- result building ------------------------------------------------------------------

_ROUTING_SOURCES = {"text_hints": "text_hint", "llm": "classifier", "decision": "classifier"}
_PRODUCT_SOURCES = frozenset({"user", "text_hint", "classifier", "fallback"})
# "Not given": the goal comes from the routing step, or from the document type.
_UNSET: Any = object()


def _is_set(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and value != "unknown"


def _goal_for_document_type(document_type: str) -> str | None:
    meta = DOCUMENT_TYPES.get(document_type, DOCUMENT_TYPES["unknown"])
    if meta.get("extractable") is False:
        return meta.get("extraction_goal")
    return meta.get("extraction_goal") or "full_policy"


def _signals(classification: Mapping[str, Any]) -> list[str]:
    return [signal for signal in classification.get("signals") or () if isinstance(signal, str)]


def _product_source(
    signals: list[str], product: Any, record: _CallRecord, user_product: str | None
) -> str:
    """Who named the product: the caller, the page text, the classifier, or nobody.

    ``fallback`` means none of the first three did: a scoped text hint filled an
    unset classifier answer, the caller passed an unset product ("unknown"), or the
    classifier said unknown and the product is the extraction model's own answer.
    """
    if _is_set(user_product):
        return "user"
    defaulted = "defaulted_unknown_policy_type"
    if user_product or defaulted in signals or defaulted in record.routed_signals:
        return "fallback"
    if record.routing_source is not None:
        if (
            record.routing_source == "llm"
            and not _is_set(record.routed_product)
            and _is_set(product)
        ):
            return "fallback"
        # "user_pinned" without a user product: the caller named the document type
        # and the early page text named the product.
        return _ROUTING_SOURCES.get(record.routing_source, "text_hint")
    if record.cached_product_source is not None:
        # A cache hit: no routing step ran; the source was stored with the result.
        return record.cached_product_source
    if "text_hint" in signals or any(signal.startswith("text_hint:") for signal in signals):
        # A cache entry stored without a source: the cached classification decides.
        return "text_hint"
    return "classifier"


def _routing_info(
    classification: Mapping[str, Any],
    payload: Mapping[str, Any],
    record: _CallRecord,
    *,
    user_product: str | None,
    goal: Any = _UNSET,
) -> RoutingInfo:
    signals = _signals(classification)
    product = classification.get("policy_type")
    document_type = classification.get("document_type") or payload.get("document_type")
    document_type = document_type if isinstance(document_type, str) and document_type else "unknown"
    source = _product_source(signals, product, record, user_product)

    audit = payload.get("extraction_audit")
    warnings = audit.get("classification_warnings") if isinstance(audit, Mapping) else None
    disagreement = (
        _is_set(classification.get("model_policy_type"))
        or any(signal.startswith("document_type_disagreement:") for signal in signals)
        or bool(warnings)
    )
    if goal is _UNSET:
        goal = record.goal if record.goal is not None else _goal_for_document_type(document_type)
    return RoutingInfo(
        product=product if _is_set(product) else None,
        document_type=document_type,
        goal=goal,
        product_source=source,
        classifier_disagreement=disagreement,
    )


def _nonnegative(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _usage(record: _CallRecord, latency_ms: int) -> Usage:
    metadata = getattr(record.ctx, "usage_metadata", None) or {}
    output_tokens = _nonnegative(metadata.get("output_tokens")) + _nonnegative(
        metadata.get("thoughts_tokens")
    )
    return Usage(
        provider_calls=record.provider_calls,
        input_tokens=_nonnegative(metadata.get("prompt_tokens")),
        output_tokens=output_tokens,
        cached_input_tokens=_nonnegative(metadata.get("cached_content_tokens")),
        # The runner's own count: last_call_retries after each response received.
        retries=_nonnegative(metadata.get("llm_retries")),
        latency_ms=max(0, latency_ms),
    )


def _system_finding(code: str, *, severity: str = "WARNING") -> Finding:
    return Finding(
        code=code,
        severity=severity,
        field_path=None,
        entity_key=None,
        message=_REASON_MESSAGES[code],
    )


def _validation_findings(payload: Mapping[str, Any]) -> tuple[Finding, ...]:
    """The validator findings the pipeline attached, in the order it stored them."""
    validation = payload.get("validation")
    rows = validation.get("findings") if isinstance(validation, Mapping) else None
    findings = []
    for row in rows or ():
        findings.append(
            Finding(
                code=str(row["code"]),
                severity=str(row["severity"]),
                field_path=row.get("field_path"),
                entity_key=row.get("entity_key"),
                message=str(row.get("message") or ""),
            )
        )
    return tuple(findings)


def _disposition_and_findings(
    payload: Mapping[str, Any],
) -> tuple[Disposition, tuple[Finding, ...]]:
    review = derive_system_review_from_payload(payload)
    system_codes = [
        code
        for code in review.reason_codes
        if code
        in (VALIDATION_METADATA_UNAVAILABLE_REASON_CODE, VALIDATION_METADATA_MALFORMED_REASON_CODE)
    ]
    if system_codes:
        # Missing or malformed metadata: its findings, if any, are not trusted.
        return Disposition(review.disposition), tuple(_system_finding(c) for c in system_codes)
    return Disposition(review.disposition), _validation_findings(payload)


# --- the public entry point -----------------------------------------------------------


class Extractor:
    """Extracts insurance documents with one provider and one set of host hooks.

    ``provider`` implements ``policyextract.providers.ExtractionProvider`` (for
    example ``policyextract.providers.gemini.GeminiProvider``, which needs the
    ``gemini`` extra). ``config`` defaults to ``ExtractorConfig()``; ``usage_meter``
    prices tokens for the result's cost fields (default: an ``UnlimitedUsageMeter``
    that prices nothing) and enforces nothing: a budget is enforced by the meter the
    provider was given (``GeminiProvider(usage_meter=...)``), so pass the same meter
    to both. ``observer`` receives run events (default: ``NullObserver``); ``cache``
    stores finished results (default: none). The extractor writes nothing to disk
    unless ``cache`` does; ``GeminiProvider`` writes the PDF to a temporary file for
    its upload and deletes it afterwards.
    """

    def __init__(
        self,
        provider: ExtractionProvider,
        *,
        config: ExtractorConfig | None = None,
        usage_meter: UsageMeter | None = None,
        observer: RunObserver | None = None,
        cache: ResultCache | None = None,
    ) -> None:
        if provider is None:
            raise TypeError("Extractor needs a provider")
        self._provider = provider
        self._config = config if config is not None else ExtractorConfig()
        self._usage_meter = usage_meter
        self._observer = observer
        self._cache = cache

    @property
    def config(self) -> ExtractorConfig:
        return self._config

    def extract(
        self,
        pdf_bytes: bytes,
        *,
        product: str | None = None,
        document_type: str | None = None,
        force_refresh: bool = False,
        correlation_id: str | None = None,
        progress: Callable[[str], None] | None = None,
    ) -> ExtractionResult:
        """Extract one PDF; see the module docstring for the failure mapping.

        ``product`` and ``document_type`` pin routing (the strongest signal; a
        classifier that disagrees is recorded, not obeyed). ``force_refresh`` skips
        the cache read. ``progress`` receives short status lines.
        """
        if not isinstance(pdf_bytes, (bytes, bytearray, memoryview)):
            raise TypeError("pdf_bytes must be bytes")
        pdf_bytes = bytes(pdf_bytes)
        if len(pdf_bytes) > self._config.max_file_bytes:
            raise UnsupportedMediaError(f"PDFs are limited to {self._config.max_file_bytes} bytes.")

        record = _CallRecord()
        pipeline = self._new_pipeline(_CallProvider(self._provider, record))
        _record_steps(pipeline, record)
        if self._cache is not None:
            _record_cache(pipeline, record, product)
        started = time.perf_counter()
        data, _usage_metadata, error = self._run_pipeline(
            pipeline,
            pdf_bytes,
            progress,
            force_refresh=force_refresh,
            user_policy_type=product,
            user_document_type=document_type,
            correlation_id=correlation_id,
        )
        latency_ms = round((time.perf_counter() - started) * 1000)

        if error is not None:
            outcome = classify_pipeline_error(error)
            if outcome.reason_code is None:
                exc, cause = self._error(error, outcome, record)
                raise exc from cause
            if outcome.reason_code in {OUTPUT_TRUNCATED_REASON_CODE, PROVIDER_REFUSED_REASON_CODE}:
                return self._review_result(
                    {},
                    outcome.reason_code,
                    record,
                    product,
                    latency_ms,
                    disposition=Disposition.BLOCK,
                    severity="ERROR",
                )
            return self._review_result({}, outcome.reason_code, record, product, latency_ms)
        payload = data if isinstance(data, dict) else {}
        if payload.get("extractable") is False:
            return self._review_result(
                payload, NON_EXTRACTABLE_REASON_CODE, record, product, latency_ms
            )

        routing = _routing_info(
            payload.get("classification") or {}, payload, record, user_product=product
        )
        # The validation runtime's own rule (derive_system_review_from_payload)
        # decides the disposition of an extracted result.
        disposition, findings = _disposition_and_findings(payload)
        return ExtractionResult(
            payload=payload,
            extractable=True,
            disposition=disposition,
            findings=findings,
            routing=routing,
            usage=_usage(record, latency_ms),
            contract=contract_identity(),
            policy=policy_from_payload(payload, goal=routing.goal, extractable=True),
            product_data=product_data_from_payload(payload),
        )

    # --- host seams -------------------------------------------------------------------
    # Not part of the public API. The application's ``process_pdf`` overrides them to
    # run its own runner subclass (its sandboxed PDF reader, its result cache, its
    # actor and pre-read document) and to keep the runner's usage dictionary, which
    # ``Usage`` does not carry. An override builds or runs exactly one runner per call.

    def _new_pipeline(self, provider: ExtractionProvider) -> ExtractionPipeline:
        """The runner for one call, using ``provider`` (this call's recording wrapper).

        The default is the library runner with this extractor's hooks and config.
        """
        return ExtractionPipeline(
            provider,
            usage_meter=self._usage_meter,
            observer=self._observer,
            cache=self._cache,
            config=self._config,
        )

    def _run_pipeline(
        self,
        pipeline: ExtractionPipeline,
        pdf_bytes: bytes,
        progress: Callable[[str], None] | None,
        **options: Any,
    ) -> tuple[dict | None, dict | None, str | None]:
        """Run one call's runner and return its ``(data, usage, error)``.

        ``options`` are the runner's ``force_refresh``, ``user_policy_type``,
        ``user_document_type`` and ``correlation_id``.
        """
        return pipeline.run(pdf_bytes, progress, **options)

    @staticmethod
    def _error(
        error: str, outcome: PipelineOutcome, record: _CallRecord
    ) -> tuple[ExtractionError, BaseException | None]:
        """The error to raise for a runner error string, and its cause (or None)."""
        if error.startswith(EXCEPTION_ERROR_PREFIX):
            cause = record.provider_exception
            if cause is not None and error == EXCEPTION_ERROR_PREFIX + error_summary(cause):
                if isinstance(cause, ProviderBudgetExceeded):
                    return ProviderBudgetExceeded(error), cause
                return ProviderError(error), cause
        return (outcome.error_class or ExtractionError)(error), None

    @staticmethod
    def _review_result(
        payload: dict,
        reason_code: str,
        record: _CallRecord,
        user_product: str | None,
        latency_ms: int,
        *,
        disposition: Disposition = Disposition.REVIEW,
        severity: str = "WARNING",
    ) -> ExtractionResult:
        ctx_classification = getattr(record.ctx, "classification", None) or {}
        classification = payload.get("classification") or ctx_classification
        routing = _routing_info(
            classification,
            payload,
            record,
            user_product=user_product,
            # A skipped document type has no goal; the runner's routing step reports
            # "full_policy" for it as a placeholder.
            goal=None if reason_code == NON_EXTRACTABLE_REASON_CODE else _UNSET,
        )
        return ExtractionResult(
            payload=payload,
            extractable=False,
            disposition=disposition,
            findings=(_system_finding(reason_code, severity=severity),),
            routing=routing,
            usage=_usage(record, latency_ms),
            contract=contract_identity(),
            policy=None,
        )

import contextlib
import copy
import math
import time
from collections.abc import Mapping, Sequence

from policyextract._logging import logger
from policyextract._redaction import error_summary, short_hash
from policyextract._util.ids import new_correlation_id
from policyextract.config import ExtractorConfig
from policyextract.contract import EXTRACTION_MODEL, extraction_contract_fingerprint
from policyextract.decision_routing import DECISION_MAX_DOCUMENT_BYTES, classify_by_decision
from policyextract.errors import ExtractionError, ProviderBudgetExceeded, UnsupportedMediaError
from policyextract.hooks import (
    NullObserver,
    ResultCache,
    RunInfo,
    RunObserver,
    UnlimitedUsageMeter,
    UsageMeter,
)
from policyextract.pdf.ops import PdfProcessor, count_pdf_pages
from policyextract.pdf.packet_triage import slice_sandboxed_pdf, triage_packet_pages
from policyextract.pdf.sandbox import SandboxedPdf, validate_page_count
from policyextract.pipeline.cache_keys import extraction_result_cache_scope, result_cache_key
from policyextract.products.product_profiles import get_product_profile
from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.prompting.extraction_hints import build_carrier_context
from policyextract.prompting.knowledge_base import CarrierKnowledgeBase
from policyextract.providers.base import (
    OUTPUT_TRUNCATED_CODE,
    PROVIDER_FINISH_REASON_UNEXPECTED_CODE,
    PROVIDER_REFUSED_CODE,
    ExtractionProvider,
    classify_generation_outcome,
)
from policyextract.routing import (
    classify_policy,
    effective_extraction_goal,
    infer_document_type_hint,
    infer_policy_type_hint,
    resolve_routing,
    routing_needs_llm_classifier,
)
from policyextract.validation import (
    ValidationFinding,
    ValidationResult,
    build_validation_metadata,
    derive_system_review_from_payload,
)
from policyextract.validation.rules import (
    AMBIGUOUS_DOCUMENT_TYPE,
    AMBIGUOUS_DOCUMENT_TYPES,
    MULTIPLE_POLICIES_DETECTED,
    validate_classifier_disagreement,
    validate_coverage_signal_omissions,
    validate_liability_conflicts,
    validate_malformed_rows,
    validate_pipeline_audit_findings,
    validate_premium_anomaly,
    validate_product_disagreement,
    validate_scanned_document_ungrounded,
    validate_truncated_packet,
    validate_ungrounded_critical_fields,
)

from .cache_version import (
    CACHE_VERSION,
    POLICY_TYPE_ENUM,
    PRODUCED_BY_KEY,
    PRODUCT_MODULE_KEY,
    product_module_identity,
)
from .coverage_signal_audit import (
    audit_coverage_signal_gaps,
    collect_coverage_text_signals,
)
from .extraction_assembly import assemble_extraction_result
from .extraction_evidence import build_field_evidence
from .extraction_invoke import invoke_extraction
from .extraction_outcomes import (
    PipelineReturn,
    cache_hit_outcome,
    exception_outcome,
    non_extractable_outcome,
    parse_error_outcome,
    persist_extraction_event,
    success_outcome,
    unknown_policy_outcome,
)
from .extraction_postprocess import apply_parsed_extraction
from .extraction_response import parse_json_response
from .extraction_types import ExtractionContext
from .strategy import (
    bounded_strategy_metadata,
    collect_preflight_signals,
    select_extraction_strategy,
    strategy_event_metadata,
    strategy_quality_flags,
)

_OUTPUT_TRUNCATED_ERROR = "Extraction Output Truncated"
_PROVIDER_REFUSED_ERROR = "Extraction Refused by Provider"
_TARGETED_VERIFICATION_MAX_TARGETS = 12
_REPAIR_AUDIT_PAGE_KEYS = (
    "general_liability_text_limits",
    "memo_cargo_reefer",
    "memo_physical_damage",
    "coverage_text_candidates",
)


def _remap_slice_page_index(slice_index: object, selected_indices: Sequence[int]) -> int | None:
    """Translate a 0-based slice page index to its 0-based original PDF page index."""
    if (
        isinstance(slice_index, int)
        and not isinstance(slice_index, bool)
        and 0 <= slice_index < len(selected_indices)
    ):
        return int(selected_indices[slice_index])
    return None


def _remap_slice_page_number(slice_page: object, selected_indices: Sequence[int]) -> int | None:
    """Translate a 1-based slice page number to its 1-based original PDF page number."""
    if (
        isinstance(slice_page, int)
        and not isinstance(slice_page, bool)
        and 1 <= slice_page <= len(selected_indices)
    ):
        return int(selected_indices[slice_page - 1]) + 1
    return None


def _remap_audit_page_indices(
    result: dict,
    selected_indices: Sequence[int],
    *,
    keys: Sequence[str],
) -> None:
    """Map 0-based ``page_index`` values inside ``extraction_audit`` lists back to original PDF."""
    audit = result.get("extraction_audit")
    if not isinstance(audit, dict):
        return
    for key in keys:
        rows = audit.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            slice_index = row.get("page_index")
            original_index = _remap_slice_page_index(slice_index, selected_indices)
            if original_index is None:
                continue
            row["page_index"] = original_index
            signal_id = row.get("signal_id")
            if isinstance(signal_id, str):
                parts = signal_id.split(":")
                if len(parts) == 3 and parts[1] == str(slice_index):
                    row["signal_id"] = f"{parts[0]}:{original_index}:{parts[2]}"


def _remap_verification_page_numbers(result: dict, selected_indices: Sequence[int]) -> None:
    """Map 1-based verifier ``page_number`` values from the sliced PDF back to original PDF."""
    verification = result.get("verification")
    if not isinstance(verification, dict):
        return
    for key in ("corrections", "target_results"):
        rows = verification.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            mapped = _remap_slice_page_number(row.get("page_number"), selected_indices)
            if mapped is not None:
                row["page_number"] = mapped


class _ProviderOutcomeAbort(Exception):
    """Internal control-flow signal when routing/extraction is truncated or refused."""

    def __init__(self, reason_code: str, detail_reason: str | None = None) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.detail_reason = detail_reason


def _elapsed_ms(started_at: float) -> int:
    """Nonnegative integer milliseconds measured with the existing monotonic clock."""
    return max(0, round((time.perf_counter() - started_at) * 1000))


class ExtractionPipeline:
    def __init__(
        self,
        provider: ExtractionProvider,
        *,
        usage_meter: UsageMeter | None = None,
        observer: RunObserver | None = None,
        cache: ResultCache | None = None,
        config: ExtractorConfig | None = None,
    ):
        self._config = config if config is not None else ExtractorConfig()
        self._usage_meter = usage_meter if usage_meter is not None else UnlimitedUsageMeter()
        self._observer = observer if observer is not None else NullObserver()
        self._cache = cache
        # Best-effort bookkeeping never swallows these (the host's soft time limit).
        self._reraise = tuple(self._config.reraise)
        self.kb = CarrierKnowledgeBase(self._config.carrier_hints_path)
        self._provider = provider

    @contextlib.contextmanager
    def _best_effort(self):
        """Ignore failures of optional bookkeeping, but never the worker's soft limit."""
        try:
            yield
        except self._reraise:
            raise
        except Exception as exc:
            logger.debug(f"best-effort step skipped: {type(exc).__name__}")

    def _open_pdf(self, file_bytes: bytes, pdf_document: SandboxedPdf | None):
        """The PDF reader for one run; a host may read through its own sandbox.

        The library reader reads with this extractor's page cap and sandbox limits.
        """
        return PdfProcessor(file_bytes, document=pdf_document, config=self._config)

    def _open_result_cache(self):
        """The result cache for one run, or None to run without one."""
        return self._cache

    def _cache_get(self, cache, file_hash: str, scope: str):
        if cache is None:
            return None
        return cache.get(result_cache_key(CACHE_VERSION, scope, file_hash))

    def _cache_put(self, cache, file_hash: str, scope: str, result: dict) -> None:
        if cache is None:
            return
        cache.put(result_cache_key(CACHE_VERSION, scope, file_hash), result)

    def run(
        self,
        file_bytes: bytes,
        status_callback=None,
        force_refresh: bool = False,
        user_policy_type: str | None = None,
        user_document_type: str | None = None,
        correlation_id: str | None = None,
        actor_ref: str | None = None,
        pdf_document: SandboxedPdf | None = None,
    ) -> tuple[dict | None, dict, str | None]:
        """Extract one PDF.

        ``pdf_document`` is the sandbox read the caller already made while
        validating the upload, so the PDF is parsed once; without it the
        processor reads it in the sandbox on first use.
        """
        if user_policy_type is not None and user_policy_type not in POLICY_TYPE_ENUM:
            return None, {"source": "error", "cost": 0}, "Invalid policy type"
        if user_document_type is not None:
            from policyextract.taxonomy import DOCUMENT_TYPES

            if user_document_type not in DOCUMENT_TYPES:
                return None, {"source": "error", "cost": 0}, "Invalid document type"

        processor = self._open_pdf(file_bytes, pdf_document)
        try:
            # The first sandbox read: an unreadable, encrypted, over-long or
            # unsafe PDF stops here, before any provider call.
            page_count = processor.get_page_count()
            validate_page_count(page_count, max_pages=self._config.max_pages)
        except UnsupportedMediaError as exc:
            return None, {"source": "error", "cost": 0}, str(exc)
        model_page_budget = max(1, min(self._config.max_model_pages, self._config.max_pages))
        triage = triage_packet_pages(processor, max_model_pages=model_page_budget)
        cache_scope = extraction_result_cache_scope(
            user_policy_type,
            user_document_type,
            max_model_pages=model_page_budget if triage.sliced else None,
            selected_page_indices=triage.selected_indices if triage.sliced else None,
        )
        ctx = ExtractionContext(
            file_bytes=file_bytes,
            file_hash=processor.get_hash(),
            user_selected_policy_type=user_policy_type,
            user_selected_document_type=user_document_type,
            correlation_id=correlation_id or new_correlation_id("extract"),
        )
        ctx.usage_metadata["correlation_id"] = ctx.correlation_id
        ctx.usage_metadata["extraction_mode"] = "manual" if user_policy_type else "auto"

        ctx.run_handle = self._observer.run_started(
            RunInfo(
                correlation_id=ctx.correlation_id,
                file_sha256=ctx.file_hash,
                user_product=user_policy_type,
                user_document_type=user_document_type,
                contract_fingerprint=extraction_contract_fingerprint(),
                actor_ref=actor_ref,
                cache_version=CACHE_VERSION,
                provider=self._provider_name(),
            )
        )
        ctx.extraction_run_id = self._observer.run_reference(ctx.run_handle)
        self._record_run_step(ctx, "validated", "success")

        strategy_decision = select_extraction_strategy(
            collect_preflight_signals(processor, file_bytes),
            user_selected_product=user_policy_type,
        )
        strategy_metadata = bounded_strategy_metadata(strategy_decision)
        ctx.usage_metadata.update(strategy_metadata)
        self._record_run_step(
            ctx,
            "strategy",
            "success",
            metadata=strategy_metadata,
        )
        self._observer.event(
            ctx.run_handle,
            "extraction_started",
            status="started",
            metadata={
                "file_hash": short_hash(ctx.file_hash, length=12),
                "page_count": page_count,
                "mode": ctx.usage_metadata["extraction_mode"],
                "user_policy_type": user_policy_type,
                "force_refresh": force_refresh,
                **strategy_event_metadata(ctx.usage_metadata),
            },
        )
        started_at = time.perf_counter()

        cache_system = self._open_result_cache()
        lookup_started = time.perf_counter()
        cached_result = self._cache_get(cache_system, ctx.file_hash, cache_scope)
        cache_hit = False
        cached_profile = None
        if cached_result and not force_refresh:
            cached_profile = self._profile_for_result(cached_result, ctx)
            cache_hit = self._cached_product_module_is_current(cached_result, cached_profile)
            if not cache_hit:
                logger.info("Cached result is from another product module version; extracting")
        self._record_run_step(
            ctx,
            "cache_lookup",
            "hit" if cache_hit else "miss",
            metadata={"source": cache_scope},
            duration_ms=_elapsed_ms(lookup_started),
        )
        if cache_hit:
            validation_profile = self._validation_profile_for_cached_result(
                cached_result, ctx, cached_profile
            )
            if isinstance(cached_result, dict):
                self._apply_cached_classification(cached_result, ctx)
                self._mark_cached_verification(cached_result, validation_profile)
            self._apply_deterministic_validation(
                cached_result,
                ctx,
                validation_profile,
            )
            outcome = cache_hit_outcome(self._observer, cached_result, ctx, page_count, started_at)
            self._finish_run(
                ctx,
                "cache_hit",
                outcome.usage,
                extraction_goal="cache",
                final_result=outcome.data,
            )
            if isinstance(outcome.data, dict):
                outcome.data["_extraction_run_id"] = ctx.extraction_run_id
                outcome.data["_source_document_sha256"] = ctx.file_hash
            return outcome.data, outcome.usage, outcome.error

        uploaded_file = None
        extraction_goal = None
        try:
            active_processor = processor
            model_file_bytes = file_bytes
            if triage.sliced:
                try:
                    model_file_bytes = processor.create_slice(
                        list(triage.selected_indices),
                        strict=True,
                    )
                    sliced_page_count = count_pdf_pages(model_file_bytes)
                    if (
                        sliced_page_count != len(triage.selected_indices)
                        or sliced_page_count > model_page_budget
                    ):
                        raise ExtractionError(
                            "Sliced PDF page count does not match model page budget."
                        )
                except self._reraise:
                    raise
                except Exception as exc:
                    self._record_run_step(
                        ctx,
                        "packet_triage",
                        "failed",
                        metadata={"error_class": type(exc).__name__},
                    )
                    if isinstance(exc, ExtractionError):
                        raise
                    raise ExtractionError(
                        "Failed to slice PDF packet to model page budget."
                    ) from exc
                ctx.file_bytes = model_file_bytes
                raw_doc = getattr(processor, "_document", None)
                sliced_doc = (
                    slice_sandboxed_pdf(raw_doc, triage.selected_indices)
                    if isinstance(raw_doc, SandboxedPdf)
                    else None
                )
                active_processor = PdfProcessor(
                    model_file_bytes,
                    document=sliced_doc,
                    config=self._config,
                )
                triage_meta = triage.audit_metadata()
                ctx.usage_metadata["packet_triage"] = triage_meta
                self._record_run_step(
                    ctx,
                    "packet_triage",
                    "success",
                    metadata=triage_meta,
                )

            context_started = time.perf_counter()
            uploaded_file = self._upload_document(model_file_bytes, status_callback)
            self._record_run_step(
                ctx,
                "gemini_context",
                "uploaded",
                duration_ms=_elapsed_ms(context_started),
            )
            if (
                routing_needs_llm_classifier(
                    user_policy_type,
                    infer_document_type_hint(active_processor),
                    infer_policy_type_hint(active_processor),
                    user_document_type,
                )
                and status_callback
            ):
                status_callback(" Classifying Policy Type...")

            routing_started = time.perf_counter()
            decision = resolve_routing(
                processor=active_processor,
                user_policy_type=user_policy_type,
                user_document_type=user_document_type,
                classify_fn=lambda: self._classify(ctx, uploaded_file),
            )
            ctx.classification = decision.classification
            if decision.classification.get("classifier_finish_reason") or (
                "classifier_finish_reason_unexpected"
                in (decision.classification.get("signals") or [])
            ):
                ctx.usage_metadata.setdefault(
                    "classifier_finish_reason",
                    str(decision.classification.get("classifier_finish_reason") or "UNEXPECTED"),
                )
            extraction_goal = effective_extraction_goal(decision)
            self._record_run_step(
                ctx,
                "routing",
                "success",
                metadata={
                    "routing_source": decision.skip_reason,
                    "goal": extraction_goal,
                },
                duration_ms=_elapsed_ms(routing_started),
            )
            if not decision.extractable:
                outcome = non_extractable_outcome(
                    self._observer,
                    ctx,
                    active_processor,
                    started_at,
                )
                self._finish_run(
                    ctx,
                    "non_extractable",
                    outcome.usage,
                    extraction_goal=extraction_goal,
                    routing_source=decision.skip_reason,
                )
                if isinstance(outcome.data, dict):
                    outcome.data["_extraction_run_id"] = ctx.extraction_run_id
                    outcome.data["_source_document_sha256"] = ctx.file_hash
                return outcome.data, outcome.usage, outcome.error

            if status_callback:
                status_callback(" PerformingExtraction (Universal One-Shot)...")

            profile = get_product_profile(
                decision.scoped_policy_type,
                decision.classification.get("document_type"),
            )
            registry_json = (
                profile.compact_registry_json()
                if profile is not None
                else get_cached_registry_json(decision.scoped_policy_type)
            )
            carrier_ctx = build_carrier_context(
                self.kb,
                early_text_lower=active_processor.early_page_text_lower(),
                doc_type=ctx.classification.get("document_type", "unknown"),
                policy_type=decision.scoped_policy_type or ctx.policy_type,
                extraction_goal=extraction_goal,
            )
            ctx.carrier_hints = carrier_ctx.carrier_hint_block

            invocation_started = time.perf_counter()
            response = invoke_extraction(
                extraction_goal,
                transport=self._provider,
                uploaded_file=uploaded_file,
                user_policy_type=user_policy_type,
                scoped_policy_type=decision.scoped_policy_type,
                carrier_hint_block=carrier_ctx.carrier_hint_block,
                registry_json=registry_json,
                unreliable_fields=carrier_ctx.unreliable_fields,
                correlation_id=ctx.correlation_id,
                profile=profile,
            )
            self._record_llm_usage(ctx, response)
            invocation_outcome, invocation_detail = classify_generation_outcome(response)
            invocation_meta: dict[str, object] = {"model": EXTRACTION_MODEL}
            if getattr(response, "model_version", None):
                invocation_meta["model_version"] = response.model_version
            if getattr(response, "finish_reason", None):
                invocation_meta["finish_reason"] = response.finish_reason
            if getattr(response, "block_reason", None):
                invocation_meta["block_reason"] = response.block_reason
            if invocation_outcome in {OUTPUT_TRUNCATED_CODE, PROVIDER_REFUSED_CODE}:
                self._record_run_step(
                    ctx,
                    "invocation",
                    "failed",
                    metadata={**invocation_meta, "error_class": invocation_outcome.lower()},
                    duration_ms=_elapsed_ms(invocation_started),
                )
                outcome = self._provider_outcome_failure(
                    ctx, started_at, invocation_outcome, invocation_detail
                )
                return outcome.data, outcome.usage, outcome.error
            self._record_run_step(
                ctx,
                "invocation",
                "success",
                metadata=invocation_meta,
                duration_ms=_elapsed_ms(invocation_started),
            )
            unexpected_finish_reason = (
                invocation_detail
                if invocation_outcome == PROVIDER_FINISH_REASON_UNEXPECTED_CODE
                else None
            )

            parse_started = time.perf_counter()
            raw_data = parse_json_response(response.text, ctx)
            parse_duration_ms = _elapsed_ms(parse_started)
            if not raw_data:
                outcome = parse_error_outcome(self._observer, ctx, started_at)
                self._record_run_step(
                    ctx,
                    "response_parse",
                    "failed",
                    metadata={"error_class": "parse_error"},
                    duration_ms=parse_duration_ms,
                )
                self._fail_run(ctx, "parse_error", outcome.usage)
                return outcome.data, outcome.usage, outcome.error
            self._record_run_step(ctx, "response_parse", "success", duration_ms=parse_duration_ms)

            post_started = time.perf_counter()
            post_error = apply_parsed_extraction(
                raw_data,
                ctx,
                extraction_goal,
                user_policy_type=user_policy_type,
                user_document_type=user_document_type,
                profile=profile,
            )
            if post_error:
                outcome = unknown_policy_outcome(self._observer, ctx, started_at)
                self._record_run_step(
                    ctx,
                    "postprocess",
                    "failed",
                    metadata={"error_class": "unknown_policy_type"},
                    duration_ms=_elapsed_ms(post_started),
                )
                self._fail_run(ctx, "unknown_policy_type", outcome.usage)
                return outcome.data, outcome.usage, outcome.error
            self._record_run_step(
                ctx,
                "postprocess",
                "success",
                duration_ms=_elapsed_ms(post_started),
            )
            if extraction_goal == "endorsement_summary":
                endorsement_audit: dict[str, object] = {
                    "errors": list(ctx.errors),
                    "classification_warnings": list(ctx.classification_warnings),
                }
                if ctx.user_selected_policy_type:
                    endorsement_audit["user_selected_policy_type"] = ctx.user_selected_policy_type
                if ctx.user_selected_document_type:
                    endorsement_audit["user_selected_document_type"] = (
                        ctx.user_selected_document_type
                    )
                malformed_rows = list(ctx.usage_metadata.get("malformed_rows") or [])
                if malformed_rows:
                    endorsement_audit["malformed_rows"] = malformed_rows
                schema_flags = list(ctx.usage_metadata.get("schema_quality_flags") or [])
                if (
                    strategy_decision.signals.file_valid
                    and strategy_decision.signals.document_kind_hint == "scanned"
                ):
                    early_text = active_processor.early_page_text_lower()
                    if (
                        not isinstance(early_text, str) or not early_text.strip()
                    ) and "grounding_uncheckable_no_text" not in schema_flags:
                        schema_flags.append("grounding_uncheckable_no_text")
                if schema_flags:
                    endorsement_audit["quality_flags"] = schema_flags
                final_result = {
                    "classification": ctx.classification,
                    "endorsement": ctx.extracted_data.get("endorsement", {}),
                    "policy_data_source": "endorsement_summary",
                    "extraction_audit": endorsement_audit,
                }
                product_data = ctx.extracted_data.get("product_data")
                if isinstance(product_data, Mapping) and product_data:
                    final_result["product_data"] = copy.deepcopy(dict(product_data))
            else:
                assembly_started = time.perf_counter()
                final_result = assemble_extraction_result(ctx, active_processor)
                if triage.sliced:
                    final_result["page_dimensions"] = processor.get_dimensions()
                    _remap_audit_page_indices(
                        final_result,
                        triage.selected_indices,
                        keys=_REPAIR_AUDIT_PAGE_KEYS,
                    )
                self._record_run_step(
                    ctx,
                    "assembly",
                    "success",
                    duration_ms=_elapsed_ms(assembly_started),
                )
                if extraction_goal == "full_policy":
                    final_policy_type = (
                        (final_result.get("classification") or {}).get("policy_type")
                        or ctx.policy_type
                        or decision.scoped_policy_type
                    )
                    coverage_text_signals = collect_coverage_text_signals(
                        active_processor,
                        final_policy_type,
                    )
                    ctx.usage_metadata["coverage_text_signal_count"] = len(coverage_text_signals)
                    signal_warnings = audit_coverage_signal_gaps(
                        coverage_text_signals,
                        final_result.get("coverages") or [],
                    )
                    if signal_warnings:
                        final_result.setdefault("extraction_audit", {})["coverage_signal_audit"] = (
                            signal_warnings
                        )
                if triage.sliced:
                    final_result["field_evidence"] = build_field_evidence(
                        active_processor,
                        final_result,
                        page_index_map=triage.selected_indices,
                    )
                else:
                    final_result["field_evidence"] = build_field_evidence(
                        active_processor, final_result
                    )
                final_result["policy_data_source"] = ctx.usage_metadata.get(
                    "policy_data_source", "full_policy"
                )

            if triage.sliced and isinstance(final_result, dict):
                triage_audit = final_result.setdefault("extraction_audit", {})
                if isinstance(triage_audit, dict):
                    triage_audit["packet_triage"] = copy.deepcopy(triage.audit_metadata())
                    quality_flags = list(triage_audit.get("quality_flags") or [])
                    if "packet_pages_omitted" not in quality_flags:
                        quality_flags.append("packet_pages_omitted")
                    triage_audit["quality_flags"] = quality_flags

            if unexpected_finish_reason is not None:
                final_result.setdefault("extraction_audit", {})["provider_finish_reason"] = (
                    unexpected_finish_reason
                )
            if ctx.usage_metadata.get("classifier_finish_reason"):
                final_result.setdefault("extraction_audit", {}).setdefault(
                    "classifier_finish_reason",
                    str(ctx.usage_metadata["classifier_finish_reason"]),
                )
            if ctx.usage_metadata.get("classifier_disagreements"):
                final_result.setdefault("extraction_audit", {}).setdefault(
                    "classifier_disagreements",
                    copy.deepcopy(list(ctx.usage_metadata["classifier_disagreements"])),
                )
            if ctx.usage_metadata.get("multiple_policies_detected"):
                final_result.setdefault("extraction_audit", {}).setdefault(
                    "multiple_policies_detected",
                    copy.deepcopy(ctx.usage_metadata["multiple_policies_detected"]),
                )

            # Validation must use the profile selected by routing.  The
            # provider payload is evidence, not a new routing decision.
            if profile is None and isinstance(final_result, dict):
                final_result.setdefault("extraction_audit", {})["validation_unscoped"] = True
            initial_validation = self._apply_deterministic_validation(final_result, ctx, profile)
            self._run_targeted_verification(
                final_result,
                ctx,
                profile,
                initial_validation,
                page_count=len(triage.selected_indices) if triage.sliced else page_count,
                uploaded_file=uploaded_file,
            )
            if triage.sliced and isinstance(final_result, dict):
                _remap_audit_page_indices(
                    final_result,
                    triage.selected_indices,
                    keys=("coverage_signal_audit",),
                )
                _remap_verification_page_numbers(final_result, triage.selected_indices)

            # Record the product a later cache read resolves (the same
            # resolution as the hit path): an unscoped run of a classified
            # product is still read, and validated on a hit, by that
            # product's module. When routing scoped the run to another
            # product module, whose prompt, schema and validators produced
            # the result, record that one too, so an edit to it misses.
            self._record_product_module(
                final_result,
                self._profile_for_result(final_result, ctx),
                producer=profile,
            )

            save_started = time.perf_counter()
            try:
                self._cache_put(cache_system, ctx.file_hash, cache_scope, final_result)
                self._record_run_step(
                    ctx,
                    "local_cache_save",
                    "success",
                    duration_ms=_elapsed_ms(save_started),
                )
            except self._reraise:
                raise
            except Exception as e:
                logger.error(f"Failed to save cache: {error_summary(e)}")
                self._record_run_step(
                    ctx,
                    "local_cache_save",
                    "failed",
                    metadata={"error_class": type(e).__name__},
                    duration_ms=_elapsed_ms(save_started),
                )

            if uploaded_file is not None:
                document_to_cleanup = uploaded_file
                # Mark it consumed before cleanup so an unexpected control-flow
                # failure cannot make the finally block delete it twice.
                uploaded_file = None
                self._cleanup_uploaded_document(ctx, document_to_cleanup)

            outcome = success_outcome(self._observer, ctx, started_at, final_result)
            self._finish_run(
                ctx,
                "success",
                outcome.usage,
                extraction_goal=extraction_goal,
                routing_source=decision.skip_reason,
                final_result=final_result,
            )
            final_result["_extraction_run_id"] = ctx.extraction_run_id
            final_result["_source_document_sha256"] = ctx.file_hash
            return outcome.data, outcome.usage, outcome.error

        except _ProviderOutcomeAbort as abort:
            self._record_run_step(
                ctx,
                "routing",
                "failed",
                metadata={"error_class": abort.reason_code.lower()},
            )
            outcome = self._provider_outcome_failure(
                ctx, started_at, abort.reason_code, abort.detail_reason
            )
            return outcome.data, outcome.usage, outcome.error
        except self._reraise as exc:
            # The worker's soft limit is a terminal signal for the job, not an
            # extraction outcome: let the executor mark the job timed out.
            self._fail_run(ctx, type(exc).__name__, None)
            raise
        except Exception as e:
            outcome = exception_outcome(self._observer, ctx, started_at, e)
            self._fail_run(ctx, type(e).__name__, outcome.usage)
            return outcome.data, outcome.usage, outcome.error

        finally:
            # Keep the uploaded document alive through assembly,
            # verification, validation, and cache save.  Early returns still
            # clean up the uploaded file on every outcome.
            if uploaded_file is not None:
                document_to_cleanup = uploaded_file
                uploaded_file = None
                self._cleanup_uploaded_document(ctx, document_to_cleanup)

    def _provider_outcome_failure(
        self,
        ctx: ExtractionContext,
        started_at: float,
        reason_code: str,
        detail_reason: str | None,
    ) -> PipelineReturn:
        """Record an explicit failure when the provider truncated or refused output."""
        status = reason_code.lower()
        error_message = (
            _OUTPUT_TRUNCATED_ERROR
            if reason_code == OUTPUT_TRUNCATED_CODE
            else _PROVIDER_REFUSED_ERROR
        )
        metadata: dict[str, object] = {
            "document_type": ctx.classification.get("document_type", "unknown"),
            "policy_type": ctx.policy_type,
            "reason_code": reason_code,
        }
        if detail_reason:
            metadata["finish_reason"] = detail_reason
        persist_extraction_event(
            self._observer,
            ctx,
            started_at,
            event_name="extraction_failed",
            status=status,
            level="error",
            message=error_message,
            metadata=metadata,
        )
        self._fail_run(ctx, status, ctx.usage_metadata)
        return PipelineReturn(data=None, usage=ctx.usage_metadata, error=error_message)

    def _classify(self, ctx: ExtractionContext, uploaded_file) -> dict:
        """Classify with closed questions when enabled and certain, else with the LLM."""

        def _on_response(response) -> None:
            self._record_llm_usage(ctx, response)
            outcome_code, detail_reason = classify_generation_outcome(response)
            if outcome_code in {OUTPUT_TRUNCATED_CODE, PROVIDER_REFUSED_CODE}:
                raise _ProviderOutcomeAbort(outcome_code, detail_reason)
            if outcome_code == PROVIDER_FINISH_REASON_UNEXPECTED_CODE:
                ctx.usage_metadata["classifier_finish_reason"] = detail_reason or "UNEXPECTED"

        call = {
            "uploaded_file": uploaded_file,
            "correlation_id": ctx.correlation_id,
            "on_response": _on_response,
        }
        small_enough = len(ctx.file_bytes) <= DECISION_MAX_DOCUMENT_BYTES
        if self._config.decision_routing and small_enough:
            try:
                classification = classify_by_decision(self._provider, **call)
            except (*self._reraise, ProviderBudgetExceeded):
                raise
            except Exception as exc:
                logger.warning(f"Decision classifier failed: {error_summary(exc)}")
                classification = None
            if classification is not None:
                return classification
        return classify_policy(self._provider, **call)

    def _cleanup_uploaded_document(self, ctx: ExtractionContext, uploaded_file) -> None:
        """Best-effort cleanup for one temporary provider document reference."""
        cleanup_started = time.perf_counter()
        try:
            self._provider.delete_document(uploaded_file)
            cleanup_status = "success"
        except self._reraise:
            raise
        except Exception:
            cleanup_status = "failed"
            self._warn_orphaned_provider_document(ctx, uploaded_file)
        self._record_run_step(
            ctx,
            "gemini_file_cleanup",
            cleanup_status,
            duration_ms=_elapsed_ms(cleanup_started),
        )

    def _warn_orphaned_provider_document(self, ctx: ExtractionContext, uploaded_file) -> None:
        """Record the provider file id of a document whose cleanup failed.

        The id is the provider's resource name, not document content; keeping it
        in telemetry lets an operator sweep the file by hand.
        """
        name_for = getattr(self._provider, "provider_file_name", None)
        provider_file_name = name_for(uploaded_file) if callable(name_for) else None
        metadata = {"provider_file_name": str(provider_file_name or "unknown")[:120]}
        try:
            self._observer.event(
                ctx.run_handle,
                "gemini_file_cleanup_failed",
                level="warning",
                status="failed",
                metadata=metadata,
            )
        except self._reraise:
            raise
        except Exception:
            logger.warning(
                "gemini_file_cleanup_failed correlation_id=%s provider_file_name=%s",
                ctx.correlation_id,
                metadata["provider_file_name"],
            )

    def _apply_cached_classification(self, cached_result: dict, ctx: ExtractionContext) -> None:
        """Keep cached model evidence while applying the effective selection."""
        cached_classification = cached_result.get("classification")
        if not isinstance(cached_classification, dict):
            return

        effective_classification = dict(cached_classification)
        selected_policy_type = ctx.user_selected_policy_type
        model_policy_type = cached_classification.get("policy_type")
        if selected_policy_type:
            if (
                model_policy_type
                and model_policy_type != "unknown"
                and model_policy_type != selected_policy_type
            ):
                effective_classification["model_policy_type"] = model_policy_type
                warning = (
                    f"Model classification ({model_policy_type}) differs from "
                    f"user-selected ({selected_policy_type})."
                )
                ctx.classification_warnings.append(warning)
                audit = cached_result.setdefault("extraction_audit", {})
                if isinstance(audit, dict):
                    warnings = list(audit.get("classification_warnings") or [])
                    if warning not in warnings:
                        warnings.append(warning)
                    audit["classification_warnings"] = warnings
            effective_classification["policy_type"] = selected_policy_type
            effective_classification["confidence"] = "high"
            audit = cached_result.setdefault("extraction_audit", {})
            if isinstance(audit, dict):
                audit["user_selected_policy_type"] = selected_policy_type

        selected_document_type = ctx.user_selected_document_type
        model_document_type = cached_classification.get("document_type")
        if selected_document_type:
            if model_document_type and model_document_type != selected_document_type:
                effective_classification["model_document_type"] = model_document_type
                warning = (
                    f"Model document type ({model_document_type}) differs from "
                    f"user-selected ({selected_document_type})."
                )
                ctx.classification_warnings.append(warning)
                signals = list(effective_classification.get("signals") or [])
                marker = f"document_type_disagreement:{model_document_type}"
                if marker not in signals:
                    signals.append(marker)
                effective_classification["signals"] = signals
                audit = cached_result.setdefault("extraction_audit", {})
                if isinstance(audit, dict):
                    warnings = list(audit.get("classification_warnings") or [])
                    if warning not in warnings:
                        warnings.append(warning)
                    audit["classification_warnings"] = warnings
                    disagreements = list(audit.get("classifier_disagreements") or [])
                    entry = {
                        "field": "document_type",
                        "source": "model",
                        "observed": str(model_document_type),
                        "selected": selected_document_type,
                    }
                    if entry not in disagreements:
                        disagreements.append(entry)
                    audit["classifier_disagreements"] = disagreements
            effective_classification["document_type"] = selected_document_type
            audit = cached_result.setdefault("extraction_audit", {})
            if isinstance(audit, dict):
                audit["user_selected_document_type"] = selected_document_type

        cached_result["classification"] = effective_classification
        ctx.classification = effective_classification

    @staticmethod
    def _mark_cached_verification(cached_result: dict, profile=None) -> None:
        """Preserve prior correction provenance while marking this run provider-free."""
        metadata_fn = getattr(profile, "cached_verification_metadata", None)
        if callable(metadata_fn):
            cached_result["verification"] = metadata_fn(cached_result.get("verification"))

    @staticmethod
    def _record_product_module(final_result: dict, profile, producer=None) -> None:
        """Record the identity of the product module that reads this result.

        ``profile`` is the one a cache read of this result resolves, so the write
        and the hit check agree. Set after validation and verification, before
        the cache save. Results of policy types without a product module (legacy
        stubs, unknown) carry none.

        ``producer`` is the routing profile. When it is a product module other
        than the reader (routing scoped the run to one product and the model
        classified the document as another policy type), its identity is
        recorded under ``produced_by`` as well: its prompt, schema and validators
        made the result, and neither the shared CACHE_VERSION nor the reader's
        digest hashes them.
        """
        if not isinstance(final_result, dict):
            return
        reader_type = getattr(profile, "policy_type", None)
        identity = product_module_identity(reader_type)
        record = dict(identity) if identity is not None else {}
        producer_type = getattr(producer, "policy_type", None)
        if producer_type != reader_type:
            produced_by = product_module_identity(producer_type)
            if produced_by is not None:
                record[PRODUCED_BY_KEY] = produced_by
        if record:
            final_result[PRODUCT_MODULE_KEY] = record

    @staticmethod
    def _cached_product_module_is_current(cached_result, cached_profile) -> bool:
        """Whether a cached result may be served for the product that would read it.

        A result read with a product module's validators must carry that module's
        current identity (product, VERSION and product digest); a missing or other
        identity is a miss. A result no product module reads must carry none, or
        one that is still current. A recorded ``produced_by`` identity (the
        product module routing scoped the run to) must be current as well.
        """
        recorded = (
            cached_result.get(PRODUCT_MODULE_KEY) if isinstance(cached_result, dict) else None
        )
        if recorded is None:
            return cached_profile is None
        if not isinstance(recorded, dict):
            return False
        if PRODUCED_BY_KEY in recorded:
            # The product module that routing scoped the run to must be current too.
            produced_by = recorded[PRODUCED_BY_KEY]
            if not isinstance(produced_by, dict):
                return False
            if produced_by != product_module_identity(produced_by.get("product")):
                return False
            recorded = {key: value for key, value in recorded.items() if key != PRODUCED_BY_KEY}
            if not recorded:
                return cached_profile is None
        product = recorded.get("product")
        if cached_profile is not None and product != cached_profile.policy_type:
            return False
        current = product_module_identity(product)
        return current is not None and recorded == current

    @staticmethod
    def _cached_result_policy_type(result: dict, user_selected_policy_type: str | None) -> str:
        """The policy type whose product module reads a cached result.

        Both cache sides resolve it from the same inputs: the user's selection,
        which is part of the cache scope, then the result's own classification,
        then "unknown". Never the run's routing classification, which the write
        side has and a later read does not, so a result without a classified
        policy type records no other product than the one a read resolves.
        """
        classification = result.get("classification") if isinstance(result, dict) else {}
        classification = classification if isinstance(classification, dict) else {}
        return user_selected_policy_type or classification.get("policy_type") or "unknown"

    def _profile_for_result(self, result: dict, ctx: ExtractionContext):
        """Resolve the product profile that reads a result, on both cache sides."""
        classification = result.get("classification") if isinstance(result, dict) else {}
        classification = classification if isinstance(classification, dict) else {}
        policy_type = self._cached_result_policy_type(result, ctx.user_selected_policy_type)
        document_type = classification.get("document_type") or None
        profile = get_product_profile(policy_type, document_type)
        if profile is None and policy_type:
            profile = get_product_profile(policy_type)
        return profile

    def _validation_profile_for_cached_result(
        self,
        cached_result: dict | None,
        ctx: ExtractionContext,
        cached_profile,
    ):
        """Resolve the validator profile so cache hits match the live run's validation scope."""
        if ctx.user_selected_policy_type or not isinstance(cached_result, dict):
            return cached_profile
        audit = cached_result.get("extraction_audit")
        if isinstance(audit, Mapping) and audit.get("validation_unscoped") is True:
            return None
        recorded = cached_result.get(PRODUCT_MODULE_KEY)
        if isinstance(recorded, Mapping) and isinstance(recorded.get(PRODUCED_BY_KEY), Mapping):
            producer_product = recorded[PRODUCED_BY_KEY].get("product")
            if isinstance(producer_product, str) and producer_product:
                cls = cached_result.get("classification")
                doc_type = cls.get("document_type") if isinstance(cls, Mapping) else None
                producer_profile = get_product_profile(
                    producer_product, doc_type
                ) or get_product_profile(producer_product)
                if producer_profile is not None:
                    return producer_profile
        return cached_profile

    @staticmethod
    def _pipeline_validation_findings(
        final_result: dict,
        ctx: ExtractionContext | None = None,
        *,
        include_shared_rules: bool = False,
    ) -> tuple[ValidationFinding, ...]:
        """Deterministic pipeline-level findings persisted across re-validation and cache hits."""
        findings: list[ValidationFinding] = []
        validate_pipeline_audit_findings(final_result, ctx, findings)
        validate_classifier_disagreement(final_result, ctx, findings)
        validate_liability_conflicts(final_result, findings)
        if include_shared_rules:
            validate_product_disagreement(final_result, ctx, findings)
            validate_malformed_rows(final_result, findings)
            validate_ungrounded_critical_fields(final_result, findings)
            validate_coverage_signal_omissions(final_result, findings)
            validate_premium_anomaly(final_result, findings)
            validate_scanned_document_ungrounded(final_result, findings)
            validate_truncated_packet(final_result, findings)
            cls = final_result.get("classification")
            cls_map = cls if isinstance(cls, dict) else {}
            doc = str(cls_map.get("document_type") or "").strip().lower()
            source = final_result.get("policy_data_source")
            observed = set()
            for key in ("model_document_type", "routing_document_type"):
                val = cls_map.get(key)
                if isinstance(val, str) and val.strip():
                    observed.add(val.strip().lower())
            for sig in cls_map.get("signals") or []:
                if isinstance(sig, str) and sig.startswith("document_type_disagreement:"):
                    suffix = sig.split(":", 1)[1].strip().lower()
                    if suffix:
                        observed.add(suffix)
            audit = final_result.get("extraction_audit")
            audit_map = audit if isinstance(audit, dict) else {}
            for entry in audit_map.get("classifier_disagreements") or []:
                if isinstance(entry, Mapping) and entry.get("field") == "document_type":
                    val = entry.get("observed")
                    if isinstance(val, str) and val.strip():
                        observed.add(val.strip().lower())
            if doc in AMBIGUOUS_DOCUMENT_TYPES or bool(observed & AMBIGUOUS_DOCUMENT_TYPES):
                findings.append(
                    ValidationFinding(
                        severity="WARNING",
                        code="AMBIGUOUS_DOCUMENT_TYPE",
                        field_path="classification.document_type",
                        entity_key="classification[0]",
                        message=AMBIGUOUS_DOCUMENT_TYPE,
                    )
                )
            if source == "coi_summary" or doc in {"certificate_of_insurance", "memorandum"}:
                coi_summary = final_result.get("coi_summary")
                coi_policies = (
                    coi_summary.get("policies") if isinstance(coi_summary, Mapping) else None
                )
                if isinstance(coi_policies, list) and len(coi_policies) > 1:
                    findings.append(
                        ValidationFinding(
                            severity="WARNING",
                            code="MULTIPLE_POLICIES_DETECTED",
                            field_path="coi_summary.policies",
                            entity_key="coi_summary[0]",
                            message=MULTIPLE_POLICIES_DETECTED,
                        )
                    )
            elif (
                source != "endorsement_summary"
                and doc != "endorsement"
                and (
                    bool(audit_map.get("multiple_policies_detected"))
                    or "multiple_policies" in (audit_map.get("quality_flags") or [])
                )
            ):
                findings.append(
                    ValidationFinding(
                        severity="WARNING",
                        code="MULTIPLE_POLICIES_DETECTED",
                        field_path="extraction_audit.multiple_policies_detected",
                        entity_key="policy[0]",
                        message=MULTIPLE_POLICIES_DETECTED,
                    )
                )
        return tuple(findings)

    @staticmethod
    def _merge_unique_findings(
        primary: tuple[ValidationFinding, ...],
        extra: tuple[ValidationFinding, ...],
    ) -> tuple[ValidationFinding, ...]:
        merged = list(primary)
        seen = {
            (item.severity, item.code, item.field_path, item.entity_key, item.message)
            for item in primary
        }
        for item in extra:
            key = (item.severity, item.code, item.field_path, item.entity_key, item.message)
            if key not in seen:
                seen.add(key)
                merged.append(item)
        return tuple(merged)

    def _apply_deterministic_validation(
        self,
        final_result: dict,
        ctx: ExtractionContext,
        profile,
    ) -> ValidationResult:
        """Attach M9 metadata and return the exact result used for eligibility."""
        if not isinstance(final_result, dict):
            return ValidationResult()
        validate_result = getattr(profile, "validate_result", None) if profile is not None else None
        if not callable(validate_result):
            pipeline_findings = self._pipeline_validation_findings(
                final_result, ctx, include_shared_rules=True
            )
            if not pipeline_findings:
                return ValidationResult()
            result = ValidationResult(pipeline_findings)
            final_result["validation"] = build_validation_metadata(result)
            self._record_run_step(
                ctx,
                "deterministic_validation",
                "success",
                metadata={"count": len(result)},
            )
            return result
        pipeline_findings = self._pipeline_validation_findings(
            final_result, ctx, include_shared_rules=False
        )
        result = validate_result(final_result, ctx, None)
        if result is None:
            result = ValidationResult()
        elif not isinstance(result, ValidationResult):
            result = ValidationResult(tuple(result))
        if pipeline_findings:
            result = ValidationResult(
                self._merge_unique_findings(tuple(result.findings), pipeline_findings)
            )
        final_result["validation"] = build_validation_metadata(result)
        self._record_run_step(
            ctx,
            "deterministic_validation",
            "success",
            metadata={"count": len(result)},
        )
        return result

    @staticmethod
    def _safe_nonnegative_int(value, default: int = 0) -> int:
        if isinstance(value, int) and not isinstance(value, bool):
            return max(0, value)
        return default

    def _retry_count(self, correlation_id: str, before: int = 0) -> int:
        try:
            cumulative = self._safe_nonnegative_int(self._provider.retries_for(correlation_id))
        except self._reraise:
            raise
        except Exception:
            cumulative = 0
        try:
            last_call = self._safe_nonnegative_int(self._provider.last_call_retries())
        except self._reraise:
            raise
        except Exception:
            last_call = 0
        return max(0, cumulative - before, last_call)

    def _unavailable_call_reserved_cost(self, response=None) -> float:
        """Return the per-call reserved cost retained when provider usage is unavailable."""
        for source, attr in (
            (response, "reserved_cost"),
            (self._usage_meter, "reserved_cost"),
            (self._usage_meter, "cost_per_call_usd"),
        ):
            raw = getattr(source, attr, None)
            if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw):
                return max(0.0, float(raw))
        return 0.0

    def _response_usage_metadata(self, response, *, latency_ms: int, retries: int) -> dict:
        usage = getattr(response, "usage", None)
        if usage is None:
            return {
                "input_tokens": 0,
                "cached_input_tokens": 0,
                "output_tokens": 0,
                "thoughts_tokens": 0,
                "total_tokens": 0,
                "cost": self._unavailable_call_reserved_cost(response),
                "latency_ms": self._safe_nonnegative_int(latency_ms),
                "retries": self._safe_nonnegative_int(retries),
            }
        input_tokens = self._safe_nonnegative_int(getattr(usage, "input_tokens", 0))
        cached_input_tokens = min(
            input_tokens,
            self._safe_nonnegative_int(getattr(usage, "cached_input_tokens", 0)),
        )
        output_tokens = self._safe_nonnegative_int(getattr(usage, "output_tokens", 0))
        thoughts_tokens = self._safe_nonnegative_int(getattr(usage, "thoughts_tokens", 0))
        billable_output_tokens = output_tokens + thoughts_tokens
        total_tokens = self._safe_nonnegative_int(getattr(usage, "total_tokens", 0))
        if not total_tokens:
            total_tokens = input_tokens + billable_output_tokens
        model = str(getattr(response, "model", None) or EXTRACTION_MODEL)
        pricing = self._usage_meter.pricing(model)
        fresh_input = max(0, input_tokens - cached_input_tokens)
        cost = (
            fresh_input * pricing["input"]
            + cached_input_tokens * pricing.get("cached_input", pricing["input"])
            + billable_output_tokens * pricing["output"]
        )
        return {
            "input_tokens": input_tokens,
            "cached_input_tokens": cached_input_tokens,
            "output_tokens": output_tokens,
            "thoughts_tokens": thoughts_tokens,
            "total_tokens": total_tokens,
            "cost": max(0.0, float(cost)),
            "latency_ms": self._safe_nonnegative_int(latency_ms),
            "retries": self._safe_nonnegative_int(retries),
        }

    @staticmethod
    def _append_verification_incomplete_reasons(
        final_result: dict,
        reasons: tuple[str, ...] | list[str],
    ) -> None:
        if not reasons:
            return
        audit = final_result.setdefault("extraction_audit", {})
        if not isinstance(audit, dict):
            return
        existing = list(audit.get("verification_incomplete") or [])
        for reason in reasons:
            if reason and reason not in existing:
                existing.append(reason)
        audit["verification_incomplete"] = existing

    def _verification_target_cap_status(
        self,
        final_result: dict,
        initial_validation: ValidationResult,
        targets: tuple,
        target_fn,
    ) -> str | None:
        """Return an incomplete-reason token when verification cap is exceeded or fails."""
        if len(targets) > _TARGETED_VERIFICATION_MAX_TARGETS:
            return "target_cap_exceeded"
        if len(targets) < _TARGETED_VERIFICATION_MAX_TARGETS:
            return None
        selected_paths = {getattr(target, "field_path", None) for target in targets}
        selected_cov_codes: set[str] = set()
        for target in targets:
            if getattr(target, "code", None) == "COVERAGE_SOURCE_CHECK":
                current = getattr(target, "current_value", None)
                if isinstance(current, dict):
                    for code in current.get("allowed_codes") or ():
                        if isinstance(code, str):
                            selected_cov_codes.add(code)
                field_path = getattr(target, "field_path", "")
                if isinstance(field_path, str) and field_path.startswith("coverages."):
                    selected_cov_codes.add(field_path.removeprefix("coverages."))
        remaining_findings = ValidationResult(
            tuple(
                finding
                for finding in initial_validation.findings
                if finding.field_path not in selected_paths
            )
        )
        remaining_payload = dict(final_result)
        if selected_cov_codes:
            if isinstance(final_result.get("coverages"), list):
                remaining_payload["coverages"] = [
                    row
                    for row in final_result["coverages"]
                    if not (
                        isinstance(row, dict) and row.get("coverage_code") in selected_cov_codes
                    )
                ]
            audit = final_result.get("extraction_audit")
            if isinstance(audit, dict):
                filtered_audit = dict(audit)
                if isinstance(audit.get("rejected_coverages"), list):
                    filtered_audit["rejected_coverages"] = [
                        row
                        for row in audit["rejected_coverages"]
                        if not (
                            isinstance(row, dict) and row.get("coverage_code") in selected_cov_codes
                        )
                    ]
                if isinstance(audit.get("coverage_signal_audit"), list):
                    filtered_audit["coverage_signal_audit"] = [
                        sig
                        for sig in audit["coverage_signal_audit"]
                        if not (isinstance(sig, dict) and sig.get("label") in selected_cov_codes)
                    ]
                remaining_payload["extraction_audit"] = filtered_audit
        try:
            overflow = tuple(target_fn(remaining_payload, remaining_findings))
        except self._reraise:
            raise
        except Exception as exc:
            logger.warning(
                "Targeted verification overflow detection failed: %s",
                error_summary(exc),
            )
            return "target_cap_check_failed"
        return "target_cap_exceeded" if overflow else None

    def _verification_target_cap_exceeded(
        self,
        final_result: dict,
        initial_validation: ValidationResult,
        targets: tuple,
        target_fn,
    ) -> bool:
        """Return True when more than 12 eligible targets existed or cap check failed."""
        return (
            self._verification_target_cap_status(
                final_result,
                initial_validation,
                targets,
                target_fn,
            )
            is not None
        )

    def _run_targeted_verification(
        self,
        final_result: dict,
        ctx: ExtractionContext,
        profile,
        initial_validation: ValidationResult,
        *,
        page_count: int,
        uploaded_file,
    ) -> ValidationResult:
        """Run at most one product-owned verifier pass, then M9 once."""
        target_fn = getattr(profile, "verification_targets", None) if profile else None
        metadata_fn = getattr(profile, "verification_metadata", None) if profile else None
        if not callable(target_fn) or not callable(metadata_fn):
            return initial_validation

        try:
            targets = tuple(target_fn(final_result, initial_validation))
        except self._reraise:
            raise
        except Exception as exc:
            logger.warning(
                "Targeted verification target selection failed: %s",
                error_summary(exc),
            )
            self._append_verification_incomplete_reasons(final_result, ("target_selection_failed",))
            final_validation = self._apply_deterministic_validation(final_result, ctx, profile)
            final_result["verification"] = metadata_fn(
                (),
                used_in_current_run=False,
                status="unusable_output",
            )
            verification = final_result["verification"]
            self._record_run_step(
                ctx,
                "targeted_verification",
                "unusable_output",
                metadata={
                    "target_count": verification["target_count"],
                    "call_count": verification["call_count"],
                    "corrected_count": verification["corrected_count"],
                    "latency_ms": verification["usage"]["latency_ms"],
                    "retries": verification["usage"]["retries"],
                },
                duration_ms=verification["usage"]["latency_ms"],
            )
            return final_validation
        if not targets:
            final_result["verification"] = metadata_fn(
                (),
                used_in_current_run=False,
                status="not_eligible",
            )
            return initial_validation

        target_cap_reason = self._verification_target_cap_status(
            final_result,
            initial_validation,
            targets,
            target_fn,
        )
        if len(targets) > _TARGETED_VERIFICATION_MAX_TARGETS:
            targets = targets[:_TARGETED_VERIFICATION_MAX_TARGETS]

        request_fn = getattr(profile, "build_targeted_verification_request", None)
        apply_fn = getattr(profile, "apply_targeted_verification", None)
        if not callable(request_fn) or not callable(apply_fn):
            incomplete_reasons = ["unusable_output"]
            if target_cap_reason:
                incomplete_reasons.append(target_cap_reason)
            self._append_verification_incomplete_reasons(final_result, incomplete_reasons)
            final_result["verification"] = metadata_fn(
                targets,
                used_in_current_run=False,
                status="unusable_output",
            )
            return self._apply_deterministic_validation(final_result, ctx, profile)

        retry_before = 0
        with self._best_effort():
            retry_before = self._safe_nonnegative_int(
                self._provider.retries_for(ctx.correlation_id)
            )
        attempted = False
        status = "unusable_output"
        application = None
        response = None
        call_started = time.perf_counter()
        usage = None
        try:
            request = request_fn(
                targets,
                document=uploaded_file,
                correlation_id=ctx.correlation_id,
                model=EXTRACTION_MODEL,
            )
            if request is None:
                raise ValueError("targeted verification request unavailable")
            attempted = True
            response = self._provider.generate_structured(request)
            elapsed_ms = _elapsed_ms(call_started)
            retry_count = self._retry_count(ctx.correlation_id, retry_before)
            usage = self._response_usage_metadata(
                response,
                latency_ms=getattr(response, "latency_ms", None)
                if isinstance(getattr(response, "latency_ms", None), int)
                else elapsed_ms,
                retries=retry_count,
            )
            self._record_llm_usage(ctx, response)
            verifier_outcome, _verifier_detail = classify_generation_outcome(response)
            if verifier_outcome is not None:
                # Any non-STOP finish reason or block reason on targeted verification is
                # treated as unusable output; never apply partial corrections.
                status = "unusable_output"
            else:
                application = apply_fn(
                    response.text,
                    final_result,
                    targets,
                    page_count=page_count,
                )
                if application is not None and getattr(application, "accepted", False):
                    candidate = getattr(application, "payload", None)
                    if isinstance(candidate, dict):
                        final_result.clear()
                        final_result.update(candidate)
                    status = str(getattr(application, "status", "no_correction"))
                else:
                    status = "unusable_output"
        except self._reraise:
            raise
        except Exception:
            # A provider failure or unusable response is a completed one-pass
            # attempt.  Keep the assembled payload untouched and still perform
            # the one mandatory post-attempt validation below.
            status = "provider_failed" if attempted else "unusable_output"
            usage = {
                "input_tokens": 0,
                "cached_input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "cost": 0.0,
                "latency_ms": _elapsed_ms(call_started),
                "retries": self._retry_count(ctx.correlation_id, retry_before),
            }
            if attempted:
                with self._best_effort():
                    ctx.usage_metadata["llm_retries"] = max(
                        self._safe_nonnegative_int(ctx.usage_metadata.get("llm_retries")),
                        self._safe_nonnegative_int(self._provider.retries_for(ctx.correlation_id)),
                    )

        unresolved_count = (
            int(getattr(application, "unresolved_count", 0))
            if application is not None and getattr(application, "accepted", False)
            else 0
        )
        incomplete_reasons = []
        if status in {"provider_failed", "unusable_output"}:
            incomplete_reasons.append(status)
        if unresolved_count > 0:
            incomplete_reasons.append("unresolved_targets")
        if target_cap_reason:
            incomplete_reasons.append(target_cap_reason)
        if incomplete_reasons:
            self._append_verification_incomplete_reasons(final_result, incomplete_reasons)

        final_validation = self._apply_deterministic_validation(final_result, ctx, profile)
        final_result["verification"] = metadata_fn(
            targets,
            used_in_current_run=attempted,
            status=status,
            call_count=1 if attempted else 0,
            corrected_count=(
                int(getattr(application, "corrected_count", 0))
                if application is not None and getattr(application, "accepted", False)
                else 0
            ),
            unchanged_count=(
                int(getattr(application, "unchanged_count", 0))
                if application is not None and getattr(application, "accepted", False)
                else 0
            ),
            unresolved_count=unresolved_count,
            corrections=(
                getattr(application, "corrections", ())
                if application is not None and getattr(application, "accepted", False)
                else ()
            ),
            target_results=(
                getattr(application, "target_results", ())
                if application is not None and getattr(application, "accepted", False)
                else ()
            ),
            usage=usage,
        )
        verification = final_result["verification"]
        self._record_run_step(
            ctx,
            "targeted_verification",
            status,
            metadata={
                "target_count": verification["target_count"],
                "call_count": verification["call_count"],
                "corrected_count": verification["corrected_count"],
                "latency_ms": verification["usage"]["latency_ms"],
                "retries": verification["usage"]["retries"],
            },
            duration_ms=verification["usage"]["latency_ms"],
        )
        return final_validation

    def _record_run_step(
        self,
        ctx: ExtractionContext,
        name: str,
        status: str,
        *,
        metadata: dict | None = None,
        duration_ms: int | None = None,
    ) -> None:
        if not ctx.extraction_run_id:
            return
        self._observer.step(
            ctx.run_handle,
            name,
            status,
            metadata=metadata,
            duration_ms=duration_ms,
        )

    def _provider_name(self) -> str:
        explicit = getattr(self._provider, "provider_name", None)
        if isinstance(explicit, str) and explicit.strip():
            return explicit.strip()
        return type(self._provider).__name__

    def _run_identity(
        self,
        ctx: ExtractionContext,
        *,
        final_result: dict | None = None,
        retry_count: int = 0,
    ) -> dict:
        product_module = (
            final_result.get(PRODUCT_MODULE_KEY) if isinstance(final_result, dict) else None
        )
        product_version = (
            product_module.get("version") if isinstance(product_module, dict) else None
        )
        if not product_version:
            policy_type = (
                ctx.policy_type
                if ctx.policy_type and ctx.policy_type != "unknown"
                else ctx.user_selected_policy_type
            )
            identity = product_module_identity(policy_type)
            product_version = identity["version"] if identity is not None else None
        return {
            "provider": self._provider_name(),
            "model_version": ctx.usage_metadata.get("model_version"),
            "product_version": product_version,
            "cache_version": CACHE_VERSION,
            "retry_count": self._safe_nonnegative_int(retry_count),
        }

    def _finish_run(
        self,
        ctx: ExtractionContext,
        outcome: str,
        usage: dict | None,
        *,
        extraction_goal: str | None = None,
        routing_source: str | None = None,
        final_result: dict | None = None,
    ) -> None:
        if not ctx.extraction_run_id:
            return
        result = final_result or {}
        usage = dict(usage or {})
        retries = self._safe_nonnegative_int(self._provider.retries_for(ctx.correlation_id))
        usage["llm_retries"] = retries
        validation = result.get("validation") if isinstance(result, dict) else {}
        validation_summary = (
            validation.get("summary")
            if isinstance(validation, dict) and isinstance(validation.get("summary"), dict)
            else None
        )
        audit = result.get("extraction_audit") if isinstance(result, dict) else None
        audit = audit if isinstance(audit, dict) else {}
        quality_flags: dict = {
            "rejected_coverages": len(audit.get("rejected_coverages") or []),
            "signal_warnings": len(audit.get("coverage_signal_audit") or []),
        }
        observed_flags = [
            flag for flag in (audit.get("quality_flags") or []) if isinstance(flag, str) and flag
        ]
        if observed_flags:
            quality_flags["observed_flags"] = observed_flags
        field_grounding = audit.get("field_grounding")
        if isinstance(field_grounding, dict) and isinstance(field_grounding.get("summary"), dict):
            quality_flags["field_grounding_summary"] = {
                str(key): self._safe_nonnegative_int(val)
                for key, val in field_grounding["summary"].items()
                if key in {"found", "not_found", "uncheckable"}
            }
        vin_quality = audit.get("vin_quality")
        if isinstance(vin_quality, dict):
            quality_flags["vin_quality"] = {
                "checked_count": self._safe_nonnegative_int(vin_quality.get("checked_count")),
                "check_digit_mismatch_count": self._safe_nonnegative_int(
                    vin_quality.get("check_digit_mismatch_count")
                ),
                "check_digit_mismatch_entities": [
                    str(item)
                    for item in (vin_quality.get("check_digit_mismatch_entities") or [])
                    if isinstance(item, str) and item.startswith("vehicle[")
                ],
                "synthetic_repeating_count": self._safe_nonnegative_int(
                    vin_quality.get("synthetic_repeating_count")
                ),
                "synthetic_repeating_entities": [
                    str(item)
                    for item in (vin_quality.get("synthetic_repeating_entities") or [])
                    if isinstance(item, str) and item.startswith("vehicle[")
                ],
            }
        if validation_summary is not None:
            quality_flags["validation"] = validation_summary
        strategy_flags = strategy_quality_flags(ctx.usage_metadata)
        if strategy_flags:
            quality_flags["strategy"] = strategy_flags
        verification = result.get("verification") if isinstance(result, dict) else None
        if isinstance(verification, dict):
            quality_flags["verification"] = verification
        system_review = derive_system_review_from_payload(result)
        quality_flags["system_review_disposition"] = system_review.disposition
        quality_flags["system_reason_codes"] = list(system_review.reason_codes)
        quality_flags["run_identity"] = self._run_identity(
            ctx, final_result=result, retry_count=retries
        )
        self._observer.run_finished(
            ctx.run_handle,
            outcome,
            usage=usage,
            summary={
                "policy_type": ctx.policy_type,
                "document_type": ctx.classification.get("document_type"),
                "extraction_goal": extraction_goal,
                "routing_source": routing_source,
                "quality_flags": quality_flags,
                "config_fingerprint": extraction_contract_fingerprint(),
            },
        )

    def _fail_run(self, ctx: ExtractionContext, error_class: str, usage: dict | None) -> None:
        if not ctx.extraction_run_id:
            return
        enriched = dict(usage) if isinstance(usage, dict) else dict(ctx.usage_metadata)
        retries = 0
        with self._best_effort():
            retries = self._safe_nonnegative_int(self._provider.retries_for(ctx.correlation_id))
        enriched["llm_retries"] = max(
            self._safe_nonnegative_int(enriched.get("llm_retries")),
            retries,
        )
        enriched["run_identity"] = self._run_identity(ctx, retry_count=enriched["llm_retries"])
        self._observer.run_failed(ctx.run_handle, error_class, enriched)

    def _upload_document(self, file_bytes, status_callback):
        logger.info("Uploading document to extraction provider...")
        if status_callback:
            status_callback(" Reading the Document...")
        uploaded_file = self._provider.upload_document(file_bytes)
        logger.info("Document uploaded to extraction provider")
        return uploaded_file

    def _record_llm_usage(self, ctx, response):
        if response is None:
            return
        ctx.usage_metadata["llm_retries"] = ctx.usage_metadata.get(
            "llm_retries", 0
        ) + self._safe_nonnegative_int(self._provider.last_call_retries())
        model_version = getattr(response, "model_version", None)
        if isinstance(model_version, str) and model_version.strip():
            ctx.usage_metadata["model_version"] = model_version.strip()
        usage = getattr(response, "usage", None)
        if usage is None:
            reserved_cost = self._unavailable_call_reserved_cost(response)
            ctx.usage_metadata["usage_unavailable_calls"] = (
                self._safe_nonnegative_int(ctx.usage_metadata.get("usage_unavailable_calls")) + 1
            )
            ctx.usage_metadata["usage_unavailable_cost"] = (
                float(ctx.usage_metadata.get("usage_unavailable_cost") or 0.0) + reserved_cost
            )
            ctx.usage_metadata["cost"] = (
                float(ctx.usage_metadata.get("cost") or 0.0) + reserved_cost
            )
            return
        input_tokens = self._safe_nonnegative_int(getattr(usage, "input_tokens", 0))
        cached_tokens = min(
            input_tokens,
            self._safe_nonnegative_int(getattr(usage, "cached_input_tokens", 0)),
        )
        output_tokens = self._safe_nonnegative_int(getattr(usage, "output_tokens", 0))
        thoughts_tokens = self._safe_nonnegative_int(getattr(usage, "thoughts_tokens", 0))
        total_tokens = self._safe_nonnegative_int(getattr(usage, "total_tokens", 0))
        if not total_tokens:
            total_tokens = input_tokens + output_tokens + thoughts_tokens
        ctx.usage_metadata["prompt_tokens"] = (
            self._safe_nonnegative_int(ctx.usage_metadata.get("prompt_tokens")) + input_tokens
        )
        ctx.usage_metadata["cached_content_tokens"] = (
            self._safe_nonnegative_int(ctx.usage_metadata.get("cached_content_tokens"))
            + cached_tokens
        )
        ctx.usage_metadata["output_tokens"] = (
            self._safe_nonnegative_int(ctx.usage_metadata.get("output_tokens")) + output_tokens
        )
        ctx.usage_metadata["thoughts_tokens"] = (
            self._safe_nonnegative_int(ctx.usage_metadata.get("thoughts_tokens")) + thoughts_tokens
        )
        ctx.usage_metadata["total_tokens"] = (
            self._safe_nonnegative_int(ctx.usage_metadata.get("total_tokens")) + total_tokens
        )
        response_usage = self._response_usage_metadata(
            response,
            latency_ms=getattr(response, "latency_ms", 0),
            retries=0,
        )
        ctx.usage_metadata["cost"] = (
            float(ctx.usage_metadata.get("cost") or 0.0) + response_usage["cost"]
        )

import hashlib
import time
from typing import Optional

from core.logger import logger
from core.telemetry import persist_event, new_correlation_id, short_hash
from core.application.usage_service import UsageService
from core.application.pdf_upload import validate_pdf_page_count
from core.application.errors import UnsupportedMediaError
from core.application.extraction_runs import ExtractionRunService
from core.variant_tracker import VariantTracker

from .knowledge_base import CarrierKnowledgeBase
from .coverage_registry_minify import get_cached_registry_json
from .product_profiles import get_product_profile
from .cache_version import POLICY_TYPE_ENUM
from .extraction_types import ExtractionContext
from .extraction_local_cache import (
    ExtractionCache,
    extraction_result_cache_scope,
)
from .extraction_response import parse_json_response
from .extraction_assembly import assemble_extraction_result
from .extraction_postprocess import apply_parsed_extraction
from .extraction_invoke import invoke_extraction
from .extraction_hints import build_carrier_context
from .identifier_protection import (
    ProtectedProvider,
    findings_from_summary,
    protect_document,
)
from .extraction_outcomes import (
    cache_hit_outcome,
    protection_blocked_outcome,
    exception_outcome,
    non_extractable_outcome,
    parse_error_outcome,
    success_outcome,
    unknown_policy_outcome,
)
from .coverage_signal_audit import (
    audit_coverage_signal_gaps,
    collect_coverage_text_signals,
)
from .document_routing import (
    classify_policy,
    effective_extraction_goal,
    infer_document_type_hint,
    infer_policy_type_hint,
    resolve_routing,
    routing_needs_llm_classifier,
)
from .provider import ExtractionProvider
from .extraction_contract import EXTRACTION_MODEL, extraction_contract_fingerprint
from .extraction_evidence import build_field_evidence
from .pdf_ops import PdfProcessor
from .strategy import (
    bounded_strategy_metadata,
    collect_preflight_signals,
    select_extraction_strategy,
    strategy_event_metadata,
    strategy_quality_flags,
)
from .validation import (
    ValidationResult,
    build_validation_metadata,
    derive_system_review_from_payload,
)


def _elapsed_ms(started_at: float) -> int:
    """Nonnegative integer milliseconds measured with the existing monotonic clock."""
    return max(0, round((time.perf_counter() - started_at) * 1000))


def _provider_context_status(uploaded_file, active_cache) -> str:
    if not active_cache:
        return "unavailable"
    return "created" if uploaded_file else "reused"


def _provider_cache_identity(protection) -> str:
    material = (
        str(protection.status).encode()
        + b"\x00"
        + str(protection.scanned_policy).encode()
        + b"\x00"
        + (protection.protected_bytes or b"")
    )
    return hashlib.sha256(material).hexdigest()


class ExtractionPipeline:
    def __init__(
        self,
        session,
        *,
        provider: ExtractionProvider,
        usage_service: UsageService | None = None,
    ):
        self.session = session
        self.usage_service = usage_service or UsageService(self.session)
        self.run_service = ExtractionRunService(self.session)
        self.kb = CarrierKnowledgeBase()
        self._provider = provider

    def run(
        self,
        file_bytes: bytes,
        status_callback=None,
        force_refresh: bool = False,
        user_policy_type: Optional[str] = None,
        user_document_type: Optional[str] = None,
        correlation_id: Optional[str] = None,
    ) -> tuple[Optional[dict], dict, Optional[str]]:
        if user_policy_type is not None and user_policy_type not in POLICY_TYPE_ENUM:
            return None, {"source": "error", "cost": 0}, "Invalid policy type"
        if user_document_type is not None:
            from core.document_taxonomy import DOCUMENT_TYPES

            if user_document_type not in DOCUMENT_TYPES:
                return None, {"source": "error", "cost": 0}, "Invalid document type"

        processor = PdfProcessor(file_bytes)
        page_count = processor.get_page_count()
        try:
            validate_pdf_page_count(page_count)
        except UnsupportedMediaError as exc:
            return None, {"source": "error", "cost": 0}, str(exc)
        cache_scope = extraction_result_cache_scope(
            user_policy_type, user_document_type
        )
        ctx = ExtractionContext(
            file_bytes=file_bytes,
            file_hash=processor.get_hash(),
            user_selected_policy_type=user_policy_type,
            user_selected_document_type=user_document_type,
            correlation_id=correlation_id or new_correlation_id("extract"),
        )
        ctx.usage_metadata["correlation_id"] = ctx.correlation_id
        ctx.usage_metadata["extraction_mode"] = (
            "manual" if user_policy_type else "auto"
        )

        try:
            run = self.run_service.start_pipeline_run(
                correlation_id=ctx.correlation_id,
                document_sha256=ctx.file_hash,
                requested_policy_type=user_policy_type,
            )
            ctx.extraction_run_id = run.id
            self._record_run_step(ctx, "validated", "success")
        except Exception as exc:
            self._rollback_lifecycle_session()
            logger.warning(f"Extraction run persistence unavailable: {exc}")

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
        persist_event(
            self.session,
            "extraction_started",
            category="extraction",
            correlation_id=ctx.correlation_id,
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

        cache_system = ExtractionCache()
        lookup_started = time.perf_counter()
        cached_result = cache_system.get(ctx.file_hash, cache_scope)
        self._record_run_step(
            ctx,
            "cache_lookup",
            "hit" if cached_result and not force_refresh else "miss",
            metadata={"source": cache_scope},
            duration_ms=_elapsed_ms(lookup_started),
        )
        if cached_result and not force_refresh:
            cached_profile = self._profile_for_result(cached_result, ctx)
            if isinstance(cached_result, dict):
                self._apply_cached_classification(cached_result, ctx)
                self._mark_cached_verification(cached_result, cached_profile)
                ctx.protection_findings = findings_from_summary(
                    cached_result.get("identifier_protection")
                )
            self._apply_deterministic_validation(
                cached_result,
                ctx,
                cached_profile,
            )
            outcome = cache_hit_outcome(
                self.session, cached_result, ctx, page_count, started_at
            )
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

        # Identifier protection runs before any byte reaches the provider.  It
        # measures its own duration so the pipeline clock is not consumed here.
        if status_callback:
            status_callback(" Protecting Identifiers...")
        protection = protect_document(file_bytes)
        ctx.identifier_protection = protection.summary()
        ctx.protection_findings = protection.findings()
        self._record_run_step(
            ctx,
            "identifier_protection",
            protection.status,
            metadata=protection.step_metadata(),
            duration_ms=protection.duration_ms,
        )
        if protection.blocked:
            outcome = protection_blocked_outcome(
                self.session, ctx, started_at, ctx.identifier_protection
            )
            self._finish_run(
                ctx,
                "protection_blocked",
                outcome.usage,
                final_result=outcome.data,
            )
            if isinstance(outcome.data, dict):
                outcome.data["_extraction_run_id"] = ctx.extraction_run_id
                outcome.data["_source_document_sha256"] = ctx.file_hash
            return outcome.data, outcome.usage, outcome.error
        provider_bytes = protection.protected_bytes
        transport = ProtectedProvider(self._provider, protection.vault)

        uploaded_file = None
        active_cache = None
        extraction_goal = None
        try:
            context_started = time.perf_counter()
            uploaded_file, active_cache = self._prepare_provider_context(
                provider_bytes,
                processor,
                ctx,
                cache_system,
                status_callback,
                cache_identity=_provider_cache_identity(protection),
                allow_cache_reuse=not protection.ocr_attempted,
            )
            self._record_run_step(
                ctx,
                "gemini_context",
                _provider_context_status(uploaded_file, active_cache),
                duration_ms=_elapsed_ms(context_started),
            )
            if routing_needs_llm_classifier(
                user_policy_type,
                infer_document_type_hint(processor),
                infer_policy_type_hint(processor),
                user_document_type,
            ) and status_callback:
                status_callback(" Classifying Policy Type...")

            routing_started = time.perf_counter()
            decision = resolve_routing(
                processor=processor,
                user_policy_type=user_policy_type,
                user_document_type=user_document_type,
                classify_fn=lambda: classify_policy(
                    transport,
                    active_cache=active_cache,
                    uploaded_file=uploaded_file,
                    correlation_id=ctx.correlation_id,
                ),
            )
            ctx.classification = decision.classification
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
                    self.session,
                    ctx,
                    processor,
                    started_at,
                    self._track_variant,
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
                early_text_lower=processor.early_page_text_lower(),
                doc_type=ctx.classification.get("document_type", "unknown"),
                policy_type=decision.scoped_policy_type or ctx.policy_type,
                extraction_goal=extraction_goal,
            )
            ctx.carrier_hints = carrier_ctx.carrier_hint_block

            invocation_started = time.perf_counter()
            response = invoke_extraction(
                extraction_goal,
                transport=transport,
                active_cache=active_cache,
                uploaded_file=uploaded_file,
                user_policy_type=user_policy_type,
                scoped_policy_type=decision.scoped_policy_type,
                carrier_hint_block=carrier_ctx.carrier_hint_block,
                registry_json=registry_json,
                unreliable_fields=carrier_ctx.unreliable_fields,
                correlation_id=ctx.correlation_id,
                profile=profile,
            )
            self._record_run_step(
                ctx,
                "invocation",
                "success",
                metadata={"model": EXTRACTION_MODEL},
                duration_ms=_elapsed_ms(invocation_started),
            )
            self._record_llm_usage(ctx, response)
            ctx.protection_findings = protection.findings()

            parse_started = time.perf_counter()
            raw_data = parse_json_response(response.text, ctx)
            parse_duration_ms = _elapsed_ms(parse_started)
            if not raw_data:
                outcome = parse_error_outcome(self.session, ctx, started_at)
                self._record_run_step(
                    ctx,
                    "response_parse",
                    "failed",
                    metadata={"error_class": "parse_error"},
                    duration_ms=parse_duration_ms,
                )
                self._fail_run(ctx, "parse_error", outcome.usage)
                return outcome.data, outcome.usage, outcome.error
            self._record_run_step(
                ctx, "response_parse", "success", duration_ms=parse_duration_ms
            )

            post_started = time.perf_counter()
            post_error = apply_parsed_extraction(
                raw_data,
                ctx,
                extraction_goal,
                user_policy_type=user_policy_type,
                user_document_type=user_document_type,
            )
            if post_error:
                outcome = unknown_policy_outcome(self.session, ctx, started_at)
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
            ctx.variant_status = self._track_variant(processor, ctx)

            if extraction_goal == "endorsement_summary":
                final_result = {
                    "classification": ctx.classification,
                    "endorsement": ctx.extracted_data.get("endorsement", {}),
                    "policy_data_source": "endorsement_summary",
                    "variant_status": ctx.variant_status,
                }
            else:
                assembly_started = time.perf_counter()
                final_result = assemble_extraction_result(ctx, processor)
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
                        processor,
                        final_policy_type,
                    )
                    ctx.usage_metadata["coverage_text_signal_count"] = len(
                        coverage_text_signals
                    )
                    signal_warnings = audit_coverage_signal_gaps(
                        coverage_text_signals,
                        final_result.get("coverages") or [],
                    )
                    if signal_warnings:
                        final_result.setdefault("extraction_audit", {})[
                            "coverage_signal_audit"
                        ] = signal_warnings
                final_result["field_evidence"] = build_field_evidence(
                    processor, final_result
                )
                final_result["policy_data_source"] = ctx.usage_metadata.get(
                    "policy_data_source", "full_policy"
                )
                final_result["variant_status"] = ctx.variant_status

            # Validation must use the profile selected by routing.  The
            # provider payload is evidence, not a new routing decision.
            initial_validation = self._apply_deterministic_validation(
                final_result, ctx, profile
            )
            self._run_targeted_verification(
                final_result,
                ctx,
                profile,
                initial_validation,
                page_count=page_count,
                uploaded_file=uploaded_file,
                active_cache=active_cache,
                transport=transport,
                protection=protection,
            )
            # Token bookkeeping is final only after every provider response
            # has been restored, so the summary is attached last.
            final_result["identifier_protection"] = protection.summary()

            save_started = time.perf_counter()
            try:
                cache_system.save(ctx.file_hash, final_result, cache_scope)
                self._record_run_step(
                    ctx,
                    "local_cache_save",
                    "success",
                    duration_ms=_elapsed_ms(save_started),
                )
            except Exception as e:
                logger.error(f"Failed to save cache: {e}")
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

            outcome = success_outcome(self.session, ctx, started_at, final_result)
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

        except Exception as e:
            outcome = exception_outcome(self.session, ctx, started_at, e)
            self._fail_run(ctx, type(e).__name__, outcome.usage)
            return outcome.data, outcome.usage, outcome.error

        finally:
            # Keep the opaque document/cache context alive through assembly,
            # verification, validation, and cache save.  Early returns still
            # clean up the uploaded file on every outcome.
            if uploaded_file is not None:
                document_to_cleanup = uploaded_file
                uploaded_file = None
                self._cleanup_uploaded_document(ctx, document_to_cleanup)

    def _cleanup_uploaded_document(self, ctx: ExtractionContext, uploaded_file) -> None:
        """Best-effort cleanup for one temporary provider document reference."""
        cleanup_started = time.perf_counter()
        try:
            self._provider.delete_document(uploaded_file)
            cleanup_status = "success"
        except Exception:
            cleanup_status = "failed"
        self._record_run_step(
            ctx,
            "gemini_file_cleanup",
            cleanup_status,
            duration_ms=_elapsed_ms(cleanup_started),
        )

    def _apply_cached_classification(
        self, cached_result: dict, ctx: ExtractionContext
    ) -> None:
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
                    warnings.append(warning)
                    audit["classification_warnings"] = warnings
            effective_classification["policy_type"] = selected_policy_type
            effective_classification["confidence"] = "high"
            audit = cached_result.setdefault("extraction_audit", {})
            if isinstance(audit, dict):
                audit["user_selected_policy_type"] = selected_policy_type

        cached_result["classification"] = effective_classification
        ctx.classification = effective_classification

    @staticmethod
    def _mark_cached_verification(cached_result: dict, profile=None) -> None:
        """Preserve prior correction provenance while marking this run provider-free."""
        metadata_fn = getattr(profile, "cached_verification_metadata", None)
        if callable(metadata_fn):
            cached_result["verification"] = metadata_fn(
                cached_result.get("verification")
            )

    def _profile_for_result(self, result: dict, ctx: ExtractionContext):
        """Resolve a product profile for a cached result."""
        classification = result.get("classification") if isinstance(result, dict) else {}
        classification = classification if isinstance(classification, dict) else {}
        policy_type = (
            ctx.user_selected_policy_type
            or classification.get("policy_type")
            or ctx.policy_type
        )
        document_type = classification.get("document_type") or None
        profile = get_product_profile(policy_type, document_type)
        if profile is None and policy_type:
            profile = get_product_profile(policy_type)
        return profile

    def _apply_deterministic_validation(
        self,
        final_result: dict,
        ctx: ExtractionContext,
        profile,
    ) -> ValidationResult:
        """Attach M9 metadata and return the exact result used for eligibility."""
        if not isinstance(final_result, dict):
            return ValidationResult()
        protection_findings = tuple(ctx.protection_findings or ())
        validate_result = getattr(profile, "validate_result", None) if profile else None
        if not callable(validate_result):
            if not protection_findings:
                return ValidationResult()
            result = ValidationResult()
        else:
            result = validate_result(final_result, ctx, None)
            if result is None:
                result = ValidationResult()
            elif not isinstance(result, ValidationResult):
                result = ValidationResult(tuple(result))
        if protection_findings:
            # System-owned protection findings join the product findings so the
            # review disposition reflects withheld pages and unresolved tokens.
            result = ValidationResult(tuple(result.findings) + protection_findings)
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
            cumulative = self._safe_nonnegative_int(
                self._provider.retries_for(correlation_id)
            )
        except Exception:
            cumulative = 0
        try:
            last_call = self._safe_nonnegative_int(
                self._provider.last_call_retries()
            )
        except Exception:
            last_call = 0
        return max(0, cumulative - before, last_call)

    def _response_usage_metadata(
        self, response, *, latency_ms: int, retries: int
    ) -> dict:
        usage = getattr(response, "usage", None)
        input_tokens = self._safe_nonnegative_int(
            getattr(usage, "input_tokens", 0) if usage is not None else 0
        )
        cached_input_tokens = min(
            input_tokens,
            self._safe_nonnegative_int(
                getattr(usage, "cached_input_tokens", 0) if usage is not None else 0
            ),
        )
        output_tokens = self._safe_nonnegative_int(
            getattr(usage, "output_tokens", 0) if usage is not None else 0
        )
        total_tokens = self._safe_nonnegative_int(
            getattr(usage, "total_tokens", 0) if usage is not None else 0
        )
        if not total_tokens:
            total_tokens = input_tokens + output_tokens
        model = str(getattr(response, "model", None) or EXTRACTION_MODEL)
        pricing = self.usage_service.PRICING.get(
            model, self.usage_service.PRICING["default"]
        )
        fresh_input = max(0, input_tokens - cached_input_tokens)
        cost = (
            fresh_input * pricing["input"]
            + cached_input_tokens * pricing.get("cached_input", pricing["input"])
            + output_tokens * pricing["output"]
        )
        return {
            "input_tokens": input_tokens,
            "cached_input_tokens": cached_input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": total_tokens,
            "cost": max(0.0, float(cost)),
            "latency_ms": self._safe_nonnegative_int(latency_ms),
            "retries": self._safe_nonnegative_int(retries),
        }

    def _run_targeted_verification(
        self,
        final_result: dict,
        ctx: ExtractionContext,
        profile,
        initial_validation: ValidationResult,
        *,
        page_count: int,
        uploaded_file,
        active_cache,
        transport=None,
        protection=None,
    ) -> ValidationResult:
        """Run at most one product-owned verifier pass, then M9 once."""
        transport = transport if transport is not None else self._provider
        target_fn = getattr(profile, "verification_targets", None) if profile else None
        metadata_fn = getattr(profile, "verification_metadata", None) if profile else None
        if not callable(target_fn) or not callable(metadata_fn):
            return initial_validation

        try:
            targets = tuple(target_fn(final_result, initial_validation))
        except Exception:
            targets = ()
        if not targets:
            final_result["verification"] = metadata_fn(
                (),
                used_in_current_run=False,
                status="not_eligible",
            )
            return initial_validation

        request_fn = getattr(profile, "build_targeted_verification_request", None)
        apply_fn = getattr(profile, "apply_targeted_verification", None)
        if not callable(request_fn) or not callable(apply_fn):
            final_result["verification"] = metadata_fn(
                targets,
                used_in_current_run=False,
                status="unusable_output",
            )
            return initial_validation

        retry_before = 0
        try:
            retry_before = self._safe_nonnegative_int(
                self._provider.retries_for(ctx.correlation_id)
            )
        except Exception:
            pass
        attempted = False
        status = "unusable_output"
        application = None
        response = None
        call_started = time.perf_counter()
        usage = None
        try:
            request = request_fn(
                targets,
                document=uploaded_file if active_cache is None else None,
                cache=active_cache,
                correlation_id=ctx.correlation_id,
                model=EXTRACTION_MODEL,
            )
            if request is None:
                raise ValueError("targeted verification request unavailable")
            attempted = True
            response = transport.generate_structured(request)
            if protection is not None:
                ctx.protection_findings = protection.findings()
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
                try:
                    ctx.usage_metadata["llm_retries"] = max(
                        self._safe_nonnegative_int(ctx.usage_metadata.get("llm_retries")),
                        self._safe_nonnegative_int(
                            self._provider.retries_for(ctx.correlation_id)
                        ),
                    )
                except Exception:
                    pass

        final_validation = self._apply_deterministic_validation(
            final_result, ctx, profile
        )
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
            unresolved_count=(
                int(getattr(application, "unresolved_count", 0))
                if application is not None and getattr(application, "accepted", False)
                else 0
            ),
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

    def _rollback_lifecycle_session(self) -> None:
        """Leave best-effort lifecycle failures unable to poison later work."""
        try:
            self.session.rollback()
        except Exception:
            # The original lifecycle exception is already bounded/logged by
            # the caller; a rollback failure must not alter extraction outcome.
            pass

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
        try:
            self.run_service.record_pipeline_step(
                ctx.extraction_run_id,
                name,
                status,
                duration_ms=duration_ms,
                metadata=metadata,
            )
        except Exception as exc:
            self._rollback_lifecycle_session()
            logger.warning(f"Extraction run step unavailable: {exc}")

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
        usage["llm_retries"] = self._provider.retries_for(ctx.correlation_id)
        validation = result.get("validation") if isinstance(result, dict) else {}
        validation_summary = (
            validation.get("summary")
            if isinstance(validation, dict)
            and isinstance(validation.get("summary"), dict)
            else None
        )
        quality_flags = {
            "rejected_coverages": len(
                (result.get("extraction_audit") or {}).get("rejected_coverages") or []
            ),
            "signal_warnings": len(
                (result.get("extraction_audit") or {}).get("coverage_signal_audit") or []
            ),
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
        try:
            self.run_service.record_pipeline_step(ctx.extraction_run_id, "completed", outcome)
            self.run_service.finish_pipeline_run(
                ctx.extraction_run_id,
                outcome,
                usage,
                result_summary={
                    "policy_type": ctx.policy_type,
                    "document_type": ctx.classification.get("document_type"),
                    "extraction_goal": extraction_goal,
                    "routing_source": routing_source,
                    "quality_flags": quality_flags,
                    "config_fingerprint": extraction_contract_fingerprint(),
                },
            )
        except Exception as exc:
            self._rollback_lifecycle_session()
            logger.warning(f"Extraction run finish unavailable: {exc}")

    def _fail_run(self, ctx: ExtractionContext, error_class: str, usage: dict | None) -> None:
        if not ctx.extraction_run_id:
            return
        try:
            self.run_service.record_pipeline_step(ctx.extraction_run_id, "completed", "failed", metadata={"error_class": error_class})
            self.run_service.fail_pipeline_run(ctx.extraction_run_id, error_class, usage)
        except Exception as exc:
            self._rollback_lifecycle_session()
            logger.warning(f"Extraction run failure persistence unavailable: {exc}")

    def _prepare_provider_context(
        self,
        file_bytes,
        processor,
        ctx,
        cache_system,
        status_callback,
        *,
        cache_identity: str | None = None,
        allow_cache_reuse: bool = True,
    ):
        if status_callback:
            status_callback(" Checking Context Cache...")
        identity = cache_identity or hashlib.sha256(file_bytes).hexdigest()
        active_cache = (
            self._provider.get_reusable_cache(identity, cache_system)
            if allow_cache_reuse
            else None
        )
        uploaded_file = None

        if not active_cache:
            logger.info("Uploading document to extraction provider...")
            if status_callback:
                status_callback(" Reading the Document...")
            uploaded_file = self._provider.upload_document(file_bytes)
            logger.info("Document uploaded to extraction provider")

            if status_callback:
                status_callback(" Creating Context Cache...")
            if not allow_cache_reuse:
                if self._should_attempt_cache(processor):
                    active_cache = self._provider.create_cache(uploaded_file)
            elif not cache_system.is_marked_non_cacheable(
                identity
            ) and self._should_attempt_cache(processor):
                active_cache = self._provider.create_cache(uploaded_file)
                if active_cache:
                    self._provider.save_cache_metadata(
                        identity, cache_system, active_cache
                    )
            else:
                cache_system.mark_non_cacheable(
                    identity, "document_too_small_for_cache"
                )
                logger.info("Skipping cache create (small/non-cacheable document).")

        return uploaded_file, active_cache

    def _record_llm_usage(self, ctx, response):
        if response is None:
            return
        ctx.usage_metadata["llm_retries"] = ctx.usage_metadata.get(
            "llm_retries", 0
        ) + self._safe_nonnegative_int(
            self._provider.last_call_retries()
        )
        usage = getattr(response, "usage", None)
        if usage is None:
            return
        input_tokens = self._safe_nonnegative_int(getattr(usage, "input_tokens", 0))
        cached_tokens = min(
            input_tokens,
            self._safe_nonnegative_int(getattr(usage, "cached_input_tokens", 0)),
        )
        output_tokens = self._safe_nonnegative_int(getattr(usage, "output_tokens", 0))
        total_tokens = self._safe_nonnegative_int(getattr(usage, "total_tokens", 0))
        if not total_tokens:
            total_tokens = input_tokens + output_tokens
        ctx.usage_metadata["prompt_tokens"] = (
            self._safe_nonnegative_int(ctx.usage_metadata.get("prompt_tokens"))
            + input_tokens
        )
        ctx.usage_metadata["cached_content_tokens"] = (
            self._safe_nonnegative_int(ctx.usage_metadata.get("cached_content_tokens"))
            + cached_tokens
        )
        ctx.usage_metadata["output_tokens"] = (
            self._safe_nonnegative_int(ctx.usage_metadata.get("output_tokens"))
            + output_tokens
        )
        ctx.usage_metadata["total_tokens"] = (
            self._safe_nonnegative_int(ctx.usage_metadata.get("total_tokens"))
            + total_tokens
        )
        response_usage = self._response_usage_metadata(
            response,
            latency_ms=getattr(response, "latency_ms", 0),
            retries=0,
        )
        ctx.usage_metadata["cost"] = float(
            ctx.usage_metadata.get("cost") or 0.0
        ) + response_usage["cost"]

    def _track_variant(self, processor: PdfProcessor, ctx: ExtractionContext) -> str:
        try:
            tracker = VariantTracker()
            variant_result = tracker.check_and_record(
                fingerprint=processor.layout_fingerprint(),
                carrier_name=ctx.classification.get("carrier_name", "unknown"),
                document_type=ctx.classification.get("document_type", "unknown"),
                policy_type=ctx.classification.get("policy_type", "unknown"),
                page_count=processor.get_page_count(),
                file_hash=ctx.file_hash,
            )
            return variant_result.get("status", "known")
        except Exception as exc:
            logger.warning(f"VARIANT TRACKER: unable to record variant: {exc}")
            return "known"

    def _should_attempt_cache(self, processor: PdfProcessor) -> bool:
        return len(processor.early_page_text().strip()) >= 1200


def process_pdf(
    file_bytes,
    api_key,
    status_callback=None,
    force_refresh: bool = False,
    user_policy_type: Optional[str] = None,
    user_document_type: Optional[str] = None,
    correlation_id: Optional[str] = None,
    session=None,
):
    """Compatibility entry point; provider composition lives in ``entry.py``."""
    from .entry import process_pdf as composed_process_pdf

    return composed_process_pdf(
        file_bytes,
        api_key,
        status_callback=status_callback,
        force_refresh=force_refresh,
        user_policy_type=user_policy_type,
        user_document_type=user_document_type,
        correlation_id=correlation_id,
        session=session,
    )

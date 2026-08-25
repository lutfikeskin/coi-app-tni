import time
from typing import Optional

from google import genai

from core.database import get_db_engine, get_session
from core.logger import logger
from core.telemetry import persist_event, new_correlation_id, short_hash
from core.application.usage_service import UsageService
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
from .extraction_outcomes import (
    cache_hit_outcome,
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
from .gemini_transport import GeminiTransport, EXTRACTION_MODEL
from .extraction_contract import extraction_contract_fingerprint
from .extraction_evidence import build_field_evidence
from .pdf_ops import PdfProcessor


def _elapsed_ms(started_at: float) -> int:
    """Nonnegative integer milliseconds measured with the existing monotonic clock."""
    return max(0, round((time.perf_counter() - started_at) * 1000))


def _gemini_context_status(uploaded_file, active_cache) -> str:
    if not active_cache:
        return "unavailable"
    return "created" if uploaded_file else "reused"


class GeminiExtractionPipeline:
    def __init__(self, api_key: str, session):
        self.client = genai.Client(api_key=api_key)
        self.session = session
        self.usage_service = UsageService(self.session)
        self.run_service = ExtractionRunService(self.session)
        self.kb = CarrierKnowledgeBase()
        self._transport = GeminiTransport(self.client, self.usage_service)

    def run(
        self,
        file_bytes: bytes,
        status_callback=None,
        force_refresh: bool = False,
        user_policy_type: Optional[str] = None,
        correlation_id: Optional[str] = None,
    ) -> tuple[Optional[dict], dict, Optional[str]]:
        if user_policy_type is not None and user_policy_type not in POLICY_TYPE_ENUM:
            return None, {"source": "error", "cost": 0}, "Invalid policy type"

        processor = PdfProcessor(file_bytes)
        cache_scope = extraction_result_cache_scope(user_policy_type)
        ctx = ExtractionContext(
            file_bytes=file_bytes,
            file_hash=processor.get_hash(),
            user_selected_policy_type=user_policy_type,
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
            logger.warning(f"Extraction run persistence unavailable: {exc}")

        page_count = processor.get_page_count()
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
            outcome = cache_hit_outcome(
                self.session, cached_result, ctx, page_count, started_at
            )
            self._finish_run(ctx, "cache_hit", outcome.usage, extraction_goal="cache")
            if isinstance(outcome.data, dict):
                outcome.data["_extraction_run_id"] = ctx.extraction_run_id
                outcome.data["_source_document_sha256"] = ctx.file_hash
            return outcome.data, outcome.usage, outcome.error

        uploaded_file = None
        extraction_goal = None
        raw_data = None
        try:
            context_started = time.perf_counter()
            uploaded_file, active_cache = self._prepare_gemini_context(
                file_bytes, processor, ctx, cache_system, status_callback
            )
            self._record_run_step(
                ctx,
                "gemini_context",
                _gemini_context_status(uploaded_file, active_cache),
                duration_ms=_elapsed_ms(context_started),
            )
            if routing_needs_llm_classifier(
                user_policy_type,
                infer_document_type_hint(processor),
                infer_policy_type_hint(processor),
            ):
                if status_callback:
                    status_callback(" Classifying Policy Type...")

            routing_started = time.perf_counter()
            decision = resolve_routing(
                processor=processor,
                user_policy_type=user_policy_type,
                classify_fn=lambda: classify_policy(
                    self._transport,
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
                    "goal": extraction_goal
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
                self._finish_run(ctx, "non_extractable", outcome.usage, extraction_goal=extraction_goal, routing_source=decision.skip_reason)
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
                transport=self._transport,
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

        except Exception as e:
            outcome = exception_outcome(self.session, ctx, started_at, e)
            self._fail_run(ctx, type(e).__name__, outcome.usage)
            return outcome.data, outcome.usage, outcome.error

        finally:
            if uploaded_file:
                cleanup_started = time.perf_counter()
                try:
                    self.client.files.delete(name=uploaded_file.name)
                    cleanup_status = "success"
                except Exception:
                    cleanup_status = "failed"
                self._record_run_step(
                    ctx,
                    "gemini_file_cleanup",
                    cleanup_status,
                    duration_ms=_elapsed_ms(cleanup_started),
                )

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
            final_result["field_evidence"] = build_field_evidence(processor, final_result)
            final_result["policy_data_source"] = ctx.usage_metadata.get(
                "policy_data_source", "full_policy"
            )
            final_result["variant_status"] = ctx.variant_status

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

        outcome = success_outcome(self.session, ctx, started_at, final_result)
        self._finish_run(ctx, "success", outcome.usage, extraction_goal=extraction_goal, routing_source=decision.skip_reason, final_result=final_result)
        final_result["_extraction_run_id"] = ctx.extraction_run_id
        final_result["_source_document_sha256"] = ctx.file_hash
        return outcome.data, outcome.usage, outcome.error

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
        usage["llm_retries"] = self._transport.retries_for(ctx.correlation_id)
        quality_flags = {
            "rejected_coverages": len((result.get("extraction_audit") or {}).get("rejected_coverages") or []),
            "signal_warnings": len((result.get("extraction_audit") or {}).get("coverage_signal_audit") or []),
        }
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
            logger.warning(f"Extraction run finish unavailable: {exc}")

    def _fail_run(self, ctx: ExtractionContext, error_class: str, usage: dict | None) -> None:
        if not ctx.extraction_run_id:
            return
        try:
            self.run_service.record_pipeline_step(ctx.extraction_run_id, "completed", "failed", metadata={"error_class": error_class})
            self.run_service.fail_pipeline_run(ctx.extraction_run_id, error_class, usage)
        except Exception as exc:
            logger.warning(f"Extraction run failure persistence unavailable: {exc}")

    def _prepare_gemini_context(
        self, file_bytes, processor, ctx, cache_system, status_callback
    ):
        if status_callback:
            status_callback(" Checking Context Cache...")
        active_cache = self._transport.get_reusable_cache(ctx.file_hash, cache_system)
        uploaded_file = None

        if not active_cache:
            logger.info("Uploading to Gemini File API...")
            if status_callback:
                status_callback(" Reading the Document...")
            uploaded_file = self._transport.upload_to_gemini(file_bytes)
            logger.info(f"File uploaded: {uploaded_file.name}")

            if status_callback:
                status_callback(" Creating Context Cache...")
            if not cache_system.is_marked_non_cacheable(
                ctx.file_hash
            ) and self._should_attempt_cache(processor):
                active_cache = self._transport.create_cache(uploaded_file)
                if active_cache:
                    cache_system.save_gemini_cache_meta(
                        file_hash=ctx.file_hash,
                        cache_name=active_cache.name,
                        expire_time=getattr(active_cache, "expire_time", None),
                        model=EXTRACTION_MODEL,
                    )
            else:
                cache_system.mark_non_cacheable(
                    ctx.file_hash, "document_too_small_for_cache"
                )
                logger.info("Skipping cache create (small/non-cacheable document).")

        return uploaded_file, active_cache

    def _record_llm_usage(self, ctx, response):
        ctx.usage_metadata["llm_retries"] = ctx.usage_metadata.get(
            "llm_retries", 0
        ) + int(getattr(self._transport, "_last_call_retries", 0))
        if response.usage_metadata:
            ctx.usage_metadata["prompt_tokens"] = (
                response.usage_metadata.prompt_token_count or 0
            )
            ctx.usage_metadata["cached_content_tokens"] = (
                response.usage_metadata.cached_content_token_count or 0
            )
            ctx.usage_metadata["output_tokens"] = (
                response.usage_metadata.candidates_token_count or 0
            )
            ctx.usage_metadata["total_tokens"] = (
                response.usage_metadata.total_token_count or 0
            )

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
    correlation_id: Optional[str] = None,
    session=None,
):
    owns_session = session is None
    if session is None:
        session = get_session(get_db_engine())
    try:
        pipeline = GeminiExtractionPipeline(api_key=api_key, session=session)
        return pipeline.run(
            file_bytes,
            status_callback,
            force_refresh=force_refresh,
            user_policy_type=user_policy_type,
            correlation_id=correlation_id,
        )
    finally:
        if owns_session:
            session.close()

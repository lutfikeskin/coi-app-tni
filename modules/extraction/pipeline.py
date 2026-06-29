import time
from typing import Optional

from google import genai

from core.database import get_db_engine, get_session
from core.logger import logger
from core.telemetry import persist_event, new_correlation_id, short_hash
from core.application.usage_service import UsageService
from core.variant_tracker import VariantTracker

from .knowledge_base import CarrierKnowledgeBase
from .coverage_registry_minify import get_cached_registry_json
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
from .pdf_ops import PdfProcessor


class GeminiExtractionPipeline:
    def __init__(self, api_key: str, session):
        self.client = genai.Client(api_key=api_key)
        self.session = session
        self.usage_service = UsageService(self.session)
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
        cached_result = cache_system.get(ctx.file_hash, cache_scope)
        if cached_result and not force_refresh:
            outcome = cache_hit_outcome(
                self.session, cached_result, ctx, page_count, started_at
            )
            return outcome.data, outcome.usage, outcome.error

        uploaded_file = None
        extraction_goal = None
        raw_data = None
        try:
            uploaded_file, active_cache = self._prepare_gemini_context(
                file_bytes, processor, ctx, cache_system, status_callback
            )

            if routing_needs_llm_classifier(
                user_policy_type,
                infer_document_type_hint(processor),
                infer_policy_type_hint(processor),
            ):
                if status_callback:
                    status_callback(" Classifying Policy Type...")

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

            if not decision.extractable:
                outcome = non_extractable_outcome(
                    self.session,
                    ctx,
                    processor,
                    started_at,
                    self._track_variant,
                )
                return outcome.data, outcome.usage, outcome.error

            if status_callback:
                status_callback(" PerformingExtraction (Universal One-Shot)...")

            registry_json = get_cached_registry_json(decision.scoped_policy_type)
            carrier_ctx = build_carrier_context(
                self.kb,
                early_text_lower=processor.early_page_text_lower(),
                doc_type=ctx.classification.get("document_type", "unknown"),
                policy_type=decision.scoped_policy_type or ctx.policy_type,
                extraction_goal=extraction_goal,
            )
            ctx.carrier_hints = carrier_ctx.carrier_hint_block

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
            )
            self._record_llm_usage(ctx, response)

            raw_data = parse_json_response(response.text, ctx)
            if not raw_data:
                outcome = parse_error_outcome(self.session, ctx, started_at)
                return outcome.data, outcome.usage, outcome.error

            post_error = apply_parsed_extraction(
                raw_data,
                ctx,
                extraction_goal,
                user_policy_type=user_policy_type,
            )
            if post_error:
                outcome = unknown_policy_outcome(self.session, ctx, started_at)
                return outcome.data, outcome.usage, outcome.error

            ctx.variant_status = self._track_variant(processor, ctx)

        except Exception as e:
            outcome = exception_outcome(self.session, ctx, started_at, e)
            return outcome.data, outcome.usage, outcome.error

        finally:
            if uploaded_file:
                try:
                    self.client.files.delete(name=uploaded_file.name)
                except Exception:
                    pass

        if extraction_goal == "endorsement_summary":
            final_result = {
                "classification": ctx.classification,
                "endorsement": ctx.extracted_data.get("endorsement", {}),
                "policy_data_source": "endorsement_summary",
                "variant_status": ctx.variant_status,
            }
        else:
            final_result = assemble_extraction_result(ctx, processor)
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
            final_result["policy_data_source"] = ctx.usage_metadata.get(
                "policy_data_source", "full_policy"
            )
            final_result["variant_status"] = ctx.variant_status

        try:
            cache_system.save(ctx.file_hash, final_result, cache_scope)
        except Exception as e:
            logger.error(f"Failed to save cache: {e}")

        outcome = success_outcome(self.session, ctx, started_at, final_result)
        return outcome.data, outcome.usage, outcome.error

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
                fingerprint=ctx.file_hash,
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

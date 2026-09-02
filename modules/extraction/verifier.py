"""One targeted verifier pass per extraction run.

The pipeline orchestrator calls this helper after the initial deterministic
validation. Gemini SDK types stay in ``gemini_transport``; this module talks
to ``StructuredGenerationProvider.generate_structured`` through the host
transport.
"""

from __future__ import annotations

import time
from typing import Any, Protocol

from .extraction_contract import EXTRACTION_MODEL
from .extraction_types import ExtractionContext
from .validation import ValidationResult


class _VerificationHost(Protocol):
    _transport: Any

    def _apply_deterministic_validation(
        self, final_result: dict, ctx: ExtractionContext, profile: Any
    ) -> ValidationResult: ...

    def _record_llm_usage(self, ctx: ExtractionContext, response: Any) -> None: ...

    def _record_run_step(
        self,
        ctx: ExtractionContext,
        name: str,
        status: str,
        *,
        metadata: dict | None = None,
        duration_ms: int | None = None,
    ) -> None: ...

    def _retry_count(self, correlation_id: str, before: int = 0) -> int: ...

    def _response_usage_metadata(
        self, response: Any, *, latency_ms: int, retries: int
    ) -> dict: ...

    def _safe_nonnegative_int(self, value: Any, default: int = 0) -> int: ...


def _elapsed_ms(started_at: float) -> int:
    return max(0, round((time.perf_counter() - started_at) * 1000))


def _accepted_counts(application: Any) -> dict[str, Any]:
    if application is None or not application.accepted:
        return {
            "corrected_count": 0,
            "unchanged_count": 0,
            "unresolved_count": 0,
            "corrections": (),
            "target_results": (),
        }
    return {
        "corrected_count": int(application.corrected_count),
        "unchanged_count": int(application.unchanged_count),
        "unresolved_count": int(application.unresolved_count),
        "corrections": application.corrections,
        "target_results": application.target_results,
    }


def mark_cached_verification(cached_result: dict, profile: Any) -> None:
    """Preserve prior correction provenance while marking this run provider-free."""
    if profile is None:
        return
    metadata = profile.cached_verification_metadata(cached_result.get("verification"))
    if metadata is not None:
        cached_result["verification"] = metadata


def run_one_verifier_pass(
    host: _VerificationHost,
    final_result: dict,
    ctx: ExtractionContext,
    profile: Any,
    initial_validation: ValidationResult,
    *,
    page_count: int,
    uploaded_file: Any,
    active_cache: Any,
) -> ValidationResult:
    """Run at most one product-owned verifier pass, then M9 once."""
    if profile is None:
        return initial_validation

    try:
        targets = tuple(profile.verification_targets(final_result, initial_validation))
    except Exception:
        targets = ()
    if not targets:
        metadata = profile.verification_metadata(
            (),
            used_in_current_run=False,
            status="not_eligible",
        )
        if metadata is not None:
            final_result["verification"] = metadata
        return initial_validation

    request = profile.build_targeted_verification_request(
        targets,
        document=uploaded_file if active_cache is None else None,
        cache=active_cache,
        correlation_id=ctx.correlation_id,
        model=EXTRACTION_MODEL,
    )

    retry_before = 0
    try:
        retry_before = host._safe_nonnegative_int(
            host._transport.retries_for(ctx.correlation_id)
        )
    except Exception:
        pass
    attempted = False
    status = "unusable_output"
    application = None
    call_started = time.perf_counter()
    usage = None
    try:
        if request is None:
            raise ValueError("targeted verification request unavailable")
        attempted = True
        response = host._transport.generate_structured(request)
        elapsed_ms = _elapsed_ms(call_started)
        retry_count = host._retry_count(ctx.correlation_id, retry_before)
        latency = response.latency_ms if isinstance(response.latency_ms, int) else elapsed_ms
        usage = host._response_usage_metadata(
            response,
            latency_ms=latency,
            retries=retry_count,
        )
        host._record_llm_usage(ctx, response)
        application = profile.apply_targeted_verification(
            response.text,
            final_result,
            targets,
            page_count=page_count,
        )
        if application is not None and application.accepted:
            candidate = application.payload
            if isinstance(candidate, dict):
                final_result.clear()
                final_result.update(candidate)
            status = str(application.status)
        else:
            status = "unusable_output"
    except Exception:
        # A provider failure or unusable response is a completed one-pass
        # attempt. Keep the assembled payload untouched and still perform
        # the one mandatory post-attempt validation below.
        status = "provider_failed" if attempted else "unusable_output"
        usage = {
            "input_tokens": 0,
            "cached_input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "cost": 0.0,
            "latency_ms": _elapsed_ms(call_started),
            "retries": host._retry_count(ctx.correlation_id, retry_before),
        }
        if attempted:
            try:
                ctx.usage_metadata["llm_retries"] = max(
                    host._safe_nonnegative_int(ctx.usage_metadata.get("llm_retries")),
                    host._safe_nonnegative_int(
                        host._transport.retries_for(ctx.correlation_id)
                    ),
                )
            except Exception:
                pass

    if attempted:
        final_validation = host._apply_deterministic_validation(
            final_result, ctx, profile
        )
    else:
        final_validation = initial_validation
    counts = _accepted_counts(application)
    metadata = profile.verification_metadata(
        targets,
        used_in_current_run=attempted,
        status=status,
        call_count=1 if attempted else 0,
        usage=usage,
        **counts,
    )
    if metadata is not None:
        final_result["verification"] = metadata
        verification = metadata
        host._record_run_step(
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

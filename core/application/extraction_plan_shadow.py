"""Ephemeral, log-only observation of an in-memory ExtractionPlan (M08a)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Literal

from core.application.scalar_field_registry import SCALAR_FIELD_EXTRACTOR_IDS
from core.document_intelligence_contracts import ExtractionPlan, ProcessingBudget
from core.telemetry import log_event


EXTRACTION_PLAN_SHADOW_FAILED = "extraction_plan_shadow_failed"
_ShadowStatus = Literal["success", "failure"]

# Public compatibility surface; ordered truth is the scalar registry projection.
REGISTERED_DETERMINISTIC_EXTRACTOR_IDS: tuple[str, ...] = SCALAR_FIELD_EXTRACTOR_IDS


@dataclass(frozen=True)
class ExtractionPlanShadowOutcome:
    """Safe aggregate result of one post-baseline extraction-plan observation."""

    status: _ShadowStatus
    duration_ms: int
    extractor_id_count: int | None = None
    candidate_generation_mode: str | None = None
    failure_code: str | None = None


def build_shadow_extraction_plan(*, candidate_generation_mode: str) -> ExtractionPlan:
    """Build an in-memory plan listing registered extractors when CG is shadowed."""

    extractor_ids = (
        REGISTERED_DETERMINISTIC_EXTRACTOR_IDS
        if candidate_generation_mode == "shadow"
        else ()
    )
    return ExtractionPlan(
        document_type=None,
        policy_type=None,
        extractor_ids=extractor_ids,
        budget=ProcessingBudget(),
    )


def observe_extraction_plan_shadow(
    *,
    candidate_generation_mode: str,
    emit: Callable[..., object] = log_event,
) -> ExtractionPlanShadowOutcome:
    """Build in-memory ExtractionPlan; emit extraction_plan_shadow_observed; never raise."""

    started = time.perf_counter()
    try:
        plan = build_shadow_extraction_plan(
            candidate_generation_mode=candidate_generation_mode
        )
        outcome = ExtractionPlanShadowOutcome(
            status="success",
            duration_ms=_elapsed_ms(started),
            extractor_id_count=len(plan.extractor_ids),
            candidate_generation_mode=candidate_generation_mode,
        )
        _emit_success(outcome, plan.extractor_ids, emit)
        return outcome
    except Exception:
        outcome = ExtractionPlanShadowOutcome(
            status="failure",
            duration_ms=_elapsed_ms(started),
            failure_code=EXTRACTION_PLAN_SHADOW_FAILED,
        )
        _emit_failure(outcome, emit)
        return outcome


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


def _emit_success(
    outcome: ExtractionPlanShadowOutcome,
    extractor_ids: tuple[str, ...],
    emit: Callable[..., object],
) -> None:
    metadata = {
        "mode": "shadow",
        "extractor_id_count": outcome.extractor_id_count,
        "extractor_ids": list(extractor_ids),
        "candidate_generation_mode": outcome.candidate_generation_mode,
        "provider_call_count": 0,
        "retry_count": 0,
        "estimated_cost_usd": 0.0,
    }
    try:
        emit(
            "extraction_plan_shadow_observed",
            status=outcome.status,
            duration_ms=outcome.duration_ms,
            metadata=metadata,
        )
    except Exception:
        pass


def _emit_failure(
    outcome: ExtractionPlanShadowOutcome,
    emit: Callable[..., object],
) -> None:
    metadata = {
        "mode": "shadow",
        "failure_code": EXTRACTION_PLAN_SHADOW_FAILED,
    }
    try:
        emit(
            "extraction_plan_shadow_observed",
            status=outcome.status,
            duration_ms=outcome.duration_ms,
            metadata=metadata,
        )
    except Exception:
        pass

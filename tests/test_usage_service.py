"""Unit tests for UsageService pricing, thinking-token billing, usage_unavailable, and telemetry."""

from __future__ import annotations

from datetime import datetime

import pytest

from core.application.telemetry_queries import (
    TelemetryQueryService,
    build_window,
    health_status,
    usage_aggregate,
)
from core.application.usage_service import UsageService
from core.constants import GEMINI_RESERVED_COST_PER_CALL
from core.database import ApiUsage
from core.logger import logger
from core.platform.config import extraction_inline_pdf_enabled
from modules.extraction.evaluation.live_runner import _estimate_cost
from policyextract.hooks import InMemoryBudgetMeter, token_cost_usd
from policyextract.providers.base import TokenUsage


def test_reserved_cost_constant_is_deduplicated_and_raised():
    assert GEMINI_RESERVED_COST_PER_CALL == pytest.approx(0.10)


def test_pricing_table_includes_gemini_35_and_gemini_4_models():
    for model in (
        "gemini-3.1-flash-lite",
        "gemini-3.5-flash-lite",
        "gemini-4-hydrogen",
        "gemini-4-neon",
        "gemini-4-carbon",
    ):
        assert model in UsageService.PRICING
        entry = UsageService.PRICING[model]
        assert entry["input"] > 0
        assert entry["output"] > 0
        assert entry["cached_input"] > 0


def test_unknown_model_falls_back_to_default_pricing_with_warning():
    messages: list[str] = []
    sink_id = logger.add(
        lambda message: messages.append(message.record["message"]), level="WARNING"
    )
    try:
        pricing = UsageService.pricing_for("gemini-unknown-99")
    finally:
        logger.remove(sink_id)

    assert pricing is UsageService.PRICING["default"]
    assert any("gemini-unknown-99" in msg and "default pricing" in msg for msg in messages)


def test_thinking_tokens_are_billed_at_output_rate_across_cost_helpers(mock_db_session):
    service = UsageService(mock_db_session)
    model = "gemini-3.5-flash-lite"
    pricing = UsageService.PRICING[model]

    cost_service = service._cost_for(
        model,
        input_tokens=1_000,
        output_tokens=200,
        cached_input_tokens=250,
        status="success",
        thoughts_tokens=300,
    )
    expected = 750 * pricing["input"] + 250 * pricing["cached_input"] + 500 * pricing["output"]
    assert cost_service == pytest.approx(expected)

    usage = TokenUsage(
        input_tokens=1_000,
        output_tokens=200,
        cached_input_tokens=250,
        total_tokens=1_500,
        thoughts_tokens=300,
    )
    assert token_cost_usd(pricing, usage) == pytest.approx(expected)

    meter = InMemoryBudgetMeter(
        daily_limit_usd=5.0,
        cost_per_call_usd=0.10,
        pricing={model: pricing},
    )
    reservation = meter.reserve(model=model, request_type="extraction", correlation_id="c1")
    meter.settle(
        reservation,
        model=model,
        usage=usage,
        request_type="extraction",
        correlation_id="c1",
        status="success",
    )
    assert meter.spent_usd == pytest.approx(expected)


def test_usage_unavailable_keeps_reserved_cost_instead_of_zero(mock_db_session):
    service = UsageService(mock_db_session)
    reserved = service.reserve_usage(
        model_name="gemini-3.1-flash-lite",
        request_type="extraction",
        correlation_id="corr-unavail",
        daily_limit=2.5,
        reserved_cost=0.12,
    )
    assert reserved is not None

    settled = service.settle_usage(
        reserved.id,
        model_name="gemini-3.1-flash-lite",
        input_tokens=0,
        output_tokens=0,
        status="usage_unavailable",
        correlation_id="corr-unavail",
    )
    assert settled.status == "usage_unavailable"
    assert settled.cost == pytest.approx(0.12)
    assert service.get_daily_usage() == pytest.approx(0.12)

    # Direct _cost_for call with status="usage_unavailable" keeps reserved cost (not 0.0).
    assert service._cost_for(
        "gemini-3.1-flash-lite", 0, 0, 0, "usage_unavailable", reserved_cost=0.12
    ) == pytest.approx(0.12)
    assert service._cost_for(
        "gemini-3.1-flash-lite", 0, 0, 0, "usage_unavailable"
    ) == pytest.approx(GEMINI_RESERVED_COST_PER_CALL)

    # InMemoryBudgetMeter also keeps the reserved amount on usage_unavailable.
    meter = InMemoryBudgetMeter(daily_limit_usd=1.0, cost_per_call_usd=0.10)
    res = meter.reserve(model="m", request_type="extraction", correlation_id="c2")
    meter.settle(
        res,
        model="m",
        usage=None,
        request_type="extraction",
        correlation_id="c2",
        status="usage_unavailable",
    )
    assert meter.spent_usd == pytest.approx(0.10)


def test_live_runner_estimate_cost_reads_usage_service_pricing_and_thoughts_tokens():
    pricing = UsageService.PRICING["gemini-4-hydrogen"]
    estimated = _estimate_cost(
        {
            "extraction_model": "gemini-4-hydrogen",
            "prompt_tokens": 2_000,
            "cached_content_tokens": 500,
            "output_tokens": 300,
            "thoughts_tokens": 700,
        }
    )
    expected = 1_500 * pricing["input"] + 500 * pricing["cached_input"] + 1_000 * pricing["output"]
    assert estimated == pytest.approx(expected)


def test_live_runner_estimate_cost_preserves_usage_unavailable_reservation():
    assert _estimate_cost({"usage_unavailable_calls": 1}) == pytest.approx(
        GEMINI_RESERVED_COST_PER_CALL
    )
    assert _estimate_cost(
        {"usage_unavailable_calls": 2, "usage_unavailable_cost": 0.25}
    ) == pytest.approx(0.25)
    assert _estimate_cost(
        {
            "extraction_model": "gemini-3.1-flash-lite",
            "prompt_tokens": 100,
            "output_tokens": 10,
            "thoughts_tokens": 20,
            "usage_unavailable_calls": 1,
        }
    ) == pytest.approx(0.000070 + GEMINI_RESERVED_COST_PER_CALL)


def test_telemetry_distinguishes_usage_unavailable_from_hard_errors(mock_db_session):
    now = datetime.utcnow()
    mock_db_session.add_all(
        [
            ApiUsage(
                timestamp=now,
                model_name="gemini-3.1-flash-lite",
                input_tokens=100,
                output_tokens=20,
                cost=0.001,
                status="success",
                request_type="extraction",
                correlation_id="corr-ok",
                latency_ms=100,
            ),
            ApiUsage(
                timestamp=now,
                model_name="gemini-3.1-flash-lite",
                input_tokens=0,
                output_tokens=0,
                cost=0.10,
                status="usage_unavailable",
                request_type="extraction",
                correlation_id="corr-unavail",
                latency_ms=120,
            ),
            ApiUsage(
                timestamp=now,
                model_name="gemini-3.1-flash-lite",
                input_tokens=0,
                output_tokens=0,
                cost=0.0,
                status="failure",
                request_type="extraction",
                correlation_id="corr-err",
                error_message="RuntimeError",
                latency_ms=50,
            ),
        ]
    )
    mock_db_session.commit()

    window = build_window("Last 7 days")
    agg = usage_aggregate(mock_db_session, window)
    assert agg.calls == 3
    assert agg.success == 1
    assert agg.usage_unavailable == 1
    assert agg.issues == 1
    assert agg.spend == pytest.approx(0.101)

    incidents = TelemetryQueryService(mock_db_session).incident_dataframe(window)
    assert list(incidents["correlation_id"]) == ["corr-err"]

    # Without the hard failure, usage_unavailable alone does not mark health Critical.
    mock_db_session.query(ApiUsage).filter_by(correlation_id="corr-err").delete()
    mock_db_session.commit()
    agg_clean = usage_aggregate(mock_db_session, window)
    assert agg_clean.issues == 0
    assert agg_clean.usage_unavailable == 1
    label, tone, _note = health_status(0.0, agg_clean.issues, 0)
    assert (label, tone) == ("Healthy", "healthy")


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, True),
        ({"EXTRACTION_INLINE_PDF": ""}, True),
        ({"EXTRACTION_INLINE_PDF": "true"}, True),
        ({"EXTRACTION_INLINE_PDF": "1"}, True),
        ({"EXTRACTION_INLINE_PDF": "false"}, False),
        ({"EXTRACTION_INLINE_PDF": "0"}, False),
        ({"EXTRACTION_INLINE_PDF": "no"}, False),
        ({"EXTRACTION_INLINE_PDF": "off"}, False),
    ],
)
def test_extraction_inline_pdf_defaults_true_and_supports_opt_out(env, expected):
    assert extraction_inline_pdf_enabled(env) is expected

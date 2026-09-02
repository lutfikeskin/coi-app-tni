"""Privacy-safe evaluation report projections."""

from __future__ import annotations

import hashlib
from typing import Any

from .contract import (
    M07_DIAGNOSTIC_PROTOCOL_VERSION,
    M07_PROTOCOL_ID,
    M07_PROTOCOL_VERSION,
    M07_REPEAT_COUNT,
    _FROZEN_QUALITY_PATHS,
    _TRACKED_COHORT_KEYS,
    _TRACKED_METRIC_KEYS,
    _TRACKED_READINESS_KEYS,
)

def _public_readiness(readiness: dict[str, Any]) -> dict[str, Any]:
    missing_ids = readiness.get("missing_or_invalid_fixture_ids") or []
    return {
        "schema_version": readiness.get("schema_version"),
        "sanitized_count": readiness.get("sanitized_count"),
        "available_sanitized_count": readiness.get("available_sanitized_count"),
        "required_release_fixture_count": readiness.get(
            "required_release_fixture_count"
        ),
        "missing_or_invalid_fixture_count": len(missing_ids),
        "private_holdout_count": readiness.get("private_holdout_count"),
        "required_private_holdout_count": readiness.get(
            "required_private_holdout_count"
        ),
        "sanitized_ready": readiness.get("sanitized_ready"),
        "private_holdout_ready": readiness.get("private_holdout_ready"),
        "release_ready": readiness.get("release_ready"),
    }


def _public_live_metrics(metrics: dict[str, Any]) -> dict[str, Any]:
    public = {
        key: value for key, value in metrics.items() if key != "cases"
    }
    public["failures"] = [
        {
            "carrier": failure.get("carrier"),
            "document_type": failure.get("document_type"),
            "policy_type": failure.get("policy_type"),
            "fields": list(failure.get("fields") or []),
        }
        for failure in public.get("failures") or []
    ]
    return public


def _tracked_baseline_payload(report: dict[str, Any]) -> dict[str, Any]:
    """Return the minimized schema-4 aggregate that may be committed."""
    contract = report.get("contract") or {}
    cohort = report.get("cohort") or {}
    readiness = report.get("readiness") or {}
    metrics = report.get("metrics") or {}
    return {
        "schema_version": report.get("schema_version"),
        "live_execution": True,
        "tier": report.get("tier"),
        "contract": {
            "version": contract.get("version"),
            "routing_model": contract.get("routing_model"),
            "extraction_model": contract.get("extraction_model"),
            "thinking_budget": contract.get("thinking_budget"),
            "config_fingerprint": contract.get("config_fingerprint"),
            "cache_version": contract.get("cache_version"),
        },
        "metrics_contract": report.get("metrics_contract"),
        "cohort": {
            key: cohort.get(key) for key in _TRACKED_COHORT_KEYS if key in cohort
        },
        "readiness": {
            key: readiness.get(key)
            for key in _TRACKED_READINESS_KEYS
            if key in readiness
        },
        "metrics": {
            key: metrics.get(key) for key in _TRACKED_METRIC_KEYS if key in metrics
        },
    }


def _public_m07_gate(gate: dict[str, Any]) -> dict[str, Any]:
    from .m07_gate import (
        _safe_m07_stage_aggregates,
        _safe_number,
        _safe_repeat_metrics,
    )

    safe_reasons = {
        "baseline_unavailable",
        "baseline_tier_mismatch",
        "cohort_fingerprint_mismatch",
        "baseline_cohort_incomplete",
        "live_authorization_required",
        "repeat_authorization_required",
        "gemini_api_key_required",
        "sanitized_tier_required",
        "complete_sanitized_cohort_required",
        "repeat_count_must_be_three",
        "positive_provider_cost_cap_required",
        "semantic_contract_changed",
        "latency_baseline_unavailable",
        "provider_cost_cap_reached",
        "missing_diagnostic_aggregates",
        "incomplete_sample",
        "incomplete_measured_samples",
        "sample_execution_error",
        "quality_comparison_failed",
    }

    def public_reasons(values: Any) -> list[str]:
        if not isinstance(values, list):
            return []
        result = []
        for value in values:
            if not isinstance(value, str):
                continue
            if value in safe_reasons:
                result.append(value)
                continue
            if value.startswith("quality:") and value[8:] in _FROZEN_QUALITY_PATHS:
                result.append(value)
                continue
            if value in {
                "cold_latency_regression",
                "warm_latency_regression",
                "incomplete_cold_latency_samples",
                "incomplete_warm_latency_samples",
            }:
                result.append(value)
        return result

    samples = []
    for sample in gate.get("samples") or []:
        if not isinstance(sample, dict):
            continue
        condition = sample.get("condition")
        role = sample.get("role")
        ordinal = sample.get("ordinal")
        if condition not in {"cold", "warm"} or role not in {
            "primer",
            "measured",
        }:
            continue
        if not isinstance(ordinal, int) or isinstance(ordinal, bool):
            continue
        p95 = sample.get("p95_duration_ms")
        if not isinstance(p95, int) or isinstance(p95, bool) or p95 < 0:
            p95 = None
        samples.append(
            {
                "condition": condition,
                "ordinal": ordinal,
                "role": role,
                "complete_case_set": sample.get("complete_case_set") is True,
                "metrics": _safe_repeat_metrics(sample.get("metrics") or {}),
                "estimated_cost": round(
                    _safe_number(sample.get("estimated_cost")), 6
                ),
                "p95_duration_ms": p95 if role == "measured" else None,
                "diagnostic_stage_aggregates": (
                    _safe_m07_stage_aggregates(
                        sample.get("diagnostic_stage_aggregates")
                    )
                    if sample.get("complete_case_set") is True
                    else {}
                ),
            }
        )

    latency = {}
    for condition in ("cold", "warm"):
        source = gate.get("latency", {}).get(condition, {})
        series = [
            value
            for value in source.get("p95_duration_ms_samples") or []
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0
        ]
        median = source.get("median_p95_duration_ms")
        if not isinstance(median, int) or isinstance(median, bool) or median < 0:
            median = None
        latency[condition] = {
            "p95_duration_ms_samples": series,
            "median_p95_duration_ms": median,
        }

    cohort = gate.get("cohort") or {}
    baseline = gate.get("baseline") or {}
    quality = gate.get("quality") or {}
    decision = gate.get("decision") or {}
    provider_cost = gate.get("provider_cost") or {}
    return {
        "protocol_id": M07_PROTOCOL_ID,
        "protocol_version": M07_PROTOCOL_VERSION,
        "repeat_count": M07_REPEAT_COUNT,
        "diagnostic": {
            "protocol_version": M07_DIAGNOSTIC_PROTOCOL_VERSION,
        },
        "cohort": {
            "manifest_fingerprint": cohort.get("manifest_fingerprint"),
            "case_count": (
                cohort.get("case_count")
                if isinstance(cohort.get("case_count"), int)
                and not isinstance(cohort.get("case_count"), bool)
                else 0
            ),
        },
        "baseline": {
            "semantic_contract_changed": baseline.get(
                "semantic_contract_changed"
            )
            is True,
            "cache_identity_changed": baseline.get("cache_identity_changed")
            is True,
            "inherited_critical_parity": baseline.get(
                "inherited_critical_parity"
            )
            is True,
        },
        "samples": samples,
        "latency": latency,
        "quality": {
            "passed": quality.get("passed") is True,
            "regressions": [
                value
                for value in quality.get("regressions") or []
                if isinstance(value, str)
                and (
                    value in _FROZEN_QUALITY_PATHS
                    or value == "complete_case_set"
                    or value == "semantic_contract_changed"
                )
            ],
        },
        "decision": {
            "passed": decision.get("passed") is True,
            "reasons": public_reasons(decision.get("reasons")),
        },
        "provider_cost": {
            "authorized_cap_usd": round(
                _safe_number(provider_cost.get("authorized_cap_usd")), 6
            ),
            "aggregate_spent_usd": round(
                _safe_number(provider_cost.get("aggregate_spent_usd")), 6
            ),
        },
    }


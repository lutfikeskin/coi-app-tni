"""M07 live-gate protocol: isolated repeats, latency series, and decision."""

from __future__ import annotations

import inspect
import math
import os
import shutil
import tempfile
from collections.abc import Callable
from contextlib import contextmanager
from typing import Any

from .contract import (
    _FROZEN_QUALITY_PATHS,
    M07_DIAGNOSTIC_PROTOCOL_VERSION,
    M07_DIAGNOSTIC_STAGES,
    M07_PROTOCOL_ID,
    M07_PROTOCOL_VERSION,
    M07_REPEAT_COUNT,
    _cache_identity_changed,
    _semantic_contract_changed,
)
from .live_runner import _max_case_cost_usd, _run_live_cases
from .report import _nearest_rank_percentile, _nested_metric, _quality_gate


def _m07_stage_aggregates(steps: Any) -> dict[str, dict[str, int]]:
    """Aggregate one run's declared diagnostic stages from durable steps.

    Missing, malformed, negative, duplicate, and undeclared entries are
    ignored so raw step data can never reach a persisted artifact.
    """
    aggregates: dict[str, dict[str, int]] = {}
    if not isinstance(steps, list):
        return aggregates
    counted: set[str] = set()
    for entry in steps:
        if not isinstance(entry, dict):
            continue
        stage = entry.get("name")
        if stage not in M07_DIAGNOSTIC_STAGES or stage in counted:
            continue
        duration = entry.get("duration_ms")
        if isinstance(duration, bool) or not isinstance(duration, int) or duration < 0:
            continue
        counted.add(stage)
        aggregates[stage] = {
            "completed_step_count": 1,
            "total_duration_ms": duration,
            "maximum_duration_ms": duration,
        }
    return aggregates


def _cohort_m07_stage_aggregates(
    per_run: list[dict[str, dict[str, int]]],
) -> dict[str, dict[str, int]]:
    """Combine per-run aggregates into cohort totals for completed runs."""
    combined: dict[str, list[int]] = {}
    for aggregates in per_run:
        for stage, entry in aggregates.items():
            combined.setdefault(stage, []).append(entry["total_duration_ms"])
    return {
        stage: {
            "completed_step_count": len(durations),
            "total_duration_ms": sum(durations),
            "maximum_duration_ms": max(durations),
        }
        for stage, durations in sorted(combined.items())
    }


def _safe_m07_stage_aggregates(value: Any) -> dict[str, dict[str, int]]:
    """Project raw aggregate maps onto the sanitized public shape."""
    safe: dict[str, dict[str, int]] = {}
    if not isinstance(value, dict):
        return safe
    for stage in M07_DIAGNOSTIC_STAGES:
        entry = value.get(stage)
        if not isinstance(entry, dict):
            continue
        fields: list[int] = []
        for key in (
            "completed_step_count",
            "total_duration_ms",
            "maximum_duration_ms",
        ):
            item = entry.get(key)
            if isinstance(item, bool) or not isinstance(item, int) or item < 0:
                fields = []
                break
            fields.append(item)
        if len(fields) == 3:
            safe[stage] = {
                "completed_step_count": fields[0],
                "total_duration_ms": fields[1],
                "maximum_duration_ms": fields[2],
            }
    return safe


def _safe_repeat_metrics(metrics: dict[str, Any]) -> dict[str, Any]:
    safe: dict[str, Any] = {}

    def set_path(path: str, value: Any) -> None:
        current = safe
        parts = path.split(".")
        for part in parts[:-1]:
            current = current.setdefault(part, {})
        current[parts[-1]] = value

    for path in _FROZEN_QUALITY_PATHS:
        value = _nested_metric(metrics, path)
        if value is not None:
            set_path(path, value)
    for key in (
        "case_count",
        "passed",
        "available_case_count",
        "complete_case_set",
        "coverage_error_count",
        "silent_critical_error_count",
    ):
        if key in metrics:
            safe[key] = metrics[key]
    expected_disp = metrics.get("expected_dispositions")
    if isinstance(expected_disp, dict):
        safe_expected = {
            k: expected_disp[k]
            for k in ("labelled_count", "match_count", "missed_review_count")
            if isinstance(expected_disp.get(k), int) and not isinstance(expected_disp.get(k), bool)
        }
        if safe_expected:
            safe["expected_dispositions"] = safe_expected
    return safe


@contextmanager
def _isolated_cache_directory(
    directory_factory: Callable[[], str] | None = None,
    cleanup: Callable[[str], None] | None = None,
):
    directory_factory = directory_factory or (lambda: tempfile.mkdtemp(prefix="m07-gate-cache-"))
    cleanup = cleanup or (lambda path: shutil.rmtree(path, ignore_errors=True))
    previous = os.environ.get("EXTRACTION_CACHE_DIR")
    cache_directory = str(directory_factory())
    os.environ["EXTRACTION_CACHE_DIR"] = cache_directory
    try:
        yield cache_directory
    finally:
        if previous is None:
            os.environ.pop("EXTRACTION_CACHE_DIR", None)
        else:
            os.environ["EXTRACTION_CACHE_DIR"] = previous
        cleanup(cache_directory)


def _safe_number(value: Any, default: float = 0.0) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = float(value)
        if math.isfinite(value):
            return value
    return default


def _repeat_sample(
    condition: str,
    ordinal: int,
    role: str,
    result: dict[str, Any],
) -> dict[str, Any]:
    metrics = result if isinstance(result, dict) else {}
    p95 = metrics.get("p95_duration_ms") if role == "measured" else None
    if not isinstance(p95, int) or isinstance(p95, bool) or p95 < 0:
        p95 = None
    complete_case_set = metrics.get("complete_case_set") is True
    return {
        "condition": condition,
        "ordinal": ordinal,
        "role": role,
        "complete_case_set": complete_case_set,
        "metrics": _safe_repeat_metrics(metrics),
        "estimated_cost": round(_safe_number(metrics.get("estimated_cost")), 6),
        "p95_duration_ms": p95,
        "diagnostic_stage_aggregates": (
            _safe_m07_stage_aggregates(metrics.get("diagnostic_stage_aggregates"))
            if complete_case_set
            else {}
        ),
    }


def _invoke_gate_runner(
    runner: Callable[..., dict[str, Any]],
    api_key: str,
    max_cases: int,
    tier: str,
    remaining_cost_usd: float,
    *,
    steps_lookup: Callable[[int], Any] | None = None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "tier": tier,
        "force_refresh": True,
        "max_provider_cost_usd": remaining_cost_usd,
        "steps_lookup": steps_lookup,
    }
    try:
        parameters = inspect.signature(runner).parameters
    except (TypeError, ValueError):
        parameters = {}
    accepts_kwargs = any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    )
    if not accepts_kwargs and parameters:
        kwargs = {name: value for name, value in kwargs.items() if name in parameters}
    return runner(api_key, max_cases, **kwargs)


def _run_m07_gate(
    *,
    current_report: dict[str, Any],
    baseline: dict[str, Any] | None,
    api_key: str,
    max_cases: int,
    authorized_cap_usd: float,
    tier: str = "sanitized",
    runner: Callable[..., dict[str, Any]] | None = None,
    directory_factory: Callable[[], str] | None = None,
    cleanup: Callable[[str], None] | None = None,
    steps_lookup: Callable[[int], Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    runner = runner or _run_live_cases
    current_contract = current_report.get("contract") or {}
    baseline_contract = (baseline or {}).get("contract") or {}
    semantic_changed = _semantic_contract_changed(
        baseline_contract,
        current_contract,
    )
    cache_changed = _cache_identity_changed(
        baseline_contract,
        current_contract,
    )
    gate: dict[str, Any] = {
        "protocol_id": M07_PROTOCOL_ID,
        "protocol_version": M07_PROTOCOL_VERSION,
        "repeat_count": M07_REPEAT_COUNT,
        "diagnostic": {
            "protocol_version": M07_DIAGNOSTIC_PROTOCOL_VERSION,
        },
        "cohort": {
            "manifest_fingerprint": current_report.get("cohort", {}).get("manifest_fingerprint"),
            "case_count": max_cases,
        },
        "baseline": {
            "semantic_contract_changed": semantic_changed,
            "cache_identity_changed": cache_changed,
            "inherited_critical_parity": False,
        },
        "samples": [],
        "latency": {
            "cold": {
                "p95_duration_ms_samples": [],
                "median_p95_duration_ms": None,
            },
            "warm": {
                "p95_duration_ms_samples": [],
                "median_p95_duration_ms": None,
            },
        },
        "quality": {
            "passed": False,
            "regressions": [],
        },
        "decision": {
            "passed": False,
            "reasons": [],
        },
        "provider_cost": {
            "authorized_cap_usd": round(authorized_cap_usd, 6),
            "aggregate_spent_usd": 0.0,
        },
    }
    reasons: list[str] = []
    if baseline is None:
        reasons.append("baseline_unavailable")
    if semantic_changed:
        reasons.append("semantic_contract_changed")
    baseline_metrics = (baseline or {}).get("metrics") or {}
    baseline_p95 = baseline_metrics.get("p95_duration_ms")
    if not isinstance(baseline_p95, (int, float)) or isinstance(baseline_p95, bool):
        reasons.append("latency_baseline_unavailable")

    if reasons:
        gate["decision"]["reasons"] = reasons
        return gate, None

    aggregate_spent = 0.0
    sample_costs: list[float] = []
    measured_results: list[tuple[str, dict[str, Any]]] = []
    all_sample_results: list[tuple[str, dict[str, Any]]] = []
    stop = False

    def run_sample(condition: str, ordinal: int, role: str) -> None:
        nonlocal aggregate_spent, stop
        remaining = max(0.0, authorized_cap_usd - aggregate_spent)
        # Reserve the worst plausible sample cost (largest completed sample, or
        # the per-case ceiling times the cohort size) before invoking the
        # runner, so the authorized cap is never exceeded by a whole sample.
        reserve = max(
            max(sample_costs, default=0.0),
            _max_case_cost_usd() * max(1, int(max_cases)),
        )
        if aggregate_spent + reserve > authorized_cap_usd:
            reasons.append("provider_cost_cap_reached")
            stop = True
            return
        try:
            result = _invoke_gate_runner(
                runner,
                api_key,
                max_cases,
                tier,
                remaining,
                steps_lookup=steps_lookup,
            )
        except Exception:
            result = {
                "complete_case_set": False,
                "estimated_cost": 0.0,
                "p95_duration_ms": None,
            }
            reasons.append("sample_execution_error")
        if not isinstance(result, dict):
            result = {
                "complete_case_set": False,
                "estimated_cost": 0.0,
                "p95_duration_ms": None,
            }
            reasons.append("sample_execution_error")
        sample_cost = max(0.0, _safe_number(result.get("estimated_cost")))
        aggregate_spent += sample_cost
        sample_costs.append(sample_cost)
        gate["samples"].append(_repeat_sample(condition, ordinal, role, result))
        all_sample_results.append((condition, result))
        if role == "measured":
            measured_results.append((condition, result))
        if result.get("cost_cap_reached") or aggregate_spent >= authorized_cap_usd:
            reasons.append("provider_cost_cap_reached")
            stop = True
        if result.get("complete_case_set") is not True:
            reasons.append("incomplete_sample")
            stop = True
        elif steps_lookup is not None and not _safe_m07_stage_aggregates(
            result.get("diagnostic_stage_aggregates")
        ):
            # An otherwise complete diagnostic sample without sanitized stage
            # aggregates is non-diagnostic: record one privacy-safe failure
            # reason and stop before spending further authorized budget.
            reasons.append("missing_diagnostic_aggregates")
            stop = True

    for ordinal in range(1, M07_REPEAT_COUNT + 1):
        if stop:
            break
        with _isolated_cache_directory(directory_factory, cleanup):
            run_sample("cold", ordinal, "measured")
    for ordinal in range(1, M07_REPEAT_COUNT + 1):
        if stop:
            break
        with _isolated_cache_directory(directory_factory, cleanup):
            run_sample("warm", ordinal, "primer")
            if not stop:
                run_sample("warm", ordinal, "measured")

    measured_count = len(measured_results)
    if measured_count != M07_REPEAT_COUNT * 2:
        reasons.append("incomplete_measured_samples")

    expected_sample_count = M07_REPEAT_COUNT * 3
    sample_count = len(all_sample_results)
    # Frozen quality parity covers every completed sample, including warm
    # primers; latency statistics stay limited to the measured samples.
    quality_results: list[dict[str, Any]] = [
        _quality_gate(
            result,
            baseline_metrics,
            semantic_contract_changed=semantic_changed,
        )
        for _condition, result in all_sample_results
    ]
    quality_regressions = list(
        dict.fromkeys(reason for result in quality_results for reason in result["regressions"])
    )
    quality_passed = (
        sample_count == expected_sample_count
        and bool(quality_results)
        and all(result["passed"] for result in quality_results)
    )
    inherited_parity = (
        sample_count == expected_sample_count
        and bool(quality_results)
        and all(result["inherited_critical_parity"] for result in quality_results)
    )
    gate["baseline"]["inherited_critical_parity"] = inherited_parity
    gate["quality"] = {
        "passed": quality_passed,
        "regressions": quality_regressions,
    }
    if not quality_passed:
        reasons.extend(f"quality:{value}" for value in quality_regressions)
        if not quality_regressions:
            reasons.append("quality_comparison_failed")

    for condition in ("cold", "warm"):
        series = [
            int(result["p95_duration_ms"])
            for sample_condition, result in measured_results
            if sample_condition == condition
            and isinstance(result.get("p95_duration_ms"), int)
            and not isinstance(result.get("p95_duration_ms"), bool)
        ]
        if len(series) != M07_REPEAT_COUNT:
            reasons.append(f"incomplete_{condition}_latency_samples")
            continue
        median = _nearest_rank_percentile(series, 0.5)
        gate["latency"][condition] = {
            "p95_duration_ms_samples": series,
            "median_p95_duration_ms": median,
        }
        if median > baseline_p95:
            reasons.append(f"{condition}_latency_regression")

    gate["provider_cost"]["aggregate_spent_usd"] = round(aggregate_spent, 6)
    gate["decision"] = {
        "passed": not reasons,
        "reasons": list(dict.fromkeys(reasons)),
    }
    current_metrics = measured_results[-1][1] if measured_results else None
    return gate, current_metrics

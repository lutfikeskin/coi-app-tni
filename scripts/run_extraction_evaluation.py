"""Report extraction readiness and optionally run provider-backed evaluation."""

from __future__ import annotations

import hashlib
import inspect
import json
import math
import os
import shutil
import sys
import tempfile
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from accuracy_harness import fixture_inventory, manifest_readiness  # pyright: ignore[reportMissingImports]
from core.extraction_contract import (
    EXTRACTION_CONTRACT_VERSION,
    EXTRACTION_MODEL,
    ROUTING_MODEL,
    THINKING_BUDGET,
    extraction_contract_fingerprint,
)

REPORT_SCHEMA_VERSION = 4
COHORT_AUTHORITY = "accuracy_manifest"
COHORT_PATH = "tests/accuracy_manifest.json"
DEFAULT_BASELINE_REPORT = ROOT / "tests" / "accuracy_baseline.json"
M07_PROTOCOL_ID = "m07_live_gate"
M07_PROTOCOL_VERSION = 1
M07_REPEAT_COUNT = 3
M07_DIAGNOSTIC_PROTOCOL_VERSION = 1
M07_DIAGNOSTIC_STAGES: tuple[str, ...] = (
    "cache_lookup",
    "gemini_context",
    "routing",
    "invocation",
    "response_parse",
    "postprocess",
    "gemini_file_cleanup",
    "assembly",
    "local_cache_save",
)
_TRACKED_COHORT_KEYS = ("authority", "tier", "manifest_fingerprint")
_TRACKED_READINESS_KEYS = (
    "schema_version",
    "sanitized_count",
    "available_sanitized_count",
    "required_release_fixture_count",
    "missing_or_invalid_fixture_count",
    "private_holdout_count",
    "required_private_holdout_count",
    "sanitized_ready",
    "private_holdout_ready",
    "release_ready",
)
_TRACKED_METRIC_KEYS = (
    "case_count",
    "passed",
    "document_accuracy",
    "compared_field_count",
    "correct_field_count",
    "field_accuracy",
    "critical_error_count",
    "warning_count",
    "available_case_count",
    "complete_case_set",
    "coverage_error_count",
    "token_totals",
    "estimated_cost",
    "p95_duration_ms",
    "critical_scalars",
    "collections",
    "coverage",
    "correction_burden",
)
METRICS_CONTRACT = {
    "critical_scalars": {"category": "policy"},
    "collections": {"category": "collection_count"},
    "coverage": {
        "metrics": ["precision", "recall"],
        "precision_scope": "exhaustive_structured",
    },
    "cost": {"field": "estimated_cost"},
    "latency": {"field": "p95_duration_ms", "aggregation": "p95"},
    "correction_burden": {
        "source": "golden_reference_proxy",
        "observed_reviewer_corrections_available": False,
    },
}
_FROZEN_METRIC_PATHS = (
    "passed",
    "document_accuracy",
    "field_accuracy",
    "critical_error_count",
    "warning_count",
    "estimated_cost",
    "p95_duration_ms",
    "critical_scalars.accuracy",
    "critical_scalars.compared_field_count",
    "critical_scalars.correct_field_count",
    "critical_scalars.critical_error_count",
    "critical_scalars.warning_count",
    "collections.accuracy",
    "collections.compared_field_count",
    "collections.correct_field_count",
    "collections.critical_error_count",
    "collections.warning_count",
    "coverage.precision",
    "coverage.recall",
    "correction_burden.mismatch_count",
    "correction_burden.critical_mismatch_count",
    "correction_burden.warning_mismatch_count",
    "correction_burden.documents_with_mismatch",
    "correction_burden.mismatches_per_document",
)
_FROZEN_QUALITY_PATHS = tuple(
    path for path in _FROZEN_METRIC_PATHS
    if path not in {"estimated_cost", "p95_duration_ms"}
)
_HIGHER_IS_BETTER_PATHS = {
    "passed",
    "document_accuracy",
    "field_accuracy",
    "critical_scalars.accuracy",
    "critical_scalars.correct_field_count",
    "collections.accuracy",
    "collections.correct_field_count",
    "coverage.precision",
    "coverage.recall",
}
_SEMANTIC_CONTRACT_KEYS = (
    "version",
    "routing_model",
    "extraction_model",
    "thinking_budget",
    "config_fingerprint",
)


def _safe_fingerprint(*values: Any) -> str:
    payload = "|".join("" if value is None else str(value) for value in values)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _contract_identity() -> dict[str, Any]:
    from modules.extraction.cache_version import CACHE_VERSION

    return {
        "version": EXTRACTION_CONTRACT_VERSION,
        "routing_model": ROUTING_MODEL,
        "extraction_model": EXTRACTION_MODEL,
        "thinking_budget": THINKING_BUDGET,
        "config_fingerprint": extraction_contract_fingerprint(),
        "cache_version": CACHE_VERSION,
    }


def _report_identity(contract: dict[str, Any] | None) -> str:
    contract = contract or {}
    return _safe_fingerprint(
        contract.get("config_fingerprint"),
        contract.get("cache_version"),
    )


def _semantic_contract_changed(
    baseline_contract: dict[str, Any] | None,
    current_contract: dict[str, Any] | None,
) -> bool:
    baseline_contract = baseline_contract or {}
    current_contract = current_contract or {}
    return any(
        baseline_contract.get(key) != current_contract.get(key)
        for key in _SEMANTIC_CONTRACT_KEYS
    )


def _cache_identity_changed(
    baseline_contract: dict[str, Any] | None,
    current_contract: dict[str, Any] | None,
) -> bool:
    baseline_contract = baseline_contract or {}
    current_contract = current_contract or {}
    return baseline_contract.get("cache_version") != current_contract.get(
        "cache_version"
    )


def _manifest_fingerprint() -> str:
    path = ROOT / COHORT_PATH
    try:
        content = path.read_bytes()
    except OSError:
        content = b""
    return hashlib.sha256(content).hexdigest()[:16]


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


def _live_cases(tier: str = "sanitized") -> list[dict[str, Any]]:
    """Return the live cohort from the accuracy manifest, not directory discovery."""
    cases = []
    for fixture in fixture_inventory():
        include_sanitized = tier in {"sanitized", "release"}
        if (
            not include_sanitized
            or fixture.get("tier") != "sanitized"
            or not fixture.get("available")
        ):
            continue
        cases.append(
            {
                **fixture,
                "pdf_path": ROOT / str(fixture["pdf_path"]),
                "golden_path": ROOT / str(fixture["golden_path"]),
            }
        )

    private_root = os.getenv("EXTRACTION_PRIVATE_ACCURACY_ROOT")
    if tier in {"private", "release"} and private_root:
        root = Path(private_root)
        if root.exists():
            for golden_path in sorted(root.rglob("*.json")):
                if golden_path.name == "ontology_golden.json":
                    continue
                pdf_path = golden_path.with_suffix(".pdf")
                if not pdf_path.is_file():
                    continue
                relative_key = str(golden_path.relative_to(root).with_suffix(""))
                fixture_digest = hashlib.sha256(
                    relative_key.encode("utf-8")
                ).hexdigest()[:12]
                cases.append(
                    {
                        "id": f"private:{fixture_digest}",
                        "tier": "private",
                        "pdf_path": pdf_path,
                        "golden_path": golden_path,
                    }
                )
    return cases


def _estimate_cost(usage: dict) -> float:
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    cached_tokens = int(usage.get("cached_content_tokens") or 0)
    fresh = max(0, prompt_tokens - cached_tokens)
    cached = min(prompt_tokens, cached_tokens)
    output = int(usage.get("output_tokens") or 0)
    return (
        fresh * 0.25 / 1_000_000
        + cached * 0.025 / 1_000_000
        + output * 1.50 / 1_000_000
    )


def _durable_run_usage(
    result: dict | None,
    fallback_usage: dict,
    *,
    lookup_run=None,
) -> dict:
    """Use durable totals and contract identity so routing calls are included."""
    run_id = result.get("_extraction_run_id") if isinstance(result, dict) else None
    if not run_id:
        return fallback_usage
    if lookup_run is None:
        from core.database import ExtractionRun, get_db_engine, get_session

        session = get_session(get_db_engine())
        try:
            run = session.get(ExtractionRun, int(run_id))
        finally:
            session.close()
    else:
        run = lookup_run(int(run_id))
    if run is None:
        return fallback_usage
    return {
        **fallback_usage,
        "source": run.source or fallback_usage.get("source"),
        "duration_ms": run.duration_ms or fallback_usage.get("duration_ms"),
        "prompt_tokens": run.input_tokens or 0,
        "cached_content_tokens": run.cached_input_tokens or 0,
        "output_tokens": run.output_tokens or 0,
        "total_tokens": run.total_tokens or 0,
        "cost": run.cost,
        "contract_version": run.contract_version,
        "routing_model": run.routing_model,
        "extraction_model": run.extraction_model,
        "config_fingerprint": run.config_fingerprint,
        "document_type": run.document_type,
        "policy_type": run.resolved_policy_type,
    }


def _durable_run_steps(run_id: int) -> Any:
    """Read a run's bounded steps in memory without persisting anything."""
    from core.database import ExtractionRun, get_db_engine, get_session

    session = get_session(get_db_engine())
    try:
        run = session.get(ExtractionRun, int(run_id))
        return run.steps_json if run is not None else None
    finally:
        session.close()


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
        if (
            isinstance(duration, bool)
            or not isinstance(duration, int)
            or duration < 0
        ):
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
            if (
                isinstance(item, bool)
                or not isinstance(item, int)
                or item < 0
            ):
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


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 6)


def _nearest_rank_percentile(values: list[int], percentile: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    rank = max(1, math.ceil(len(ordered) * percentile))
    return ordered[min(len(ordered) - 1, rank - 1)]


def _group_metrics(checks: list[dict[str, Any]], category: str) -> dict[str, Any]:
    selected = [check for check in checks if check.get("category") == category]
    correct = sum(1 for check in selected if check.get("status") == "correct")
    critical_errors = sum(1 for check in selected if check.get("status") == "critical")
    warnings = sum(1 for check in selected if check.get("status") == "warning")
    return {
        "compared_field_count": len(selected),
        "correct_field_count": correct,
        "critical_error_count": critical_errors,
        "warning_count": warnings,
        "accuracy": _ratio(correct, len(selected)),
    }


def _correction_burden(cases: list[dict[str, Any]], checks: list[dict[str, Any]]) -> dict[str, Any]:
    mismatched = [check for check in checks if check.get("status") != "correct"]
    documents_with_mismatch = sum(
        1
        for case in cases
        if any(check.get("status") != "correct" for check in case.get("checks", []))
    )
    return {
        "source": "golden_reference_proxy",
        "observed_reviewer_corrections_available": False,
        "mismatch_count": len(mismatched),
        "critical_mismatch_count": sum(
            1 for check in mismatched if check.get("status") == "critical"
        ),
        "warning_mismatch_count": sum(
            1 for check in mismatched if check.get("status") == "warning"
        ),
        "documents_with_mismatch": documents_with_mismatch,
        "mismatches_per_document": _ratio(len(mismatched), len(cases)),
    }


def _summarize_checks(checks: list[dict[str, Any]]) -> dict[str, Any]:
    field_counts: dict[str, dict[str, int]] = defaultdict(
        lambda: {"correct": 0, "total": 0, "critical_errors": 0, "warnings": 0}
    )
    correct = 0
    critical_errors = 0
    warnings = 0
    coverage_true_positive = 0
    coverage_false_negative = 0
    coverage_false_positive = 0

    for check in checks:
        field = str(check.get("field") or "unknown")
        status = str(check.get("status") or "critical")
        field_counts[field]["total"] += 1
        if status == "correct":
            correct += 1
            field_counts[field]["correct"] += 1
        elif status == "warning":
            warnings += 1
            field_counts[field]["warnings"] += 1
        else:
            critical_errors += 1
            field_counts[field]["critical_errors"] += 1

        if check.get("category") == "coverage_presence":
            if check.get("unexpected"):
                coverage_false_positive += 1
            elif status == "correct":
                coverage_true_positive += 1
            else:
                coverage_false_negative += 1

    field_accuracy = {}
    for field, counts in sorted(field_counts.items()):
        field_accuracy[field] = {
            **counts,
            "accuracy": _ratio(counts["correct"], counts["total"]),
        }

    coverage_precision_denominator = coverage_true_positive + coverage_false_positive
    coverage_recall_denominator = coverage_true_positive + coverage_false_negative
    return {
        "compared_field_count": len(checks),
        "correct_field_count": correct,
        "field_accuracy": _ratio(correct, len(checks)),
        "critical_error_count": critical_errors,
        "warning_count": warnings,
        "by_field": field_accuracy,
        "critical_scalars": _group_metrics(checks, "policy"),
        "collections": _group_metrics(checks, "collection_count"),
        "coverage": {
            "true_positive": coverage_true_positive,
            "false_negative": coverage_false_negative,
            "false_positive": coverage_false_positive,
            "precision": _ratio(coverage_true_positive, coverage_precision_denominator),
            "recall": _ratio(coverage_true_positive, coverage_recall_denominator),
            "precision_scope": "checks",
        },
    }


def _coverage_presence_counts(
    checks: list[dict[str, Any]],
) -> tuple[int, int, int]:
    true_positive = 0
    false_negative = 0
    false_positive = 0
    for check in checks:
        if check.get("category") != "coverage_presence":
            continue
        if check.get("unexpected"):
            false_positive += 1
        elif check.get("status") == "correct":
            true_positive += 1
        else:
            false_negative += 1
    return true_positive, false_negative, false_positive


def _coverage_metrics_from_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    exhaustive_checks: list[dict[str, Any]] = []
    declared_checks: list[dict[str, Any]] = []
    exhaustive_case_count = 0
    non_exhaustive_case_count = 0
    for case in cases:
        checks = [
            check
            for check in case.get("checks", [])
            if check.get("category") == "coverage_presence"
        ]
        if not checks:
            continue
        if case.get("compare_mode") == "structured":
            exhaustive_case_count += 1
            exhaustive_checks.extend(checks)
        else:
            non_exhaustive_case_count += 1
        declared_checks.extend(
            check for check in checks if not check.get("unexpected")
        )

    exhaustive_tp, _exhaustive_fn, exhaustive_fp = _coverage_presence_counts(
        exhaustive_checks
    )
    declared_tp, declared_fn, _declared_fp = _coverage_presence_counts(declared_checks)
    if exhaustive_case_count == 0:
        precision = None
        precision_scope = "unavailable"
    else:
        precision = _ratio(exhaustive_tp, exhaustive_tp + exhaustive_fp)
        precision_scope = "exhaustive_structured"
    return {
        "true_positive": exhaustive_tp,
        "false_negative": declared_fn,
        "false_positive": exhaustive_fp,
        "precision": precision,
        "recall": _ratio(declared_tp, declared_tp + declared_fn),
        "precision_scope": precision_scope,
        "exhaustive_case_count": exhaustive_case_count,
        "non_exhaustive_case_count": non_exhaustive_case_count,
        "declared_true_positive": declared_tp,
    }


def _summarize_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    checks = [check for case in cases for check in case.get("checks", [])]
    summary = _summarize_checks(checks)
    passed = sum(bool(case.get("passed")) for case in cases)
    return {
        "case_count": len(cases),
        "passed": passed,
        "document_accuracy": _ratio(passed, len(cases)),
        **summary,
        "coverage": _coverage_metrics_from_cases(cases),
        "correction_burden": _correction_burden(cases, checks),
    }


def _cohort_metrics(cases: list[dict[str, Any]]) -> dict[str, Any]:
    cohorts = {}
    for dimension in ("carrier", "document_type", "policy_type", "scanned"):
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for case in cases:
            value = case.get(dimension)
            key = str(value).lower() if isinstance(value, bool) else str(value or "unknown")
            grouped[key].append(case)
        cohorts[f"by_{dimension}"] = {
            key: _summarize_cases(rows) for key, rows in sorted(grouped.items())
        }
    return cohorts


def _run_live_cases(
    api_key: str,
    max_cases: int,
    tier: str = "sanitized",
    *,
    force_refresh: bool = True,
    max_provider_cost_usd: float | None = None,
    steps_lookup: Callable[[int], Any] | None = None,
) -> dict:
    from accuracy_config import CARRIER_FIELD_WEIGHTS, VARIABLE_COUNT_TOLERANCE  # pyright: ignore[reportMissingImports]
    from core.extraction_canonical import canonicalize_extraction_payload
    from core.extraction_compare import compare_extraction_details
    from modules.extraction import process_pdf

    available_cases = _live_cases(tier)
    cases = available_cases[:max_cases]
    durations, costs = [], []
    token_totals = {"input": 0, "cached_input": 0, "output": 0, "total": 0}
    case_results = []
    run_stage_aggregates: list[dict[str, dict[str, int]]] = []
    run_contracts = set()
    cost_cap_reached = False

    for case in cases:
        golden_path = Path(case["golden_path"])
        pdf_path = Path(case["pdf_path"])
        golden = json.loads(golden_path.read_text(encoding="utf-8"))
        meta = golden.get("_meta") or {}
        carrier = case.get("carrier") or meta.get("carrier") or "default"
        config = dict(
            CARRIER_FIELD_WEIGHTS.get(carrier, CARRIER_FIELD_WEIGHTS["default"])
        )
        result, usage, error = process_pdf(
            pdf_path.read_bytes(),
            api_key=api_key,
            force_refresh=force_refresh,
        )
        usage = _durable_run_usage(result, usage or {})
        if steps_lookup is not None:
            run_id = (
                result.get("_extraction_run_id")
                if isinstance(result, dict)
                else None
            )
            if run_id:
                run_stage_aggregates.append(
                    _m07_stage_aggregates(steps_lookup(int(run_id)))
                )
        token_totals["input"] += int(usage.get("prompt_tokens") or 0)
        token_totals["cached_input"] += int(
            usage.get("cached_content_tokens") or 0
        )
        token_totals["output"] += int(usage.get("output_tokens") or 0)
        token_totals["total"] += int(usage.get("total_tokens") or 0)
        durations.append(int(usage.get("duration_ms") or 0))
        costs.append(
            float(usage["cost"])
            if usage.get("cost") is not None
            else _estimate_cost(usage)
        )
        if usage.get("config_fingerprint"):
            run_contracts.add(
                (
                    usage.get("contract_version"),
                    usage.get("routing_model"),
                    usage.get("extraction_model"),
                    usage.get("config_fingerprint"),
                )
            )

        dimensions = {
            "carrier": carrier,
            "document_type": case.get("document_type")
            or meta.get("document_type")
            or usage.get("document_type"),
            "policy_type": case.get("policy_type")
            or meta.get("policy_type")
            or usage.get("policy_type"),
            "scanned": bool(case.get("scanned", False)),
        }
        if error:
            comparison_data = {
                "compare_mode": case.get("compare_mode") or "unknown",
                "checks": [
                    {
                        "field": "pipeline",
                        "category": "pipeline",
                        "status": "critical",
                        "critical": True,
                    }
                ],
            }
        else:
            comparison = compare_extraction_details(
                canonicalize_extraction_payload(result or {}),
                canonicalize_extraction_payload(golden),
                carrier_config=config,
            )
            comparison_data = comparison.safe_dict()

        checks = comparison_data["checks"]
        case_results.append(
            {
                "tier": case.get("tier") or tier,
                **dimensions,
                "compare_mode": comparison_data["compare_mode"],
                "passed": not any(
                    check.get("status") == "critical" for check in checks
                ),
                "pipeline_error": bool(error),
                "checks": checks,
            }
        )
        if (
            max_provider_cost_usd is not None
            and sum(costs) >= max_provider_cost_usd
        ):
            cost_cap_reached = True
            break

    p95 = _nearest_rank_percentile(durations, 0.95)
    summary = _summarize_cases(case_results)
    failures = [
        {
            "carrier": case["carrier"],
            "document_type": case["document_type"],
            "policy_type": case["policy_type"],
            "fields": [
                check["field"]
                for check in case["checks"]
                if check.get("status") == "critical"
            ],
        }
        for case in case_results
        if not case["passed"]
    ]
    report = {
        **summary,
        "available_case_count": len(available_cases),
        "complete_case_set": (
            len(cases) == len(available_cases) and not cost_cap_reached
        ),
        "coverage_error_count": sum(
            counts["critical_errors"]
            for field, counts in summary["by_field"].items()
            if field.startswith("coverages.")
        ),
        "token_totals": token_totals,
        "estimated_cost": round(sum(costs), 6),
        "p95_duration_ms": p95,
        "cohorts": _cohort_metrics(case_results),
        "run_contracts": [
            {
                "contract_version": values[0],
                "routing_model": values[1],
                "extraction_model": values[2],
                "config_fingerprint": values[3],
            }
            for values in sorted(run_contracts, key=lambda row: str(row))
        ],
        "failures": failures[:25],
    }
    if max_provider_cost_usd is not None:
        report["cost_cap_reached"] = cost_cap_reached
    if steps_lookup is not None:
        report["diagnostic_stage_aggregates"] = _cohort_m07_stage_aggregates(
            run_stage_aggregates
        )
    return report


def _nested_metric(metrics: dict[str, Any], path: str) -> Any:
    current: Any = metrics
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _metric_deltas(current: dict, baseline: dict) -> dict[str, Any]:
    current_metrics = current.get("metrics") or {}
    baseline_metrics = baseline.get("metrics") or {}
    deltas = {}
    for path in _FROZEN_METRIC_PATHS:
        current_value = _nested_metric(current_metrics, path)
        baseline_value = _nested_metric(baseline_metrics, path)
        if isinstance(current_value, (int, float)) and isinstance(
            baseline_value, (int, float)
        ):
            deltas[path] = round(current_value - baseline_value, 6)
    return deltas


def _baseline_comparison(current: dict, baseline: dict) -> dict[str, Any]:
    return {
        "semantic_contract_changed": _semantic_contract_changed(
            baseline.get("contract"),
            current.get("contract"),
        ),
        "cache_identity_changed": _cache_identity_changed(
            baseline.get("contract"),
            current.get("contract"),
        ),
        "metric_deltas": _metric_deltas(current, baseline),
    }


def _quality_gate(
    current_metrics: dict[str, Any],
    baseline_metrics: dict[str, Any],
    *,
    semantic_contract_changed: bool = False,
) -> dict[str, Any]:
    regressions: list[str] = []
    for path in _FROZEN_QUALITY_PATHS:
        current_value = _nested_metric(current_metrics, path)
        baseline_value = _nested_metric(baseline_metrics, path)
        if current_value is None or baseline_value is None:
            if current_value != baseline_value:
                regressions.append(path)
            continue
        if not isinstance(current_value, (int, float)) or not isinstance(
            baseline_value, (int, float)
        ):
            if current_value != baseline_value:
                regressions.append(path)
            continue
        if path in _HIGHER_IS_BETTER_PATHS:
            regressed = current_value < baseline_value
        elif path in {
            "critical_error_count",
            "warning_count",
            "critical_scalars.critical_error_count",
            "collections.critical_error_count",
            "critical_scalars.warning_count",
            "collections.warning_count",
            "correction_burden.mismatch_count",
            "correction_burden.critical_mismatch_count",
            "correction_burden.warning_mismatch_count",
            "correction_burden.documents_with_mismatch",
            "correction_burden.mismatches_per_document",
        }:
            regressed = current_value > baseline_value
        else:
            regressed = current_value != baseline_value
        if regressed:
            regressions.append(path)

    complete_case_set = current_metrics.get("complete_case_set") is True
    current_case_count = current_metrics.get("case_count")
    available_case_count = current_metrics.get("available_case_count")
    if (
        available_case_count is not None
        and current_case_count != available_case_count
    ):
        complete_case_set = False
    baseline_case_count = baseline_metrics.get("case_count")
    if (
        baseline_case_count is not None
        and current_case_count is not None
        and current_case_count != baseline_case_count
    ):
        complete_case_set = False
    if not complete_case_set:
        regressions.append("complete_case_set")
    if semantic_contract_changed:
        regressions.append("semantic_contract_changed")

    exact_quality_parity = all(
        _nested_metric(current_metrics, path)
        == _nested_metric(baseline_metrics, path)
        for path in _FROZEN_QUALITY_PATHS
    )
    inherited_critical_parity = (
        complete_case_set
        and exact_quality_parity
        and current_metrics.get("critical_error_count")
        == baseline_metrics.get("critical_error_count")
    )
    return {
        "passed": complete_case_set and not regressions,
        "inherited_critical_parity": inherited_critical_parity,
        "regressions": list(dict.fromkeys(regressions)),
    }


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
    ):
        if key in metrics:
            safe[key] = metrics[key]
    return safe


def _public_m07_gate(gate: dict[str, Any]) -> dict[str, Any]:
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


def _find_baseline(output_dir: Path, tier: str) -> Path | None:
    configured = os.getenv("ACCURACY_BASELINE_REPORT")
    if configured:
        candidates = [Path(configured)]
    else:
        candidates = [DEFAULT_BASELINE_REPORT]
    del output_dir, tier

    for path in candidates:
        if not path.is_file():
            continue
        try:
            candidate = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        metrics = candidate.get("metrics") or {}
        if (
            candidate.get("live_execution")
            and metrics
            and metrics.get("complete_case_set") is True
            and candidate.get("schema_version") == REPORT_SCHEMA_VERSION
        ):
            return path
    return None


def _render_markdown(report: dict) -> str:
    readiness = report["readiness"]
    contract = report.get("contract") or {}
    lines = [
        "# Extraction accuracy evaluation",
        "",
        f"Tier: `{report['tier']}`",
        "",
        f"Contract: `{contract.get('version')}` / `{contract.get('config_fingerprint')}`",
        "",
        f"Cache version: `{contract.get('cache_version') or 'unknown'}`",
        "",
        f"Cohort: `{report.get('cohort', {}).get('authority') or COHORT_AUTHORITY}`",
        "",
        f"Sanitized fixtures: `{readiness['sanitized_count']}` declared, "
        f"`{readiness['available_sanitized_count']}` available / "
        f"`{readiness['required_release_fixture_count']}` required",
        "",
        f"Private holdouts: `{readiness['private_holdout_count']}` / "
        f"`{readiness['required_private_holdout_count']}`",
        "",
        f"Live execution: `{report['live_execution']}`",
    ]
    metrics = report.get("metrics")
    if metrics:
        coverage = metrics.get("coverage") or {}
        precision = coverage.get("precision")
        precision_display = (
            "unavailable" if precision is None else precision
        )
        lines.extend(
            [
                "",
                "## Metrics",
                "",
                f"- Documents: `{metrics['passed']}` / `{metrics['case_count']}` passed "
                f"(`{metrics['document_accuracy']}`)",
                f"- Fields: `{metrics['correct_field_count']}` / "
                f"`{metrics['compared_field_count']}` correct "
                f"(`{metrics['field_accuracy']}`)",
                f"- Critical errors: `{metrics['critical_error_count']}`",
                f"- Coverage precision / recall: "
                f"`{precision_display}` / `{coverage.get('recall')}` "
                f"(`{coverage.get('precision_scope') or 'unavailable'}`)",
                f"- Estimated cost: `${metrics['estimated_cost']}`",
                f"- P95 duration: `{metrics['p95_duration_ms']} ms`",
            ]
        )
        critical_scalars = metrics.get("critical_scalars") or {}
        if critical_scalars:
            lines.append(
                f"- Critical scalars: `{critical_scalars.get('correct_field_count')}` / "
                f"`{critical_scalars.get('compared_field_count')}` "
                f"(`{critical_scalars.get('accuracy')}`)",
            )
        collections = metrics.get("collections") or {}
        if collections:
            lines.append(
                f"- Collections: `{collections.get('correct_field_count')}` / "
                f"`{collections.get('compared_field_count')}` "
                f"(`{collections.get('accuracy')}`)",
            )
        correction_burden = metrics.get("correction_burden") or {}
        if correction_burden:
            lines.append(
                "- Correction burden (golden-reference proxy, not observed reviewer corrections): "
                f"`{correction_burden.get('mismatch_count')}` mismatches / "
                f"`{correction_burden.get('documents_with_mismatch')}` documents",
            )
    baseline = report.get("baseline_comparison")
    if baseline:
        lines.extend(
            [
                "",
                "## Baseline comparison",
                "",
                f"Baseline: `{baseline['report']}`",
                "",
                f"Metric deltas: `{json.dumps(baseline['metric_deltas'], sort_keys=True)}`",
            ]
        )
    return "\n".join(lines) + "\n"


def _persist_report(report: dict, output_dir: Path = Path("artifacts")) -> dict:
    output_dir.mkdir(exist_ok=True)
    history_dir = output_dir / "extraction_evaluations"
    history_dir.mkdir(exist_ok=True)

    baseline_path = _find_baseline(output_dir, report["tier"])
    if baseline_path:
        try:
            baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            baseline = None
        if baseline:
            report["baseline_comparison"] = {
                "report": baseline_path.name,
                **_baseline_comparison(report, baseline),
            }
    if "m07_live_gate" in report:
        report["m07_live_gate"] = _public_m07_gate(
            report.get("m07_live_gate") or {}
        )

    stamp = (
        report["generated_at"]
        .replace("-", "")
        .replace(":", "")
        .replace(".", "")
        .replace("+", "_")
    )
    identity = _report_identity(report.get("contract"))
    history_path = history_dir / f"{stamp}_{report['tier']}_{identity}.json"
    latest_json = output_dir / "extraction_accuracy_readiness.json"
    latest_markdown = output_dir / "extraction_accuracy_readiness.md"
    report["artifacts"] = {
        "history": str(history_path),
        "latest_json": str(latest_json),
        "latest_markdown": str(latest_markdown),
    }
    serialized = json.dumps(report, indent=2)
    history_path.write_text(serialized, encoding="utf-8")
    latest_json.write_text(serialized, encoding="utf-8")
    latest_markdown.write_text(_render_markdown(report), encoding="utf-8")
    return report["artifacts"]


def _default_max_cases(tier: str) -> int:
    return len(_live_cases(tier))


def main() -> int:
    tier = os.getenv("ACCURACY_TIER", "sanitized")
    private_root = os.getenv("EXTRACTION_PRIVATE_ACCURACY_ROOT")
    output_dir = Path(os.getenv("ACCURACY_OUTPUT_DIR", "artifacts"))
    report = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "tier": tier,
        "contract": _contract_identity(),
        "metrics_contract": METRICS_CONTRACT,
        "cohort": {
            "authority": COHORT_AUTHORITY,
            "path": COHORT_PATH,
            "tier": tier,
            "manifest_fingerprint": _manifest_fingerprint(),
        },
        "readiness": _public_readiness(manifest_readiness(private_root)),
        "private_root_configured": bool(private_root),
        "live_execution": False,
    }
    allow_live = _env_flag("ACCURACY_ALLOW_LIVE")
    gate_requested = _env_flag("ACCURACY_M07_LIVE_GATE")

    if gate_requested:
        available_cases = _live_cases("sanitized")
        available_count = len(available_cases)
        baseline_path = _find_baseline(output_dir, "sanitized")
        baseline = None
        if baseline_path:
            try:
                baseline = json.loads(
                    baseline_path.read_text(encoding="utf-8")
                )
            except (OSError, json.JSONDecodeError):
                baseline = None

        reasons: list[str] = []
        api_key = os.getenv("GEMINI_API_KEY")
        if not allow_live:
            reasons.append("live_authorization_required")
        if not _env_flag("ACCURACY_M07_REPEAT_AUTHORIZED"):
            reasons.append("repeat_authorization_required")
        if not api_key:
            reasons.append("gemini_api_key_required")
        if tier != "sanitized":
            reasons.append("sanitized_tier_required")
        try:
            max_cases = int(os.getenv("ACCURACY_MAX_CASES", ""))
        except (TypeError, ValueError):
            max_cases = -1
        if available_count <= 0 or max_cases != available_count:
            reasons.append("complete_sanitized_cohort_required")
        try:
            repeat_count = int(os.getenv("ACCURACY_M07_REPEAT_COUNT", ""))
        except (TypeError, ValueError):
            repeat_count = -1
        if repeat_count != M07_REPEAT_COUNT:
            reasons.append("repeat_count_must_be_three")
        try:
            authorized_cap = float(
                os.getenv("ACCURACY_MAX_PROVIDER_COST_USD", "")
            )
        except (TypeError, ValueError):
            authorized_cap = 0.0
        if not math.isfinite(authorized_cap) or authorized_cap <= 0:
            reasons.append("positive_provider_cost_cap_required")
            authorized_cap = 0.0
        if baseline is None:
            reasons.append("baseline_unavailable")
        else:
            baseline_cohort = baseline.get("cohort") or {}
            if baseline.get("tier") != "sanitized":
                reasons.append("baseline_tier_mismatch")
            if baseline_cohort.get("manifest_fingerprint") != report["cohort"][
                "manifest_fingerprint"
            ]:
                reasons.append("cohort_fingerprint_mismatch")
            baseline_metrics = baseline.get("metrics") or {}
            if (
                baseline_metrics.get("complete_case_set") is not True
                or baseline_metrics.get("case_count") != available_count
            ):
                reasons.append("baseline_cohort_incomplete")
            if _semantic_contract_changed(
                baseline.get("contract") or {}, report["contract"]
            ):
                reasons.append("semantic_contract_changed")
            baseline_p95 = baseline_metrics.get("p95_duration_ms")
            if not isinstance(baseline_p95, (int, float)) or isinstance(
                baseline_p95, bool
            ):
                reasons.append("latency_baseline_unavailable")

        def blocked_gate() -> dict[str, Any]:
            baseline_contract = (baseline or {}).get("contract") or {}
            return {
                "protocol_id": M07_PROTOCOL_ID,
                "protocol_version": M07_PROTOCOL_VERSION,
                "repeat_count": M07_REPEAT_COUNT,
                "diagnostic": {
                    "protocol_version": M07_DIAGNOSTIC_PROTOCOL_VERSION,
                },
                "cohort": {
                    "manifest_fingerprint": report["cohort"][
                        "manifest_fingerprint"
                    ],
                    "case_count": available_count,
                },
                "baseline": {
                    "semantic_contract_changed": _semantic_contract_changed(
                        baseline_contract, report["contract"]
                    ),
                    "cache_identity_changed": _cache_identity_changed(
                        baseline_contract, report["contract"]
                    ),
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
                "quality": {"passed": False, "regressions": []},
                "decision": {
                    "passed": False,
                    "reasons": list(dict.fromkeys(reasons)),
                },
                "provider_cost": {
                    "authorized_cap_usd": round(authorized_cap, 6),
                    "aggregate_spent_usd": 0.0,
                },
            }

        if reasons:
            report["m07_live_gate"] = blocked_gate()
            _persist_report(report, output_dir)
            print(json.dumps(report, indent=2))
            return 1

        # Preflight and authorization have passed; this report now describes a
        # live provider-backed diagnostic execution.
        report["live_execution"] = True
        gate, current_metrics = _run_m07_gate(
            current_report=report,
            baseline=baseline,
            api_key=api_key,
            max_cases=max_cases,
            authorized_cap_usd=authorized_cap,
            tier=tier,
            steps_lookup=_durable_run_steps,
        )
        report["m07_live_gate"] = gate
        if current_metrics is not None:
            public_metrics = dict(current_metrics)
            public_metrics.pop("cost_cap_reached", None)
            public_metrics.pop("diagnostic_stage_aggregates", None)
            report["metrics"] = _public_live_metrics(public_metrics)
        _persist_report(report, output_dir)
        print(json.dumps(report, indent=2))
        return 0 if gate["decision"]["passed"] else 1

    if tier == "release" and not report["readiness"]["release_ready"]:
        report["blocked_reason"] = "sanitized_release_corpus_incomplete"
    elif allow_live:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise SystemExit(
                "GEMINI_API_KEY is required when ACCURACY_ALLOW_LIVE is enabled"
            )
        try:
            max_provider_cost_usd = float(
                os.getenv("ACCURACY_MAX_PROVIDER_COST_USD", "")
            )
        except (TypeError, ValueError):
            max_provider_cost_usd = 0.0
        if (
            not math.isfinite(max_provider_cost_usd)
            or max_provider_cost_usd <= 0
        ):
            raise SystemExit(
                "ACCURACY_MAX_PROVIDER_COST_USD must be a positive finite "
                "number when ACCURACY_ALLOW_LIVE is enabled"
            )
        default_max_cases = _default_max_cases(tier)
        max_cases = max(
            1,
            int(os.getenv("ACCURACY_MAX_CASES", str(default_max_cases))),
        )
        report["live_execution"] = True
        report["metrics"] = _public_live_metrics(
            _run_live_cases(
                api_key,
                max_cases,
                tier=tier,
                max_provider_cost_usd=max_provider_cost_usd,
            )
        )

    _persist_report(report, output_dir)
    print(json.dumps(report, indent=2))
    if tier == "release" and not report["readiness"]["release_ready"]:
        print(
            "Release evaluation is not ready: complete the approved sanitized "
            "and private holdout corpora before provider calls."
        )
        return 2
    if tier == "release" and not report.get("metrics", {}).get(
        "complete_case_set", True
    ):
        print("Release evaluation is incomplete: run every available release fixture.")
        return 2
    return 1 if report.get("metrics", {}).get("critical_error_count") else 0


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").lower() in {"1", "true", "yes"}


@contextmanager
def _isolated_cache_directory(
    directory_factory: Callable[[], str] | None = None,
    cleanup: Callable[[str], None] | None = None,
):
    directory_factory = directory_factory or (
        lambda: tempfile.mkdtemp(prefix="m07-gate-cache-")
    )
    cleanup = cleanup or (
        lambda path: shutil.rmtree(path, ignore_errors=True)
    )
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
            _safe_m07_stage_aggregates(
                metrics.get("diagnostic_stage_aggregates")
            )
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
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    )
    if not accepts_kwargs and parameters:
        kwargs = {
            name: value for name, value in kwargs.items() if name in parameters
        }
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
            "manifest_fingerprint": current_report.get("cohort", {}).get(
                "manifest_fingerprint"
            ),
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
    if not isinstance(baseline_p95, (int, float)) or isinstance(
        baseline_p95, bool
    ):
        reasons.append("latency_baseline_unavailable")

    if reasons:
        gate["decision"]["reasons"] = reasons
        return gate, None

    aggregate_spent = 0.0
    measured_results: list[tuple[str, dict[str, Any]]] = []
    all_sample_results: list[tuple[str, dict[str, Any]]] = []
    stop = False

    def run_sample(condition: str, ordinal: int, role: str) -> None:
        nonlocal aggregate_spent, stop
        remaining = max(0.0, authorized_cap_usd - aggregate_spent)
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
        aggregate_spent += max(0.0, _safe_number(result.get("estimated_cost")))
        gate["samples"].append(
            _repeat_sample(condition, ordinal, role, result)
        )
        all_sample_results.append((condition, result))
        if role == "measured":
            measured_results.append((condition, result))
        if result.get("cost_cap_reached") or aggregate_spent >= authorized_cap_usd:
            reasons.append("provider_cost_cap_reached")
            stop = True
        if result.get("complete_case_set") is not True:
            reasons.append("incomplete_sample")
            stop = True
        elif (
            steps_lookup is not None
            and not _safe_m07_stage_aggregates(
                result.get("diagnostic_stage_aggregates")
            )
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
        dict.fromkeys(
            reason
            for result in quality_results
            for reason in result["regressions"]
        )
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

    gate["provider_cost"]["aggregate_spent_usd"] = round(
        aggregate_spent, 6
    )
    gate["decision"] = {
        "passed": not reasons,
        "reasons": list(dict.fromkeys(reasons)),
    }
    current_metrics = measured_results[-1][1] if measured_results else None
    return gate, current_metrics


if __name__ == "__main__":
    raise SystemExit(main())

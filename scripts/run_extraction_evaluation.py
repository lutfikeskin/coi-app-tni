"""Report extraction readiness and optionally run provider-backed evaluation."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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
    "document_accuracy",
    "field_accuracy",
    "critical_error_count",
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


def _safe_fingerprint(*parts: Any) -> str:
    payload = "|".join("" if part is None else str(part) for part in parts)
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


def _contract_changed(
    baseline_contract: dict[str, Any] | None,
    current_contract: dict[str, Any] | None,
) -> bool:
    baseline_contract = baseline_contract or {}
    current_contract = current_contract or {}
    return (
        baseline_contract.get("config_fingerprint")
        != current_contract.get("config_fingerprint")
        or baseline_contract.get("cache_version")
        != current_contract.get("cache_version")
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


def _run_live_cases(api_key: str, max_cases: int, tier: str = "sanitized") -> dict:
    from accuracy_config import CARRIER_FIELD_WEIGHTS, VARIABLE_COUNT_TOLERANCE  # pyright: ignore[reportMissingImports]
    from core.extraction_canonical import canonicalize_extraction_payload
    from core.extraction_compare import compare_extraction_details
    from modules.extraction import process_pdf

    available_cases = _live_cases(tier)
    cases = available_cases[:max_cases]
    durations, costs = [], []
    token_totals = {"input": 0, "cached_input": 0, "output": 0, "total": 0}
    case_results = []
    run_contracts = set()

    for case in cases:
        golden_path = Path(case["golden_path"])
        pdf_path = Path(case["pdf_path"])
        golden = json.loads(golden_path.read_text(encoding="utf-8"))
        meta = golden.get("_meta") or {}
        carrier = case.get("carrier") or meta.get("carrier") or "default"
        config = dict(
            CARRIER_FIELD_WEIGHTS.get(carrier, CARRIER_FIELD_WEIGHTS["default"])
        )
        config["variable_count_tolerance"] = VARIABLE_COUNT_TOLERANCE
        result, usage, error = process_pdf(
            pdf_path.read_bytes(),
            api_key=api_key,
            force_refresh=True,
        )
        usage = _durable_run_usage(result, usage or {})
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
    return {
        **summary,
        "available_case_count": len(available_cases),
        "complete_case_set": len(cases) == len(available_cases),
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
                "contract_changed": _contract_changed(
                    baseline.get("contract"),
                    report.get("contract"),
                ),
                "metric_deltas": _metric_deltas(report, baseline),
            }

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
    allow_live = os.getenv("ACCURACY_ALLOW_LIVE", "").lower() in {
        "1",
        "true",
        "yes",
    }
    if tier == "release" and not report["readiness"]["release_ready"]:
        report["blocked_reason"] = "sanitized_release_corpus_incomplete"
    elif allow_live:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise SystemExit(
                "GEMINI_API_KEY is required when ACCURACY_ALLOW_LIVE is enabled"
            )
        default_max_cases = _default_max_cases(tier)
        max_cases = max(
            1,
            int(os.getenv("ACCURACY_MAX_CASES", str(default_max_cases))),
        )
        report["live_execution"] = True
        report["metrics"] = _public_live_metrics(
            _run_live_cases(api_key, max_cases, tier=tier)
        )

    output_dir = Path(os.getenv("ACCURACY_OUTPUT_DIR", "artifacts"))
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


if __name__ == "__main__":
    raise SystemExit(main())

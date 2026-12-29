"""Evaluation summaries, quality gate, markdown, and artifact persistence."""

from __future__ import annotations

import json
import math
import os
from collections import defaultdict
from pathlib import Path
from typing import Any

from .contract import (
    _FROZEN_METRIC_PATHS,
    _FROZEN_QUALITY_PATHS,
    _HIGHER_IS_BETTER_PATHS,
    COHORT_AUTHORITY,
    DEFAULT_BASELINE_REPORT,
    REPORT_SCHEMA_VERSION,
    _cache_identity_changed,
    _report_identity,
    _semantic_contract_changed,
    product_baseline_report,
)
from .privacy import _public_m07_gate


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
        declared_checks.extend(check for check in checks if not check.get("unexpected"))

    exhaustive_tp, _exhaustive_fn, exhaustive_fp = _coverage_presence_counts(exhaustive_checks)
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


# The system review's dispositions, plus ERROR for a pipeline error with no payload.
_DISPOSITIONS = ("PASS", "REVIEW", "BLOCK", "ERROR")
_UNKNOWN_DISPOSITION = "UNKNOWN"


def _disposition_metrics(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """What the system review did with each case, against the golden values.

    ``pass_precision`` is the share of PASS cases with no critical field error, and
    ``silent_critical_error_count`` counts the PASS cases that do have one: a wrong
    value that nothing sent to review. ``ERROR`` is a pipeline error with no payload.
    Cases recorded without a disposition (older reports) count as ``UNKNOWN``.

    ``expected_dispositions`` compares the cases whose golden says what the review
    should do. ``missed_review_count`` is the dangerous side: the golden asks for
    REVIEW or BLOCK and the system passed the document.
    """
    counts = dict.fromkeys((*_DISPOSITIONS, _UNKNOWN_DISPOSITION), 0)
    silent = 0
    expected = {"labelled_count": 0, "match_count": 0, "missed_review_count": 0}
    for case in cases:
        disposition = str(case.get("disposition") or _UNKNOWN_DISPOSITION).upper()
        disposition = disposition if disposition in counts else _UNKNOWN_DISPOSITION
        counts[disposition] += 1
        if disposition == _DISPOSITIONS[0] and not case.get("passed"):
            silent += 1
        wanted = case.get("expected_disposition")
        if wanted:
            expected["labelled_count"] += 1
            expected["match_count"] += disposition == wanted
            expected["missed_review_count"] += (
                disposition == _DISPOSITIONS[0] and wanted != _DISPOSITIONS[0]
            )
    total = len(cases)
    passes, reviews, blocks, errors = (counts[name] for name in _DISPOSITIONS)
    return {
        "disposition_counts": counts,
        "pass_rate": _ratio(passes, total),
        "review_rate": _ratio(reviews, total),
        "block_rate": _ratio(blocks, total),
        "error_rate": _ratio(errors, total),
        "pass_precision": _ratio(passes - silent, passes),
        "silent_critical_error_count": silent,
        "expected_dispositions": expected,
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
        **_disposition_metrics(cases),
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
        if isinstance(current_value, (int, float)) and isinstance(baseline_value, (int, float)):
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
    if available_case_count is not None and current_case_count != available_case_count:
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
    silent_critical = current_metrics.get("silent_critical_error_count")
    if (
        isinstance(silent_critical, (int, float))
        and not isinstance(silent_critical, bool)
        and silent_critical > 0
    ):
        regressions.append("silent_critical_error_count")
    missed_review = _nested_metric(current_metrics, "expected_dispositions.missed_review_count")
    if (
        isinstance(missed_review, (int, float))
        and not isinstance(missed_review, bool)
        and missed_review > 0
    ):
        regressions.append("expected_dispositions.missed_review_count")

    exact_quality_parity = all(
        _nested_metric(current_metrics, path) == _nested_metric(baseline_metrics, path)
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


def _find_baseline(output_dir: Path, tier: str, product: str | None = None) -> Path | None:
    """Return the baseline report to compare against, or None.

    ACCURACY_BASELINE_REPORT wins. Otherwise a product run uses only its own
    ``tests/accuracy_baselines/<product>.json`` and a run without a product uses
    DEFAULT_BASELINE_REPORT. A baseline that records another product is refused.
    """
    configured = os.getenv("ACCURACY_BASELINE_REPORT")
    if configured:
        candidates = [Path(configured)]
    elif product is not None:
        candidates = [product_baseline_report(product)]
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
        recorded_product = (candidate.get("cohort") or {}).get("product")
        if product is not None and recorded_product not in {None, product}:
            continue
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
    ]
    cohort = report.get("cohort") or {}
    if cohort.get("product"):
        lines.extend(
            [
                f"Product: `{cohort['product']}` `{cohort.get('product_version')}` "
                f"(catalog `{cohort.get('catalog_version')}`)",
                "",
            ]
        )
    if report.get("baseline_status") == "baseline_unavailable":
        lines.extend(["Baseline: unavailable for this product", ""])
    lines += [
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
        precision_display = "unavailable" if precision is None else precision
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
        disposition_counts = metrics.get("disposition_counts") or {}
        if disposition_counts:
            lines.append(
                "- Dispositions: "
                + ", ".join(f"{name} `{disposition_counts.get(name)}`" for name in _DISPOSITIONS)
                + f"; PASS precision `{metrics.get('pass_precision')}`, "
                f"silent critical errors `{metrics.get('silent_critical_error_count')}`",
            )
        expected = metrics.get("expected_dispositions") or {}
        if expected.get("labelled_count"):
            lines.append(
                f"- Expected outcomes: `{expected['match_count']}` of "
                f"`{expected['labelled_count']}` matched, "
                f"`{expected['missed_review_count']}` passed instead of going to review"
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

    product = (report.get("cohort") or {}).get("product")
    if product is None:
        baseline_path = _find_baseline(output_dir, report["tier"])
    else:
        baseline_path = _find_baseline(output_dir, report["tier"], product)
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
    if product is not None:
        # A product without a measured baseline says so instead of comparing
        # against another product's numbers.
        report["baseline_status"] = (
            "compared" if "baseline_comparison" in report else "baseline_unavailable"
        )
    if "m07_live_gate" in report:
        report["m07_live_gate"] = _public_m07_gate(report.get("m07_live_gate") or {})

    stamp = (
        report["generated_at"].replace("-", "").replace(":", "").replace(".", "").replace("+", "_")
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

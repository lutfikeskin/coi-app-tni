import functools
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import accuracy_harness
import pytest
from accuracy_harness import fixture_inventory

from modules.extraction.evaluation import (
    COHORT_AUTHORITY,
    DEFAULT_BASELINE_REPORT,
    M07_DIAGNOSTIC_PROTOCOL_VERSION,
    M07_DIAGNOSTIC_STAGES,
    METRICS_CONTRACT,
    REPORT_SCHEMA_VERSION,
    _baseline_comparison,
    _cohort_m07_stage_aggregates,
    _cohort_metrics,
    _contract_identity,
    _default_max_cases,
    _durable_run_usage,
    _live_cases,
    _m07_stage_aggregates,
    _metric_deltas,
    _nearest_rank_percentile,
    _persist_report,
    _public_live_metrics,
    _public_m07_gate,
    _public_readiness,
    _quality_gate,
    _render_markdown,
    _report_identity,
    _run_m07_gate,
    _safe_repeat_metrics,
    _summarize_cases,
    _summarize_checks,
    _tracked_baseline_payload,
)
from modules.extraction.evaluation import cli as evaluation_script
from modules.extraction.evaluation import contract as evaluation_contract
from modules.extraction.evaluation import live_runner as evaluation_live
from modules.extraction.evaluation import report as evaluation_report
from policyextract.catalog import CATALOG_VERSION
from policyextract.products.product_profiles import registered_product_types
from policyextract.registry import default_registry


def test_evaluation_usage_includes_routing_and_extraction_run_totals():
    run = SimpleNamespace(
        source="api",
        duration_ms=321,
        input_tokens=120,
        cached_input_tokens=40,
        output_tokens=30,
        total_tokens=155,
        cost=0.001,
        contract_version="2026.07.09.1",
        routing_model="routing-model",
        extraction_model="extraction-model",
        config_fingerprint="fingerprint",
        document_type="declarations_page",
        resolved_policy_type="commercial_auto",
    )

    usage = _durable_run_usage(
        {"_extraction_run_id": 7},
        {"prompt_tokens": 100, "output_tokens": 20, "total_tokens": 120},
        lookup_run=lambda run_id: run if run_id == 7 else None,
    )

    assert usage == {
        "prompt_tokens": 120,
        "output_tokens": 30,
        "total_tokens": 155,
        "source": "api",
        "duration_ms": 321,
        "cached_content_tokens": 40,
        "cost": 0.001,
        "contract_version": "2026.07.09.1",
        "routing_model": "routing-model",
        "extraction_model": "extraction-model",
        "config_fingerprint": "fingerprint",
        "document_type": "declarations_page",
        "policy_type": "commercial_auto",
    }


def test_check_summary_emits_field_accuracy_and_coverage_precision_recall():
    summary = _summarize_checks(
        [
            {
                "field": "policy.policy_number",
                "category": "policy",
                "status": "correct",
            },
            {
                "field": "coverages.AUTO_LIAB_CSL.presence",
                "category": "coverage_presence",
                "status": "correct",
            },
            {
                "field": "coverages.UM_CSL.presence",
                "category": "coverage_presence",
                "status": "critical",
            },
            {
                "field": "coverages.MED_PAY.presence",
                "category": "coverage_presence",
                "status": "warning",
                "unexpected": True,
            },
        ]
    )

    assert summary["compared_field_count"] == 4
    assert summary["correct_field_count"] == 2
    assert summary["field_accuracy"] == 0.5
    assert summary["critical_error_count"] == 1
    assert summary["warning_count"] == 1
    assert summary["coverage"] == {
        "true_positive": 1,
        "false_negative": 1,
        "false_positive": 1,
        "precision": 0.5,
        "recall": 0.5,
        "precision_scope": "checks",
    }
    assert summary["by_field"]["policy.policy_number"]["accuracy"] == 1.0
    assert summary["critical_scalars"] == {
        "compared_field_count": 1,
        "correct_field_count": 1,
        "critical_error_count": 0,
        "warning_count": 0,
        "accuracy": 1.0,
    }
    assert summary["collections"]["compared_field_count"] == 0


def test_cohort_metrics_roll_up_each_declared_dimension():
    cases = [
        {
            "passed": True,
            "carrier": "geico",
            "document_type": "memorandum",
            "policy_type": "commercial_auto",
            "scanned": False,
            "checks": [
                {
                    "field": "policy.policy_number",
                    "category": "policy",
                    "status": "correct",
                }
            ],
        },
        {
            "passed": False,
            "carrier": "progressive",
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
            "scanned": True,
            "checks": [
                {
                    "field": "policy.policy_number",
                    "category": "policy",
                    "status": "critical",
                }
            ],
        },
    ]

    cohorts = _cohort_metrics(cases)

    assert cohorts["by_carrier"]["geico"]["document_accuracy"] == 1.0
    assert cohorts["by_carrier"]["progressive"]["document_accuracy"] == 0.0
    assert cohorts["by_policy_type"]["commercial_auto"]["case_count"] == 2
    assert cohorts["by_scanned"]["true"]["critical_error_count"] == 1


def _sample_report(generated_at: str, field_accuracy: float) -> dict:
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "generated_at": generated_at,
        "tier": "sanitized",
        "contract": {
            "version": "test-contract",
            "routing_model": "routing-model",
            "extraction_model": "extraction-model",
            "config_fingerprint": "test-fingerprint",
            "cache_version": "v_auto_testcache",
        },
        "readiness": {
            "sanitized_count": 5,
            "available_sanitized_count": 5,
            "required_release_fixture_count": 40,
            "private_holdout_count": 0,
            "required_private_holdout_count": 25,
        },
        "private_root_configured": False,
        "live_execution": True,
        "metrics": {
            "case_count": 1,
            "passed": 1,
            "document_accuracy": 1.0,
            "compared_field_count": 10,
            "correct_field_count": int(field_accuracy * 10),
            "field_accuracy": field_accuracy,
            "critical_error_count": 0,
            "complete_case_set": True,
            "coverage": {
                "precision": 1.0,
                "recall": 1.0,
                "precision_scope": "exhaustive_structured",
            },
            "critical_scalars": {
                "compared_field_count": 6,
                "correct_field_count": 6,
                "critical_error_count": 0,
                "warning_count": 0,
                "accuracy": 1.0,
            },
            "collections": {
                "compared_field_count": 2,
                "correct_field_count": 2,
                "critical_error_count": 0,
                "warning_count": 0,
                "accuracy": 1.0,
            },
            "correction_burden": {
                "mismatch_count": 0,
                "critical_mismatch_count": 0,
                "warning_mismatch_count": 0,
                "documents_with_mismatch": 0,
                "mismatches_per_document": 0.0,
            },
            "estimated_cost": 0.01,
            "p95_duration_ms": 100,
        },
    }


def test_persist_report_writes_history_latest_markdown_and_baseline_delta(tmp_path, monkeypatch):
    first = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    first_paths = _persist_report(first, tmp_path)

    assert Path(first_paths["history"]).is_file()
    assert Path(first_paths["latest_json"]).is_file()
    assert Path(first_paths["latest_markdown"]).is_file()

    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", first_paths["history"])
    second = _sample_report("2026-07-19T11:00:00+00:00", 0.9)
    _persist_report(second, tmp_path)

    assert second["baseline_comparison"]["semantic_contract_changed"] is False
    assert second["baseline_comparison"]["cache_identity_changed"] is False
    assert second["baseline_comparison"]["metric_deltas"]["field_accuracy"] == 0.1
    assert "Baseline comparison" in Path(second["artifacts"]["latest_markdown"]).read_text(
        encoding="utf-8"
    )


def test_nearest_rank_p95_does_not_understate_small_samples():
    assert _nearest_rank_percentile([1, 100], 0.95) == 100
    assert _nearest_rank_percentile(list(range(1, 11)), 0.95) == 10
    assert _nearest_rank_percentile([], 0.95) == 0


def test_private_case_ids_hash_paths_instead_of_persisting_names(tmp_path, monkeypatch):
    private_root = tmp_path / "Customer Name" / "Policy 123"
    private_root.mkdir(parents=True)
    (private_root / "document.json").write_text("{}", encoding="utf-8")
    (private_root / "document.pdf").write_bytes(b"%PDF-1.7")
    monkeypatch.setenv("EXTRACTION_PRIVATE_ACCURACY_ROOT", str(tmp_path))
    monkeypatch.setattr(evaluation_live, "fixture_inventory", list)

    cases = _live_cases("private")

    assert len(cases) == 1
    assert cases[0]["id"].startswith("private:")
    assert "Customer" not in cases[0]["id"]
    assert "Policy" not in cases[0]["id"]


def test_release_default_includes_every_sanitized_and_private_case(tmp_path, monkeypatch):
    sanitized_pdf = tmp_path / "sanitized.pdf"
    sanitized_golden = tmp_path / "sanitized.json"
    sanitized_pdf.write_bytes(b"%PDF-1.7")
    sanitized_golden.write_text("{}", encoding="utf-8")
    private_pdf = tmp_path / "private.pdf"
    private_golden = tmp_path / "private.json"
    private_pdf.write_bytes(b"%PDF-1.7")
    private_golden.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("EXTRACTION_PRIVATE_ACCURACY_ROOT", str(tmp_path))
    monkeypatch.setattr(
        evaluation_live,
        "fixture_inventory",
        lambda: [
            {
                "id": "sanitized",
                "tier": "sanitized",
                "available": True,
                "pdf_path": str(sanitized_pdf),
                "golden_path": str(sanitized_golden),
            }
        ],
    )

    cases = _live_cases("release")

    assert {case["tier"] for case in cases} == {"sanitized", "private"}
    assert _default_max_cases("release") == len(cases)


def test_readiness_only_configured_report_is_not_used_as_live_baseline(tmp_path, monkeypatch):
    live = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    live_paths = _persist_report(live, tmp_path)
    readiness = _sample_report("2026-07-19T11:00:00+00:00", 0.0)
    readiness["live_execution"] = False
    readiness.pop("metrics")
    readiness_paths = _persist_report(readiness, tmp_path)

    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", readiness_paths["history"])
    skipped = _sample_report("2026-07-19T12:00:00+00:00", 0.9)
    _persist_report(skipped, tmp_path)
    assert "baseline_comparison" not in skipped

    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", live_paths["history"])
    current = _sample_report("2026-07-19T13:00:00+00:00", 0.9)
    _persist_report(current, tmp_path)

    assert current["baseline_comparison"]["report"] == Path(live_paths["history"]).name
    assert current["baseline_comparison"]["metric_deltas"]["field_accuracy"] == 0.1


def test_incomplete_configured_report_is_not_used_as_baseline(tmp_path, monkeypatch):
    complete = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    complete["metrics"]["complete_case_set"] = True
    complete_paths = _persist_report(complete, tmp_path)
    incomplete = _sample_report("2026-07-19T11:00:00+00:00", 0.2)
    incomplete["metrics"]["complete_case_set"] = False
    incomplete_paths = _persist_report(incomplete, tmp_path)

    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", incomplete_paths["history"])
    skipped = _sample_report("2026-07-19T12:00:00+00:00", 0.9)
    skipped["metrics"]["complete_case_set"] = True
    _persist_report(skipped, tmp_path)
    assert "baseline_comparison" not in skipped

    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", complete_paths["history"])
    current = _sample_report("2026-07-19T13:00:00+00:00", 0.9)
    current["metrics"]["complete_case_set"] = True
    _persist_report(current, tmp_path)

    assert current["baseline_comparison"]["report"] == Path(complete_paths["history"]).name
    assert current["baseline_comparison"]["metric_deltas"]["field_accuracy"] == 0.1


def test_configured_report_without_completeness_marker_is_not_a_baseline(tmp_path, monkeypatch):
    legacy = _sample_report("2026-07-19T10:00:00+00:00", 0.2)
    legacy["metrics"].pop("complete_case_set")
    legacy_paths = _persist_report(legacy, tmp_path)
    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", legacy_paths["history"])

    current = _sample_report("2026-07-19T11:00:00+00:00", 0.9)
    _persist_report(current, tmp_path)

    assert "baseline_comparison" not in current


def _schema3_live_report(generated_at: str, field_accuracy: float) -> dict:
    report = _sample_report(generated_at, field_accuracy)
    report["schema_version"] = 3
    report["metrics"]["coverage"]["precision"] = round(2 / 3, 6)
    report["metrics"]["coverage"]["precision_scope"] = "checks"
    return report


def test_schema3_default_baseline_is_not_compared_to_schema4(tmp_path, monkeypatch):
    schema3 = _schema3_live_report("2026-07-19T10:00:00+00:00", 0.8)
    schema3_paths = _persist_report(schema3, tmp_path)
    monkeypatch.delenv("ACCURACY_BASELINE_REPORT", raising=False)
    monkeypatch.setattr(
        evaluation_report,
        "DEFAULT_BASELINE_REPORT",
        Path(schema3_paths["history"]),
    )

    current = _sample_report("2026-07-19T11:00:00+00:00", 0.8)
    current["metrics"]["coverage"]["precision"] = 0.5
    _persist_report(current, tmp_path)

    assert current["schema_version"] == REPORT_SCHEMA_VERSION
    assert schema3["contract"]["config_fingerprint"] == current["contract"]["config_fingerprint"]
    assert schema3["contract"]["cache_version"] == current["contract"]["cache_version"]
    assert "baseline_comparison" not in current


def test_configured_schema3_baseline_is_not_compared_to_schema4(tmp_path, monkeypatch):
    schema3 = _schema3_live_report("2026-07-19T10:00:00+00:00", 0.8)
    paths = _persist_report(schema3, tmp_path)
    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", paths["history"])

    current = _sample_report("2026-07-19T11:00:00+00:00", 0.8)
    current["metrics"]["coverage"]["precision"] = 0.5
    _persist_report(current, tmp_path)

    assert schema3["contract"]["config_fingerprint"] == current["contract"]["config_fingerprint"]
    assert schema3["contract"]["cache_version"] == current["contract"]["cache_version"]
    assert "baseline_comparison" not in current


def test_default_tracked_schema4_is_used_when_history_has_newer_schema3(tmp_path, monkeypatch):
    compatible = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    compatible_paths = _persist_report(compatible, tmp_path)
    schema3 = _schema3_live_report("2026-07-19T11:00:00+00:00", 0.2)
    _persist_report(schema3, tmp_path)
    monkeypatch.delenv("ACCURACY_BASELINE_REPORT", raising=False)
    monkeypatch.setattr(
        evaluation_report,
        "DEFAULT_BASELINE_REPORT",
        Path(compatible_paths["history"]),
    )

    current = _sample_report("2026-07-19T12:00:00+00:00", 0.9)
    current["metrics"]["coverage"]["precision"] = 0.5
    _persist_report(current, tmp_path)

    assert current["baseline_comparison"]["report"] == Path(compatible_paths["history"]).name
    assert current["baseline_comparison"]["semantic_contract_changed"] is False
    assert current["baseline_comparison"]["cache_identity_changed"] is False
    assert current["baseline_comparison"]["metric_deltas"]["field_accuracy"] == 0.1
    assert "coverage.precision" in current["baseline_comparison"]["metric_deltas"]


def test_case_summary_labels_golden_reference_correction_burden_as_proxy():
    summary = _summarize_cases(
        [
            {
                "passed": False,
                "checks": [
                    {
                        "field": "policy.policy_number",
                        "category": "policy",
                        "status": "critical",
                    },
                    {
                        "field": "collections.vehicles.count",
                        "category": "collection_count",
                        "status": "warning",
                    },
                ],
            },
            {
                "passed": True,
                "checks": [
                    {
                        "field": "policy.carrier_name",
                        "category": "policy",
                        "status": "correct",
                    }
                ],
            },
        ]
    )

    assert summary["critical_scalars"]["accuracy"] == 0.5
    assert summary["collections"]["warning_count"] == 1
    assert summary["correction_burden"] == {
        "source": "golden_reference_proxy",
        "observed_reviewer_corrections_available": False,
        "mismatch_count": 2,
        "critical_mismatch_count": 1,
        "warning_mismatch_count": 1,
        "documents_with_mismatch": 1,
        "mismatches_per_document": 1.0,
    }


def test_markdown_labels_correction_burden_as_golden_reference_proxy():
    report = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    report["contract"]["cache_version"] = "v_auto_testhash"
    report["cohort"] = {"authority": COHORT_AUTHORITY}
    report["metrics"]["critical_scalars"] = {
        "compared_field_count": 6,
        "correct_field_count": 6,
        "accuracy": 1.0,
    }
    report["metrics"]["collections"] = {
        "compared_field_count": 2,
        "correct_field_count": 2,
        "accuracy": 1.0,
    }
    report["metrics"]["correction_burden"] = {
        "source": "golden_reference_proxy",
        "observed_reviewer_corrections_available": False,
        "mismatch_count": 0,
        "documents_with_mismatch": 0,
    }

    markdown = _render_markdown(report)

    assert "Cache version: `v_auto_testhash`" in markdown
    assert "Cohort: `accuracy_manifest`" in markdown
    assert "Critical scalars: `6` / `6` (`1.0`)" in markdown
    assert "Collections: `2` / `2` (`1.0`)" in markdown
    assert (
        "Correction burden (golden-reference proxy, not observed reviewer corrections)" in markdown
    )


def test_contract_identity_includes_cache_version_with_extraction_contract():
    from policyextract.contract import EXTRACTION_CONTRACT_VERSION

    identity = _contract_identity()

    assert identity["version"] == EXTRACTION_CONTRACT_VERSION
    assert identity["routing_model"]
    assert identity["extraction_model"]
    assert identity["thinking_level"] == "minimal"
    assert identity["config_fingerprint"]
    assert identity["cache_version"].startswith("v_auto_")
    assert "sha256" not in identity["cache_version"]


def test_sanitized_live_cases_use_available_manifest_fixtures_only(monkeypatch):
    monkeypatch.delenv("EXTRACTION_PRIVATE_ACCURACY_ROOT", raising=False)
    inventory_ids = [
        row["id"]
        for row in fixture_inventory()
        if row.get("tier") == "sanitized" and row.get("available")
    ]

    cases = _live_cases("sanitized")

    assert [case["id"] for case in cases] == inventory_ids
    assert _default_max_cases("sanitized") == len(cases)
    assert all(case.get("tier") == "sanitized" for case in cases)


def test_metrics_contract_does_not_claim_observed_reviewer_corrections():
    assert METRICS_CONTRACT["correction_burden"]["source"] == "golden_reference_proxy"
    assert METRICS_CONTRACT["correction_burden"]["observed_reviewer_corrections_available"] is False
    assert METRICS_CONTRACT["critical_scalars"]["category"] == "policy"
    assert METRICS_CONTRACT["collections"]["category"] == "collection_count"
    assert METRICS_CONTRACT["coverage"]["metrics"] == ["precision", "recall"]
    assert METRICS_CONTRACT["coverage"]["precision_scope"] == "exhaustive_structured"
    assert METRICS_CONTRACT["cost"]["field"] == "estimated_cost"
    assert METRICS_CONTRACT["latency"]["field"] == "p95_duration_ms"


def test_readiness_report_records_frozen_evaluation_contract(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCURACY_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("ACCURACY_TIER", "sanitized")
    monkeypatch.delenv("ACCURACY_ALLOW_LIVE", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("EXTRACTION_PRIVATE_ACCURACY_ROOT", raising=False)

    assert evaluation_script.main() == 0

    report_path = tmp_path / "extraction_accuracy_readiness.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    serialized = report_path.read_text(encoding="utf-8")
    markdown = (tmp_path / "extraction_accuracy_readiness.md").read_text(encoding="utf-8")

    assert report["live_execution"] is False
    assert "metrics" not in report
    assert report["contract"]["cache_version"].startswith("v_auto_")
    assert report["contract"]["config_fingerprint"]
    assert report["contract"]["thinking_level"] == "minimal"
    assert report["metrics_contract"] == METRICS_CONTRACT
    assert report["cohort"]["authority"] == COHORT_AUTHORITY
    assert report["cohort"]["path"] == "tests/accuracy_manifest.json"
    assert report["cohort"]["manifest_fingerprint"]
    assert report["readiness"]["missing_or_invalid_fixture_count"] == 0
    assert "fixtures" not in report["readiness"]
    assert "missing_or_invalid_fixture_ids" not in report["readiness"]
    assert "fixture_id" not in serialized
    assert "pdf_path" not in serialized
    assert "golden_path" not in serialized
    assert "layout_fingerprint" not in serialized
    for row in fixture_inventory():
        fixture_id = str(row.get("id") or "")
        if fixture_id:
            assert fixture_id not in serialized
        for key in ("pdf_path", "golden_path"):
            value = str(row.get(key) or "")
            if not value:
                continue
            assert value not in serialized
            assert Path(value).name not in serialized
    assert "Cache version:" in markdown
    assert "Correction burden" not in markdown


def test_cache_only_identity_change_is_not_semantic_contract_change(tmp_path, monkeypatch):
    first = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    first["contract"]["cache_version"] = "v_auto_cacheaaa"
    first_paths = _persist_report(first, tmp_path)
    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", first_paths["history"])

    second = _sample_report("2026-07-19T11:00:00+00:00", 0.8)
    second["contract"]["cache_version"] = "v_auto_cachebbb"
    _persist_report(second, tmp_path)

    assert first["contract"]["config_fingerprint"] == second["contract"]["config_fingerprint"]
    assert second["baseline_comparison"]["semantic_contract_changed"] is False
    assert second["baseline_comparison"]["cache_identity_changed"] is True
    assert Path(first_paths["history"]).name != Path(second["artifacts"]["history"]).name
    assert _report_identity(first["contract"]) != _report_identity(second["contract"])

    for key, value in (
        ("version", "changed-contract"),
        ("routing_model", "changed-routing"),
        ("extraction_model", "changed-extraction"),
        ("thinking_level", "high"),
        ("config_fingerprint", "changed-fingerprint"),
    ):
        current = _sample_report("2026-07-19T12:00:00+00:00", 0.8)
        current["contract"]["cache_version"] = first["contract"]["cache_version"]
        current["contract"][key] = value
        comparison = _baseline_comparison(current, first)
        assert comparison["semantic_contract_changed"] is True
        assert comparison["cache_identity_changed"] is False


def _gate_metrics(
    *,
    critical_error_count: int = 1,
    field_accuracy: float = 0.8,
    p95_duration_ms: int = 100,
    complete_case_set: bool = True,
) -> dict:
    metrics = _sample_report("2026-07-19T10:00:00+00:00", field_accuracy)["metrics"]
    metrics["critical_error_count"] = critical_error_count
    metrics["p95_duration_ms"] = p95_duration_ms
    metrics["available_case_count"] = metrics["case_count"]
    metrics["complete_case_set"] = complete_case_set
    return metrics


def _gate_report(metrics: dict) -> dict:
    report = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    report["metrics"] = metrics
    report["cohort"] = {"manifest_fingerprint": "cohort-fingerprint"}
    return report


def test_quality_gate_accepts_inherited_one_critical_error_and_rejects_regressions():
    baseline = _gate_metrics()

    parity = _quality_gate(_gate_metrics(), baseline)
    assert parity["passed"] is True
    assert parity["inherited_critical_parity"] is True
    assert "zero" not in json.dumps(parity).lower()

    critical_regression = _quality_gate(_gate_metrics(critical_error_count=2), baseline)
    assert critical_regression["passed"] is False
    assert "critical_error_count" in critical_regression["regressions"]

    accuracy_regression = _quality_gate(_gate_metrics(field_accuracy=0.7), baseline)
    assert accuracy_regression["passed"] is False
    assert "field_accuracy" in accuracy_regression["regressions"]

    semantic_regression = _quality_gate(
        _gate_metrics(),
        baseline,
        semantic_contract_changed=True,
    )
    assert semantic_regression["passed"] is False
    assert "semantic_contract_changed" in semantic_regression["regressions"]


def test_m07_gate_runs_three_isolated_cold_and_warm_trials_with_primer(tmp_path, monkeypatch):
    baseline_metrics = _gate_metrics()
    baseline = _gate_report(baseline_metrics)
    current = _gate_report(_gate_metrics())
    directories = iter(
        [str(tmp_path / f"cold-{ordinal}") for ordinal in range(1, 4)]
        + [str(tmp_path / f"warm-{ordinal}") for ordinal in range(1, 4)]
    )
    calls = []
    cleaned = []
    durations = {
        "cold-1": 100,
        "cold-2": 900,
        "cold-3": 100,
        "warm-1": 100,
        "warm-2": 100,
        "warm-3": 100,
    }

    def runner(api_key, max_cases, **kwargs):
        cache_dir = os.environ["EXTRACTION_CACHE_DIR"]
        cache_name = Path(cache_dir).name
        calls.append((api_key, max_cases, cache_name, kwargs))
        result = dict(_gate_metrics(p95_duration_ms=durations[cache_name]))
        result["estimated_cost"] = 0.01
        return result

    original_cache_dir = str(tmp_path / "prior-cache")
    monkeypatch.setenv("EXTRACTION_CACHE_DIR", original_cache_dir)
    gate, current_metrics = _run_m07_gate(
        current_report=current,
        baseline=baseline,
        api_key="environment-only-key",
        max_cases=1,
        authorized_cap_usd=10.0,
        runner=runner,
        directory_factory=lambda: next(directories),
        cleanup=cleaned.append,
    )

    assert current_metrics["complete_case_set"] is True
    assert len(calls) == 9
    assert [call[2] for call in calls] == [
        "cold-1",
        "cold-2",
        "cold-3",
        "warm-1",
        "warm-1",
        "warm-2",
        "warm-2",
        "warm-3",
        "warm-3",
    ]
    assert all(call[3]["force_refresh"] is True for call in calls)
    assert len(cleaned) == 6
    assert gate["repeat_count"] == 3
    assert gate["decision"]["passed"] is True
    assert gate["latency"]["cold"]["p95_duration_ms_samples"] == [100, 900, 100]
    assert gate["latency"]["cold"]["median_p95_duration_ms"] == 100
    assert gate["latency"]["warm"]["median_p95_duration_ms"] == 100
    assert sum(sample["role"] == "primer" for sample in gate["samples"]) == 3
    assert sum(sample["role"] == "measured" for sample in gate["samples"]) == 6
    assert os.environ["EXTRACTION_CACHE_DIR"] == original_cache_dir


def test_m07_gate_persists_only_safe_repeat_aggregates(tmp_path, monkeypatch):
    metrics = _gate_metrics()
    metrics["cases"] = [{"fixture_id": "fixture-sensitive", "duration_ms": 99}]
    metrics["failures"] = [{"policy_number": "POLICY-SENSITIVE"}]
    metrics["raw_provider_response"] = "provider-sensitive"
    metrics["secret"] = "secret-sensitive"

    safe = _safe_repeat_metrics(metrics)
    serialized = json.dumps(safe)

    assert "fixture-sensitive" not in serialized
    assert "POLICY-SENSITIVE" not in serialized
    assert "provider-sensitive" not in serialized
    assert "secret-sensitive" not in serialized
    assert safe["field_accuracy"] == 0.8
    assert safe["critical_scalars"]["accuracy"] == 1.0
    gate = {
        "protocol_id": "ignored",
        "protocol_version": 999,
        "repeat_count": 99,
        "cohort": {
            "manifest_fingerprint": "cohort-fingerprint",
            "case_count": 5,
            "fixture_path": "path-sensitive",
        },
        "baseline": {
            "semantic_contract_changed": False,
            "cache_identity_changed": True,
            "inherited_critical_parity": True,
        },
        "samples": [
            {
                "condition": "cold",
                "ordinal": 1,
                "role": "measured",
                "complete_case_set": True,
                "metrics": metrics,
                "estimated_cost": 0.01,
                "p95_duration_ms": 100,
                "cache_directory": "cache-sensitive",
            }
        ],
        "latency": {
            "cold": {
                "p95_duration_ms_samples": [100, 100, 100],
                "median_p95_duration_ms": 100,
            },
            "warm": {
                "p95_duration_ms_samples": [100, 100, 100],
                "median_p95_duration_ms": 100,
            },
        },
        "quality": {"passed": True, "regressions": ["secret-sensitive"]},
        "decision": {"passed": True, "reasons": ["secret-sensitive"]},
        "provider_cost": {
            "authorized_cap_usd": 1.0,
            "aggregate_spent_usd": 0.01,
            "secret": "secret-sensitive",
        },
    }
    public = _public_m07_gate(gate)
    report = _sample_report("2026-07-19T13:00:00+00:00", 0.8)
    report["m07_live_gate"] = gate
    monkeypatch.setattr(evaluation_report, "_find_baseline", lambda *_: None)
    paths = _persist_report(report, tmp_path)
    persisted = Path(paths["latest_json"]).read_text(encoding="utf-8")

    assert json.dumps(public) == json.dumps(report["m07_live_gate"])
    assert "fixture-sensitive" not in persisted
    assert "POLICY-SENSITIVE" not in persisted
    assert "provider-sensitive" not in persisted
    assert "secret-sensitive" not in persisted
    assert "path-sensitive" not in persisted
    assert "cache-sensitive" not in persisted
    assert report["m07_live_gate"]["protocol_id"] == "m07_live_gate"
    assert report["m07_live_gate"]["protocol_version"] == 1


@pytest.mark.parametrize(
    ("cold", "warm", "reason"),
    [
        ([180, 180, 100], [100, 100, 100], "cold_latency_regression"),
        ([100, 100, 100], [180, 180, 100], "warm_latency_regression"),
    ],
)
def test_m07_gate_compares_separate_median_latency_series(cold, warm, reason):
    baseline = _gate_report(_gate_metrics(p95_duration_ms=100))
    current = _gate_report(_gate_metrics(p95_duration_ms=100))
    directories = iter(
        [f"cold-{index}" for index in range(3)] + [f"warm-{index}" for index in range(3)]
    )
    values = iter(cold + [value for duration in warm for value in (100, duration)])

    def runner(api_key, max_cases, **kwargs):
        result = dict(_gate_metrics(p95_duration_ms=next(values)))
        result["estimated_cost"] = 0.01
        return result

    gate, _ = _run_m07_gate(
        current_report=current,
        baseline=baseline,
        api_key="environment-only-key",
        max_cases=1,
        authorized_cap_usd=10.0,
        runner=runner,
        directory_factory=lambda: next(directories),
        cleanup=lambda _path: None,
    )

    assert reason in gate["decision"]["reasons"]
    assert gate["decision"]["passed"] is False


def test_m07_gate_stops_after_completed_sample_reaches_cost_cap():
    baseline = _gate_report(_gate_metrics())
    current = _gate_report(_gate_metrics())
    directories = iter(["cold-1", "cold-2", "cold-3"])
    calls = []

    def runner(api_key, max_cases, **kwargs):
        calls.append(kwargs["max_provider_cost_usd"])
        result = dict(_gate_metrics())
        result["estimated_cost"] = 0.6
        return result

    gate, _ = _run_m07_gate(
        current_report=current,
        baseline=baseline,
        api_key="environment-only-key",
        max_cases=1,
        authorized_cap_usd=1.0,
        runner=runner,
        directory_factory=lambda: next(directories),
        cleanup=lambda _path: None,
    )

    # The first sample spent 0.6 of the 1.0 cap; a second sample of the same
    # size cannot fit, so it never starts and the cap is not overspent.
    assert calls == [1.0]
    assert gate["provider_cost"] == {
        "authorized_cap_usd": 1.0,
        "aggregate_spent_usd": 0.6,
    }
    assert "provider_cost_cap_reached" in gate["decision"]["reasons"]
    assert gate["decision"]["passed"] is False


def test_m07_gate_reserves_the_per_case_ceiling_before_the_first_sample(monkeypatch):
    baseline = _gate_report(_gate_metrics())
    current = _gate_report(_gate_metrics())
    calls = []

    def runner(api_key, max_cases, **kwargs):
        calls.append(kwargs["max_provider_cost_usd"])
        return dict(_gate_metrics())

    # 5 cases x 0.30 USD ceiling = 1.50 USD reserve, above the 1.00 USD cap.
    monkeypatch.setenv("ACCURACY_MAX_CASE_COST_USD", "0.30")
    gate, _ = _run_m07_gate(
        current_report=current,
        baseline=baseline,
        api_key="environment-only-key",
        max_cases=5,
        authorized_cap_usd=1.0,
        runner=runner,
        directory_factory=lambda: "cold-1",
        cleanup=lambda _path: None,
    )

    assert calls == []
    assert gate["provider_cost"]["aggregate_spent_usd"] == 0.0
    assert "provider_cost_cap_reached" in gate["decision"]["reasons"]
    assert gate["decision"]["passed"] is False


def test_run_live_cases_stops_mid_cohort_after_completed_fixture_reaches_cost_cap(
    tmp_path, monkeypatch
):
    cases = []
    for index in range(3):
        golden_path = tmp_path / f"golden-{index}.json"
        pdf_path = tmp_path / f"fixture-{index}.pdf"
        golden_path.write_text(
            json.dumps({"_meta": {"carrier": "default"}}),
            encoding="utf-8",
        )
        pdf_path.write_bytes(b"%PDF-fake")
        cases.append(
            {
                "tier": "sanitized",
                "golden_path": str(golden_path),
                "pdf_path": str(pdf_path),
                "carrier": "default",
                "document_type": "commercial_auto",
                "policy_type": "commercial_auto",
            }
        )

    calls = []

    def process_pdf(pdf_bytes, *, api_key, force_refresh):
        calls.append((pdf_bytes, api_key, force_refresh))
        return (
            {"fake": "extraction-result"},
            {"duration_ms": 100, "cost": 0.6},
            None,
        )

    class FakeComparison:
        def safe_dict(self):
            return {"compare_mode": "exact", "checks": []}

    from core import extraction_canonical, extraction_compare
    from modules import extraction

    monkeypatch.setattr(evaluation_live, "_live_cases", lambda _tier: cases)
    monkeypatch.setattr(
        extraction_canonical,
        "canonicalize_extraction_payload",
        lambda payload: payload,
    )
    monkeypatch.setattr(
        extraction_compare,
        "compare_extraction_details",
        lambda *args, **kwargs: FakeComparison(),
    )
    monkeypatch.setattr(extraction, "process_pdf", process_pdf)

    report = evaluation_live._run_live_cases(
        "environment-only-key",
        max_cases=3,
        max_provider_cost_usd=1.0,
    )

    # The first case spent 0.6 of the 1.0 cap. The second case is reserved at
    # the same size, cannot fit, and never reaches the provider.
    assert [call[1:] for call in calls] == [("environment-only-key", True)]
    assert report["available_case_count"] == 3
    assert report["case_count"] == 1
    assert report["complete_case_set"] is False
    assert report["cost_cap_reached"] is True
    assert report["estimated_cost"] == 0.6


def test_run_live_cases_never_starts_a_case_the_remaining_budget_cannot_cover(
    tmp_path, monkeypatch
):
    golden_path = tmp_path / "golden.json"
    pdf_path = tmp_path / "fixture.pdf"
    golden_path.write_text(json.dumps({"_meta": {"carrier": "default"}}), encoding="utf-8")
    pdf_path.write_bytes(b"%PDF-fake")
    cases = [
        {
            "tier": "sanitized",
            "golden_path": str(golden_path),
            "pdf_path": str(pdf_path),
            "carrier": "default",
            "document_type": "commercial_auto",
            "policy_type": "commercial_auto",
        }
    ]
    calls = []

    def process_pdf(pdf_bytes, *, api_key, force_refresh):
        calls.append(api_key)
        return ({"fake": "extraction-result"}, {"duration_ms": 100, "cost": 0.01}, None)

    from modules import extraction

    monkeypatch.setattr(evaluation_live, "_live_cases", lambda _tier: cases)
    monkeypatch.setattr(extraction, "process_pdf", process_pdf)

    # The configured per-case ceiling (0.10) exceeds the remaining budget (0.05).
    monkeypatch.setenv("ACCURACY_MAX_CASE_COST_USD", "0.10")
    report = evaluation_live._run_live_cases(
        "environment-only-key",
        max_cases=1,
        max_provider_cost_usd=0.05,
    )

    assert calls == []
    assert report["case_count"] == 0
    assert report["cost_cap_reached"] is True
    assert report["complete_case_set"] is False
    assert report["estimated_cost"] == 0.0

    # Invalid or non-positive ceilings fall back to the 0.05 default, which fits.
    monkeypatch.setenv("ACCURACY_MAX_CASE_COST_USD", "not-a-number")
    assert evaluation_live._max_case_cost_usd() == 0.05
    monkeypatch.setenv("ACCURACY_MAX_CASE_COST_USD", "-1")
    assert evaluation_live._max_case_cost_usd() == 0.05
    monkeypatch.delenv("ACCURACY_MAX_CASE_COST_USD")
    report = evaluation_live._run_live_cases(
        "environment-only-key",
        max_cases=1,
        max_provider_cost_usd=0.05,
    )
    assert calls == ["environment-only-key"]
    assert report["case_count"] == 1


def test_run_live_cases_with_a_product_sends_only_that_products_cases(tmp_path, monkeypatch):
    def write_pair(directory, name, policy_type):
        golden_path = directory / f"{name}.json"
        pdf_path = directory / f"{name}.pdf"
        golden_path.write_text(
            json.dumps(
                {
                    "_meta": {
                        "carrier": "default",
                        "document_type": "declarations_page",
                        "policy_type": policy_type,
                        "compare_mode": "flat",
                    }
                }
            ),
            encoding="utf-8",
        )
        pdf_path.write_bytes(f"%PDF-{name}".encode())
        return {
            "id": name,
            "tier": "sanitized",
            "carrier": "default",
            "document_type": "declarations_page",
            "policy_type": policy_type,
            "scanned": False,
            "compare_mode": "flat",
            "pdf_path": str(pdf_path),
            "golden_path": str(golden_path),
        }

    sanitized = tmp_path / "sanitized"
    sanitized.mkdir()
    manifest = {
        "schema_version": 2,
        "required_release_fixture_count": 3,
        "required_private_holdout_count": 0,
        "fixtures": [
            write_pair(sanitized, "ca-one", "commercial_auto"),
            write_pair(sanitized, "pa-one", "personal_auto"),
            write_pair(sanitized, "ca-two", "commercial_auto"),
            write_pair(sanitized, "pa-two", "personal_auto"),
        ],
    }
    private = tmp_path / "private"
    private.mkdir()
    write_pair(private, "held-ca", "commercial_auto")
    write_pair(private, "held-pa", "personal_auto")
    monkeypatch.setattr(accuracy_harness, "load_accuracy_manifest", lambda: manifest)
    monkeypatch.setenv("EXTRACTION_PRIVATE_ACCURACY_ROOT", str(private))

    sent = []

    def process_pdf(pdf_bytes, *, api_key, force_refresh):
        sent.append(pdf_bytes.decode().removeprefix("%PDF-"))
        return ({"fake": "extraction-result"}, {"duration_ms": 100, "cost": 0.01}, None)

    class FakeComparison:
        def safe_dict(self):
            return {"compare_mode": "flat", "checks": []}

    from core import extraction_canonical, extraction_compare
    from modules import extraction

    monkeypatch.setattr(
        extraction_canonical,
        "canonicalize_extraction_payload",
        lambda payload: payload,
    )
    monkeypatch.setattr(
        extraction_compare,
        "compare_extraction_details",
        lambda *args, **kwargs: FakeComparison(),
    )
    monkeypatch.setattr(extraction, "process_pdf", process_pdf)

    personal = evaluation_live._run_live_cases(
        "environment-only-key", max_cases=10, tier="release", product="personal_auto"
    )
    assert sent == ["pa-one", "pa-two", "held-pa"]
    assert personal["available_case_count"] == 3
    assert personal["case_count"] == 3

    sent.clear()
    commercial = evaluation_live._run_live_cases(
        "environment-only-key", max_cases=10, tier="sanitized", product="commercial_auto"
    )
    assert sent == ["ca-one", "ca-two"]
    assert commercial["available_case_count"] == 2

    sent.clear()
    everything = evaluation_live._run_live_cases("environment-only-key", max_cases=10)
    assert sent == ["ca-one", "pa-one", "ca-two", "pa-two"]
    assert everything["available_case_count"] == 4


@pytest.mark.parametrize(
    ("tier", "max_cases", "repeat_count", "cost_cap", "expected_reason"),
    [
        ("release", "5", "3", "1.0", "sanitized_tier_required"),
        ("sanitized", "4", "3", "1.0", "complete_sanitized_cohort_required"),
        ("sanitized", "5", "2", "1.0", "repeat_count_must_be_three"),
        ("sanitized", "5", "3", None, "positive_provider_cost_cap_required"),
        ("sanitized", "5", "3", "0", "positive_provider_cost_cap_required"),
        ("sanitized", "5", "3", "-1", "positive_provider_cost_cap_required"),
    ],
)
def test_m07_gate_blocks_invalid_protocol_configuration_before_provider_call(
    tmp_path,
    monkeypatch,
    tier,
    max_cases,
    repeat_count,
    cost_cap,
    expected_reason,
):
    monkeypatch.setenv("ACCURACY_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("ACCURACY_M07_LIVE_GATE", "true")
    monkeypatch.setenv("ACCURACY_ALLOW_LIVE", "true")
    monkeypatch.setenv("ACCURACY_M07_REPEAT_AUTHORIZED", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "environment-only-key")
    monkeypatch.setenv("ACCURACY_TIER", tier)
    monkeypatch.setenv("ACCURACY_MAX_CASES", max_cases)
    monkeypatch.setenv("ACCURACY_M07_REPEAT_COUNT", repeat_count)
    if cost_cap is None:
        monkeypatch.delenv("ACCURACY_MAX_PROVIDER_COST_USD", raising=False)
    else:
        monkeypatch.setenv("ACCURACY_MAX_PROVIDER_COST_USD", cost_cap)

    monkeypatch.setattr(
        evaluation_script,
        "_live_cases",
        lambda _tier: [{"tier": "sanitized"} for _ in range(5)],
    )
    monkeypatch.setattr(evaluation_script, "_find_baseline", lambda *_: None)
    monkeypatch.setattr(
        evaluation_script,
        "_run_m07_gate",
        lambda **_kwargs: pytest.fail("provider gate must not run"),
    )

    assert evaluation_script.main() == 1

    report = json.loads(
        (tmp_path / "extraction_accuracy_readiness.json").read_text(encoding="utf-8")
    )
    assert expected_reason in report["m07_live_gate"]["decision"]["reasons"]
    assert report["live_execution"] is False


def _configure_authorized_m07_main(monkeypatch, tmp_path):
    monkeypatch.setenv("ACCURACY_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("ACCURACY_M07_LIVE_GATE", "true")
    monkeypatch.setenv("ACCURACY_ALLOW_LIVE", "true")
    monkeypatch.setenv("ACCURACY_M07_REPEAT_AUTHORIZED", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "environment-only-key")
    monkeypatch.setenv("ACCURACY_TIER", "sanitized")
    monkeypatch.setenv("ACCURACY_MAX_CASES", "5")
    monkeypatch.setenv("ACCURACY_M07_REPEAT_COUNT", "3")
    monkeypatch.setenv("ACCURACY_MAX_PROVIDER_COST_USD", "1.0")
    monkeypatch.setattr(
        evaluation_script,
        "_live_cases",
        lambda _tier: [{"tier": "sanitized"} for _ in range(5)],
    )
    monkeypatch.setattr(
        evaluation_script,
        "_public_readiness",
        lambda _readiness: {"release_ready": True},
    )
    monkeypatch.setattr(
        evaluation_script,
        "_manifest_fingerprint",
        lambda: "cohort-fingerprint",
    )
    # A --product run fingerprints that product's subset of the manifest.
    monkeypatch.setattr(
        evaluation_script,
        "_product_manifest_fingerprint",
        lambda _product: "cohort-fingerprint",
    )
    baseline = _gate_report(_gate_metrics())
    baseline["metrics"]["case_count"] = 5
    baseline["metrics"]["available_case_count"] = 5
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(json.dumps(baseline), encoding="utf-8")
    monkeypatch.setattr(
        evaluation_script,
        "_find_baseline",
        lambda *_args: baseline_path,
    )
    monkeypatch.setattr(
        evaluation_script,
        "_contract_identity",
        lambda: dict(baseline["contract"]),
    )
    monkeypatch.setattr(
        evaluation_script,
        "_persist_report",
        lambda report, _output_dir: report.get("artifacts", {}),
    )
    return baseline


@pytest.mark.parametrize(
    ("passed", "reason"),
    [
        (True, None),
        (False, "semantic_contract_changed"),
        (False, "quality_comparison_failed"),
        (False, "incomplete_measured_samples"),
        (False, "cold_latency_regression"),
        (False, "warm_latency_regression"),
    ],
)
def test_authorized_m07_main_exit_requires_complete_inherited_parity_and_latency(
    tmp_path, monkeypatch, passed, reason
):
    baseline = _configure_authorized_m07_main(monkeypatch, tmp_path)
    gate = {
        "baseline": {
            "semantic_contract_changed": reason == "semantic_contract_changed",
            "cache_identity_changed": False,
            "inherited_critical_parity": passed,
        },
        "quality": {"passed": passed, "regressions": []},
        "samples": [{"complete_case_set": passed} for _ in range(6 if passed else 5)],
        "latency": {
            "cold": {"median_p95_duration_ms": 100},
            "warm": {"median_p95_duration_ms": 100},
        },
        "decision": {
            "passed": passed,
            "reasons": [] if reason is None else [reason],
        },
    }
    captured = {}

    def fake_gate(**kwargs):
        captured.update(kwargs)
        return gate, _gate_metrics()

    monkeypatch.setattr(evaluation_script, "_run_m07_gate", fake_gate)

    exit_code = evaluation_script.main()

    assert captured["api_key"] == "environment-only-key"
    assert captured["max_cases"] == 5
    assert exit_code == (0 if passed else 1)
    assert (exit_code == 0) is (reason is None)
    if passed:
        assert gate["baseline"]["inherited_critical_parity"] is True
        assert baseline["metrics"]["critical_error_count"] == 1


@pytest.mark.parametrize("cost_cap", [None, "invalid", "0", "-1", "nan", "inf"])
def test_ordinary_non_gate_live_invalid_cost_cap_blocks_before_runner(
    tmp_path, monkeypatch, cost_cap
):
    monkeypatch.setenv("ACCURACY_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("ACCURACY_ALLOW_LIVE", "true")
    monkeypatch.delenv("ACCURACY_M07_LIVE_GATE", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "environment-only-key")
    if cost_cap is None:
        monkeypatch.delenv("ACCURACY_MAX_PROVIDER_COST_USD", raising=False)
    else:
        monkeypatch.setenv("ACCURACY_MAX_PROVIDER_COST_USD", cost_cap)
    monkeypatch.setattr(
        evaluation_script,
        "_run_live_cases",
        lambda *_args, **_kwargs: pytest.fail("live runner must not run"),
    )

    with pytest.raises(SystemExit, match="positive finite number"):
        evaluation_script.main()


def test_ordinary_non_gate_live_forwards_valid_cost_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCURACY_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("ACCURACY_ALLOW_LIVE", "true")
    monkeypatch.delenv("ACCURACY_M07_LIVE_GATE", raising=False)
    monkeypatch.setenv("ACCURACY_TIER", "sanitized")
    monkeypatch.setenv("ACCURACY_MAX_CASES", "1")
    monkeypatch.setenv("ACCURACY_MAX_PROVIDER_COST_USD", "1.25")
    monkeypatch.setenv("GEMINI_API_KEY", "environment-only-key")
    monkeypatch.setattr(
        evaluation_script,
        "_public_readiness",
        lambda _readiness: {"release_ready": True},
    )
    monkeypatch.setattr(
        evaluation_script,
        "_live_cases",
        lambda _tier: [{"tier": "sanitized"}],
    )
    captured = {}

    def runner(api_key, max_cases, **kwargs):
        captured.update(
            api_key=api_key,
            max_cases=max_cases,
            **kwargs,
        )
        return _gate_metrics(critical_error_count=0)

    monkeypatch.setattr(evaluation_script, "_run_live_cases", runner)
    monkeypatch.setattr(
        evaluation_script,
        "_persist_report",
        lambda report, _output_dir: report.get("artifacts", {}),
    )

    assert evaluation_script.main() == 0
    assert captured == {
        "api_key": "environment-only-key",
        "max_cases": 1,
        "tier": "sanitized",
        "max_provider_cost_usd": 1.25,
    }


def test_ordinary_non_gate_live_persists_incomplete_cost_cap_result(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCURACY_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("ACCURACY_ALLOW_LIVE", "true")
    monkeypatch.delenv("ACCURACY_M07_LIVE_GATE", raising=False)
    monkeypatch.setenv("ACCURACY_TIER", "sanitized")
    monkeypatch.setenv("ACCURACY_MAX_CASES", "2")
    monkeypatch.setenv("ACCURACY_MAX_PROVIDER_COST_USD", "1.00")
    monkeypatch.setenv("GEMINI_API_KEY", "environment-only-key")
    monkeypatch.setattr(
        evaluation_script,
        "_live_cases",
        lambda _tier: [{"tier": "sanitized"}, {"tier": "sanitized"}],
    )
    metrics = _gate_metrics(critical_error_count=0, complete_case_set=False)
    metrics["case_count"] = 1
    metrics["available_case_count"] = 2
    metrics["cost_cap_reached"] = True
    monkeypatch.setattr(
        evaluation_script,
        "_run_live_cases",
        lambda *_args, **_kwargs: metrics,
    )
    monkeypatch.setattr(evaluation_script, "_find_baseline", lambda *_: None)

    assert evaluation_script.main() == 0

    report = json.loads(
        (tmp_path / "extraction_accuracy_readiness.json").read_text(encoding="utf-8")
    )
    assert report["metrics"]["cost_cap_reached"] is True
    assert report["metrics"]["complete_case_set"] is False
    assert report["metrics"]["case_count"] == 1
    assert report["metrics"]["available_case_count"] == 2


def test_ordinary_non_gate_live_critical_error_exit_remains_nonzero(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCURACY_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("ACCURACY_ALLOW_LIVE", "true")
    monkeypatch.delenv("ACCURACY_M07_LIVE_GATE", raising=False)
    monkeypatch.setenv("ACCURACY_TIER", "sanitized")
    monkeypatch.setenv("ACCURACY_MAX_CASES", "1")
    monkeypatch.setenv("ACCURACY_MAX_PROVIDER_COST_USD", "1.00")
    monkeypatch.setenv("GEMINI_API_KEY", "environment-only-key")
    monkeypatch.setattr(
        evaluation_script,
        "_public_readiness",
        lambda _readiness: {"release_ready": True},
    )
    monkeypatch.setattr(
        evaluation_script,
        "_live_cases",
        lambda _tier: [{"tier": "sanitized"}],
    )
    monkeypatch.setattr(
        evaluation_script,
        "_run_live_cases",
        lambda *_args, **_kwargs: _gate_metrics(critical_error_count=1),
    )
    monkeypatch.setattr(
        evaluation_script,
        "_persist_report",
        lambda report, _output_dir: report.get("artifacts", {}),
    )

    assert evaluation_script.main() == 1


def test_m07_gate_blocks_without_authorization_or_provider_call(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCURACY_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("ACCURACY_M07_LIVE_GATE", "true")
    monkeypatch.setenv("ACCURACY_TIER", "sanitized")
    monkeypatch.setenv("ACCURACY_MAX_CASES", "5")
    monkeypatch.setenv("ACCURACY_M07_REPEAT_COUNT", "3")
    monkeypatch.setenv("ACCURACY_MAX_PROVIDER_COST_USD", "1.00")
    monkeypatch.delenv("ACCURACY_ALLOW_LIVE", raising=False)
    monkeypatch.delenv("ACCURACY_M07_REPEAT_AUTHORIZED", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(
        evaluation_script,
        "_live_cases",
        lambda tier: [{"tier": "sanitized"}] * 5,
    )
    monkeypatch.setattr(evaluation_script, "_find_baseline", lambda *_: None)
    monkeypatch.setattr(
        evaluation_script,
        "_run_m07_gate",
        lambda **_kwargs: pytest.fail("provider gate must not run"),
    )

    assert evaluation_script.main() == 1
    report = json.loads(
        (tmp_path / "extraction_accuracy_readiness.json").read_text(encoding="utf-8")
    )
    reasons = report["m07_live_gate"]["decision"]["reasons"]
    assert "live_authorization_required" in reasons
    assert "repeat_authorization_required" in reasons
    assert "gemini_api_key_required" in reasons


def test_metric_deltas_include_frozen_nested_metrics():
    current = {
        "metrics": {
            "document_accuracy": 1.0,
            "field_accuracy": 0.9,
            "critical_error_count": 1,
            "estimated_cost": 0.02,
            "p95_duration_ms": 120,
            "critical_scalars": {
                "accuracy": 0.8,
                "compared_field_count": 10,
                "correct_field_count": 8,
                "critical_error_count": 1,
                "warning_count": 0,
            },
            "collections": {
                "accuracy": 1.0,
                "compared_field_count": 2,
                "correct_field_count": 2,
                "critical_error_count": 0,
                "warning_count": 0,
            },
            "coverage": {"precision": 0.5, "recall": 0.75},
            "correction_burden": {
                "mismatch_count": 4,
                "critical_mismatch_count": 1,
                "warning_mismatch_count": 1,
                "documents_with_mismatch": 2,
                "mismatches_per_document": 2.0,
            },
        }
    }
    baseline = {
        "metrics": {
            "document_accuracy": 0.9,
            "field_accuracy": 0.8,
            "critical_error_count": 2,
            "estimated_cost": 0.01,
            "p95_duration_ms": 100,
            "critical_scalars": {
                "accuracy": 0.7,
                "compared_field_count": 10,
                "correct_field_count": 7,
                "critical_error_count": 2,
                "warning_count": 1,
            },
            "collections": {
                "accuracy": 0.5,
                "compared_field_count": 2,
                "correct_field_count": 1,
                "critical_error_count": 1,
                "warning_count": 0,
            },
            "coverage": {"precision": 1.0, "recall": 0.5},
            "correction_burden": {
                "mismatch_count": 2,
                "critical_mismatch_count": 2,
                "warning_mismatch_count": 0,
                "documents_with_mismatch": 1,
                "mismatches_per_document": 1.0,
            },
        }
    }

    deltas = _metric_deltas(current, baseline)

    assert deltas["document_accuracy"] == 0.1
    assert deltas["field_accuracy"] == 0.1
    assert deltas["critical_error_count"] == -1
    assert deltas["estimated_cost"] == 0.01
    assert deltas["p95_duration_ms"] == 20
    assert deltas["critical_scalars.accuracy"] == 0.1
    assert deltas["critical_scalars.correct_field_count"] == 1
    assert deltas["critical_scalars.critical_error_count"] == -1
    assert deltas["collections.accuracy"] == 0.5
    assert deltas["collections.correct_field_count"] == 1
    assert deltas["coverage.precision"] == -0.5
    assert deltas["coverage.recall"] == 0.25
    assert deltas["correction_burden.mismatch_count"] == 2
    assert deltas["correction_burden.documents_with_mismatch"] == 1
    assert deltas["correction_burden.mismatches_per_document"] == 1.0


def test_coverage_precision_uses_exhaustive_cohort_only():
    summary = _summarize_cases(
        [
            {
                "passed": True,
                "compare_mode": "structured",
                "checks": [
                    {
                        "field": "coverages.AUTO_LIAB_CSL.presence",
                        "category": "coverage_presence",
                        "status": "correct",
                    },
                    {
                        "field": "coverages.MED_PAY.presence",
                        "category": "coverage_presence",
                        "status": "warning",
                        "unexpected": True,
                    },
                ],
            },
            {
                "passed": True,
                "compare_mode": "flat",
                "checks": [
                    {
                        "field": "coverages.AUTO_LIAB_CSL.presence",
                        "category": "coverage_presence",
                        "status": "correct",
                    }
                ],
            },
        ]
    )

    coverage = summary["coverage"]
    assert coverage["precision"] == 0.5
    assert coverage["recall"] == 1.0
    assert coverage["precision_scope"] == "exhaustive_structured"
    assert coverage["true_positive"] == 1
    assert coverage["false_positive"] == 1
    assert coverage["declared_true_positive"] == 2
    assert coverage["precision"] != round(2 / 3, 6)


def test_coverage_precision_unavailable_for_non_exhaustive_only_cohort():
    summary = _summarize_cases(
        [
            {
                "passed": True,
                "compare_mode": "flat",
                "checks": [
                    {
                        "field": "coverages.AUTO_LIAB_CSL.presence",
                        "category": "coverage_presence",
                        "status": "correct",
                    }
                ],
            }
        ]
    )

    assert summary["coverage"]["precision"] is None
    assert summary["coverage"]["precision_scope"] == "unavailable"
    assert summary["coverage"]["recall"] == 1.0
    assert summary["coverage"]["false_positive"] == 0


def test_public_readiness_drops_fixture_identifiers_and_paths():
    public = _public_readiness(
        {
            "schema_version": 2,
            "sanitized_count": 1,
            "available_sanitized_count": 0,
            "required_release_fixture_count": 40,
            "missing_or_invalid_fixture_ids": ["named-fixture"],
            "private_holdout_count": 0,
            "required_private_holdout_count": 25,
            "sanitized_ready": False,
            "private_holdout_ready": False,
            "release_ready": False,
            "fixtures": [
                {
                    "id": "named-fixture",
                    "pdf_path": "tests/data/example.pdf",
                    "golden_path": "tests/data/example.json",
                }
            ],
        }
    )
    serialized = json.dumps(public)

    assert public["missing_or_invalid_fixture_count"] == 1
    assert "fixtures" not in public
    assert "missing_or_invalid_fixture_ids" not in public
    assert "named-fixture" not in serialized
    assert "pdf_path" not in serialized
    assert "golden_path" not in serialized
    assert "tests/data/example" not in serialized


def test_public_live_metrics_drop_case_identifiers():
    public = _public_live_metrics(
        {
            "case_count": 1,
            "failures": [
                {
                    "fixture_id": "named-fixture",
                    "carrier": "geico",
                    "document_type": "memorandum",
                    "policy_type": "commercial_auto",
                    "fields": ["policy.policy_number"],
                }
            ],
            "cases": [
                {
                    "fixture_id": "named-fixture",
                    "pdf_path": "tests/data/example.pdf",
                    "golden_path": "tests/data/example.json",
                }
            ],
        }
    )
    serialized = json.dumps(public)

    assert "cases" not in public
    assert "fixture_id" not in serialized
    assert "named-fixture" not in serialized
    assert "pdf_path" not in serialized
    assert "golden_path" not in serialized
    assert public["failures"] == [
        {
            "carrier": "geico",
            "document_type": "memorandum",
            "policy_type": "commercial_auto",
            "fields": ["policy.policy_number"],
        }
    ]


def test_default_baseline_path_is_tracked_aggregate_file():
    assert DEFAULT_BASELINE_REPORT.name == "accuracy_baseline.json"
    assert DEFAULT_BASELINE_REPORT.parent.name == "tests"


def test_unset_env_uses_tracked_baseline_not_history(tmp_path, monkeypatch):
    monkeypatch.delenv("ACCURACY_BASELINE_REPORT", raising=False)
    tracked = _sample_report("2026-07-19T09:00:00+00:00", 0.5)
    tracked_path = tmp_path / "accuracy_baseline.json"
    tracked_path.write_text(json.dumps(_tracked_baseline_payload(tracked)), encoding="utf-8")
    monkeypatch.setattr(evaluation_report, "DEFAULT_BASELINE_REPORT", tracked_path)

    history = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    _persist_report(history, tmp_path)

    current = _sample_report("2026-07-19T12:00:00+00:00", 0.9)
    _persist_report(current, tmp_path)

    assert current["baseline_comparison"]["report"] == "accuracy_baseline.json"
    assert current["baseline_comparison"]["metric_deltas"]["field_accuracy"] == 0.4


def test_explicit_baseline_env_overrides_tracked_default(tmp_path, monkeypatch):
    tracked = _sample_report("2026-07-19T09:00:00+00:00", 0.5)
    tracked_path = tmp_path / "accuracy_baseline.json"
    tracked_path.write_text(json.dumps(_tracked_baseline_payload(tracked)), encoding="utf-8")
    monkeypatch.setattr(evaluation_report, "DEFAULT_BASELINE_REPORT", tracked_path)

    override = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    override_paths = _persist_report(override, tmp_path)
    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", override_paths["history"])

    current = _sample_report("2026-07-19T12:00:00+00:00", 0.9)
    _persist_report(current, tmp_path)

    assert current["baseline_comparison"]["report"] == Path(override_paths["history"]).name
    assert current["baseline_comparison"]["metric_deltas"]["field_accuracy"] == 0.1


def test_tracked_baseline_payload_omits_identifiers_and_values():
    report = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    report["cohort"] = {
        "authority": COHORT_AUTHORITY,
        "path": "tests/accuracy_manifest.json",
        "tier": "sanitized",
        "manifest_fingerprint": "abcd1234abcd1234",
    }
    report["metrics"]["cases"] = [
        {
            "fixture_id": "named-fixture",
            "pdf_path": "tests/data/example.pdf",
            "expected": "POLICY-123",
            "actual": "POLICY-123",
        }
    ]
    report["metrics"]["failures"] = [
        {
            "fixture_id": "named-fixture",
            "carrier": "geico",
            "fields": ["policy.policy_number"],
        }
    ]
    report["metrics"]["by_field"] = {"policy.policy_number": {"accuracy": 1.0}}
    report["metrics"]["cohorts"] = {"by_carrier": {"geico": {"case_count": 1}}}
    report["artifacts"] = {"history": "artifacts/extraction_evaluations/named-fixture.json"}
    report["readiness"]["missing_or_invalid_fixture_ids"] = ["named-fixture"]

    payload = _tracked_baseline_payload(report)
    serialized = json.dumps(payload)

    assert payload["schema_version"] == REPORT_SCHEMA_VERSION
    assert payload["live_execution"] is True
    assert payload["metrics"]["complete_case_set"] is True
    assert payload["metrics"]["field_accuracy"] == 0.8
    assert payload["cohort"]["manifest_fingerprint"] == "abcd1234abcd1234"
    assert "path" not in payload["cohort"]
    assert "cases" not in payload["metrics"]
    assert "failures" not in payload["metrics"]
    assert "by_field" not in payload["metrics"]
    assert "cohorts" not in payload["metrics"]
    assert "artifacts" not in payload
    assert "named-fixture" not in serialized
    assert "example.pdf" not in serialized
    assert "POLICY-123" not in serialized
    assert "accuracy_manifest.json" not in serialized
    assert "missing_or_invalid_fixture_ids" not in serialized


def test_tracked_accuracy_baseline_file_is_schema4_compatible_and_privacy_safe():
    if not DEFAULT_BASELINE_REPORT.is_file():
        pytest.skip("tracked baseline has not been captured yet")

    payload = json.loads(DEFAULT_BASELINE_REPORT.read_text(encoding="utf-8"))
    serialized = json.dumps(payload)
    metrics = payload.get("metrics") or {}

    assert payload.get("schema_version") == REPORT_SCHEMA_VERSION
    assert payload.get("live_execution") is True
    assert metrics.get("complete_case_set") is True
    assert metrics.get("case_count") == 5
    assert "cases" not in metrics
    assert "failures" not in metrics
    assert "by_field" not in metrics
    assert "cohorts" not in metrics
    assert "artifacts" not in payload
    assert "path" not in (payload.get("cohort") or {})
    assert "fixture_id" not in serialized
    assert "pdf_path" not in serialized
    assert "golden_path" not in serialized
    assert "expected" not in serialized
    assert "actual" not in serialized
    for row in fixture_inventory():
        fixture_id = str(row.get("id") or "")
        if fixture_id:
            assert fixture_id not in serialized
        for key in ("pdf_path", "golden_path"):
            value = str(row.get(key) or "")
            if not value:
                continue
            assert value not in serialized
            assert Path(value).name not in serialized


def test_m07_stage_aggregates_filter_invalid_durable_steps():
    steps = [
        {"name": "validated", "status": "success"},
        {"name": "cache_lookup", "status": "miss", "duration_ms": 10},
        {"name": "cache_lookup", "status": "miss", "duration_ms": 99},
        {"name": "gemini_context", "status": "created"},
        {"name": "routing", "status": "success", "duration_ms": -4},
        {"name": "invocation", "status": "success", "duration_ms": True},
        {"name": "response_parse", "status": "success", "duration_ms": "30"},
        {"name": "postprocess", "status": "success", "duration_ms": 8},
        "not-a-dict",
        {"name": "assembly", "status": "success", "duration_ms": 12},
        {"name": "local_cache_save", "status": "success", "duration_ms": 3},
        {"name": "gemini_file_cleanup", "status": "success", "duration_ms": 6},
        {"fixture_id": "fixture-sensitive", "duration_ms": 5},
    ]

    aggregates = _m07_stage_aggregates(steps)

    assert set(aggregates) == {
        "cache_lookup",
        "postprocess",
        "assembly",
        "local_cache_save",
        "gemini_file_cleanup",
    }
    assert aggregates["cache_lookup"] == {
        "completed_step_count": 1,
        "total_duration_ms": 10,
        "maximum_duration_ms": 10,
    }
    assert aggregates["postprocess"]["total_duration_ms"] == 8
    assert "fixture-sensitive" not in json.dumps(aggregates)
    assert _m07_stage_aggregates(None) == {}
    assert _m07_stage_aggregates("not-a-list") == {}
    for stage in M07_DIAGNOSTIC_STAGES:
        entry = aggregates.get(stage)
        if entry is None:
            continue
        assert set(entry) == {
            "completed_step_count",
            "total_duration_ms",
            "maximum_duration_ms",
        }

    cohort = _cohort_m07_stage_aggregates(
        [
            aggregates,
            _m07_stage_aggregates([{"name": "cache_lookup", "status": "hit", "duration_ms": 30}]),
        ]
    )
    assert cohort["cache_lookup"] == {
        "completed_step_count": 2,
        "total_duration_ms": 40,
        "maximum_duration_ms": 30,
    }


def test_non_gate_evaluation_does_not_publish_stage_aggregates(tmp_path, monkeypatch):
    golden_path = tmp_path / "golden.json"
    pdf_path = tmp_path / "fixture.pdf"
    golden_path.write_text(json.dumps({"_meta": {"carrier": "default"}}), encoding="utf-8")
    pdf_path.write_bytes(b"%PDF-fake")

    def process_pdf(pdf_bytes, *, api_key, force_refresh):
        return (
            {"fake": "extraction-result"},
            {"duration_ms": 100, "cost": 0.1},
            None,
        )

    class FakeComparison:
        def safe_dict(self):
            return {"compare_mode": "exact", "checks": []}

    from core import extraction_canonical, extraction_compare
    from modules import extraction

    monkeypatch.setattr(
        evaluation_live,
        "_live_cases",
        lambda _tier: [
            {
                "tier": "sanitized",
                "golden_path": str(golden_path),
                "pdf_path": str(pdf_path),
                "carrier": "default",
            }
        ],
    )
    monkeypatch.setattr(
        extraction_canonical,
        "canonicalize_extraction_payload",
        lambda payload: payload,
    )
    monkeypatch.setattr(
        extraction_compare,
        "compare_extraction_details",
        lambda *args, **kwargs: FakeComparison(),
    )
    monkeypatch.setattr(extraction, "process_pdf", process_pdf)

    report = evaluation_live._run_live_cases("environment-only-key", max_cases=1)

    assert "diagnostic_stage_aggregates" not in report
    assert report["p95_duration_ms"] == _nearest_rank_percentile([100], 0.95)
    assert report["complete_case_set"] is True
    assert report["estimated_cost"] == 0.1


def _diagnostic_gate_runner(metrics_variants):
    variants = iter(metrics_variants)

    def runner(api_key, max_cases, **kwargs):
        result = dict(_gate_metrics(p95_duration_ms=100))
        result["estimated_cost"] = 0.01
        result.update(next(variants))
        return result

    return runner


def test_public_m07_gate_serializes_only_complete_safe_stage_aggregates():
    baseline = _gate_report(_gate_metrics(p95_duration_ms=100))
    current = _gate_report(_gate_metrics(p95_duration_ms=100))
    directories = iter(f"dir-{index}" for index in range(9))
    aggregates = {
        "invocation": {
            "completed_step_count": 1,
            "total_duration_ms": 300,
            "maximum_duration_ms": 300,
        },
        "gemini_context": {
            "completed_step_count": 1,
            "total_duration_ms": 25,
            "maximum_duration_ms": 25,
        },
    }

    gate, _current_metrics = _run_m07_gate(
        current_report=current,
        baseline=baseline,
        api_key="environment-only-key",
        max_cases=1,
        authorized_cap_usd=10.0,
        runner=_diagnostic_gate_runner([{"diagnostic_stage_aggregates": aggregates}] * 9),
        directory_factory=lambda: next(directories),
        cleanup=lambda _path: None,
    )

    assert gate["diagnostic"] == {"protocol_version": M07_DIAGNOSTIC_PROTOCOL_VERSION}
    for sample in gate["samples"]:
        assert sample["diagnostic_stage_aggregates"] == aggregates

    public = _public_m07_gate(gate)

    assert public["protocol_version"] == 1
    assert public["diagnostic"] == {"protocol_version": M07_DIAGNOSTIC_PROTOCOL_VERSION}
    assert len(public["samples"]) == 9
    for sample in public["samples"]:
        assert sample["diagnostic_stage_aggregates"] == aggregates
    for field in (
        "repeat_count",
        "cohort",
        "baseline",
        "samples",
        "latency",
        "quality",
        "decision",
        "provider_cost",
    ):
        assert field in public
    assert public["decision"]["passed"] is True

    partial = _public_m07_gate(
        {
            **gate,
            "samples": [
                {
                    "condition": "cold",
                    "ordinal": 1,
                    "role": "measured",
                    "complete_case_set": False,
                    "metrics": {},
                    "estimated_cost": 0.01,
                    "p95_duration_ms": None,
                    "diagnostic_stage_aggregates": aggregates,
                }
            ],
        }
    )
    assert partial["samples"][0]["diagnostic_stage_aggregates"] == {}


def test_m07_stage_aggregate_sanitization_drops_sensitive_sentinels(tmp_path, monkeypatch):
    metrics = _gate_metrics()
    metrics["raw_provider_response"] = "provider-sensitive"
    sentinel_aggregates = {
        "invocation": {
            "completed_step_count": 1,
            "total_duration_ms": 100,
            "maximum_duration_ms": 100,
            "fixture_path": "path-sensitive",
            "cases": [{"case_id": "case-sensitive", "duration_ms": 1}],
            "cache_name": "cache-sensitive",
        },
        "secret_stage": {
            "completed_step_count": 1,
            "total_duration_ms": 1,
            "maximum_duration_ms": 1,
        },
        "routing": {
            "completed_step_count": "two",
            "total_duration_ms": -1,
            "maximum_duration_ms": None,
        },
    }
    gate = {
        "protocol_id": "ignored",
        "protocol_version": 999,
        "repeat_count": 99,
        "cohort": {"manifest_fingerprint": "cohort-fingerprint"},
        "baseline": {
            "semantic_contract_changed": False,
            "cache_identity_changed": False,
            "inherited_critical_parity": True,
        },
        "samples": [
            {
                "condition": "cold",
                "ordinal": 1,
                "role": "measured",
                "complete_case_set": True,
                "metrics": metrics,
                "estimated_cost": 0.01,
                "p95_duration_ms": 100,
                "diagnostic_stage_aggregates": sentinel_aggregates,
            },
            {
                "condition": "warm",
                "ordinal": 1,
                "role": "primer",
                "complete_case_set": False,
                "metrics": {},
                "estimated_cost": 0.0,
                "p95_duration_ms": None,
                "diagnostic_stage_aggregates": sentinel_aggregates,
            },
        ],
        "latency": {
            "cold": {
                "p95_duration_ms_samples": [100],
                "median_p95_duration_ms": 100,
            },
            "warm": {
                "p95_duration_ms_samples": [],
                "median_p95_duration_ms": None,
            },
        },
        "quality": {"passed": True, "regressions": []},
        "decision": {"passed": True, "reasons": []},
        "provider_cost": {
            "authorized_cap_usd": 1.0,
            "aggregate_spent_usd": 0.01,
        },
    }

    public = _public_m07_gate(gate)

    complete_sample = public["samples"][0]
    assert complete_sample["diagnostic_stage_aggregates"] == {
        "invocation": {
            "completed_step_count": 1,
            "total_duration_ms": 100,
            "maximum_duration_ms": 100,
        }
    }
    partial_sample = public["samples"][1]
    assert partial_sample["diagnostic_stage_aggregates"] == {}
    serialized = json.dumps(public)
    for sentinel in (
        "path-sensitive",
        "case-sensitive",
        "cache-sensitive",
        "provider-sensitive",
        "secret_stage",
    ):
        assert sentinel not in serialized

    report = _sample_report("2026-07-19T14:00:00+00:00", 0.8)
    report["m07_live_gate"] = gate
    monkeypatch.setattr(evaluation_report, "_find_baseline", lambda *_: None)
    paths = _persist_report(report, tmp_path)
    persisted = Path(paths["latest_json"]).read_text(encoding="utf-8")
    rendered = Path(paths["latest_markdown"]).read_text(encoding="utf-8")
    for sentinel in (
        "path-sensitive",
        "case-sensitive",
        "cache-sensitive",
        "provider-sensitive",
        "secret_stage",
    ):
        assert sentinel not in persisted
        assert sentinel not in rendered


def test_m07_diagnostics_do_not_change_latency_or_quality_decision():
    baseline = _gate_report(_gate_metrics(p95_duration_ms=100))
    current = _gate_report(_gate_metrics(p95_duration_ms=100))
    divergent_aggregates = {
        "invocation": {
            "completed_step_count": 9,
            "total_duration_ms": 999_999,
            "maximum_duration_ms": 999_999,
        }
    }

    def run_gate(with_diagnostics):
        directories = iter(f"dir-{index}" for index in range(9))
        extra = (
            [{"diagnostic_stage_aggregates": divergent_aggregates}] * 9
            if with_diagnostics
            else [{}]
        )
        if not with_diagnostics:
            extra = extra * 9
        gate, _metrics = _run_m07_gate(
            current_report=current,
            baseline=baseline,
            api_key="environment-only-key",
            max_cases=1,
            authorized_cap_usd=10.0,
            runner=_diagnostic_gate_runner(extra),
            directory_factory=lambda: next(directories),
            cleanup=lambda _path: None,
        )
        return gate

    plain_gate = run_gate(False)
    diagnostic_gate = run_gate(True)

    assert plain_gate["decision"] == diagnostic_gate["decision"]
    assert plain_gate["latency"] == diagnostic_gate["latency"]
    assert plain_gate["quality"] == diagnostic_gate["quality"]
    assert plain_gate["provider_cost"] == diagnostic_gate["provider_cost"]
    assert diagnostic_gate["decision"]["passed"] is True


def test_authorized_m07_main_sets_live_execution_before_gate_invocation(tmp_path, monkeypatch):
    _configure_authorized_m07_main(monkeypatch, tmp_path)
    captured = {}

    def fake_gate(**kwargs):
        captured["current_report"] = kwargs["current_report"]
        return {"decision": {"passed": True, "reasons": []}}, _gate_metrics()

    monkeypatch.setattr(evaluation_script, "_run_m07_gate", fake_gate)

    exit_code = evaluation_script.main()

    assert exit_code == 0
    assert captured["current_report"]["live_execution"] is True


@pytest.mark.parametrize(
    "mutated_key,mutated_value",
    [
        ("version", "mutated-contract-version"),
        ("routing_model", "mutated-routing-model"),
        ("extraction_model", "mutated-extraction-model"),
        ("thinking_level", "high"),
        ("config_fingerprint", "mutated-config-fingerprint"),
    ],
)
def test_authorized_m07_main_blocks_semantic_contract_change_before_live_flag(
    tmp_path, monkeypatch, mutated_key, mutated_value
):
    baseline = _configure_authorized_m07_main(monkeypatch, tmp_path)
    reports: list[dict] = []
    monkeypatch.setattr(
        evaluation_script,
        "_persist_report",
        lambda report, _output_dir: reports.append(report) or {},
    )
    mutated_contract = dict(baseline["contract"])
    mutated_contract[mutated_key] = mutated_value
    monkeypatch.setattr(
        evaluation_script,
        "_contract_identity",
        lambda: mutated_contract,
    )
    monkeypatch.setattr(
        evaluation_script,
        "_run_m07_gate",
        lambda **_kwargs: pytest.fail("provider gate must not run"),
    )

    exit_code = evaluation_script.main()

    assert exit_code == 1
    report = reports[-1]
    assert report["live_execution"] is False
    gate = report["m07_live_gate"]
    assert "semantic_contract_changed" in gate["decision"]["reasons"]
    assert gate["baseline"]["semantic_contract_changed"] is True
    assert gate["samples"] == []
    assert gate["provider_cost"]["aggregate_spent_usd"] == 0.0


@pytest.mark.parametrize("bad_p95", [None, "100", True])
def test_authorized_m07_main_blocks_invalid_baseline_latency_before_live_flag(
    tmp_path, monkeypatch, bad_p95
):
    baseline = _configure_authorized_m07_main(monkeypatch, tmp_path)
    reports: list[dict] = []
    monkeypatch.setattr(
        evaluation_script,
        "_persist_report",
        lambda report, _output_dir: reports.append(report) or {},
    )
    baseline["metrics"]["p95_duration_ms"] = bad_p95
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(json.dumps(baseline), encoding="utf-8")
    monkeypatch.setattr(
        evaluation_script,
        "_run_m07_gate",
        lambda **_kwargs: pytest.fail("provider gate must not run"),
    )

    exit_code = evaluation_script.main()

    assert exit_code == 1
    report = reports[-1]
    assert report["live_execution"] is False
    gate = report["m07_live_gate"]
    assert "latency_baseline_unavailable" in gate["decision"]["reasons"]
    assert gate["samples"] == []
    assert gate["provider_cost"]["aggregate_spent_usd"] == 0.0


def test_m07_diagnostic_mode_passes_when_safe_aggregates_present():
    baseline = _gate_report(_gate_metrics(p95_duration_ms=100))
    current = _gate_report(_gate_metrics(p95_duration_ms=100))
    directories = iter(f"dir-{index}" for index in range(9))
    aggregates = {
        "invocation": {
            "completed_step_count": 1,
            "total_duration_ms": 300,
            "maximum_duration_ms": 300,
        },
        "gemini_context": {
            "completed_step_count": 1,
            "total_duration_ms": 25,
            "maximum_duration_ms": 25,
        },
    }

    gate, _metrics = _run_m07_gate(
        current_report=current,
        baseline=baseline,
        api_key="environment-only-key",
        max_cases=1,
        authorized_cap_usd=10.0,
        runner=_diagnostic_gate_runner([{"diagnostic_stage_aggregates": aggregates}] * 9),
        directory_factory=lambda: next(directories),
        cleanup=lambda _path: None,
        steps_lookup=lambda _run_id: [],
    )

    assert gate["decision"]["passed"] is True
    assert gate["decision"]["reasons"] == []
    assert len(gate["samples"]) == 9


@pytest.mark.parametrize(
    "aggregates",
    [
        None,
        {},
        {
            "undeclared_stage": {
                "completed_step_count": 1,
                "total_duration_ms": 5,
                "maximum_duration_ms": 5,
            }
        },
    ],
    ids=["absent", "empty", "sanitizes-to-empty"],
)
def test_m07_diagnostic_gate_fails_closed_on_missing_safe_aggregates(
    aggregates,
):
    baseline = _gate_report(_gate_metrics(p95_duration_ms=100))
    current = _gate_report(_gate_metrics(p95_duration_ms=100))
    directories = iter(f"dir-{index}" for index in range(9))
    extra = [{}] * 9
    if aggregates is not None:
        extra = [{"diagnostic_stage_aggregates": aggregates}] * 9
    calls = []
    inner_runner = _diagnostic_gate_runner(extra)

    def counting_runner(*args, **kwargs):
        calls.append(kwargs.get("max_provider_cost_usd"))
        return inner_runner(*args, **kwargs)

    gate, _metrics = _run_m07_gate(
        current_report=current,
        baseline=baseline,
        api_key="environment-only-key",
        max_cases=1,
        authorized_cap_usd=10.0,
        runner=counting_runner,
        directory_factory=lambda: next(directories),
        cleanup=lambda _path: None,
        steps_lookup=lambda _run_id: [],
    )

    # The first non-diagnostic sample stops the authorized one-shot budget.
    assert len(calls) == 1
    assert gate["decision"]["passed"] is False
    assert "missing_diagnostic_aggregates" in gate["decision"]["reasons"]
    public = _public_m07_gate(gate)
    assert "missing_diagnostic_aggregates" in public["decision"]["reasons"]


@pytest.mark.parametrize("regressed_role", ["primer", "measured"])
def test_m07_gate_quality_parity_covers_all_nine_samples(regressed_role):
    baseline = _gate_report(_gate_metrics(p95_duration_ms=100))
    current = _gate_report(_gate_metrics(p95_duration_ms=100))
    variants = [{}, {}, {}]
    for ordinal in range(1, 4):
        primer = {"field_accuracy": 0.7} if (regressed_role == "primer" and ordinal == 2) else {}
        measured = (
            {"field_accuracy": 0.7} if (regressed_role == "measured" and ordinal == 2) else {}
        )
        variants.extend([primer, measured])
    directories = iter(f"dir-{index}" for index in range(9))

    gate, _metrics = _run_m07_gate(
        current_report=current,
        baseline=baseline,
        api_key="environment-only-key",
        max_cases=1,
        authorized_cap_usd=10.0,
        runner=_diagnostic_gate_runner(variants),
        directory_factory=lambda: next(directories),
        cleanup=lambda _path: None,
    )

    assert gate["quality"]["passed"] is False
    assert "field_accuracy" in gate["quality"]["regressions"]
    assert "quality:field_accuracy" in gate["decision"]["reasons"]
    assert gate["decision"]["passed"] is False
    # Latency statistics stay limited to the six measured samples.
    assert gate["latency"]["cold"]["p95_duration_ms_samples"] == [100, 100, 100]
    assert gate["latency"]["warm"]["p95_duration_ms_samples"] == [100, 100, 100]
    assert gate["latency"]["warm"]["median_p95_duration_ms"] == 100


def test_m07_gate_authorization_and_cost_cap_remain_provider_free(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCURACY_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("ACCURACY_M07_LIVE_GATE", "true")
    monkeypatch.delenv("ACCURACY_ALLOW_LIVE", raising=False)
    monkeypatch.delenv("ACCURACY_M07_REPEAT_AUTHORIZED", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("ACCURACY_TIER", "sanitized")
    monkeypatch.setenv("ACCURACY_MAX_CASES", "5")
    monkeypatch.setenv("ACCURACY_M07_REPEAT_COUNT", "3")
    monkeypatch.delenv("ACCURACY_MAX_PROVIDER_COST_USD", raising=False)
    monkeypatch.setattr(
        evaluation_script,
        "_live_cases",
        lambda _tier: [{"tier": "sanitized"} for _ in range(5)],
    )
    monkeypatch.setattr(evaluation_script, "_find_baseline", lambda *_: None)
    monkeypatch.setattr(
        evaluation_script,
        "_run_live_cases",
        lambda *_args, **_kwargs: pytest.fail("no provider call is authorized"),
    )
    monkeypatch.setattr(
        evaluation_script,
        "_run_m07_gate",
        lambda **_kwargs: pytest.fail("no provider call is authorized"),
    )

    assert evaluation_script.main() == 1

    report = json.loads(
        (tmp_path / "extraction_accuracy_readiness.json").read_text(encoding="utf-8")
    )
    reasons = report["m07_live_gate"]["decision"]["reasons"]
    for expected in (
        "live_authorization_required",
        "repeat_authorization_required",
        "gemini_api_key_required",
        "positive_provider_cost_cap_required",
    ):
        assert expected in reasons
    assert report["m07_live_gate"]["samples"] == []
    assert report["live_execution"] is False


# --- Per-product evaluation (extraction library Milestone 3d, Phase 2) ---


def _write_fixture_pair(directory: Path, name: str, policy_type: str | None) -> tuple[Path, Path]:
    golden_path = directory / f"{name}.json"
    pdf_path = directory / f"{name}.pdf"
    meta = {
        "carrier": "default",
        "document_type": "declarations_page",
        "compare_mode": "flat",
    }
    if policy_type is not None:
        meta["policy_type"] = policy_type
    golden_path.write_text(json.dumps({"_meta": meta}), encoding="utf-8")
    pdf_path.write_bytes(b"%PDF-1.7")
    return golden_path, pdf_path


def _use_two_product_corpus(monkeypatch, tmp_path) -> None:
    """Synthetic corpus: 2 Commercial Auto and 1 Personal Auto sanitized fixtures;
    private goldens: 1 Commercial Auto, 2 Personal Auto, 1 without a product."""
    sanitized_dir = tmp_path / "sanitized"
    sanitized_dir.mkdir()
    fixtures = []
    for name, policy_type in (
        ("ca-one", "commercial_auto"),
        ("ca-two", "commercial_auto"),
        ("pa-one", "personal_auto"),
    ):
        golden_path, pdf_path = _write_fixture_pair(sanitized_dir, name, policy_type)
        fixtures.append(
            {
                "id": name,
                "tier": "sanitized",
                "carrier": "default",
                "document_type": "declarations_page",
                "policy_type": policy_type,
                "scanned": False,
                "compare_mode": "flat",
                "pdf_path": str(pdf_path),
                "golden_path": str(golden_path),
            }
        )
    manifest = {
        "schema_version": 2,
        "required_release_fixture_count": 1,
        "required_private_holdout_count": 1,
        "fixtures": fixtures,
    }
    monkeypatch.setattr(accuracy_harness, "load_accuracy_manifest", lambda: manifest)
    private_root = tmp_path / "private"
    private_root.mkdir()
    for name, policy_type in (
        ("held-ca", "commercial_auto"),
        ("held-pa-one", "personal_auto"),
        ("held-pa-two", "personal_auto"),
        ("held-unlabelled", None),
    ):
        _write_fixture_pair(private_root, name, policy_type)
    monkeypatch.setenv("EXTRACTION_PRIVATE_ACCURACY_ROOT", str(private_root))


def _readiness_env(monkeypatch, output_dir: Path) -> None:
    monkeypatch.setenv("ACCURACY_OUTPUT_DIR", str(output_dir))
    monkeypatch.setenv("ACCURACY_TIER", "sanitized")
    for name in (
        "ACCURACY_ALLOW_LIVE",
        "ACCURACY_M07_LIVE_GATE",
        "ACCURACY_BASELINE_REPORT",
        "GEMINI_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


def test_main_without_argv_parses_no_process_arguments(tmp_path, monkeypatch):
    # Fails if main() reads sys.argv itself: callers such as these tests run
    # under pytest's own argv.
    _readiness_env(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "argv", ["pytest", "--product", "no_such_product"])

    assert evaluation_script.main() == 0

    report = json.loads(
        (tmp_path / "extraction_accuracy_readiness.json").read_text(encoding="utf-8")
    )
    assert "product" not in report["cohort"]
    assert "baseline_status" not in report


def test_evaluation_script_passes_its_command_line_to_main(tmp_path):
    # Fails if the script calls main() without its arguments: the unknown
    # product would then be ignored and a readiness report written.
    repo_root = Path(__file__).resolve().parents[1]
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"GEMINI_API_KEY", "ACCURACY_ALLOW_LIVE", "ACCURACY_M07_LIVE_GATE"}
    }
    env["ACCURACY_OUTPUT_DIR"] = str(tmp_path)
    completed = subprocess.run(
        [
            sys.executable,
            str(repo_root / "scripts" / "run_extraction_evaluation.py"),
            "--product",
            "no_such_product",
        ],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert completed.returncode == 2
    assert "unknown product 'no_such_product'" in completed.stderr
    assert not (tmp_path / "extraction_accuracy_readiness.json").exists()


@pytest.mark.parametrize(
    ("product", "sanitized", "private", "baseline_report"),
    [
        ("commercial_auto", 2, 1, "commercial_auto.json"),
        ("personal_auto", 1, 2, None),
    ],
)
def test_product_run_reports_only_its_fixtures_and_its_own_baseline(
    tmp_path, monkeypatch, product, sanitized, private, baseline_report
):
    # Uses the tracked tests/accuracy_baselines directory: Commercial Auto has
    # the split Milestone 1 baseline, Personal Auto has no measured baseline.
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    _readiness_env(monkeypatch, output_dir)
    _use_two_product_corpus(monkeypatch, tmp_path)

    assert evaluation_script.main(["--product", product]) == 0

    report = json.loads(
        (output_dir / "extraction_accuracy_readiness.json").read_text(encoding="utf-8")
    )
    readiness = report["readiness"]
    assert readiness["sanitized_count"] == sanitized
    assert readiness["available_sanitized_count"] == sanitized
    assert readiness["private_holdout_count"] == private
    assert report["live_execution"] is False
    assert "metrics" not in report
    assert report["cohort"]["product"] == product
    assert report["cohort"]["product_version"] == default_registry().manifest(product).version
    assert report["cohort"]["catalog_version"] == CATALOG_VERSION
    markdown = (output_dir / "extraction_accuracy_readiness.md").read_text(encoding="utf-8")
    assert f"Product: `{product}`" in markdown
    if baseline_report is None:
        assert "baseline_comparison" not in report
        assert report["baseline_status"] == "baseline_unavailable"
        assert "Baseline: unavailable for this product" in markdown
    else:
        assert report["baseline_comparison"]["report"] == baseline_report
        assert report["baseline_status"] == "compared"


def test_run_without_product_keeps_the_whole_corpus_and_shared_baseline(tmp_path, monkeypatch):
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    _readiness_env(monkeypatch, output_dir)
    _use_two_product_corpus(monkeypatch, tmp_path)

    assert evaluation_script.main([]) == 0

    report = json.loads(
        (output_dir / "extraction_accuracy_readiness.json").read_text(encoding="utf-8")
    )
    assert report["readiness"]["sanitized_count"] == 3
    assert report["readiness"]["private_holdout_count"] == 4
    assert set(report["cohort"]) == {"authority", "path", "tier", "manifest_fingerprint"}
    assert report["baseline_comparison"]["report"] == DEFAULT_BASELINE_REPORT.name
    assert "baseline_status" not in report


@pytest.mark.parametrize("product", ["bop", "general_liability", "unknown", "no_such_product"])
def test_product_option_refuses_unregistered_products(tmp_path, monkeypatch, capsys, product):
    # Legacy stubs (bop, general_liability, unknown) are not product modules.
    _readiness_env(monkeypatch, tmp_path)

    with pytest.raises(SystemExit) as exited:
        evaluation_script.main(["--product", product])

    assert exited.value.code not in (0, None)
    error = capsys.readouterr().err
    assert f"unknown product {product!r}" in error
    assert "registered products: " + ", ".join(registered_product_types()) in error
    assert not (tmp_path / "extraction_accuracy_readiness.json").exists()


def test_product_live_cases_keep_only_that_products_sanitized_and_private_cases(
    tmp_path, monkeypatch
):
    _use_two_product_corpus(monkeypatch, tmp_path)

    assert [case["id"] for case in _live_cases("sanitized", "commercial_auto")] == [
        "ca-one",
        "ca-two",
    ]
    release_pa = _live_cases("release", "personal_auto")
    assert [case["tier"] for case in release_pa] == ["sanitized", "private", "private"]
    assert release_pa[0]["id"] == "pa-one"
    assert len(_live_cases("release")) == 7
    assert _default_max_cases("sanitized", "personal_auto") == 1
    assert _default_max_cases("sanitized") == 3


def test_product_live_run_forwards_the_product_to_the_runner(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCURACY_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("ACCURACY_ALLOW_LIVE", "true")
    monkeypatch.delenv("ACCURACY_M07_LIVE_GATE", raising=False)
    monkeypatch.setenv("ACCURACY_TIER", "sanitized")
    monkeypatch.setenv("ACCURACY_MAX_PROVIDER_COST_USD", "1.25")
    monkeypatch.setenv("GEMINI_API_KEY", "environment-only-key")
    monkeypatch.delenv("ACCURACY_MAX_CASES", raising=False)
    _use_two_product_corpus(monkeypatch, tmp_path)
    captured = {}

    def runner(api_key, max_cases, **kwargs):
        captured.update(api_key=api_key, max_cases=max_cases, **kwargs)
        return _gate_metrics(critical_error_count=0)

    monkeypatch.setattr(evaluation_script, "_run_live_cases", runner)
    monkeypatch.setattr(
        evaluation_script,
        "_persist_report",
        lambda report, _output_dir: report.get("artifacts", {}),
    )

    assert evaluation_script.main(["--product", "personal_auto"]) == 0
    assert captured == {
        "api_key": "environment-only-key",
        "max_cases": 1,
        "tier": "sanitized",
        "max_provider_cost_usd": 1.25,
        "product": "personal_auto",
    }


def test_product_gate_counts_and_runs_only_that_products_cohort(tmp_path, monkeypatch):
    _configure_authorized_m07_main(monkeypatch, tmp_path)
    calls = []

    def live_cases(tier, product=None):
        calls.append((tier, product))
        count = 5 if product == "commercial_auto" else 7
        return [{"tier": "sanitized"} for _ in range(count)]

    monkeypatch.setattr(evaluation_script, "_live_cases", live_cases)
    captured = {}

    def fake_gate(**kwargs):
        captured.update(kwargs)
        return {"decision": {"passed": True, "reasons": []}}, _gate_metrics()

    monkeypatch.setattr(evaluation_script, "_run_m07_gate", fake_gate)

    assert evaluation_script.main(["--product", "commercial_auto"]) == 0
    assert calls == [("sanitized", "commercial_auto")]
    assert captured["max_cases"] == 5
    runner = captured["runner"]
    assert isinstance(runner, functools.partial)
    assert runner.func is evaluation_script._run_live_cases
    assert runner.keywords == {"product": "commercial_auto"}


def _add_sanitized_fixture(tmp_path, name: str, policy_type: str) -> None:
    """Add one sanitized fixture to the synthetic manifest of ``_use_two_product_corpus``."""
    golden_path, pdf_path = _write_fixture_pair(tmp_path / "sanitized", name, policy_type)
    accuracy_harness.load_accuracy_manifest()["fixtures"].append(
        {
            "id": name,
            "tier": "sanitized",
            "carrier": "default",
            "document_type": "declarations_page",
            "policy_type": policy_type,
            "scanned": False,
            "compare_mode": "flat",
            "pdf_path": str(pdf_path),
            "golden_path": str(golden_path),
        }
    )


def test_a_personal_auto_fixture_does_not_change_the_commercial_auto_cohort_fingerprint(
    tmp_path, monkeypatch
):
    _use_two_product_corpus(monkeypatch, tmp_path)
    fingerprint = evaluation_contract._product_manifest_fingerprint
    commercial_before = fingerprint("commercial_auto")
    personal_before = fingerprint("personal_auto")
    assert commercial_before != personal_before

    _add_sanitized_fixture(tmp_path, "pa-two", "personal_auto")

    assert fingerprint("commercial_auto") == commercial_before
    # Positive controls: the product's own subset moves with its fixtures.
    assert fingerprint("personal_auto") != personal_before
    _add_sanitized_fixture(tmp_path, "ca-three", "commercial_auto")
    assert fingerprint("commercial_auto") != commercial_before


def test_a_personal_auto_fixture_does_not_trip_the_commercial_auto_cohort_check(
    tmp_path, monkeypatch
):
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    _readiness_env(monkeypatch, output_dir)
    monkeypatch.setenv("ACCURACY_M07_LIVE_GATE", "true")
    _use_two_product_corpus(monkeypatch, tmp_path)
    monkeypatch.setattr(
        evaluation_script,
        "_run_m07_gate",
        lambda **_kwargs: pytest.fail("provider gate must not run"),
    )
    # A Commercial Auto baseline measured on the corpus before the new fixture.
    baseline = _gate_report(_gate_metrics())
    baseline["cohort"] = {
        "manifest_fingerprint": evaluation_contract._product_manifest_fingerprint("commercial_auto")
    }
    baseline_path = tmp_path / "commercial_auto.json"
    baseline_path.write_text(json.dumps(baseline), encoding="utf-8")
    monkeypatch.setattr(evaluation_script, "_find_baseline", lambda *_args: baseline_path)

    def gate_reasons() -> list[str]:
        assert evaluation_script.main(["--product", "commercial_auto"]) == 1
        report = json.loads(
            (output_dir / "extraction_accuracy_readiness.json").read_text(encoding="utf-8")
        )
        assert report["cohort"]["manifest_fingerprint"] == (
            evaluation_contract._product_manifest_fingerprint("commercial_auto")
        )
        return report["m07_live_gate"]["decision"]["reasons"]

    assert "cohort_fingerprint_mismatch" not in gate_reasons()
    _add_sanitized_fixture(tmp_path, "pa-two", "personal_auto")
    assert "cohort_fingerprint_mismatch" not in gate_reasons()
    # Positive control: a new Commercial Auto fixture changes its cohort.
    _add_sanitized_fixture(tmp_path, "ca-three", "commercial_auto")
    assert "cohort_fingerprint_mismatch" in gate_reasons()


def test_a_run_without_product_fingerprints_the_whole_manifest_file(tmp_path, monkeypatch):
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    _readiness_env(monkeypatch, output_dir)

    assert evaluation_script.main([]) == 0

    report = json.loads(
        (output_dir / "extraction_accuracy_readiness.json").read_text(encoding="utf-8")
    )
    manifest_bytes = (evaluation_contract.ROOT / evaluation_contract.COHORT_PATH).read_bytes()
    assert (
        report["cohort"]["manifest_fingerprint"]
        == (hashlib.sha256(manifest_bytes).hexdigest()[:16])
    )


def test_product_gate_without_its_baseline_blocks_before_provider(tmp_path, monkeypatch):
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    _readiness_env(monkeypatch, output_dir)
    _use_two_product_corpus(monkeypatch, tmp_path)
    monkeypatch.setenv("ACCURACY_M07_LIVE_GATE", "true")
    monkeypatch.setattr(
        evaluation_script,
        "_run_m07_gate",
        lambda **_kwargs: pytest.fail("provider gate must not run"),
    )

    assert evaluation_script.main(["--product", "personal_auto"]) == 1

    report = json.loads(
        (output_dir / "extraction_accuracy_readiness.json").read_text(encoding="utf-8")
    )
    gate = report["m07_live_gate"]
    assert gate["cohort"]["case_count"] == 1
    assert "baseline_unavailable" in gate["decision"]["reasons"]
    assert report["baseline_status"] == "baseline_unavailable"


def test_product_baseline_lookup_refuses_another_products_baseline(tmp_path, monkeypatch):
    monkeypatch.delenv("ACCURACY_BASELINE_REPORT", raising=False)
    monkeypatch.setattr(
        evaluation_report,
        "product_baseline_report",
        lambda product: tmp_path / f"{product}.json",
    )
    report = _sample_report("2026-07-19T09:00:00+00:00", 0.5)
    report["cohort"] = {
        "authority": COHORT_AUTHORITY,
        "tier": "sanitized",
        "manifest_fingerprint": "abcd1234abcd1234",
        "product": "personal_auto",
        "product_version": "1.0.0",
        "catalog_version": "1.0.0",
    }
    payload = _tracked_baseline_payload(report)
    # A Personal Auto baseline saved under the Commercial Auto name.
    (tmp_path / "commercial_auto.json").write_text(json.dumps(payload), encoding="utf-8")
    (tmp_path / "personal_auto.json").write_text(json.dumps(payload), encoding="utf-8")

    assert evaluation_report._find_baseline(tmp_path, "sanitized", "commercial_auto") is None
    assert (
        evaluation_report._find_baseline(tmp_path, "sanitized", "personal_auto")
        == tmp_path / "personal_auto.json"
    )
    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", str(tmp_path / "commercial_auto.json"))
    assert evaluation_report._find_baseline(tmp_path, "sanitized", "commercial_auto") is None


def test_tracked_baseline_payload_keeps_the_product_baseline_key():
    report = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    report["cohort"] = {
        "authority": COHORT_AUTHORITY,
        "path": "tests/accuracy_manifest.json",
        "tier": "sanitized",
        "manifest_fingerprint": "abcd1234abcd1234",
    }
    assert set(_tracked_baseline_payload(report)["cohort"]) == {
        "authority",
        "tier",
        "manifest_fingerprint",
    }

    report["cohort"].update(
        product="commercial_auto", product_version="1.0.0", catalog_version="1.0.0"
    )
    cohort = _tracked_baseline_payload(report)["cohort"]
    assert cohort["product"] == "commercial_auto"
    assert cohort["product_version"] == "1.0.0"
    assert cohort["catalog_version"] == "1.0.0"
    assert "path" not in cohort


def _product_baseline_files() -> list[Path]:
    return sorted(evaluation_contract.PRODUCT_BASELINE_DIR.glob("*.json"))


def test_every_product_baseline_file_names_a_registered_product():
    files = _product_baseline_files()
    assert files, "tests/accuracy_baselines holds no product baseline"
    for path in files:
        assert path.stem in registered_product_types(), path.name


def test_commercial_auto_baseline_is_the_split_milestone_1_baseline():
    # The Milestone 1 baseline measured 5 sanitized Commercial Auto fixtures
    # (manifest fingerprint 67178f5926b73a80); the split copies it byte for byte
    # and keeps tests/accuracy_baseline.json as the baseline of runs without
    # --product.
    split = evaluation_contract.product_baseline_report("commercial_auto")
    assert split.read_bytes() == DEFAULT_BASELINE_REPORT.read_bytes()


@pytest.mark.parametrize("path", _product_baseline_files(), ids=lambda path: path.stem)
def test_product_baseline_files_are_schema4_compatible_and_privacy_safe(path):
    payload = json.loads(path.read_text(encoding="utf-8"))
    serialized = json.dumps(payload)
    metrics = payload.get("metrics") or {}
    readiness = payload.get("readiness") or {}
    cohort = payload.get("cohort") or {}

    assert payload.get("schema_version") == REPORT_SCHEMA_VERSION
    assert payload.get("live_execution") is True
    assert metrics.get("complete_case_set") is True
    assert metrics.get("case_count") == readiness.get("available_sanitized_count")
    assert cohort.get("product") in {None, path.stem}
    assert "cases" not in metrics
    assert "failures" not in metrics
    assert "by_field" not in metrics
    assert "cohorts" not in metrics
    assert "artifacts" not in payload
    assert "path" not in cohort
    assert "fixture_id" not in serialized
    assert "pdf_path" not in serialized
    assert "golden_path" not in serialized
    assert "expected" not in serialized
    assert "actual" not in serialized
    for row in fixture_inventory():
        fixture_id = str(row.get("id") or "")
        if fixture_id:
            assert fixture_id not in serialized
        for key in ("pdf_path", "golden_path"):
            value = str(row.get(key) or "")
            if not value:
                continue
            assert value not in serialized
            assert Path(value).name not in serialized


def test_durable_and_fallback_usage_accounting_match_for_thoughts_and_unavailable():
    from core.constants import GEMINI_RESERVED_COST_PER_CALL

    # 1. Complete metadata with thoughts_tokens > 0 (gemini-3.1-flash-lite: $0.000070)
    durable_complete = SimpleNamespace(
        source="api",
        duration_ms=250,
        input_tokens=100,
        cached_input_tokens=0,
        output_tokens=30,
        total_tokens=130,
        cost=0.000070,
        contract_version="v1",
        routing_model="gemini-3.1-flash-lite",
        extraction_model="gemini-3.1-flash-lite",
        config_fingerprint="fp",
        document_type="declarations_page",
        resolved_policy_type="commercial_auto",
    )
    fallback_complete = {
        "source": "api",
        "duration_ms": 250,
        "prompt_tokens": 100,
        "cached_content_tokens": 0,
        "output_tokens": 10,
        "thoughts_tokens": 20,
        "total_tokens": 130,
        "extraction_model": "gemini-3.1-flash-lite",
    }

    from_durable = _durable_run_usage(
        {"_extraction_run_id": 11},
        fallback_complete,
        lookup_run=lambda run_id: durable_complete if run_id == 11 else None,
    )
    from_fallback = _durable_run_usage(None, fallback_complete)
    from_missing_run = _durable_run_usage(
        {"_extraction_run_id": 999},
        fallback_complete,
        lookup_run=lambda _run_id: None,
    )

    for variant in (from_durable, from_fallback, from_missing_run):
        assert variant["prompt_tokens"] == 100
        assert variant["cached_content_tokens"] == 0
        assert variant["output_tokens"] == 30
        assert variant["thoughts_tokens"] == 0
        assert variant["total_tokens"] == 130
        cost = (
            float(variant["cost"])
            if variant.get("cost") is not None
            else evaluation_live._estimate_cost(variant)
        )
        assert cost == pytest.approx(0.000070)

    # 2. usage_unavailable call retains reserved cost identically on durable and fallback
    durable_unavail = SimpleNamespace(
        source="api",
        duration_ms=180,
        input_tokens=0,
        cached_input_tokens=0,
        output_tokens=0,
        total_tokens=0,
        cost=GEMINI_RESERVED_COST_PER_CALL,
        contract_version="v1",
        routing_model="gemini-3.1-flash-lite",
        extraction_model="gemini-3.1-flash-lite",
        config_fingerprint="fp",
        document_type="declarations_page",
        resolved_policy_type="commercial_auto",
    )
    unavail_variants = [
        _durable_run_usage(
            {"_extraction_run_id": 12},
            {
                "source": "api",
                "usage_unavailable_calls": 1,
                "usage_unavailable_cost": 0.10,
                "cost": 0.10,
            },
            lookup_run=lambda run_id: durable_unavail if run_id == 12 else None,
        ),
        _durable_run_usage(
            None,
            {
                "source": "api",
                "usage_unavailable_calls": 1,
                "usage_unavailable_cost": 0.10,
                "cost": 0.10,
            },
        ),
        _durable_run_usage(
            None,
            {"source": "api", "usage_unavailable_calls": 1},
        ),
        _durable_run_usage(
            None,
            {
                "source": "api",
                "usage_unavailable_calls": 1,
                "usage_unavailable_cost": 0.0,
                "cost": 0.0,
            },
        ),
    ]
    for variant in unavail_variants:
        assert variant.get("prompt_tokens", 0) == 0
        assert variant.get("output_tokens", 0) == 0
        assert variant["cost"] == pytest.approx(GEMINI_RESERVED_COST_PER_CALL)


def test_run_live_cases_durable_and_fallback_match_for_thoughts_and_usage_unavailable(
    tmp_path, monkeypatch
):
    from core import extraction_canonical, extraction_compare
    from modules import extraction
    from policyextract.testing import demo_result

    def _make_cases(count: int) -> list[dict]:
        built = []
        for idx in range(count):
            golden_path = tmp_path / f"l1-golden-{idx}.json"
            pdf_path = tmp_path / f"l1-doc-{idx}.pdf"
            golden_path.write_text(
                json.dumps({"_meta": {"carrier": "Default", "expected_disposition": "PASS"}}),
                encoding="utf-8",
            )
            pdf_path.write_bytes(f"%PDF-1.4 case-{idx}".encode())
            built.append(
                {
                    "id": f"case-{idx}",
                    "tier": "sanitized",
                    "golden_path": str(golden_path),
                    "pdf_path": str(pdf_path),
                    "carrier": "default",
                    "document_type": "declarations_page",
                    "policy_type": "commercial_auto",
                }
            )
        return built

    class _Comparison:
        def safe_dict(self):
            return {
                "compare_mode": "exact",
                "checks": [
                    {"field": "policy.policy_number", "category": "policy", "status": "correct"}
                ],
            }

    passing_payload = demo_result().payload
    monkeypatch.setattr(extraction_canonical, "canonicalize_extraction_payload", lambda p: p)
    monkeypatch.setattr(
        extraction_compare, "compare_extraction_details", lambda *a, **k: _Comparison()
    )

    cases = _make_cases(2)
    monkeypatch.setattr(evaluation_live, "_live_cases", lambda _tier: cases)

    # Durable run path: case 0 has thinking tokens (output=10+20=30, cost=0.000070),
    # case 1 had usage_unavailable (cost=0.10).
    durable_runs = {
        101: SimpleNamespace(
            source="api",
            duration_ms=100,
            input_tokens=100,
            cached_input_tokens=0,
            output_tokens=30,
            total_tokens=130,
            cost=0.000070,
            contract_version="v1",
            routing_model="gemini-3.1-flash-lite",
            extraction_model="gemini-3.1-flash-lite",
            config_fingerprint="fp",
            document_type="declarations_page",
            resolved_policy_type="commercial_auto",
        ),
        102: SimpleNamespace(
            source="api",
            duration_ms=120,
            input_tokens=0,
            cached_input_tokens=0,
            output_tokens=0,
            total_tokens=0,
            cost=0.10,
            contract_version="v1",
            routing_model="gemini-3.1-flash-lite",
            extraction_model="gemini-3.1-flash-lite",
            config_fingerprint="fp",
            document_type="declarations_page",
            resolved_policy_type="commercial_auto",
        ),
    }

    def _durable_process_pdf(pdf_bytes, *, api_key, force_refresh):
        if pdf_bytes.endswith(b"0"):
            return (
                {**passing_payload, "_extraction_run_id": 101},
                {
                    "source": "api",
                    "duration_ms": 100,
                    "prompt_tokens": 100,
                    "output_tokens": 10,
                    "thoughts_tokens": 20,
                    "total_tokens": 130,
                    "extraction_model": "gemini-3.1-flash-lite",
                },
                None,
            )
        return (
            {**passing_payload, "_extraction_run_id": 102},
            {
                "source": "api",
                "duration_ms": 120,
                "usage_unavailable_calls": 1,
                "usage_unavailable_cost": 0.10,
                "cost": 0.10,
            },
            None,
        )

    real_durable_run_usage = evaluation_live._durable_run_usage
    monkeypatch.setattr(extraction, "process_pdf", _durable_process_pdf)
    monkeypatch.setattr(
        evaluation_live,
        "_durable_run_usage",
        lambda result, fallback: real_durable_run_usage(
            result, fallback, lookup_run=durable_runs.get
        ),
    )
    durable_report = evaluation_live._run_live_cases("key", max_cases=2, max_provider_cost_usd=1.0)

    # Fallback path (no _extraction_run_id on results): must produce identical totals & cost.
    def _fallback_process_pdf(pdf_bytes, *, api_key, force_refresh):
        if pdf_bytes.endswith(b"0"):
            return (
                dict(passing_payload),
                {
                    "source": "api",
                    "duration_ms": 100,
                    "prompt_tokens": 100,
                    "output_tokens": 10,
                    "thoughts_tokens": 20,
                    "total_tokens": 130,
                    "extraction_model": "gemini-3.1-flash-lite",
                },
                None,
            )
        return (
            dict(passing_payload),
            {
                "source": "api",
                "duration_ms": 120,
                "usage_unavailable_calls": 1,
                "usage_unavailable_cost": 0.10,
                "cost": 0.10,
            },
            None,
        )

    monkeypatch.setattr(extraction, "process_pdf", _fallback_process_pdf)
    monkeypatch.setattr(evaluation_live, "_durable_run_usage", real_durable_run_usage)
    fallback_report = evaluation_live._run_live_cases("key", max_cases=2, max_provider_cost_usd=1.0)

    assert durable_report["token_totals"] == {
        "input": 100,
        "cached_input": 0,
        "output": 30,
        "total": 130,
    }
    assert fallback_report["token_totals"] == durable_report["token_totals"]
    assert durable_report["estimated_cost"] == pytest.approx(0.10007)
    assert fallback_report["estimated_cost"] == durable_report["estimated_cost"]

    # Budget cap enforcement on fallback when usage_unavailable exhausts remaining budget.
    monkeypatch.setenv("ACCURACY_MAX_CASE_COST_USD", "0.05")
    capped_cases = _make_cases(3)
    monkeypatch.setattr(evaluation_live, "_live_cases", lambda _tier: capped_cases)
    calls = []

    def _unavail_process_pdf(pdf_bytes, *, api_key, force_refresh):
        calls.append(pdf_bytes)
        return (
            dict(passing_payload),
            {"source": "api", "duration_ms": 50, "usage_unavailable_calls": 1},
            None,
        )

    monkeypatch.setattr(extraction, "process_pdf", _unavail_process_pdf)
    capped_report = evaluation_live._run_live_cases("key", max_cases=3, max_provider_cost_usd=0.10)
    assert len(calls) == 1
    assert capped_report["cost_cap_reached"] is True
    assert capped_report["estimated_cost"] == pytest.approx(0.10)

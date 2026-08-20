import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.run_extraction_evaluation as evaluation_script
from accuracy_harness import fixture_inventory
from scripts.run_extraction_evaluation import (
    COHORT_AUTHORITY,
    DEFAULT_BASELINE_REPORT,
    METRICS_CONTRACT,
    REPORT_SCHEMA_VERSION,
    _cohort_metrics,
    _contract_identity,
    _default_max_cases,
    _durable_run_usage,
    _live_cases,
    _metric_deltas,
    _nearest_rank_percentile,
    _persist_report,
    _public_live_metrics,
    _public_readiness,
    _render_markdown,
    _report_identity,
    _summarize_cases,
    _summarize_checks,
    _tracked_baseline_payload,
)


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


def test_persist_report_writes_history_latest_markdown_and_baseline_delta(
    tmp_path, monkeypatch
):
    first = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    first_paths = _persist_report(first, tmp_path)

    assert Path(first_paths["history"]).is_file()
    assert Path(first_paths["latest_json"]).is_file()
    assert Path(first_paths["latest_markdown"]).is_file()

    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", first_paths["history"])
    second = _sample_report("2026-07-19T11:00:00+00:00", 0.9)
    _persist_report(second, tmp_path)

    assert second["baseline_comparison"]["contract_changed"] is False
    assert second["baseline_comparison"]["metric_deltas"]["field_accuracy"] == 0.1
    assert "Baseline comparison" in Path(
        second["artifacts"]["latest_markdown"]
    ).read_text(encoding="utf-8")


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
    monkeypatch.setattr(evaluation_script, "fixture_inventory", lambda: [])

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
        evaluation_script,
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


def test_readiness_only_configured_report_is_not_used_as_live_baseline(
    tmp_path, monkeypatch
):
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

    assert current["baseline_comparison"]["report"] == Path(
        live_paths["history"]
    ).name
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

    assert current["baseline_comparison"]["report"] == Path(
        complete_paths["history"]
    ).name
    assert current["baseline_comparison"]["metric_deltas"]["field_accuracy"] == 0.1


def test_configured_report_without_completeness_marker_is_not_a_baseline(
    tmp_path, monkeypatch
):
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
        evaluation_script,
        "DEFAULT_BASELINE_REPORT",
        Path(schema3_paths["history"]),
    )

    current = _sample_report("2026-07-19T11:00:00+00:00", 0.8)
    current["metrics"]["coverage"]["precision"] = 0.5
    _persist_report(current, tmp_path)

    assert current["schema_version"] == REPORT_SCHEMA_VERSION
    assert (
        schema3["contract"]["config_fingerprint"]
        == current["contract"]["config_fingerprint"]
    )
    assert schema3["contract"]["cache_version"] == current["contract"]["cache_version"]
    assert "baseline_comparison" not in current


def test_configured_schema3_baseline_is_not_compared_to_schema4(
    tmp_path, monkeypatch
):
    schema3 = _schema3_live_report("2026-07-19T10:00:00+00:00", 0.8)
    paths = _persist_report(schema3, tmp_path)
    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", paths["history"])

    current = _sample_report("2026-07-19T11:00:00+00:00", 0.8)
    current["metrics"]["coverage"]["precision"] = 0.5
    _persist_report(current, tmp_path)

    assert (
        schema3["contract"]["config_fingerprint"]
        == current["contract"]["config_fingerprint"]
    )
    assert schema3["contract"]["cache_version"] == current["contract"]["cache_version"]
    assert "baseline_comparison" not in current


def test_default_tracked_schema4_is_used_when_history_has_newer_schema3(
    tmp_path, monkeypatch
):
    compatible = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    compatible_paths = _persist_report(compatible, tmp_path)
    schema3 = _schema3_live_report("2026-07-19T11:00:00+00:00", 0.2)
    _persist_report(schema3, tmp_path)
    monkeypatch.delenv("ACCURACY_BASELINE_REPORT", raising=False)
    monkeypatch.setattr(
        evaluation_script,
        "DEFAULT_BASELINE_REPORT",
        Path(compatible_paths["history"]),
    )

    current = _sample_report("2026-07-19T12:00:00+00:00", 0.9)
    current["metrics"]["coverage"]["precision"] = 0.5
    _persist_report(current, tmp_path)

    assert current["baseline_comparison"]["report"] == Path(
        compatible_paths["history"]
    ).name
    assert current["baseline_comparison"]["contract_changed"] is False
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
        "Correction burden (golden-reference proxy, not observed reviewer corrections)"
        in markdown
    )


def test_contract_identity_includes_cache_version_with_extraction_contract():
    from core.extraction_contract import EXTRACTION_CONTRACT_VERSION

    identity = _contract_identity()

    assert identity["version"] == EXTRACTION_CONTRACT_VERSION
    assert identity["routing_model"]
    assert identity["extraction_model"]
    assert identity["thinking_budget"] == 0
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
    assert (
        METRICS_CONTRACT["correction_burden"][
            "observed_reviewer_corrections_available"
        ]
        is False
    )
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
    markdown = (tmp_path / "extraction_accuracy_readiness.md").read_text(
        encoding="utf-8"
    )

    assert report["live_execution"] is False
    assert "metrics" not in report
    assert report["contract"]["cache_version"].startswith("v_auto_")
    assert report["contract"]["config_fingerprint"]
    assert report["contract"]["thinking_budget"] == 0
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


def test_cache_only_contract_change_is_detected_in_history_identity(
    tmp_path, monkeypatch
):
    first = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    first["contract"]["cache_version"] = "v_auto_cacheaaa"
    first_paths = _persist_report(first, tmp_path)
    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", first_paths["history"])

    second = _sample_report("2026-07-19T11:00:00+00:00", 0.8)
    second["contract"]["cache_version"] = "v_auto_cachebbb"
    _persist_report(second, tmp_path)

    assert (
        first["contract"]["config_fingerprint"]
        == second["contract"]["config_fingerprint"]
    )
    assert second["baseline_comparison"]["contract_changed"] is True
    assert Path(first_paths["history"]).name != Path(
        second["artifacts"]["history"]
    ).name
    assert _report_identity(first["contract"]) != _report_identity(
        second["contract"]
    )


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
    tracked_path.write_text(
        json.dumps(_tracked_baseline_payload(tracked)), encoding="utf-8"
    )
    monkeypatch.setattr(evaluation_script, "DEFAULT_BASELINE_REPORT", tracked_path)

    history = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    _persist_report(history, tmp_path)

    current = _sample_report("2026-07-19T12:00:00+00:00", 0.9)
    _persist_report(current, tmp_path)

    assert current["baseline_comparison"]["report"] == "accuracy_baseline.json"
    assert current["baseline_comparison"]["metric_deltas"]["field_accuracy"] == 0.4


def test_explicit_baseline_env_overrides_tracked_default(tmp_path, monkeypatch):
    tracked = _sample_report("2026-07-19T09:00:00+00:00", 0.5)
    tracked_path = tmp_path / "accuracy_baseline.json"
    tracked_path.write_text(
        json.dumps(_tracked_baseline_payload(tracked)), encoding="utf-8"
    )
    monkeypatch.setattr(evaluation_script, "DEFAULT_BASELINE_REPORT", tracked_path)

    override = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    override_paths = _persist_report(override, tmp_path)
    monkeypatch.setenv("ACCURACY_BASELINE_REPORT", override_paths["history"])

    current = _sample_report("2026-07-19T12:00:00+00:00", 0.9)
    _persist_report(current, tmp_path)

    assert current["baseline_comparison"]["report"] == Path(
        override_paths["history"]
    ).name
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
    report["artifacts"] = {
        "history": "artifacts/extraction_evaluations/named-fixture.json"
    }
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

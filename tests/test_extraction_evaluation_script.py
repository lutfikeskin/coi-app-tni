from pathlib import Path
from types import SimpleNamespace

import scripts.run_extraction_evaluation as evaluation_script
from scripts.run_extraction_evaluation import (
    _cohort_metrics,
    _default_max_cases,
    _durable_run_usage,
    _live_cases,
    _nearest_rank_percentile,
    _persist_report,
    _summarize_checks,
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
    }
    assert summary["by_field"]["policy.policy_number"]["accuracy"] == 1.0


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
        "schema_version": 2,
        "generated_at": generated_at,
        "tier": "sanitized",
        "contract": {
            "version": "test-contract",
            "routing_model": "routing-model",
            "extraction_model": "extraction-model",
            "config_fingerprint": "test-fingerprint",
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
            "coverage": {"precision": 1.0, "recall": 1.0},
            "estimated_cost": 0.01,
            "p95_duration_ms": 100,
        },
    }


def test_persist_report_writes_history_latest_markdown_and_baseline_delta(tmp_path):
    first = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    first_paths = _persist_report(first, tmp_path)

    assert Path(first_paths["history"]).is_file()
    assert Path(first_paths["latest_json"]).is_file()
    assert Path(first_paths["latest_markdown"]).is_file()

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


def test_readiness_only_history_is_not_used_as_live_baseline(tmp_path):
    live = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    _persist_report(live, tmp_path)
    readiness = _sample_report("2026-07-19T11:00:00+00:00", 0.0)
    readiness["live_execution"] = False
    readiness.pop("metrics")
    _persist_report(readiness, tmp_path)

    current = _sample_report("2026-07-19T12:00:00+00:00", 0.9)
    _persist_report(current, tmp_path)

    assert current["baseline_comparison"]["report"] == Path(
        live["artifacts"]["history"]
    ).name
    assert current["baseline_comparison"]["metric_deltas"]["field_accuracy"] == 0.1


def test_incomplete_live_history_is_not_used_as_baseline(tmp_path):
    complete = _sample_report("2026-07-19T10:00:00+00:00", 0.8)
    complete["metrics"]["complete_case_set"] = True
    _persist_report(complete, tmp_path)
    incomplete = _sample_report("2026-07-19T11:00:00+00:00", 0.2)
    incomplete["metrics"]["complete_case_set"] = False
    _persist_report(incomplete, tmp_path)

    current = _sample_report("2026-07-19T12:00:00+00:00", 0.9)
    current["metrics"]["complete_case_set"] = True
    _persist_report(current, tmp_path)

    assert current["baseline_comparison"]["report"] == Path(
        complete["artifacts"]["history"]
    ).name
    assert current["baseline_comparison"]["metric_deltas"]["field_accuracy"] == 0.1


def test_live_history_without_completeness_marker_is_not_a_baseline(tmp_path):
    legacy = _sample_report("2026-07-19T10:00:00+00:00", 0.2)
    legacy["metrics"].pop("complete_case_set")
    _persist_report(legacy, tmp_path)

    current = _sample_report("2026-07-19T11:00:00+00:00", 0.9)
    _persist_report(current, tmp_path)

    assert "baseline_comparison" not in current

"""Disposition-aware evaluation metrics (Milestone 5 of the extraction library ExecPlan).

Field accuracy says how often values are right. These metrics say what the system
review did with each document, which is what a user meets: PASS precision (the
share of PASS documents with no critical field error), the review, block and error
rates, and the silent critical errors (PASS documents with a wrong critical
value). They are reported for the whole run and per product.
"""

from __future__ import annotations

import json

from modules.extraction.evaluation import (
    _cohort_metrics,
    _render_markdown,
    _summarize_cases,
    _tracked_baseline_payload,
)
from modules.extraction.evaluation import contract as evaluation_contract
from modules.extraction.evaluation import live_runner as evaluation_live
from policyextract.testing import demo_result
from policyextract.validation.result import derive_system_review_from_payload

CRITICAL = {"field": "policy_number", "category": "policy", "status": "critical"}
CORRECT = {"field": "policy_number", "category": "policy", "status": "correct"}


def _case(disposition, *, passed, policy_type="commercial_auto"):
    case = {
        "carrier": "default",
        "document_type": "declarations_page",
        "policy_type": policy_type,
        "scanned": False,
        "passed": passed,
        "checks": [CORRECT if passed else CRITICAL],
    }
    if disposition is not None:
        case["disposition"] = disposition
    return case


def test_disposition_metrics_count_what_the_review_did():
    cases = [
        _case("PASS", passed=True),
        _case("PASS", passed=False),  # a wrong value nothing sent to review
        _case("REVIEW", passed=True),
        _case("BLOCK", passed=False),
        _case("ERROR", passed=False),
        _case(None, passed=True),  # a report written before dispositions were recorded
    ]

    metrics = _summarize_cases(cases)

    assert metrics["disposition_counts"] == {
        "PASS": 2,
        "REVIEW": 1,
        "BLOCK": 1,
        "ERROR": 1,
        "UNKNOWN": 1,
    }
    # Rates are rounded to six decimals, like every other ratio in the report.
    assert metrics["pass_rate"] == round(2 / 6, 6)
    assert metrics["review_rate"] == round(1 / 6, 6)
    assert metrics["block_rate"] == round(1 / 6, 6)
    assert metrics["error_rate"] == round(1 / 6, 6)
    assert metrics["pass_precision"] == 0.5
    assert metrics["silent_critical_error_count"] == 1


def test_expected_dispositions_show_what_review_missed():
    cases = [
        {**_case("PASS", passed=True), "expected_disposition": "PASS"},
        {**_case("PASS", passed=True), "expected_disposition": "REVIEW"},
        {**_case("REVIEW", passed=True), "expected_disposition": "PASS"},
        _case("PASS", passed=True),  # a golden without an expected outcome
    ]

    metrics = _summarize_cases(cases)

    assert metrics["expected_dispositions"] == {
        "labelled_count": 3,
        "match_count": 1,
        "missed_review_count": 1,
    }


def test_pass_precision_is_unavailable_without_a_pass():
    metrics = _summarize_cases([_case("REVIEW", passed=False), _case("BLOCK", passed=True)])

    assert metrics["pass_precision"] is None
    assert metrics["silent_critical_error_count"] == 0
    assert _summarize_cases([])["pass_rate"] is None


def test_an_unrecognised_disposition_counts_as_unknown():
    metrics = _summarize_cases([_case("maybe", passed=True), _case("pass", passed=True)])

    assert metrics["disposition_counts"]["UNKNOWN"] == 1
    assert metrics["disposition_counts"]["PASS"] == 1


def test_each_product_gets_its_own_disposition_metrics():
    cases = [
        _case("PASS", passed=True, policy_type="commercial_auto"),
        _case("PASS", passed=True, policy_type="commercial_auto"),
        _case("PASS", passed=False, policy_type="personal_auto"),
        _case("REVIEW", passed=True, policy_type="personal_auto"),
    ]

    by_product = _cohort_metrics(cases)["by_policy_type"]

    assert by_product["commercial_auto"]["pass_precision"] == 1.0
    assert by_product["commercial_auto"]["silent_critical_error_count"] == 0
    assert by_product["personal_auto"]["pass_precision"] == 0.0
    assert by_product["personal_auto"]["silent_critical_error_count"] == 1
    assert by_product["personal_auto"]["review_rate"] == 0.5


def test_case_disposition_is_the_applications_system_review():
    passing = demo_result().payload

    assert evaluation_live._case_disposition(passing, None) == "PASS"
    assert evaluation_live._case_disposition({}, None) == (
        derive_system_review_from_payload({}).disposition
    )
    assert evaluation_live._case_disposition("not a payload", None) == (
        derive_system_review_from_payload(None).disposition
    )
    assert evaluation_live._case_disposition(passing, "Extraction Parse Error") == "ERROR"


def test_live_runner_records_each_cases_disposition(tmp_path, monkeypatch):
    cases = []
    for index in range(2):
        golden_path = tmp_path / f"golden-{index}.json"
        pdf_path = tmp_path / f"fixture-{index}.pdf"
        golden_path.write_text(
            json.dumps({"_meta": {"carrier": "Default", "expected_disposition": "REVIEW"}}),
            encoding="utf-8",
        )
        pdf_path.write_bytes(f"%PDF-fake-{index}".encode())
        cases.append(
            {
                "tier": "sanitized",
                "golden_path": str(golden_path),
                "pdf_path": str(pdf_path),
                "carrier": "default",
                "document_type": "declarations_page",
                "policy_type": "commercial_auto",
            }
        )
    passing = demo_result().payload

    def process_pdf(pdf_bytes, *, api_key, force_refresh):
        if pdf_bytes.endswith(b"0"):
            return passing, {"duration_ms": 10, "cost": 0.0}, None
        return None, {"duration_ms": 10, "cost": 0.0}, "Extraction Parse Error"

    class Comparison:
        def safe_dict(self):
            return {"compare_mode": "exact", "checks": [CRITICAL]}

    from core import extraction_canonical, extraction_compare
    from modules import extraction

    monkeypatch.setattr(evaluation_live, "_live_cases", lambda _tier: cases)
    monkeypatch.setattr(extraction_canonical, "canonicalize_extraction_payload", lambda p: p)
    monkeypatch.setattr(
        extraction_compare, "compare_extraction_details", lambda *a, **k: Comparison()
    )
    monkeypatch.setattr(extraction, "process_pdf", process_pdf)

    report = evaluation_live._run_live_cases("key", max_cases=2, max_provider_cost_usd=1.0)

    # The report keeps only aggregates; the per-case dispositions show in the counts.
    assert "cases" not in report
    assert report["disposition_counts"]["PASS"] == 1
    assert report["disposition_counts"]["ERROR"] == 1
    # The PASS document has a critical field error: a silent critical error.
    assert report["silent_critical_error_count"] == 1
    assert report["pass_precision"] == 0.0
    assert report["expected_dispositions"]["missed_review_count"] == 1


def test_baselines_record_the_metrics_and_reports_show_them():
    for key in (
        "disposition_counts",
        "pass_precision",
        "review_rate",
        "block_rate",
        "error_rate",
        "silent_critical_error_count",
        "expected_dispositions",
    ):
        assert key in evaluation_contract._TRACKED_METRIC_KEYS
    metrics = _summarize_cases([_case("PASS", passed=True), _case("REVIEW", passed=False)])
    report = {
        "tier": "sanitized",
        "readiness": {
            "sanitized_count": 0,
            "available_sanitized_count": 0,
            "required_release_fixture_count": 0,
            "private_holdout_count": 0,
            "required_private_holdout_count": 0,
        },
        "live_execution": "executed",
        "metrics": {**metrics, "estimated_cost": 0.0, "p95_duration_ms": 0},
    }

    tracked = _tracked_baseline_payload(report)["metrics"]
    assert tracked["pass_precision"] == 1.0
    assert tracked["disposition_counts"]["REVIEW"] == 1
    assert "- Dispositions: PASS `1`, REVIEW `1`, BLOCK `0`, ERROR `0`" in _render_markdown(report)

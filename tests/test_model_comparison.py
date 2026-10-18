import json

import pytest

from modules.extraction.evaluation.comparison import load_cohort, refresh_summary, run


def test_comparison_summary_separates_completion_from_system_review():
    report = {
        "models": [{"id": "gemini"}, {"id": "luna"}],
        "cases": [
            {
                "results": {
                    "gemini": {
                        "status": "success",
                        "latency_ms": 1000,
                        "cost_usd": 0.02,
                        "calls": [
                            {"status": "success"},
                            {"status": "success", "failed": True},
                            {"status": "success", "error_message": "invalid response"},
                        ],
                        "system_review": {"disposition": "REVIEW"},
                    },
                    "luna": {
                        "status": "error",
                        "latency_ms": 2000,
                        "cost_usd": 0.01,
                        "provider_call_failures": 2,
                    },
                }
            }
        ],
    }
    refresh_summary(report)
    summaries = report["summary"]["models"]
    assert summaries["gemini"]["successful"] == 1
    assert summaries["gemini"]["provider_call_failures"] == 2
    assert report["cases"][0]["results"]["gemini"]["provider_call_failures"] == 2
    assert summaries["gemini"]["validation_status_counts"] == {"REVIEW": 1}
    assert summaries["luna"]["failed"] == 1
    assert summaries["luna"]["provider_call_failures"] == 2
    assert summaries["luna"]["validation_status_counts"] == {"unavailable": 1}
    assert summaries["luna"]["total_cost_usd"] == 0.01


def test_cohort_rejects_duplicate_document_bytes(tmp_path):
    import hashlib

    content = b"%PDF-test-opaque"
    (tmp_path / "same.pdf").write_bytes(content)
    cases = [
        {
            "id": f"case-{i:03}",
            "pdf_path": "same.pdf",
            "page_count": 1,
            "sha256": hashlib.sha256(content).hexdigest(),
        }
        for i in range(1, 26)
    ]
    (tmp_path / "manifest.json").write_text(json.dumps({"cases": cases}))
    with pytest.raises(ValueError, match="duplicate"):
        load_cohort(tmp_path)


@pytest.mark.parametrize("amount", [float("nan"), float("inf"), 0, -1])
def test_comparison_rejects_invalid_budget_before_keys_or_provider_calls(tmp_path, amount):
    with pytest.raises(ValueError, match="budget"):
        run(tmp_path, tmp_path, tmp_path / "missing.env", budget_usd=amount)

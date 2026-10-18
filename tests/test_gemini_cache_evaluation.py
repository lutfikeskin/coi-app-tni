from scripts.run_gemini_cache_evaluation import (
    _cache_operation,
    _json_diff_paths,
    _metric_summary,
    paired_diff_stats,
    paired_order,
)


def test_paired_order_alternates_across_case_and_pass():
    assert paired_order(0, 0) == ("baseline", "optimized")
    assert paired_order(1, 0) == ("optimized", "baseline")
    assert paired_order(0, 1) == ("optimized", "baseline")
    assert paired_order(1, 1) == ("baseline", "optimized")


def test_cache_operation_identifies_storage_and_ignores_model_calls():
    assert _cache_operation("gemini_cache_create") == "storage"
    assert _cache_operation("cache_storage") == "storage"
    assert _cache_operation("cache_lookup") == "lookup"
    assert _cache_operation("universal_one_shot") is None


def test_structural_diff_ignores_operational_metadata():
    left = {"policy_number": "A", "_extraction_run_id": 1, "coverages": [{"code": "GL"}]}
    right = {"policy_number": "B", "_extraction_run_id": 2, "coverages": [{"code": "GL"}]}
    assert _json_diff_paths(left, right) == [("policy_number",)]


def test_paired_diff_stats_reports_critical_changes_without_accuracy_claim():
    cases = [
        {
            "id": "case-001",
            "runs": {
                "first": {
                    "baseline": {"status": "success", "output": {"policy_number": "A"}},
                    "optimized": {"status": "success", "output": {"policy_number": "B"}},
                }
            },
        }
    ]
    stats = paired_diff_stats(cases, "first")
    assert stats["changed_output_pairs"] == 1
    assert stats["critical_diff_paths"] == 1
    assert stats["cases_with_critical_diffs"] == 1
    assert "no golden accuracy judgment" in stats["interpretation"]


def test_metric_summary_exposes_cache_calls_and_failures():
    summary = _metric_summary(
        [
            {
                "status": "success",
                "latency_ms": 100,
                "cost_usd": 0.01,
                "provider_call_failures": 1,
                "calls": [
                    {
                        "status": "success",
                        "cache_operation": "storage",
                        "input_tokens": 10,
                        "cached_input_tokens": 0,
                        "output_tokens": 2,
                        "total_tokens": 12,
                    },
                    {
                        "status": "failure",
                        "cache_operation": None,
                        "input_tokens": 0,
                        "cached_input_tokens": 0,
                        "output_tokens": 0,
                        "total_tokens": 0,
                    },
                ],
            }
        ]
    )
    assert summary["provider_call_failures"] == 1
    assert summary["cache_operation_counts"] == {"storage": 1}
    assert summary["usage"]["input_tokens"] == 10


def test_resume_rejects_results_from_a_different_extraction_source(tmp_path, monkeypatch):
    import json

    import pytest

    import scripts.run_gemini_cache_evaluation as evaluation

    manifest = {"cases": []}
    monkeypatch.setattr(evaluation, "load_cohort", lambda _path: (manifest, "cohort-digest"))
    report, _ = evaluation.prepare_report(tmp_path, tmp_path, optimized_mode="implicit")
    report["source_cache_version"] = "stale-source"
    (tmp_path / "gemini-cache-evaluation.json").write_text(json.dumps(report))
    with pytest.raises(ValueError, match="extraction source"):
        evaluation.prepare_report(tmp_path, tmp_path, optimized_mode="implicit")

from types import SimpleNamespace

from scripts.run_extraction_evaluation import _durable_run_usage


def test_evaluation_usage_includes_routing_and_extraction_run_totals():
    run = SimpleNamespace(
        source="api",
        duration_ms=321,
        input_tokens=120,
        cached_input_tokens=40,
        output_tokens=30,
        total_tokens=155,
        cost=0.001,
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
    }

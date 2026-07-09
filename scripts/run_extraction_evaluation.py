"""Report evaluation readiness without making provider calls unless explicitly enabled."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from accuracy_harness import manifest_readiness


def _live_cases() -> list[tuple[Path, Path]]:
    roots = [ROOT / "tests" / "data"]
    private_root = os.getenv("EXTRACTION_PRIVATE_ACCURACY_ROOT")
    if private_root:
        roots.append(Path(private_root))
    pairs = []
    for root in roots:
        if not root.exists():
            continue
        for golden_path in root.rglob("*.json"):
            if golden_path.name == "ontology_golden.json":
                continue
            pdf_path = golden_path.with_suffix(".pdf")
            if pdf_path.exists():
                pairs.append((pdf_path, golden_path))
    return pairs


def _estimate_cost(usage: dict) -> float:
    fresh = max(0, int(usage.get("prompt_tokens") or 0) - int(usage.get("cached_content_tokens") or 0))
    cached = min(int(usage.get("prompt_tokens") or 0), int(usage.get("cached_content_tokens") or 0))
    output = int(usage.get("output_tokens") or 0)
    return fresh * 0.25 / 1_000_000 + cached * 0.025 / 1_000_000 + output * 1.50 / 1_000_000


def _durable_run_usage(result: dict | None, fallback_usage: dict, *, lookup_run=None) -> dict:
    """Use the durable run total so routing calls count in evaluation cost.

    The public extraction API returns the final provider response metadata for
    compatibility.  A routed document can have an additional classification
    call, which belongs in the quality report's token and cost totals.
    """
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
    }


def _run_live_cases(api_key: str, max_cases: int) -> dict:
    from core.extraction_canonical import canonicalize_extraction_payload
    from core.extraction_compare import compare_extraction
    from modules.extraction import process_pdf
    from accuracy_config import CARRIER_FIELD_WEIGHTS, VARIABLE_COUNT_TOLERANCE

    cases = _live_cases()[:max_cases]
    durations, costs, failures = [], [], []
    token_totals = {"input": 0, "cached_input": 0, "output": 0, "total": 0}
    critical_error_count = 0
    coverage_error_count = 0
    passed = 0
    for pdf_path, golden_path in cases:
        golden = json.loads(golden_path.read_text(encoding="utf-8"))
        carrier = (golden.get("_meta") or {}).get("carrier", "default")
        config = dict(CARRIER_FIELD_WEIGHTS.get(carrier, CARRIER_FIELD_WEIGHTS["default"]))
        config["variable_count_tolerance"] = VARIABLE_COUNT_TOLERANCE
        result, usage, error = process_pdf(
            pdf_path.read_bytes(),
            api_key=api_key,
            force_refresh=True,
        )
        usage = _durable_run_usage(result, usage or {})
        token_totals["input"] += int(usage.get("prompt_tokens") or 0)
        token_totals["cached_input"] += int(usage.get("cached_content_tokens") or 0)
        token_totals["output"] += int(usage.get("output_tokens") or 0)
        token_totals["total"] += int(usage.get("total_tokens") or 0)
        durations.append(int(usage.get("duration_ms") or 0))
        costs.append(
            float(usage["cost"])
            if usage.get("cost") is not None
            else _estimate_cost(usage)
        )
        errors = []
        if error:
            errors = ["pipeline_error"]
        else:
            errors, _ = compare_extraction(
                canonicalize_extraction_payload(result),
                canonicalize_extraction_payload(golden),
                carrier_config=config,
            )
        if errors:
            critical_error_count += len(errors)
            coverage_error_count += sum("coverage" in item.casefold() for item in errors)
            # Persist categories only: comparison strings can contain sensitive
            # values and must not become a CI artifact.
            failures.append({"carrier": carrier, "kind": "comparison"})
        else:
            passed += 1
    ordered = sorted(durations)
    p95 = ordered[min(len(ordered) - 1, max(0, int(len(ordered) * 0.95) - 1))] if ordered else 0
    return {
        "case_count": len(cases),
        "passed": passed,
        "critical_error_count": critical_error_count,
        "coverage_error_count": coverage_error_count,
        "token_totals": token_totals,
        "estimated_cost": round(sum(costs), 6),
        "p95_duration_ms": p95,
        "failures": failures[:25],
    }


def main() -> int:
    tier = os.getenv("ACCURACY_TIER", "sanitized")
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "tier": tier,
        "readiness": manifest_readiness(),
        "private_root_configured": bool(os.getenv("EXTRACTION_PRIVATE_ACCURACY_ROOT")),
        "live_execution": False,
    }
    allow_live = os.getenv("ACCURACY_ALLOW_LIVE", "").lower() in {"1", "true", "yes"}
    if tier == "release" and not report["readiness"]["release_ready"]:
        report["blocked_reason"] = "sanitized_release_corpus_incomplete"
    elif allow_live:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise SystemExit("GEMINI_API_KEY is required when ACCURACY_ALLOW_LIVE is enabled")
        max_cases = max(1, int(os.getenv("ACCURACY_MAX_CASES", "10")))
        report["live_execution"] = True
        report["metrics"] = _run_live_cases(api_key, max_cases)
    output_dir = Path("artifacts")
    output_dir.mkdir(exist_ok=True)
    path = output_dir / "extraction_accuracy_readiness.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    (output_dir / "extraction_accuracy_readiness.md").write_text(
        "# Extraction accuracy evaluation\n\n"
        f"Tier: `{tier}`\n\n"
        f"Sanitized fixtures: `{report['readiness']['sanitized_count']}` / "
        f"`{report['readiness']['required_release_fixture_count']}`\n\n"
        f"Live execution: `{report['live_execution']}`\n",
        encoding="utf-8",
    )
    print(json.dumps(report, indent=2))
    if tier == "release" and not report["readiness"]["release_ready"]:
        print("Release evaluation is not ready: add approved sanitized fixtures before provider calls.")
        return 2
    return 1 if report.get("metrics", {}).get("critical_error_count") else 0


if __name__ == "__main__":
    raise SystemExit(main())

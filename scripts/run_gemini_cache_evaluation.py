"""Run a private, resumable Gemini cache-ordering evaluation.

This deliberately keeps the vendor-cache experiment separate from the model
comparison report.  Both variants use the same extraction composition root,
the same 25-case cohort, and ``force_refresh=True`` so application-level
result caching cannot make one variant appear faster.  The provider's cache
state is not observable as cold or warm from this process; the ``first`` and
``repeat`` labels are therefore paired pass labels, not cold-cache claims.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import statistics
import sys
import time
import uuid
from collections import Counter
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

from modules.extraction.evaluation.comparison import (
    DEFAULT_CORPUS,
    atomic_json,
    load_cohort,
    model_configs,
)

DEFAULT_OUTPUT_NAME = "gemini-cache-optimization"
PASSES = ("first", "repeat")
VARIANTS = ("baseline", "optimized")
_OPERATIONAL_KEYS = frozenset(
    {
        "_extraction_run_id",
        "_source_document_sha256",
        "started_at",
        "finished_at",
    }
)
_CRITICAL_PATH_MARKERS = (
    "policy_number",
    "effective_date",
    "expiration_date",
    "named_insured",
    "insured_name",
    "carrier_name",
    "underwriter_name",
    "coverages",
    "coverage_code",
    "limits",
    "deductible",
    "vehicle",
    "vin",
    "driver",
    "additional_interest",
    "certificate_holder",
    "premium",
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _safe_config(config: Any) -> dict[str, Any]:
    values = asdict(config)
    values["fingerprint"] = config.fingerprint()
    return values


def _variant_configs(optimized_mode: str) -> dict[str, Any]:
    """Build the two settings without changing the normal comparison config."""
    base = model_configs()["gemini"]
    if not hasattr(base, "gemini_cache_mode"):
        raise RuntimeError(
            "ExtractionModelConfig.gemini_cache_mode is required before running the cache evaluation"
        )
    return {
        "baseline": replace(base, gemini_cache_mode="off"),
        "optimized": replace(base, gemini_cache_mode=optimized_mode),
    }


def paired_order(case_index: int, pass_index: int) -> tuple[str, str]:
    """Alternate which variant is called first for every paired pass."""
    return (
        ("baseline", "optimized")
        if (case_index + pass_index) % 2 == 0
        else ("optimized", "baseline")
    )


def _cache_operation(request_type: str | None) -> str | None:
    text = (request_type or "").strip().lower()
    if "cache" not in text:
        return None
    if any(token in text for token in ("create", "write", "store", "storage", "upload")):
        return "storage"
    if any(token in text for token in ("lookup", "read", "get")):
        return "lookup"
    return "other"


def _call_row(call: Any) -> dict[str, Any]:
    request_type = call.request_type
    error_present = bool(call.error_message)
    failed = call.status != "success" or error_present
    return {
        "request_type": request_type,
        "model": call.model_name,
        "status": call.status,
        "latency_ms": call.latency_ms,
        "cost_usd": float(call.cost or 0),
        "input_tokens": call.input_tokens,
        "cached_input_tokens": call.cached_input_tokens,
        "output_tokens": call.output_tokens,
        "total_tokens": call.total_tokens,
        "failed": failed,
        "cache_operation": _cache_operation(request_type),
    }


def _call_status_counts(calls: list[dict[str, Any]]) -> dict[str, int]:
    return dict(Counter(str(call.get("status") or "unknown") for call in calls))


def _result_from_calls(
    *,
    result: dict | None,
    usage: dict | None,
    error: str | None,
    latency_ms: int,
    calls: list[dict[str, Any]],
    retries: int,
    correlation_id: str,
) -> dict[str, Any]:
    failed_calls = sum(bool(call.get("failed")) for call in calls)
    cache_calls = [call for call in calls if call.get("cache_operation")]
    accounting = {
        "cost_usd": sum(float(call.get("cost_usd") or 0) for call in calls),
        "provider_latency_ms": sum(int(call.get("latency_ms") or 0) for call in calls),
        "usage": {
            key: sum(int(call.get(key) or 0) for call in calls)
            for key in ("input_tokens", "output_tokens", "cached_input_tokens", "total_tokens")
        },
        "retries": retries,
        "provider_call_failures": failed_calls,
        "call_status_counts": _call_status_counts(calls),
        "cache_operation_counts": dict(
            Counter(str(call["cache_operation"]) for call in cache_calls)
        ),
        "calls": calls,
    }
    success = isinstance(result, dict) and not error
    return {
        "status": "success" if success else "error",
        "latency_ms": latency_ms,
        **accounting,
        "provider_call_failures": failed_calls,
        "correlation_id": correlation_id,
        "output": result,
        "pipeline_usage": usage or {},
        "error": {"kind": "extraction_failed", "code": error} if error else None,
        "cost_estimated": True,
    }


def _diff_path_critical(path: tuple[str, ...]) -> bool:
    joined = ".".join(path).lower()
    return any(marker in joined for marker in _CRITICAL_PATH_MARKERS)


def _json_diff_paths(left: Any, right: Any, path: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    """Return structural differences while ignoring operational result metadata."""
    if isinstance(left, dict) and isinstance(right, dict):
        differences: list[tuple[str, ...]] = []
        for key in sorted(set(left) | set(right)):
            if key in _OPERATIONAL_KEYS or str(key).startswith("_"):
                continue
            child = path + (str(key),)
            if key not in left or key not in right:
                differences.append(child)
                continue
            differences.extend(_json_diff_paths(left[key], right[key], child))
        return differences
    if isinstance(left, list) and isinstance(right, list):
        differences = []
        if len(left) != len(right):
            differences.append(path + ("length",))
        for index in range(min(len(left), len(right))):
            differences.extend(_json_diff_paths(left[index], right[index], path + (str(index),)))
        return differences
    return [] if left == right else [path]


def paired_diff_stats(cases: list[dict[str, Any]], pass_id: str) -> dict[str, Any]:
    comparable = equal = changed = status_disagreements = 0
    critical_paths = warning_paths = 0
    critical_cases: set[str] = set()
    path_counts: Counter[str] = Counter()
    for case in cases:
        pair = (case.get("runs") or {}).get(pass_id) or {}
        baseline = pair.get("baseline") or {}
        optimized = pair.get("optimized") or {}
        if baseline.get("status") != optimized.get("status"):
            status_disagreements += 1
        if baseline.get("status") != "success" or optimized.get("status") != "success":
            continue
        left, right = baseline.get("output"), optimized.get("output")
        if not isinstance(left, dict) or not isinstance(right, dict):
            continue
        comparable += 1
        paths = _json_diff_paths(left, right)
        if not paths:
            equal += 1
            continue
        changed += 1
        for path in paths:
            rendered = ".".join(path) or "$"
            path_counts[rendered] += 1
            if _diff_path_critical(path):
                critical_paths += 1
                critical_cases.add(str(case.get("id")))
            else:
                warning_paths += 1
    return {
        "pass": pass_id,
        "comparable_success_pairs": comparable,
        "equal_output_pairs": equal,
        "changed_output_pairs": changed,
        "status_disagreements": status_disagreements,
        "critical_diff_paths": critical_paths,
        "warning_diff_paths": warning_paths,
        "cases_with_critical_diffs": len(critical_cases),
        "changed_path_counts": dict(path_counts.most_common(100)),
        "interpretation": "Structural output differences only; no golden accuracy judgment.",
    }


def _metric_summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    completed = [result for result in results if result.get("status") in {"success", "error"}]
    latencies = sorted(int(result.get("latency_ms") or 0) for result in completed)
    calls = [call for result in completed for call in result.get("calls", [])]
    usage = {
        key: sum(int(call.get(key) or 0) for call in calls)
        for key in ("input_tokens", "cached_input_tokens", "output_tokens", "total_tokens")
    }
    return {
        "total": len(results),
        "completed": len(completed),
        "successful": sum(result.get("status") == "success" for result in results),
        "failed": sum(result.get("status") == "error" for result in results),
        "provider_call_failures": sum(
            int(result.get("provider_call_failures") or 0) for result in completed
        ),
        "median_latency_ms": statistics.median(latencies) if latencies else None,
        "p95_latency_ms": latencies[max(0, math.ceil(len(latencies) * 0.95) - 1)]
        if latencies
        else None,
        "total_cost_usd": sum(float(result.get("cost_usd") or 0) for result in completed),
        "usage": usage,
        "call_status_counts": _call_status_counts(calls),
        "cache_operation_counts": dict(
            Counter(str(call["cache_operation"]) for call in calls if call.get("cache_operation"))
        ),
    }


def refresh_summary(report: dict[str, Any]) -> None:
    by_variant: dict[str, list[dict[str, Any]]] = {variant: [] for variant in VARIANTS}
    by_pass: dict[str, dict[str, list[dict[str, Any]]]] = {
        pass_id: {variant: [] for variant in VARIANTS} for pass_id in PASSES
    }
    for case in report["cases"]:
        for pass_id in PASSES:
            pair = (case.get("runs") or {}).get(pass_id) or {}
            for variant in VARIANTS:
                result = pair.get(variant) or {}
                by_variant[variant].append(result)
                by_pass[pass_id][variant].append(result)
    report["summary"] = {
        "variants": {variant: _metric_summary(results) for variant, results in by_variant.items()},
        "passes": {
            pass_id: {
                variant: _metric_summary(results) for variant, results in pass_results.items()
            }
            for pass_id, pass_results in by_pass.items()
        },
        "paired_diff_stats": {
            pass_id: paired_diff_stats(report["cases"], pass_id) for pass_id in PASSES
        },
        "quality_note": "Unreviewed paired outputs; structural differences do not establish accuracy.",
    }
    report["updated_at"] = _now()


def _new_report(
    manifest: dict[str, Any],
    cohort_digest: str,
    configs: dict[str, Any],
    optimized_mode: str,
    output: Path,
) -> dict[str, Any]:
    from modules.extraction.cache_version import CACHE_VERSION

    return {
        "source_cache_version": CACHE_VERSION,
        "schema_version": 1,
        "tool": "gemini_cache_evaluation",
        "created_at": _now(),
        "updated_at": _now(),
        "cohort_sha256": cohort_digest,
        "cohort_size": len(manifest["cases"]),
        "output_directory": str(output),
        "usage_database": "gemini-cache-evaluation.db",
        "cache_state_note": (
            "first and repeat are paired pass labels. Vendor cache coldness is not guaranteed "
            "or inferred from this process."
        ),
        "application_cache_policy": "force_refresh=True for every provider comparison run",
        "local_cache_probe": "disabled",
        "variants": [
            {
                "id": "baseline",
                "label": "Gemini baseline (legacy request ordering)",
                "cache_mode": "off",
                "provider": "gemini",
                "settings": _safe_config(configs["baseline"]),
            },
            {
                "id": "optimized",
                "label": f"Gemini optimized ({optimized_mode} cache mode)",
                "cache_mode": optimized_mode,
                "provider": "gemini",
                "settings": _safe_config(configs["optimized"]),
            },
        ],
        "passes": [
            {"id": pass_id, "vendor_cache_state": "unknown", "order_policy": "paired alternating"}
            for pass_id in PASSES
        ],
        "cases": [
            {
                "id": case["id"],
                "sha256": case["sha256"],
                "page_count": case["page_count"],
                "pdf_kind": case.get("pdf_kind"),
                "document_type": case.get("document_type"),
                "product_type": case.get("product_type"),
                "runs": {
                    pass_id: {variant: {"status": "pending"} for variant in VARIANTS}
                    for pass_id in PASSES
                },
            }
            for case in manifest["cases"]
        ],
        "authorization": {
            "basis": "Explicit user instruction for the private extraction evaluation",
            "training_authorized": False,
            "goldens_used": False,
        },
    }


def prepare_report(
    corpus: Path,
    output: Path,
    *,
    optimized_mode: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    manifest, cohort_digest = load_cohort(corpus)
    configs = _variant_configs(optimized_mode)
    report_path = output / "gemini-cache-evaluation.json"
    if report_path.exists():
        from modules.extraction.cache_version import CACHE_VERSION

        report = json.loads(report_path.read_text(encoding="utf-8"))
        if report.get("source_cache_version") != CACHE_VERSION:
            raise ValueError("Existing cache evaluation uses different extraction source")
        if report.get("cohort_sha256") != cohort_digest:
            raise ValueError("Existing cache evaluation uses a different cohort")
        expected = {variant: configs[variant].fingerprint() for variant in VARIANTS}
        actual = {
            variant["id"]: (variant.get("settings") or {}).get("fingerprint")
            for variant in report.get("variants", [])
        }
        if actual != expected:
            raise ValueError("Existing cache evaluation uses different model settings")
        return report, configs
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    report = _new_report(manifest, cohort_digest, configs, optimized_mode, output)
    refresh_summary(report)
    atomic_json(report_path, report)
    return report, configs


def _spent(engine: Any) -> float:
    from core.database import ApiUsage, get_session

    with get_session(engine) as session:
        return sum(float(row.cost or 0) for row in session.query(ApiUsage).all())


def _run_provider_case(
    *,
    source: Path,
    api_key: str,
    config: Any,
    engine: Any,
    correlation_id: str,
    force_refresh: bool,
    include_output: bool = True,
) -> dict[str, Any]:
    from core.database import ApiUsage, AppEvent, get_session
    from modules.extraction.entry import process_pdf

    started = time.perf_counter()
    result = None
    usage: dict[str, Any] = {}
    error = None
    with get_session(engine) as session:
        try:
            result, usage, error = process_pdf(
                source.read_bytes(),
                api_key=api_key,
                force_refresh=force_refresh,
                correlation_id=correlation_id,
                session=session,
                model_config=config,
            )
        except Exception as exc:
            error = type(exc).__name__
        latency_ms = max(0, round((time.perf_counter() - started) * 1000))
        session.rollback()
        calls = (
            session.query(ApiUsage)
            .filter(ApiUsage.correlation_id == correlation_id)
            .order_by(ApiUsage.id)
            .all()
        )
        retries = sum(
            int(event.count_value or 1)
            for event in session.query(AppEvent)
            .filter(AppEvent.correlation_id == correlation_id, AppEvent.event_name == "llm_retry")
            .all()
        )
    payload = _result_from_calls(
        result=result,
        usage=usage,
        error=error,
        latency_ms=latency_ms,
        calls=[_call_row(call) for call in calls],
        retries=retries,
        correlation_id=correlation_id,
    )
    if not include_output:
        payload.pop("output", None)
    return payload


def run(
    corpus: Path,
    output: Path,
    env_file: Path,
    *,
    max_cases: int = 25,
    optimized_mode: str = "implicit",
    budget_usd: float = 2.5,
    probe_local_cache: bool = False,
) -> dict[str, Any]:
    if not math.isfinite(budget_usd) or budget_usd <= 0:
        raise ValueError("Cache evaluation budget must be a finite positive USD amount")
    if not 1 <= max_cases <= 25:
        raise ValueError("Cache evaluation max_cases must be between 1 and 25")
    from dotenv import dotenv_values

    from core.logger import logger

    # The corpus is private; only sanitized progress and aggregate metrics leave it.
    logger.disable("")
    logging.disable(logging.CRITICAL)

    values = dotenv_values(env_file)
    api_key = (values.get("GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise ValueError("GEMINI_API_KEY is required for the cache evaluation")

    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    output.chmod(0o700)
    report, configs = prepare_report(corpus, output, optimized_mode=optimized_mode)
    report["budget_usd"] = budget_usd
    report["local_cache_probe"] = "enabled" if probe_local_cache else "disabled"
    manifest, _ = load_cohort(corpus)
    sources = {case["id"]: corpus / case["pdf_path"] for case in manifest["cases"]}

    from core.database import init_sqlite_db

    engine = init_sqlite_db(output / "gemini-cache-evaluation.db")
    report_path = output / "gemini-cache-evaluation.json"
    try:
        for case_index, case in enumerate(report["cases"][:max_cases]):
            source = sources[case["id"]]
            for pass_index, pass_id in enumerate(PASSES):
                for variant in paired_order(case_index, pass_index):
                    cell = case["runs"][pass_id][variant]
                    if cell.get("status") in {"success", "error"}:
                        continue
                    if _spent(engine) + 0.05 > budget_usd:
                        raise RuntimeError("Cache evaluation budget guard reached")
                    correlation_id = (
                        f"gemini-cache-{pass_id}-{variant}-{case['id']}-{uuid.uuid4().hex[:12]}"
                    )
                    cell.update(
                        _run_provider_case(
                            source=source,
                            api_key=api_key,
                            config=configs[variant],
                            engine=engine,
                            correlation_id=correlation_id,
                            force_refresh=True,
                        )
                    )
                    if probe_local_cache:
                        cell["local_cache_probe"] = _run_provider_case(
                            source=source,
                            api_key=api_key,
                            config=configs[variant],
                            engine=engine,
                            correlation_id=f"{correlation_id}-local-probe",
                            force_refresh=False,
                            include_output=False,
                        )
                    refresh_summary(report)
                    atomic_json(report_path, report)
                    print(
                        json.dumps(
                            {
                                "case_id": case["id"],
                                "pass": pass_id,
                                "variant": variant,
                                "status": cell["status"],
                                "latency_ms": cell["latency_ms"],
                                "estimated_cost_usd": round(cell["cost_usd"], 6),
                            }
                        ),
                        flush=True,
                    )
    finally:
        engine.dispose()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--max-cases", type=int, default=25, choices=range(1, 26))
    parser.add_argument(
        "--optimized-mode", choices=("implicit", "prefix", "explicit"), default="implicit"
    )
    parser.add_argument("--budget-usd", type=float, default=2.5)
    parser.add_argument(
        "--probe-local-cache",
        action="store_true",
        help="After each provider run, probe the application result cache separately.",
    )
    args = parser.parse_args(argv)
    output = args.output or args.corpus / DEFAULT_OUTPUT_NAME
    os.umask(0o077)
    try:
        report = run(
            args.corpus,
            output,
            args.env_file,
            max_cases=args.max_cases,
            optimized_mode=args.optimized_mode,
            budget_usd=args.budget_usd,
            probe_local_cache=args.probe_local_cache,
        )
    except Exception as exc:
        print(json.dumps({"status": "failed", "error_class": type(exc).__name__}), file=sys.stderr)
        return 1
    print(json.dumps({"status": "complete", "output": str(output), "summary": report["summary"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Provider-backed live evaluation runner."""

from __future__ import annotations

import hashlib
import json
import math
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from accuracy_harness import (  # pyright: ignore[reportMissingImports]
    fixture_inventory,
    fixtures_for_product,
    golden_policy_type,
)

from .contract import ROOT
from .report import (
    _cohort_metrics,
    _nearest_rank_percentile,
    _summarize_cases,
)


def _live_cases(tier: str = "sanitized", product: str | None = None) -> list[dict[str, Any]]:
    """Return the live cohort from the accuracy manifest, not directory discovery.

    With ``product``, only sanitized fixtures declaring that ``policy_type`` and
    private goldens whose ``_meta.policy_type`` is that product are included.
    """
    cases = []
    for fixture in fixtures_for_product(fixture_inventory(), product):
        include_sanitized = tier in {"sanitized", "release"}
        if (
            not include_sanitized
            or fixture.get("tier") != "sanitized"
            or not fixture.get("available")
        ):
            continue
        cases.append(
            {
                **fixture,
                "pdf_path": ROOT / str(fixture["pdf_path"]),
                "golden_path": ROOT / str(fixture["golden_path"]),
            }
        )

    private_root = os.getenv("EXTRACTION_PRIVATE_ACCURACY_ROOT")
    if tier in {"private", "release"} and private_root:
        root = Path(private_root)
        if root.exists():
            for golden_path in sorted(root.rglob("*.json")):
                if golden_path.name == "ontology_golden.json":
                    continue
                pdf_path = golden_path.with_suffix(".pdf")
                if not pdf_path.is_file():
                    continue
                if product is not None and _private_golden_product(golden_path) != product:
                    continue
                relative_key = str(golden_path.relative_to(root).with_suffix(""))
                fixture_digest = hashlib.sha256(relative_key.encode("utf-8")).hexdigest()[:12]
                cases.append(
                    {
                        "id": f"private:{fixture_digest}",
                        "tier": "private",
                        "pdf_path": pdf_path,
                        "golden_path": golden_path,
                    }
                )
    return cases


def _private_golden_product(golden_path: Path) -> str | None:
    try:
        golden = json.loads(golden_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return golden_policy_type(golden)


def _unavailable_reserved_cost(usage: dict) -> float:
    """Return reserved spend for ``usage_unavailable`` calls recorded on ``usage``."""
    from core.constants import GEMINI_RESERVED_COST_PER_CALL

    raw_unavailable_cost = usage.get("usage_unavailable_cost")
    if raw_unavailable_cost is not None:
        explicit = max(0.0, float(raw_unavailable_cost))
        if explicit > 0.0:
            return explicit

    raw_calls = usage.get("usage_unavailable_calls")
    if raw_calls is None:
        raw_calls = usage.get("usage_unavailable_count")
    calls = max(0, int(raw_calls or 0))
    if calls == 0 and (
        usage.get("usage_unavailable") is True or usage.get("status") == "usage_unavailable"
    ):
        calls = 1
    if calls <= 0:
        return 0.0

    per_call = usage.get("reserved_cost_per_call")
    if per_call is None:
        per_call = usage.get("reserved_cost")
    unit = float(per_call) if per_call is not None else float(GEMINI_RESERVED_COST_PER_CALL)
    return calls * max(0.0, unit)


def _estimate_cost(usage: dict) -> float:
    from core.application.usage_service import UsageService
    from policyextract.contract import EXTRACTION_MODEL

    model = usage.get("extraction_model") or usage.get("model") or EXTRACTION_MODEL
    pricing = UsageService.pricing_for(model)
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    cached_tokens = int(usage.get("cached_content_tokens") or 0)
    fresh = max(0, prompt_tokens - cached_tokens)
    cached = min(prompt_tokens, cached_tokens)
    output = int(usage.get("output_tokens") or 0) + int(usage.get("thoughts_tokens") or 0)
    token_cost = (
        fresh * pricing["input"]
        + cached * pricing.get("cached_input", pricing["input"])
        + output * pricing["output"]
    )
    return token_cost + _unavailable_reserved_cost(usage)


def _normalize_usage_accounting(usage: dict, *, from_durable_run: bool = False) -> dict:
    """Normalize durable and fallback usage into one consistent accounting representation.

    Durable ``ExtractionRun`` rows fold thinking tokens into ``output_tokens`` and
    retain reserved spend for ``usage_unavailable`` calls. Fallback runner metadata
    reports ``output_tokens`` and ``thoughts_tokens`` separately, so normalize it to
    the same billable-output and unavailable-cost shape before totals or cost caps run.
    """
    normalized = dict(usage)
    prompt_tokens = max(0, int(normalized.get("prompt_tokens") or 0))
    cached_tokens = max(0, int(normalized.get("cached_content_tokens") or 0))
    output_tokens = max(0, int(normalized.get("output_tokens") or 0))
    thoughts_tokens = 0 if from_durable_run else max(0, int(normalized.get("thoughts_tokens") or 0))
    billable_output = output_tokens + thoughts_tokens
    raw_total = max(0, int(normalized.get("total_tokens") or 0))
    total_tokens = raw_total if raw_total else prompt_tokens + billable_output

    if (
        from_durable_run
        or "output_tokens" in normalized
        or "thoughts_tokens" in normalized
        or billable_output > 0
    ):
        normalized["output_tokens"] = billable_output
    if "thoughts_tokens" in normalized:
        normalized["thoughts_tokens"] = 0
    if from_durable_run or "total_tokens" in normalized or total_tokens > 0:
        normalized["total_tokens"] = total_tokens
    if from_durable_run or "prompt_tokens" in normalized or prompt_tokens > 0:
        normalized["prompt_tokens"] = prompt_tokens
    if from_durable_run or "cached_content_tokens" in normalized or cached_tokens > 0:
        normalized["cached_content_tokens"] = cached_tokens

    unavailable_cost = _unavailable_reserved_cost(normalized)
    if normalized.get("cost") is not None:
        cost_value = max(0.0, float(normalized["cost"]))
        if unavailable_cost > 0.0 and (
            (not from_durable_run and cost_value < unavailable_cost)
            or (from_durable_run and cost_value == 0.0)
        ):
            cost_value += unavailable_cost
        normalized["cost"] = cost_value
    elif unavailable_cost > 0.0:
        normalized["cost"] = _estimate_cost(normalized)

    return normalized


DEFAULT_MAX_CASE_COST_USD = 0.05


def _max_case_cost_usd() -> float:
    """Conservative ceiling for one case's provider cost (ACCURACY_MAX_CASE_COST_USD)."""
    raw = (os.getenv("ACCURACY_MAX_CASE_COST_USD") or "").strip()
    try:
        value = float(raw) if raw else DEFAULT_MAX_CASE_COST_USD
    except ValueError:
        return DEFAULT_MAX_CASE_COST_USD
    if not math.isfinite(value) or value <= 0:
        return DEFAULT_MAX_CASE_COST_USD
    return value


def _case_cost_reserve(costs: list[float]) -> float:
    """Budget to hold back before starting a case.

    The worst observed case so far or the configured ceiling, whichever is
    larger, so the cap is enforced before the provider call rather than
    after the money is spent.
    """
    return max(max(costs, default=0.0), _max_case_cost_usd())


def _durable_run_usage(
    result: dict | None,
    fallback_usage: dict,
    *,
    lookup_run=None,
) -> dict:
    """Use durable totals and contract identity so routing calls are included."""
    run_id = result.get("_extraction_run_id") if isinstance(result, dict) else None
    if not run_id:
        return _normalize_usage_accounting(fallback_usage, from_durable_run=False)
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
        return _normalize_usage_accounting(fallback_usage, from_durable_run=False)
    merged = {
        **fallback_usage,
        "source": run.source or fallback_usage.get("source"),
        "duration_ms": run.duration_ms or fallback_usage.get("duration_ms"),
        "prompt_tokens": run.input_tokens or 0,
        "cached_content_tokens": run.cached_input_tokens or 0,
        "output_tokens": run.output_tokens or 0,
        "total_tokens": run.total_tokens or 0,
        "cost": run.cost,
        "contract_version": run.contract_version,
        "routing_model": run.routing_model,
        "extraction_model": run.extraction_model,
        "config_fingerprint": run.config_fingerprint,
        "document_type": run.document_type,
        "policy_type": run.resolved_policy_type,
    }
    return _normalize_usage_accounting(merged, from_durable_run=True)


def _durable_run_steps(run_id: int) -> Any:
    """Read a run's bounded steps in memory without persisting anything."""
    from core.database import ExtractionRun, get_db_engine, get_session

    session = get_session(get_db_engine())
    try:
        run = session.get(ExtractionRun, int(run_id))
        return run.steps_json if run is not None else None
    finally:
        session.close()


def _case_disposition(result: Any, error: Any) -> str:
    """The system review a user would see for this case, or ``ERROR``.

    A pipeline error returns no payload, so it is counted apart from the three
    dispositions the application's system review gives a payload.
    """
    if error:
        return "ERROR"
    from policyextract.validation.result import derive_system_review_from_payload

    return derive_system_review_from_payload(
        result if isinstance(result, dict) else None
    ).disposition


def _run_live_cases(
    api_key: str,
    max_cases: int,
    tier: str = "sanitized",
    *,
    force_refresh: bool = True,
    max_provider_cost_usd: float | None = None,
    steps_lookup: Callable[[int], Any] | None = None,
    product: str | None = None,
) -> dict:
    from core.extraction_canonical import canonicalize_extraction_payload
    from core.extraction_compare import carrier_compare_config, compare_extraction_details
    from modules.extraction import process_pdf

    available_cases = _live_cases(tier) if product is None else _live_cases(tier, product)
    cases = available_cases[:max_cases]
    durations, costs = [], []
    token_totals = {"input": 0, "cached_input": 0, "output": 0, "total": 0}
    case_results = []
    run_stage_aggregates: list[dict[str, dict[str, int]]] = []
    run_contracts = set()
    cost_cap_reached = False

    for case in cases:
        golden_path = Path(case["golden_path"])
        pdf_path = Path(case["pdf_path"])
        golden = json.loads(golden_path.read_text(encoding="utf-8"))
        meta = golden.get("_meta") or {}
        carrier = case.get("carrier") or meta.get("carrier") or "default"
        config = carrier_compare_config(carrier)
        if (
            max_provider_cost_usd is not None
            and sum(costs) + _case_cost_reserve(costs) > max_provider_cost_usd
        ):
            # Reserve the worst plausible case cost before calling the
            # provider; a case that cannot fit the remaining budget never starts.
            cost_cap_reached = True
            break
        result, usage, error = process_pdf(
            pdf_path.read_bytes(),
            api_key=api_key,
            force_refresh=force_refresh,
        )
        usage = _durable_run_usage(result, usage or {})
        if steps_lookup is not None:
            run_id = result.get("_extraction_run_id") if isinstance(result, dict) else None
            if run_id:
                from .m07_gate import _m07_stage_aggregates

                run_stage_aggregates.append(_m07_stage_aggregates(steps_lookup(int(run_id))))
        token_totals["input"] += int(usage.get("prompt_tokens") or 0)
        token_totals["cached_input"] += int(usage.get("cached_content_tokens") or 0)
        token_totals["output"] += int(usage.get("output_tokens") or 0) + int(
            usage.get("thoughts_tokens") or 0
        )
        token_totals["total"] += int(usage.get("total_tokens") or 0)
        durations.append(int(usage.get("duration_ms") or 0))
        costs.append(
            float(usage["cost"]) if usage.get("cost") is not None else _estimate_cost(usage)
        )
        if usage.get("config_fingerprint"):
            run_contracts.add(
                (
                    usage.get("contract_version"),
                    usage.get("routing_model"),
                    usage.get("extraction_model"),
                    usage.get("config_fingerprint"),
                )
            )

        dimensions = {
            "carrier": carrier,
            "document_type": case.get("document_type")
            or meta.get("document_type")
            or usage.get("document_type"),
            "policy_type": case.get("policy_type")
            or meta.get("policy_type")
            or usage.get("policy_type"),
            "scanned": bool(case.get("scanned", False)),
        }
        if error:
            comparison_data = {
                "compare_mode": case.get("compare_mode") or "unknown",
                "checks": [
                    {
                        "field": "pipeline",
                        "category": "pipeline",
                        "status": "critical",
                        "critical": True,
                    }
                ],
            }
        else:
            comparison = compare_extraction_details(
                canonicalize_extraction_payload(result or {}),
                canonicalize_extraction_payload(golden),
                carrier_config=config,
            )
            comparison_data = comparison.safe_dict()

        checks = comparison_data["checks"]
        case_results.append(
            {
                "tier": case.get("tier") or tier,
                **dimensions,
                "compare_mode": comparison_data["compare_mode"],
                "passed": not any(check.get("status") == "critical" for check in checks),
                "pipeline_error": bool(error),
                "disposition": _case_disposition(result, error),
                "expected_disposition": meta.get("expected_disposition"),
                "checks": checks,
            }
        )
        if max_provider_cost_usd is not None and sum(costs) >= max_provider_cost_usd:
            cost_cap_reached = True
            break

    p95 = _nearest_rank_percentile(durations, 0.95)
    summary = _summarize_cases(case_results)
    failures = [
        {
            "carrier": case["carrier"],
            "document_type": case["document_type"],
            "policy_type": case["policy_type"],
            "fields": [
                check["field"] for check in case["checks"] if check.get("status") == "critical"
            ],
        }
        for case in case_results
        if not case["passed"]
    ]
    report = {
        **summary,
        "available_case_count": len(available_cases),
        "complete_case_set": (len(cases) == len(available_cases) and not cost_cap_reached),
        "coverage_error_count": sum(
            counts["critical_errors"]
            for field, counts in summary["by_field"].items()
            if field.startswith("coverages.")
        ),
        "token_totals": token_totals,
        "estimated_cost": round(sum(costs), 6),
        "p95_duration_ms": p95,
        "cohorts": _cohort_metrics(case_results),
        "run_contracts": [
            {
                "contract_version": values[0],
                "routing_model": values[1],
                "extraction_model": values[2],
                "config_fingerprint": values[3],
            }
            for values in sorted(run_contracts, key=lambda row: str(row))
        ],
        "failures": failures[:25],
    }
    if max_provider_cost_usd is not None:
        report["cost_cap_reached"] = cost_cap_reached
    if steps_lookup is not None:
        from .m07_gate import _cohort_m07_stage_aggregates

        report["diagnostic_stage_aggregates"] = _cohort_m07_stage_aggregates(run_stage_aggregates)
    return report

"""Evaluation control-plane CLI."""

from __future__ import annotations

import argparse
import functools
import json
import math
import os
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from accuracy_harness import manifest_readiness  # pyright: ignore[reportMissingImports]

from .contract import (
    COHORT_AUTHORITY,
    COHORT_PATH,
    M07_DIAGNOSTIC_PROTOCOL_VERSION,
    M07_PROTOCOL_ID,
    M07_PROTOCOL_VERSION,
    M07_REPEAT_COUNT,
    METRICS_CONTRACT,
    REPORT_SCHEMA_VERSION,
    _cache_identity_changed,
    _contract_identity,
    _manifest_fingerprint,
    _product_identity,
    _product_manifest_fingerprint,
    _semantic_contract_changed,
    evaluable_products,
)
from .live_runner import _durable_run_steps, _live_cases, _run_live_cases
from .m07_gate import _run_m07_gate
from .privacy import _public_live_metrics, _public_readiness
from .report import (
    _find_baseline,
    _persist_report,
)


def _default_max_cases(tier: str, product: str | None = None) -> int:
    return len(_product_live_cases(tier, product))


def _product_live_cases(tier: str, product: str | None) -> list[dict[str, Any]]:
    # Without a product the call keeps its one-argument form.
    if product is None:
        return _live_cases(tier)
    return _live_cases(tier, product)


def _parse_product(argv: Sequence[str]) -> str | None:
    parser = argparse.ArgumentParser(
        prog="run_extraction_evaluation.py",
        description=(
            "Report extraction evaluation readiness; with ACCURACY_ALLOW_LIVE, "
            "run provider-backed evaluation."
        ),
    )
    parser.add_argument(
        "--product",
        help=(
            "evaluate only this product module's fixtures, against "
            "tests/accuracy_baselines/<product>.json"
        ),
    )
    args = parser.parse_args(list(argv))
    if args.product is None:
        return None
    products = evaluable_products()
    if args.product not in products:
        parser.error(
            f"unknown product {args.product!r}; registered products: " + ", ".join(products)
        )
    return args.product


def main(argv: Sequence[str] | None = None) -> int:
    """Run the evaluation control plane.

    ``argv`` holds command-line arguments (the script passes ``sys.argv[1:]``);
    ``None`` parses nothing and evaluates every product, as before ``--product``.
    """
    product = None if argv is None else _parse_product(argv)
    tier = os.getenv("ACCURACY_TIER", "sanitized")
    private_root = os.getenv("EXTRACTION_PRIVATE_ACCURACY_ROOT")
    output_dir = Path(os.getenv("ACCURACY_OUTPUT_DIR", "artifacts"))
    report = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "tier": tier,
        "contract": _contract_identity(),
        "metrics_contract": METRICS_CONTRACT,
        "cohort": {
            "authority": COHORT_AUTHORITY,
            "path": COHORT_PATH,
            "tier": tier,
            # Without a product the whole manifest; with one, that product's subset.
            "manifest_fingerprint": (
                _manifest_fingerprint()
                if product is None
                else _product_manifest_fingerprint(product)
            ),
        },
        "readiness": _public_readiness(
            manifest_readiness(private_root)
            if product is None
            else manifest_readiness(private_root, product=product)
        ),
        "private_root_configured": bool(private_root),
        "live_execution": False,
    }
    if product is not None:
        report["cohort"].update(_product_identity(product))
    allow_live = _env_flag("ACCURACY_ALLOW_LIVE")
    gate_requested = _env_flag("ACCURACY_M07_LIVE_GATE")

    if gate_requested:
        available_cases = _product_live_cases("sanitized", product)
        available_count = len(available_cases)
        baseline_path = (
            _find_baseline(output_dir, "sanitized")
            if product is None
            else _find_baseline(output_dir, "sanitized", product)
        )
        baseline = None
        if baseline_path:
            try:
                baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                baseline = None

        reasons: list[str] = []
        api_key = os.getenv("GEMINI_API_KEY")
        if not allow_live:
            reasons.append("live_authorization_required")
        if not _env_flag("ACCURACY_M07_REPEAT_AUTHORIZED"):
            reasons.append("repeat_authorization_required")
        if not api_key:
            reasons.append("gemini_api_key_required")
        if tier != "sanitized":
            reasons.append("sanitized_tier_required")
        try:
            max_cases = int(os.getenv("ACCURACY_MAX_CASES", ""))
        except (TypeError, ValueError):
            max_cases = -1
        if available_count <= 0 or max_cases != available_count:
            reasons.append("complete_sanitized_cohort_required")
        try:
            repeat_count = int(os.getenv("ACCURACY_M07_REPEAT_COUNT", ""))
        except (TypeError, ValueError):
            repeat_count = -1
        if repeat_count != M07_REPEAT_COUNT:
            reasons.append("repeat_count_must_be_three")
        try:
            authorized_cap = float(os.getenv("ACCURACY_MAX_PROVIDER_COST_USD", ""))
        except (TypeError, ValueError):
            authorized_cap = 0.0
        if not math.isfinite(authorized_cap) or authorized_cap <= 0:
            reasons.append("positive_provider_cost_cap_required")
            authorized_cap = 0.0
        if baseline is None:
            reasons.append("baseline_unavailable")
        else:
            baseline_cohort = baseline.get("cohort") or {}
            if baseline.get("tier") != "sanitized":
                reasons.append("baseline_tier_mismatch")
            if (
                baseline_cohort.get("manifest_fingerprint")
                != report["cohort"]["manifest_fingerprint"]
            ):
                reasons.append("cohort_fingerprint_mismatch")
            baseline_metrics = baseline.get("metrics") or {}
            if (
                baseline_metrics.get("complete_case_set") is not True
                or baseline_metrics.get("case_count") != available_count
            ):
                reasons.append("baseline_cohort_incomplete")
            if _semantic_contract_changed(baseline.get("contract") or {}, report["contract"]):
                reasons.append("semantic_contract_changed")
            baseline_p95 = baseline_metrics.get("p95_duration_ms")
            if not isinstance(baseline_p95, (int, float)) or isinstance(baseline_p95, bool):
                reasons.append("latency_baseline_unavailable")

        def blocked_gate() -> dict[str, Any]:
            baseline_contract = (baseline or {}).get("contract") or {}
            return {
                "protocol_id": M07_PROTOCOL_ID,
                "protocol_version": M07_PROTOCOL_VERSION,
                "repeat_count": M07_REPEAT_COUNT,
                "diagnostic": {
                    "protocol_version": M07_DIAGNOSTIC_PROTOCOL_VERSION,
                },
                "cohort": {
                    "manifest_fingerprint": report["cohort"]["manifest_fingerprint"],
                    "case_count": available_count,
                },
                "baseline": {
                    "semantic_contract_changed": _semantic_contract_changed(
                        baseline_contract, report["contract"]
                    ),
                    "cache_identity_changed": _cache_identity_changed(
                        baseline_contract, report["contract"]
                    ),
                    "inherited_critical_parity": False,
                },
                "samples": [],
                "latency": {
                    "cold": {
                        "p95_duration_ms_samples": [],
                        "median_p95_duration_ms": None,
                    },
                    "warm": {
                        "p95_duration_ms_samples": [],
                        "median_p95_duration_ms": None,
                    },
                },
                "quality": {"passed": False, "regressions": []},
                "decision": {
                    "passed": False,
                    "reasons": list(dict.fromkeys(reasons)),
                },
                "provider_cost": {
                    "authorized_cap_usd": round(authorized_cap, 6),
                    "aggregate_spent_usd": 0.0,
                },
            }

        if reasons:
            report["m07_live_gate"] = blocked_gate()
            _persist_report(report, output_dir)
            print(json.dumps(report, indent=2))
            return 1

        # Preflight and authorization have passed; this report now describes a
        # live provider-backed diagnostic execution.
        report["live_execution"] = True
        gate_kwargs: dict[str, Any] = {}
        if product is not None:
            gate_kwargs["runner"] = functools.partial(_run_live_cases, product=product)
        gate, current_metrics = _run_m07_gate(
            current_report=report,
            baseline=baseline,
            api_key=api_key,
            max_cases=max_cases,
            authorized_cap_usd=authorized_cap,
            tier=tier,
            steps_lookup=_durable_run_steps,
            **gate_kwargs,
        )
        report["m07_live_gate"] = gate
        if current_metrics is not None:
            public_metrics = dict(current_metrics)
            public_metrics.pop("cost_cap_reached", None)
            public_metrics.pop("diagnostic_stage_aggregates", None)
            report["metrics"] = _public_live_metrics(public_metrics)
        _persist_report(report, output_dir)
        print(json.dumps(report, indent=2))
        return 0 if gate["decision"]["passed"] else 1

    if tier == "release" and not report["readiness"]["release_ready"]:
        report["blocked_reason"] = "sanitized_release_corpus_incomplete"
    elif allow_live:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise SystemExit("GEMINI_API_KEY is required when ACCURACY_ALLOW_LIVE is enabled")
        try:
            max_provider_cost_usd = float(os.getenv("ACCURACY_MAX_PROVIDER_COST_USD", ""))
        except (TypeError, ValueError):
            max_provider_cost_usd = 0.0
        if not math.isfinite(max_provider_cost_usd) or max_provider_cost_usd <= 0:
            raise SystemExit(
                "ACCURACY_MAX_PROVIDER_COST_USD must be a positive finite "
                "number when ACCURACY_ALLOW_LIVE is enabled"
            )
        default_max_cases = _default_max_cases(tier, product)
        max_cases = max(
            1,
            int(os.getenv("ACCURACY_MAX_CASES", str(default_max_cases))),
        )
        report["live_execution"] = True
        live_kwargs: dict[str, Any] = {}
        if product is not None:
            live_kwargs["product"] = product
        report["metrics"] = _public_live_metrics(
            _run_live_cases(
                api_key,
                max_cases,
                tier=tier,
                max_provider_cost_usd=max_provider_cost_usd,
                **live_kwargs,
            )
        )

    _persist_report(report, output_dir)
    print(json.dumps(report, indent=2))
    if tier == "release" and not report["readiness"]["release_ready"]:
        print(
            "Release evaluation is not ready: complete the approved sanitized "
            "and private holdout corpora before provider calls."
        )
        return 2
    if tier == "release" and not report.get("metrics", {}).get("complete_case_set", True):
        print("Release evaluation is incomplete: run every available release fixture.")
        return 2
    return 1 if report.get("metrics", {}).get("critical_error_count") else 0


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").lower() in {"1", "true", "yes"}

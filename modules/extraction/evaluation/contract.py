"""Frozen evaluation contract identity and metric path vocabulary."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from policyextract.contract import (
    EXTRACTION_CONTRACT_VERSION,
    EXTRACTION_MODEL,
    ROUTING_MODEL,
    THINKING_LEVEL,
    extraction_contract_fingerprint,
)

ROOT = Path(__file__).resolve().parents[3]
COHORT_PATH = "tests/accuracy_manifest.json"
DEFAULT_BASELINE_REPORT = ROOT / "tests" / "accuracy_baseline.json"
# One tracked baseline per product module, named ``<product>.json``. A product run
# compares only against its own file; DEFAULT_BASELINE_REPORT stays the baseline
# of runs without a product.
PRODUCT_BASELINE_DIR = ROOT / "tests" / "accuracy_baselines"

REPORT_SCHEMA_VERSION = 4
COHORT_AUTHORITY = "accuracy_manifest"
M07_PROTOCOL_ID = "m07_live_gate"
M07_PROTOCOL_VERSION = 1
M07_REPEAT_COUNT = 3
M07_DIAGNOSTIC_PROTOCOL_VERSION = 1
M07_DIAGNOSTIC_STAGES: tuple[str, ...] = (
    "cache_lookup",
    "gemini_context",
    "routing",
    "invocation",
    "response_parse",
    "postprocess",
    "gemini_file_cleanup",
    "assembly",
    "local_cache_save",
)
_PRODUCT_COHORT_KEYS = ("product", "product_version", "catalog_version")
_TRACKED_COHORT_KEYS = (
    "authority",
    "tier",
    "manifest_fingerprint",
    *_PRODUCT_COHORT_KEYS,
)
_TRACKED_READINESS_KEYS = (
    "schema_version",
    "sanitized_count",
    "available_sanitized_count",
    "required_release_fixture_count",
    "missing_or_invalid_fixture_count",
    "private_holdout_count",
    "required_private_holdout_count",
    "sanitized_ready",
    "private_holdout_ready",
    "release_ready",
)
_TRACKED_METRIC_KEYS = (
    "case_count",
    "passed",
    "document_accuracy",
    "compared_field_count",
    "correct_field_count",
    "field_accuracy",
    "critical_error_count",
    "warning_count",
    "disposition_counts",
    "pass_rate",
    "review_rate",
    "block_rate",
    "error_rate",
    "pass_precision",
    "silent_critical_error_count",
    "expected_dispositions",
    "available_case_count",
    "complete_case_set",
    "coverage_error_count",
    "token_totals",
    "estimated_cost",
    "p95_duration_ms",
    "critical_scalars",
    "collections",
    "coverage",
    "correction_burden",
)
METRICS_CONTRACT = {
    "critical_scalars": {"category": "policy"},
    "collections": {"category": "collection_count"},
    "coverage": {
        "metrics": ["precision", "recall"],
        "precision_scope": "exhaustive_structured",
    },
    "cost": {"field": "estimated_cost"},
    "latency": {"field": "p95_duration_ms", "aggregation": "p95"},
    "correction_burden": {
        "source": "golden_reference_proxy",
        "observed_reviewer_corrections_available": False,
    },
}
_FROZEN_METRIC_PATHS = (
    "passed",
    "document_accuracy",
    "field_accuracy",
    "critical_error_count",
    "warning_count",
    "estimated_cost",
    "p95_duration_ms",
    "critical_scalars.accuracy",
    "critical_scalars.compared_field_count",
    "critical_scalars.correct_field_count",
    "critical_scalars.critical_error_count",
    "critical_scalars.warning_count",
    "collections.accuracy",
    "collections.compared_field_count",
    "collections.correct_field_count",
    "collections.critical_error_count",
    "collections.warning_count",
    "coverage.precision",
    "coverage.recall",
    "correction_burden.mismatch_count",
    "correction_burden.critical_mismatch_count",
    "correction_burden.warning_mismatch_count",
    "correction_burden.documents_with_mismatch",
    "correction_burden.mismatches_per_document",
)
_FROZEN_QUALITY_PATHS = tuple(
    path for path in _FROZEN_METRIC_PATHS if path not in {"estimated_cost", "p95_duration_ms"}
)
_HIGHER_IS_BETTER_PATHS = {
    "passed",
    "document_accuracy",
    "field_accuracy",
    "critical_scalars.accuracy",
    "critical_scalars.correct_field_count",
    "collections.accuracy",
    "collections.correct_field_count",
    "coverage.precision",
    "coverage.recall",
}
_SEMANTIC_CONTRACT_KEYS = (
    "version",
    "routing_model",
    "extraction_model",
    "thinking_level",
    "config_fingerprint",
)


def _safe_fingerprint(*values: Any) -> str:
    payload = "|".join("" if value is None else str(value) for value in values)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _contract_identity() -> dict[str, Any]:
    from policyextract.pipeline.cache_version import CACHE_VERSION

    return {
        "version": EXTRACTION_CONTRACT_VERSION,
        "routing_model": ROUTING_MODEL,
        "extraction_model": EXTRACTION_MODEL,
        "thinking_level": THINKING_LEVEL,
        "config_fingerprint": extraction_contract_fingerprint(),
        "cache_version": CACHE_VERSION,
    }


def _report_identity(contract: dict[str, Any] | None) -> str:
    contract = contract or {}
    return _safe_fingerprint(
        contract.get("config_fingerprint"),
        contract.get("cache_version"),
    )


def _semantic_contract_changed(
    baseline_contract: dict[str, Any] | None,
    current_contract: dict[str, Any] | None,
) -> bool:
    baseline_contract = baseline_contract or {}
    current_contract = current_contract or {}
    return any(
        baseline_contract.get(key) != current_contract.get(key) for key in _SEMANTIC_CONTRACT_KEYS
    )


def _cache_identity_changed(
    baseline_contract: dict[str, Any] | None,
    current_contract: dict[str, Any] | None,
) -> bool:
    baseline_contract = baseline_contract or {}
    current_contract = current_contract or {}
    return baseline_contract.get("cache_version") != current_contract.get("cache_version")


def _manifest_fingerprint() -> str:
    path = ROOT / COHORT_PATH
    try:
        content = path.read_bytes()
    except OSError:
        content = b""
    return hashlib.sha256(content).hexdigest()[:16]


def _product_manifest_fingerprint(product: str) -> str:
    """Fingerprint of one product's cohort: its subset of the manifest.

    The subset is the manifest's settings (schema version and required counts,
    which apply to every product) and the fixtures declaring ``product`` as their
    ``policy_type``, the rows a ``--product`` run evaluates, in manifest order. A
    fixture of another product does not change it, so it cannot trip this
    product's M07 cohort check. Runs without a product keep the whole-file
    ``_manifest_fingerprint``. A manifest that cannot be read or parsed falls back
    to the whole-file fingerprint.
    """
    import accuracy_harness  # pyright: ignore[reportMissingImports]

    try:
        manifest = accuracy_harness.load_accuracy_manifest()
    except (OSError, ValueError):
        return _manifest_fingerprint()
    subset = {key: value for key, value in manifest.items() if key != "fixtures"}
    subset["fixtures"] = accuracy_harness.fixtures_for_product(
        list(manifest.get("fixtures") or []), product
    )
    content = json.dumps(
        {"product": product, "manifest": subset},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]


def evaluable_products() -> tuple[str, ...]:
    """Product ids ``--product`` accepts: the registered (enabled) product modules."""
    from policyextract.products.product_profiles import registered_product_types

    return tuple(registered_product_types())


def _product_identity(product: str) -> dict[str, str]:
    """``(product, product_version, catalog_version)`` that keys a product baseline."""
    from policyextract.registry import default_registry

    registry = default_registry()
    manifest = registry.manifest(product)
    if manifest is None or manifest.status != "enabled":
        raise ValueError(f"{product!r} is not a registered product module")
    return {
        "product": product,
        "product_version": manifest.version,
        "catalog_version": registry.catalog_version,
    }


def product_baseline_report(product: str) -> Path:
    return PRODUCT_BASELINE_DIR / f"{product}.json"

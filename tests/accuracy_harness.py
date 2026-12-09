"""Shared, no-provider helpers for live extraction evaluation discovery."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parent
MANIFEST_PATH = ROOT / "accuracy_manifest.json"
_REQUIRED_FIXTURE_FIELDS = (
    "id",
    "tier",
    "carrier",
    "document_type",
    "policy_type",
    "scanned",
    "compare_mode",
    "golden_path",
    "pdf_path",
)


def load_accuracy_manifest() -> dict:
    with MANIFEST_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def _resolve_manifest_path(value: str | None) -> Path | None:
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        path = REPO_ROOT / path
    return path


def _duplicate_counts(fixtures: list[dict], field: str) -> Counter:
    values = []
    for fixture in fixtures:
        value = fixture.get(field)
        if value is not None and value != "":
            values.append(str(value))
    return Counter(values)


def _resolved_path_counts(fixtures: list[dict], field: str) -> Counter:
    values = []
    for fixture in fixtures:
        path = _resolve_manifest_path(fixture.get(field))
        if path is not None:
            values.append(str(path.resolve()).casefold())
    return Counter(values)


def fixture_inventory(manifest: dict | None = None) -> list[dict[str, Any]]:
    """Return source-safe availability and metadata checks for declared fixtures."""
    manifest = manifest or load_accuracy_manifest()
    fixtures = list(manifest.get("fixtures") or [])
    duplicate_ids = _duplicate_counts(fixtures, "id")
    duplicate_goldens = _resolved_path_counts(fixtures, "golden_path")
    duplicate_pdfs = _resolved_path_counts(fixtures, "pdf_path")
    inventory = []

    for fixture in fixtures:
        fixture_id = str(fixture.get("id") or "")
        golden_path = _resolve_manifest_path(fixture.get("golden_path"))
        pdf_path = _resolve_manifest_path(fixture.get("pdf_path"))
        issues = []

        for field in _REQUIRED_FIXTURE_FIELDS:
            if field not in fixture or fixture.get(field) is None or fixture.get(field) == "":
                issues.append(f"missing_field:{field}")
        if "scanned" in fixture and not isinstance(fixture.get("scanned"), bool):
            issues.append("invalid_field:scanned")
        if fixture.get("compare_mode") not in {None, "structured", "flat"}:
            issues.append("invalid_field:compare_mode")
        if fixture_id and duplicate_ids[fixture_id] > 1:
            issues.append("duplicate_id")
        golden_key = str(golden_path.resolve()).casefold() if golden_path else None
        if golden_key and duplicate_goldens[golden_key] > 1:
            issues.append("duplicate_golden_path")
        pdf_key = str(pdf_path.resolve()).casefold() if pdf_path else None
        if pdf_key and duplicate_pdfs[pdf_key] > 1:
            issues.append("duplicate_pdf_path")

        if golden_path is not None and not golden_path.is_file():
            issues.append("golden_file_missing")
        if pdf_path is not None and not pdf_path.is_file():
            issues.append("pdf_file_missing")

        if golden_path is not None and golden_path.is_file():
            try:
                golden = json.loads(golden_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                issues.append("golden_invalid_json")
            else:
                meta = golden.get("_meta") or {}
                for field in ("carrier", "document_type", "policy_type"):
                    declared = fixture.get(field)
                    actual = meta.get(field)
                    if declared is not None and declared != actual:
                        issues.append(f"metadata_mismatch:{field}")
                declared_mode = fixture.get("compare_mode")
                actual_mode = meta.get("compare_mode")
                if actual_mode not in {"structured", "flat"}:
                    actual_mode = "structured" if golden.get("coverages") else "flat"
                if declared_mode is not None and declared_mode != actual_mode:
                    issues.append("metadata_mismatch:compare_mode")

        inventory.append(
            {
                "id": fixture_id,
                "tier": fixture.get("tier"),
                "carrier": fixture.get("carrier"),
                "document_type": fixture.get("document_type"),
                "policy_type": fixture.get("policy_type"),
                "scanned": fixture.get("scanned"),
                "compare_mode": fixture.get("compare_mode"),
                "golden_path": fixture.get("golden_path"),
                "pdf_path": fixture.get("pdf_path"),
                "available": not issues,
                "issues": issues,
            }
        )
    return inventory


def golden_policy_type(golden: Any) -> str | None:
    """Return the ``_meta.policy_type`` a golden declares, else None."""
    if not isinstance(golden, dict):
        return None
    meta = golden.get("_meta")
    if not isinstance(meta, dict):
        return None
    value = meta.get("policy_type")
    return value if isinstance(value, str) and value else None


def _private_fixture_count(private_root: str | Path | None, product: str | None = None) -> int:
    """Count private holdout pairs; with ``product``, only goldens of that product.

    The private corpus has no manifest, so a golden belongs to a product through
    its ``_meta.policy_type``; a golden without one counts for no product.
    """
    if not private_root:
        return 0
    root = Path(private_root)
    if not root.exists():
        return 0

    count = 0
    for golden_path in root.rglob("*.json"):
        if golden_path.name == "ontology_golden.json":
            continue
        pdf_path = golden_path.with_suffix(".pdf")
        if not pdf_path.is_file():
            continue
        try:
            golden = json.loads(golden_path.read_text(encoding="utf-8"))
            if not isinstance(golden, dict):
                continue
            with pdf_path.open("rb") as handle:
                pdf_magic = handle.read(5)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if pdf_magic != b"%PDF-":
            continue
        if product is not None and golden_policy_type(golden) != product:
            continue
        count += 1
    return count


def fixtures_for_product(
    inventory: list[dict[str, Any]], product: str | None
) -> list[dict[str, Any]]:
    """Keep the inventory rows whose declared ``policy_type`` is ``product``.

    ``None`` keeps every row. Inventory checks (duplicates in particular) are
    computed over the whole manifest before this filter.
    """
    if product is None:
        return list(inventory)
    return [row for row in inventory if row.get("policy_type") == product]


def manifest_readiness(private_root: str | Path | None = None, product: str | None = None) -> dict:
    """Readiness of the evaluation corpora, optionally for one product only.

    With ``product``, only sanitized fixtures declaring that ``policy_type`` and
    private goldens whose ``_meta.policy_type`` is that product are counted. The
    required counts are the manifest's global ones, applied to the product.
    """
    manifest = load_accuracy_manifest()
    inventory = fixtures_for_product(fixture_inventory(manifest), product)
    sanitized = [row for row in inventory if row.get("tier") == "sanitized"]
    available_sanitized = [row for row in sanitized if row["available"]]
    required_release = int(manifest.get("required_release_fixture_count") or 0)
    required_private = int(manifest.get("required_private_holdout_count") or 0)
    private_count = _private_fixture_count(private_root, product)
    sanitized_ready = len(sanitized) >= required_release and len(available_sanitized) == len(
        sanitized
    )
    private_holdout_ready = private_count >= required_private
    return {
        "schema_version": int(manifest.get("schema_version") or 0),
        "sanitized_count": len(sanitized),
        "available_sanitized_count": len(available_sanitized),
        "required_release_fixture_count": required_release,
        "missing_or_invalid_fixture_ids": [
            row["id"] or "<missing-id>" for row in sanitized if not row["available"]
        ],
        "private_holdout_count": private_count,
        "required_private_holdout_count": required_private,
        "sanitized_ready": sanitized_ready,
        "private_holdout_ready": private_holdout_ready,
        "release_ready": sanitized_ready and private_holdout_ready,
        "fixtures": inventory,
    }

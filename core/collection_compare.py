"""Shared collection row signatures for history compare and diff display."""

from __future__ import annotations

from typing import Any

from utils.text_utils import normalize_string


def _sig_string(value: Any) -> str:
    normalized = normalize_string(value)
    return "" if normalized is None else str(normalized)


def sig_bool(value: Any) -> str:
    """Canonical bool for collection multiset comparison: '' = not excluded."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else ""
    if isinstance(value, (int, float)):
        return "1" if value else ""
    text = str(value).strip().lower()
    if not text or text in {"none", "null", "nan", "false", "0", "no"}:
        return ""
    if text in {"true", "1", "yes"}:
        return "1"
    return ""


def driver_record_from_row(driver: Any) -> dict[str, Any]:
    """Stable driver dict for diff display."""
    if isinstance(driver, dict):
        return {
            "full_name": driver.get("full_name"),
            "license_number": driver.get("license_number"),
            "is_excluded": bool(driver.get("is_excluded") or False),
        }
    return {
        "full_name": getattr(driver, "full_name", None),
        "license_number": getattr(driver, "license_number", None),
        "is_excluded": bool(getattr(driver, "is_excluded", False) or False),
    }


def normalize_driver_record(driver: dict) -> dict:
    """Coerce driver dict defaults before compare/save."""
    full_name = driver.get("full_name")
    license_number = driver.get("license_number")
    return {
        **driver,
        "full_name": str(full_name).strip() if full_name is not None else full_name,
        "license_number": (
            str(license_number).strip() if license_number is not None else license_number
        ),
        "is_excluded": bool(driver.get("is_excluded") or False),
    }


def driver_compare_sig(driver: Any) -> tuple[str, str, str]:
    """Normalized driver signature for multiset comparison."""
    record = driver_record_from_row(driver)
    return (
        _sig_string(record.get("full_name")),
        _sig_string(record.get("license_number")),
        sig_bool(record.get("is_excluded")),
    )


def policy_collection_payload(policy: Any) -> dict[str, list[dict[str, Any]]]:
    """Snapshot policy collections for diff preview display."""
    return {
        "drivers": [driver_record_from_row(row) for row in (getattr(policy, "drivers", None) or [])],
    }

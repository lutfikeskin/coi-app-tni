"""Premium provenance helpers shared by extraction, manual edit, and Bitrix sync.

parse_premium_parts lives in policyextract._util.premium and is re-exported here
for compatibility. Remove in Milestone 9 of the extraction library ExecPlan.
"""

from __future__ import annotations

from datetime import datetime

from policyextract._util.premium import parse_premium_parts

__all__ = [
    "PREMIUM_SOURCE_BITRIX",
    "PREMIUM_SOURCE_EXTRACTION",
    "PREMIUM_SOURCE_LEGACY",
    "PREMIUM_SOURCE_MANUAL",
    "PROTECTED_PREMIUM_SOURCES",
    "apply_extraction_premium_metadata",
    "parse_premium_parts",
    "should_apply_bitrix_premium",
    "utcnow",
]

PREMIUM_SOURCE_EXTRACTION = "extraction"
PREMIUM_SOURCE_MANUAL = "manual"
PREMIUM_SOURCE_BITRIX = "bitrix"
PREMIUM_SOURCE_LEGACY = "legacy"

PROTECTED_PREMIUM_SOURCES = frozenset(
    {PREMIUM_SOURCE_EXTRACTION, PREMIUM_SOURCE_MANUAL, PREMIUM_SOURCE_LEGACY}
)


def apply_extraction_premium_metadata(policy_data: dict) -> None:
    """Set structured premium metadata when extraction includes a premium value."""
    premium = str(policy_data.get("premium") or "").strip()
    if not premium:
        return
    if not policy_data.get("premium_source"):
        policy_data["premium_source"] = PREMIUM_SOURCE_EXTRACTION
    if not policy_data.get("premium_amount"):
        amount, currency = parse_premium_parts(premium)
        policy_data["premium_amount"] = amount
        policy_data["premium_currency"] = currency


def should_apply_bitrix_premium(policy) -> bool:
    """Return True when Bitrix may overwrite the policy premium field."""
    if not str(getattr(policy, "premium", "") or "").strip():
        return True
    return str(getattr(policy, "premium_source", "") or "") == PREMIUM_SOURCE_BITRIX


def utcnow() -> datetime:
    return datetime.utcnow()

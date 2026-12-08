"""Unified presentation formatters for coverage limits and currency amounts."""

from __future__ import annotations

import re
from typing import Any

from policyextract.ontology.registry import COVERAGE_REGISTRY, format_liability_limit


def coverage_display_order(values: dict[str, str]) -> tuple[int, str]:
    code = values.get("coverage_code", "").strip().upper()
    vin = values.get("vehicle_vin", "").strip().upper()
    family = COVERAGE_REGISTRY.get(code, {}).get("family")
    if vin or family == "physical_damage":
        return (3, vin)
    return (0 if code.startswith("AUTO_LIAB") else 1 if code.startswith("UIM") else 2, "")


def format_currency(amount: float | None, *, include_dollar: bool = True) -> str:
    """Format a whole-dollar amount as US currency, e.g. $1,000,000."""
    if amount is None:
        return ""
    try:
        value = int(amount)
    except (TypeError, ValueError):
        return ""
    if value < 0:
        return ""
    text = f"{value:,}"
    return f"${text}" if include_dollar else text


def format_deductible(amount: float | None) -> str:
    """Format a deductible amount with dollar sign and commas."""
    if amount is None:
        return ""
    return format_currency(amount)


def format_limit_shorthand(amount: float | None) -> str:
    """Format a limit with $ and K/M suffix when cleanly divisible."""
    if amount is None:
        return ""
    try:
        value = int(amount)
    except (TypeError, ValueError):
        return ""
    if value < 0:
        return ""
    if value >= 1_000_000:
        millions = value / 1_000_000
        if millions == int(millions):
            return f"${int(millions)}M"
        text = f"{millions:.1f}".rstrip("0").rstrip(".")
        return f"${text}M"
    if value >= 1_000 and value % 1_000 == 0:
        return f"${value // 1_000}K"
    return format_currency(value)


def _coverage_field(coverage: Any, name: str) -> Any:
    if isinstance(coverage, dict):
        limits = coverage.get("limits") or {}
        if name in limits:
            return limits.get(name)
        return coverage.get(name)
    return getattr(coverage, name, None)


def format_coverage_limit(coverage: Any) -> str:
    """Format a single coverage row for display (CSL, split, per-occ, legacy)."""
    if coverage is None:
        return "N/A"

    csl = _coverage_field(coverage, "combined_single_limit")
    per_occ = _coverage_field(coverage, "per_occurrence")
    per_person = _coverage_field(coverage, "per_person")
    per_accident = _coverage_field(coverage, "per_accident")
    legacy_pp = _coverage_field(coverage, "limit_per_person")
    legacy_pa = _coverage_field(coverage, "limit_per_accident")
    legacy_pd = _coverage_field(coverage, "limit_property_damage")

    descriptor = None
    if isinstance(coverage, dict):
        descriptor = coverage.get("limit_descriptor")
    else:
        descriptor = getattr(coverage, "limit_descriptor", None)
    if descriptor and str(descriptor).strip().lower() in ("included", "statutory"):
        return str(descriptor).strip().title() if descriptor else "Included"

    if csl:
        return f"{format_currency(csl)} CSL"
    if per_occ:
        return f"{format_currency(per_occ)} Per Occ"
    if per_person and per_accident:
        return f"{format_limit_shorthand(per_person)}/{format_limit_shorthand(per_accident)}"
    if per_accident:
        return format_currency(per_accident)
    if legacy_pp and legacy_pa:
        return f"{format_currency(legacy_pp)}/{format_currency(legacy_pa)} (legacy)"
    if legacy_pp:
        return f"{format_currency(legacy_pp)} per person (legacy)"
    if legacy_pd:
        return f"{format_currency(legacy_pd)} PD (legacy)"
    return "N/A"


def format_liability_summary(structured_data: dict | None) -> str | None:
    """Format structured auto/GL liability data with dollar signs."""
    if not structured_data:
        return None
    raw = format_liability_limit(structured_data)
    if not raw:
        return None
    if structured_data.get("type") == "csl":
        return f"{format_currency(structured_data['value'])} CSL"
    if structured_data.get("type") == "per_occurrence":
        return f"{format_currency(structured_data['value'])} Occ"
    if structured_data.get("type") == "aggregate":
        return f"{format_currency(structured_data['value'])} Agg"
    if structured_data.get("type") == "split":
        parts = []
        for key in ("bi_person", "bi_accident", "pd_accident"):
            val = structured_data.get(key)
            if val is not None:
                parts.append(format_limit_shorthand(val))
        return "/".join(parts) if parts else None
    return raw


def format_um_uim_summary(text: str | None) -> str | None:
    """Normalize UM/UIM summary text; add $ to bare CSL amounts when needed."""
    if not text:
        return None
    stripped = text.strip()
    if stripped.startswith("$") or "/" in stripped and "CSL" not in stripped:
        return stripped
    if "CSL" in stripped.upper():
        parts = stripped.split()
        if parts and parts[0].replace(",", "").isdigit():
            return f"{format_currency(int(parts[0].replace(',', '')))} CSL"
    return stripped


def format_limit_for_pdf(value: Any) -> str:
    """Normalize limit text for ACORD PDF fields (preserves K/M/B suffix tokens)."""
    if value is None:
        return ""
    text = str(value).strip()
    if not text or text.lower() in {"null", "none", "n/a", "nan", "-"}:
        return ""
    shorthand = re.search(r"\$?\s*([\d,]+(?:\.\d+)?)\s*([KMBkmb])\b", text)
    if shorthand:
        num = shorthand.group(1).replace(",", "")
        suffix = shorthand.group(2).upper()
        return f"${num}{suffix}"
    token = re.search(r"\$?\s*([\d,]+(?:\.\d+)?)", text)
    if token:
        digits = re.sub(r"[^0-9]", "", token.group(1))
        if digits:
            return f"${int(digits):,}"
    digits = re.sub(r"[^0-9]", "", text)
    if digits:
        return f"${int(digits):,}"
    return text


def format_med_pay_display(amount: int | None, descriptor: str | None = None) -> str | None:
    if descriptor and str(descriptor).strip().lower() in ("included", "statutory"):
        return str(descriptor).strip().title()
    if amount is not None:
        return format_currency(amount)
    return None

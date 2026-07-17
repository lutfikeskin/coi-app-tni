"""Shared COI coverage override helpers (web + Streamlit).

GL preset expansion, Lienholder cargo disable, and reefer gating live here —
never in web routes or presenters.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from core.display_format import format_limit_for_pdf
from core.policy_limits import format_policy_limits, resolve_policy_limits
from modules.coi.constants import (
    GL_CUSTOM_FIELD_SPECS,
    GL_FIRE_DEFAULT,
    GL_LIMITS_DEFAULT,
    GL_LIMITS_OPTION_1M,
    GL_LIMITS_OPTION_2M,
    GL_LIMITS_OPTIONS,
    GL_MED_DEFAULT,
    GL_OCCURRENCE_PRESET,
    GL_PRESET_AGGREGATE,
)


# Full Streamlit-parity options including Custom (Wave 4 Increment 6).
WEB_GL_LIMITS_OPTIONS = GL_LIMITS_OPTIONS


def clean_coi_limit_text(value: Any) -> str:
    text = str(value or "").replace("\u200b", "").strip()
    if text.lower() in {"", "null", "none", "n/a", "nan", "-"}:
        return ""
    return text


def has_meaningful_limit(value: Any) -> bool:
    text = clean_coi_limit_text(value)
    return bool(text and re.search(r"\d", text))


def coverage_include_default(policy_flag: Any, limit_value: Any) -> bool:
    """Match Streamlit checkbox default: policy flag or meaningful limit."""
    if policy_flag is True:
        return True
    if policy_flag is False:
        return False
    return has_meaningful_limit(limit_value)


def _money_display(value: Any, default: str = "") -> str:
    text = clean_coi_limit_text(value) or default
    if not text:
        return ""
    formatted = format_limit_for_pdf(text)
    return str(formatted or text).strip()


def default_gl_limits_choice(policy) -> str:
    """Pick default Limits preset from resolved coverage limits."""
    limits = format_policy_limits(resolve_policy_limits(policy))
    parts = [
        limits.get("general_liability_limit") or "",
        limits.get("liability_limit") or "",
    ]
    blob = " ".join(parts).lower()
    compact = re.sub(r"[\s,$]", "", blob)
    if "2000000" in compact or re.search(r"\b2m\b", blob):
        return GL_LIMITS_OPTION_2M
    if "1000000" in compact or re.search(r"\b1m\b", blob):
        return GL_LIMITS_OPTION_1M
    return GL_LIMITS_DEFAULT


def default_gl_custom_values(payload: dict[str, Any] | None = None) -> dict[str, str]:
    """Streamlit-parity defaults for the six Custom GL ACORD fields."""
    data = payload or {}
    values: dict[str, str] = {}
    for _key, payload_key, _label, fallback in GL_CUSTOM_FIELD_SPECS:
        values[payload_key] = _money_display(data.get(payload_key), default=fallback) or fallback
    return values


def resolve_gl_limits(choice: str, custom_values: dict | None = None) -> dict[str, str]:
    """Map Limits preset or Custom widget values to generator payload keys."""
    if choice == "Custom":
        resolved: dict[str, str] = {"gl_limits_preset": "Custom"}
        for _key, payload_key, _label, _default in GL_CUSTOM_FIELD_SPECS:
            resolved[payload_key] = str((custom_values or {}).get(payload_key, "") or "")
        return resolved
    if choice not in GL_PRESET_AGGREGATE:
        choice = GL_LIMITS_DEFAULT
    agg = GL_PRESET_AGGREGATE[choice]
    return {
        "gl_limits_preset": choice,
        "gl_occurrence_limit": GL_OCCURRENCE_PRESET,
        "gl_fire_damage_limit": GL_FIRE_DEFAULT,
        "gl_med_exp_limit": GL_MED_DEFAULT,
        "gl_personal_adv_limit": GL_OCCURRENCE_PRESET,
        "gl_general_aggregate": agg,
        "gl_products_aggregate": agg,
    }


def resolve_gl_limits_preset(choice: str) -> dict[str, str]:
    """Resolve $1M / $2M presets only (Custom requires gl_custom_values via resolve_gl_limits)."""
    cleaned = (choice or "").strip()
    if cleaned not in (GL_LIMITS_OPTION_1M, GL_LIMITS_OPTION_2M):
        cleaned = GL_LIMITS_DEFAULT
    return resolve_gl_limits(cleaned)


@dataclass(frozen=True)
class CoiCoverageFormInput:
    """Operator coverage choices from Create COI (web or Streamlit)."""

    has_general_liability: bool = False
    gl_limits_preset: str = GL_LIMITS_DEFAULT
    gl_custom_values: dict[str, str] | None = None
    has_auto_liability: bool = False
    liability_limit: str = ""
    has_cargo: bool = False
    cargo_limit: str = ""
    cargo_deductible: str = ""
    has_reefer: bool = False
    reefer_limit: str = ""
    reefer_deductible: str = ""
    comp_deductible: str = ""
    coll_deductible: str = ""


def apply_coi_coverage_overrides(
    *,
    coi_type: str,
    coverage: CoiCoverageFormInput,
    extra_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build payload overrides for build_generation_payload.

    Lienholder forces cargo/reefer off. Reefer requires cargo.
    """
    cleaned_type = (coi_type or "Certificate Holder").strip() or "Certificate Holder"
    cargo_enabled = bool(coverage.has_cargo) and cleaned_type != "Lienholder"
    reefer_enabled = bool(coverage.has_reefer) and cargo_enabled

    gl_limits: dict[str, str] = {}
    if coverage.has_general_liability:
        gl_limits = resolve_gl_limits(
            coverage.gl_limits_preset,
            coverage.gl_custom_values,
        )

    overrides: dict[str, Any] = {
        "liability_limit": coverage.liability_limit if coverage.has_auto_liability else "",
        **gl_limits,
        "cargo_limit": coverage.cargo_limit if cargo_enabled else "",
        "cargo_deductible": coverage.cargo_deductible if cargo_enabled else "",
        "reefer_limit": coverage.reefer_limit if reefer_enabled else "",
        "reefer_deductible": coverage.reefer_deductible if reefer_enabled else "",
        "comp_deductible": coverage.comp_deductible,
        "coll_deductible": coverage.coll_deductible,
        "has_general_liability": bool(coverage.has_general_liability),
        "has_auto_liability": bool(coverage.has_auto_liability),
        "has_cargo": cargo_enabled,
        "has_reefer": reefer_enabled,
        "coi_type": cleaned_type,
    }
    if extra_overrides:
        overrides.update(extra_overrides)
    return overrides


def coverage_fingerprint_fields(
    coverage: CoiCoverageFormInput,
    *,
    coi_type: str,
) -> dict[str, object]:
    """Stable subset of coverage choices for job request_json / idempotency."""
    applied = apply_coi_coverage_overrides(coi_type=coi_type, coverage=coverage)
    fingerprint: dict[str, object] = {
        "has_general_liability": applied["has_general_liability"],
        "gl_limits_preset": applied.get("gl_limits_preset") or "",
        "has_auto_liability": applied["has_auto_liability"],
        "liability_limit": applied.get("liability_limit") or "",
        "has_cargo": applied["has_cargo"],
        "cargo_limit": applied.get("cargo_limit") or "",
        "cargo_deductible": applied.get("cargo_deductible") or "",
        "has_reefer": applied["has_reefer"],
        "reefer_limit": applied.get("reefer_limit") or "",
        "reefer_deductible": applied.get("reefer_deductible") or "",
        "comp_deductible": applied.get("comp_deductible") or "",
        "coll_deductible": applied.get("coll_deductible") or "",
    }
    for _key, payload_key, _label, _default in GL_CUSTOM_FIELD_SPECS:
        fingerprint[payload_key] = applied.get(payload_key) or ""
    return fingerprint

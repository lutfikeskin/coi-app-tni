"""Shared COI coverage override helpers for Create COI.

GL preset expansion, Lienholder cargo disable, and reefer gating live here —
never in web routes or presenters.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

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
from policyextract.ontology.display import format_limit_for_pdf
from policyextract.ontology.limits import format_policy_limits, resolve_policy_limits

# Full option set, including Custom.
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
    """Default checkbox state: require an actual extracted limit."""
    if policy_flag is False:
        return False
    return has_meaningful_limit(limit_value)


def _money_display(value: Any, default: str = "") -> str:
    text = clean_coi_limit_text(value) or default
    if not text:
        return ""
    formatted = format_limit_for_pdf(text)
    return str(formatted or text).strip()


def _gl_limit_amounts(text: Any) -> set[int]:
    """Extract exact integer dollar amounts from a GL limit string."""
    cleaned = clean_coi_limit_text(text).lower()
    if not cleaned:
        return set()
    amounts: set[int] = set()
    for match in re.finditer(r"\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(m\b|k\b)?", cleaned):
        raw = match.group(1).replace(",", "")
        try:
            value = float(raw)
        except ValueError:
            continue
        suffix = match.group(2)
        if suffix == "m":
            value *= 1_000_000
        elif suffix == "k":
            value *= 1_000
        if value.is_integer():
            amounts.add(int(value))
    return amounts


def default_gl_limits_choice(policy) -> str:
    """Pick default Limits preset from resolved GL coverage limits only."""
    limits = format_policy_limits(resolve_policy_limits(policy))
    amounts: set[int] = set()
    for key in ("gl_general_aggregate", "general_liability_limit", "gl_occurrence_limit"):
        amounts.update(_gl_limit_amounts(limits.get(key)))
    if 2_000_000 in amounts:
        return GL_LIMITS_OPTION_2M
    if 1_000_000 in amounts:
        return GL_LIMITS_OPTION_1M
    return GL_LIMITS_DEFAULT


def default_gl_custom_values(payload: dict[str, Any] | None = None) -> dict[str, str]:
    """Defaults for the six Custom GL ACORD fields."""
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
    """Operator coverage choices from Create COI."""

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
    has_non_trucking_liability: bool | None = None
    non_trucking_liability_limit: str = ""
    non_trucking_liability_label: str = ""
    ntl_source: str = ""
    gl_source: str = ""
    include_physical_damage: bool = False

    @property
    def source_keys(self) -> dict[str, str]:
        return {
            kind: key for kind, key in (("gl", self.gl_source), ("ntl", self.ntl_source)) if key
        }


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
    if coverage.has_non_trucking_liability is not None:
        overrides["has_non_trucking_liability"] = bool(coverage.has_non_trucking_liability)
        overrides["non_trucking_liability_limit"] = (
            coverage.non_trucking_liability_limit if coverage.has_non_trucking_liability else ""
        )
        if coverage.non_trucking_liability_label:
            overrides["non_trucking_liability_label"] = coverage.non_trucking_liability_label
    if extra_overrides:
        overrides.update(extra_overrides)
    return overrides


def coverage_fingerprint_fields(
    coverage: CoiCoverageFormInput,
    *,
    coi_type: str,
    resolved_payload: Mapping[str, Any] | None = None,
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
    if coverage.source_keys:
        fingerprint["coverage_sources"] = coverage.source_keys
        # Snapshot the limits that will print, even when the preset inputs
        # were hidden because a separate policy supplied the GL line.
        if resolved_payload and coverage.gl_source:
            fingerprint.update(has_general_liability=True, gl_limits_preset="")
            for _, key, *_ in GL_CUSTOM_FIELD_SPECS:
                fingerprint[key] = resolved_payload.get(key) or ""
        if resolved_payload and coverage.ntl_source:
            fingerprint["has_non_trucking_liability"] = True
            fingerprint["non_trucking_liability_limit"] = resolved_payload[
                "non_trucking_liability_limit"
            ]
    if coverage.include_physical_damage:
        fingerprint["include_physical_damage"] = True
    return fingerprint


def parse_bool_form(raw: str | None) -> bool:
    return str(raw or "").strip().lower() in {"1", "true", "on", "yes"}


def parse_coverage_form(
    *,
    has_general_liability: str = "",
    gl_limits_preset: str = "",
    has_auto_liability: str = "",
    liability_limit: str = "",
    has_cargo: str = "",
    cargo_limit: str = "",
    cargo_deductible: str = "",
    has_reefer: str = "",
    reefer_limit: str = "",
    reefer_deductible: str = "",
    comp_deductible: str = "",
    coll_deductible: str = "",
    gl_occurrence_limit: str = "",
    gl_fire_damage_limit: str = "",
    gl_med_exp_limit: str = "",
    gl_personal_adv_limit: str = "",
    gl_general_aggregate: str = "",
    gl_products_aggregate: str = "",
    ntl_source: str = "",
    gl_source: str = "",
    include_physical_damage: str = "",
) -> CoiCoverageFormInput:
    preset = (gl_limits_preset or "").strip() or GL_LIMITS_DEFAULT
    if preset not in WEB_GL_LIMITS_OPTIONS:
        preset = GL_LIMITS_DEFAULT
    gl_custom_values = {
        "gl_occurrence_limit": (gl_occurrence_limit or "").strip(),
        "gl_fire_damage_limit": (gl_fire_damage_limit or "").strip(),
        "gl_med_exp_limit": (gl_med_exp_limit or "").strip(),
        "gl_personal_adv_limit": (gl_personal_adv_limit or "").strip(),
        "gl_general_aggregate": (gl_general_aggregate or "").strip(),
        "gl_products_aggregate": (gl_products_aggregate or "").strip(),
    }
    return CoiCoverageFormInput(
        gl_source=gl_source.strip(),
        ntl_source=ntl_source.strip(),
        include_physical_damage=parse_bool_form(include_physical_damage),
        has_general_liability=parse_bool_form(has_general_liability),
        gl_limits_preset=preset,
        gl_custom_values=gl_custom_values,
        has_auto_liability=parse_bool_form(has_auto_liability),
        liability_limit=(liability_limit or "").strip(),
        has_cargo=parse_bool_form(has_cargo),
        cargo_limit=(cargo_limit or "").strip(),
        cargo_deductible=(cargo_deductible or "").strip(),
        has_reefer=parse_bool_form(has_reefer),
        reefer_limit=(reefer_limit or "").strip(),
        reefer_deductible=(reefer_deductible or "").strip(),
        comp_deductible=(comp_deductible or "").strip(),
        coll_deductible=(coll_deductible or "").strip(),
    )


def parse_insured_overrides(
    *,
    insured_name: str = "",
    insured_address: str = "",
    insured_city: str = "",
    insured_state_code: str = "",
    insured_zip: str = "",
    carrier_name: str = "",
    naic_number: str = "",
) -> dict[str, str]:
    raw = {
        "insured_name": insured_name,
        "insured_address": insured_address,
        "insured_city": insured_city,
        "insured_state_code": insured_state_code,
        "insured_zip": insured_zip,
        "carrier_name": carrier_name,
        "naic_number": naic_number,
    }
    return {key: (value or "").strip() for key, value in raw.items() if (value or "").strip()}


def parse_holder_overrides(
    *,
    holder_name: str = "",
    holder_address: str = "",
    holder_city: str = "",
    holder_state: str = "",
    holder_zip: str = "",
    holder_email: str = "",
) -> dict[str, str]:
    raw = {
        "name": holder_name,
        "address": holder_address,
        "city": holder_city,
        "state": holder_state,
        "zip": holder_zip,
        "email": holder_email,
    }
    return {key: (value or "").strip() for key, value in raw.items() if (value or "").strip()}


@dataclass(frozen=True)
class CoiIssueCommand:
    policy_id: int
    holder_names: tuple[str, ...]
    coverage: CoiCoverageFormInput | None = None
    insured_overrides: Mapping[str, str] | None = None
    holder_overrides: Mapping[str, str] | None = None
    desc_font_size: int = 8
    idempotency_key: str = ""
    mode: str = "single"

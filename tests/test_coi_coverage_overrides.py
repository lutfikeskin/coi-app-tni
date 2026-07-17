"""Unit tests for shared Create COI coverage override helpers."""

from __future__ import annotations

from types import SimpleNamespace

from core.application.coi_coverage_overrides import (
    GL_LIMITS_OPTION_1M,
    GL_LIMITS_OPTION_2M,
    WEB_GL_LIMITS_OPTIONS,
    CoiCoverageFormInput,
    apply_coi_coverage_overrides,
    coverage_fingerprint_fields,
    default_gl_custom_values,
    default_gl_limits_choice,
    resolve_gl_limits,
    resolve_gl_limits_preset,
)
from modules.coi.constants import GL_OCCURRENCE_PRESET


def test_web_gl_limits_options_include_custom():
    assert "Custom" in WEB_GL_LIMITS_OPTIONS
    assert GL_LIMITS_OPTION_1M in WEB_GL_LIMITS_OPTIONS
    assert GL_LIMITS_OPTION_2M in WEB_GL_LIMITS_OPTIONS


def test_resolve_gl_limits_preset_1m_and_2m():
    one = resolve_gl_limits_preset(GL_LIMITS_OPTION_1M)
    assert one["gl_limits_preset"] == GL_LIMITS_OPTION_1M
    assert one["gl_occurrence_limit"] == GL_OCCURRENCE_PRESET
    assert one["gl_general_aggregate"] == GL_LIMITS_OPTION_1M

    two = resolve_gl_limits_preset(GL_LIMITS_OPTION_2M)
    assert two["gl_general_aggregate"] == GL_LIMITS_OPTION_2M


def test_resolve_gl_limits_custom_maps_six_fields():
    custom = {
        "gl_occurrence_limit": "$750,000",
        "gl_fire_damage_limit": "$50,000",
        "gl_med_exp_limit": "$10,000",
        "gl_personal_adv_limit": "$750,000",
        "gl_general_aggregate": "$1,500,000",
        "gl_products_aggregate": "$1,500,000",
    }
    resolved = resolve_gl_limits("Custom", custom)
    assert resolved["gl_limits_preset"] == "Custom"
    assert resolved["gl_occurrence_limit"] == "$750,000"
    assert resolved["gl_products_aggregate"] == "$1,500,000"


def test_default_gl_custom_values_uses_fallbacks():
    values = default_gl_custom_values({})
    assert values["gl_occurrence_limit"]
    assert values["gl_general_aggregate"]


def test_default_gl_limits_choice_from_policy_limits(monkeypatch):
    monkeypatch.setattr(
        "core.application.coi_coverage_overrides.resolve_policy_limits",
        lambda policy: object(),
    )
    monkeypatch.setattr(
        "core.application.coi_coverage_overrides.format_policy_limits",
        lambda limits: {
            "general_liability_limit": "$2,000,000",
            "liability_limit": "",
        },
    )
    assert default_gl_limits_choice(SimpleNamespace()) == GL_LIMITS_OPTION_2M


def test_apply_coi_coverage_overrides_lienholder_forces_cargo_off():
    applied = apply_coi_coverage_overrides(
        coi_type="Lienholder",
        coverage=CoiCoverageFormInput(
            has_general_liability=True,
            gl_limits_preset=GL_LIMITS_OPTION_1M,
            has_auto_liability=True,
            liability_limit="$1,000,000",
            has_cargo=True,
            cargo_limit="$100,000",
            has_reefer=True,
            reefer_limit="$50,000",
        ),
    )
    assert applied["has_general_liability"] is True
    assert applied["has_cargo"] is False
    assert applied["has_reefer"] is False
    assert applied["cargo_limit"] == ""
    assert applied["gl_occurrence_limit"] == GL_OCCURRENCE_PRESET


def test_apply_coi_coverage_overrides_custom_gl():
    applied = apply_coi_coverage_overrides(
        coi_type="Certificate Holder",
        coverage=CoiCoverageFormInput(
            has_general_liability=True,
            gl_limits_preset="Custom",
            gl_custom_values={
                "gl_occurrence_limit": "$800,000",
                "gl_fire_damage_limit": "$90,000",
                "gl_med_exp_limit": "$7,000",
                "gl_personal_adv_limit": "$800,000",
                "gl_general_aggregate": "$1,600,000",
                "gl_products_aggregate": "$1,600,000",
            },
        ),
    )
    assert applied["gl_limits_preset"] == "Custom"
    assert applied["gl_occurrence_limit"] == "$800,000"
    assert applied["gl_general_aggregate"] == "$1,600,000"


def test_apply_coi_coverage_overrides_reefer_requires_cargo():
    applied = apply_coi_coverage_overrides(
        coi_type="Certificate Holder",
        coverage=CoiCoverageFormInput(
            has_cargo=False,
            has_reefer=True,
            reefer_limit="$50,000",
        ),
    )
    assert applied["has_reefer"] is False
    assert applied["reefer_limit"] == ""


def test_coverage_fingerprint_fields_stable():
    coverage = CoiCoverageFormInput(
        has_auto_liability=True,
        liability_limit="$1,000,000",
        has_cargo=True,
        cargo_limit="$250,000",
    )
    first = coverage_fingerprint_fields(coverage, coi_type="Certificate Holder")
    second = coverage_fingerprint_fields(coverage, coi_type="Certificate Holder")
    assert first == second
    assert first["has_auto_liability"] is True
    assert first["liability_limit"] == "$1,000,000"


def test_coverage_fingerprint_distinguishes_custom_sets():
    base = {
        "has_general_liability": True,
        "gl_limits_preset": "Custom",
        "gl_custom_values": {
            "gl_occurrence_limit": "$750,000",
            "gl_fire_damage_limit": "$50,000",
            "gl_med_exp_limit": "$10,000",
            "gl_personal_adv_limit": "$750,000",
            "gl_general_aggregate": "$1,500,000",
            "gl_products_aggregate": "$1,500,000",
        },
    }
    first = coverage_fingerprint_fields(
        CoiCoverageFormInput(**base),
        coi_type="Certificate Holder",
    )
    altered = dict(base)
    altered["gl_custom_values"] = dict(base["gl_custom_values"])
    altered["gl_custom_values"]["gl_occurrence_limit"] = "$900,000"
    second = coverage_fingerprint_fields(
        CoiCoverageFormInput(**altered),
        coi_type="Certificate Holder",
    )
    assert first != second
    assert first["gl_occurrence_limit"] == "$750,000"
    assert second["gl_occurrence_limit"] == "$900,000"

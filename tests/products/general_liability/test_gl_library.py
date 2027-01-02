"""Library-level tests for standalone Commercial General Liability (CA-12 Phase 1).

Covers:
- New catalog codes (`GL_PERSONAL_ADV_INJURY`, `GL_DAMAGE_RENTED_PREMISES`) and
  admission on both `general_liability` and `commercial_auto` (Decision #4).
- Truthful limit resolution (`resolve_policy_limits`, `format_policy_limits`)
  without fabricated defaults and without Auto MED_PAY leaking into GL.
- Standalone CGL declarations flat-limit extraction (`gl_flat_limits.py`) and
  coverage backfill (`coverage_backfill.py`).
- Multi-page CGL packet triage (`packet_triage.py`) keeping schedules/endorsements
  and skipping CG 00 01 / CG 00 02 coverage-form boilerplate.
- Canonical `product_data` -> `product_extensions` flattening in `from_payload.py`.
"""

from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

from policyextract.catalog import CATALOG_VERSION
from policyextract.model.from_payload import (
    content_from_normalized_payload,
    flatten_product_data_to_extensions,
)
from policyextract.ontology.limits import (
    apply_derived_limit_display,
    format_policy_limits,
    resolve_policy_limits,
)
from policyextract.ontology.normalization import COVERAGE_ALIAS_MAP
from policyextract.pdf.packet_triage import triage_packet_pages
from policyextract.pipeline.coverage_backfill import synthesize_missing_coverages
from policyextract.pipeline.gl_flat_limits import apply_gl_flat_repairs
from policyextract.products.product_profiles import get_product_profile
from policyextract.registry import default_registry


def test_gl_dispositions_survive_a_fresh_validation_only_process():
    script = """
import sys
import policyextract.validation as validation

for code in (
    "MISSING_GL_OCCURRENCE", "MISSING_GL_AGGREGATE", "CLAIMS_MADE_MISSING_RETRO_DATE",
    "INVALID_GL_SUBLIMIT_ORDER", "UNEXPECTED_VEHICLE_SCHEDULE", "AMBIGUOUS_GL_TRIGGER",
):
    assert validation.is_known_validation_code(code), code
    finding = validation.ValidationFinding("ERROR", code, "coverages", None, "Check coverage")
    metadata = validation.build_validation_metadata(validation.ValidationResult((finding,)))
    review = validation.derive_system_review_from_payload({"validation": metadata})
    assert review.disposition == "BLOCK" and review.reason_codes == (code,)
    assert validation.system_review_from_summary({
        "system_review_disposition": "BLOCK",
        "system_review_priority": 3,
        "system_reason_codes": [code],
    }) == review
assert "policyextract.products.product_profiles" not in sys.modules
assert "policyextract.products.general_liability.validators" not in sys.modules
"""
    subprocess.run([sys.executable, "-c", script], check=True)


def test_catalog_version_and_new_gl_codes_admitted_on_gl_and_ca():
    assert CATALOG_VERSION == "1.1.0"
    reg = default_registry()
    gl_manifest = reg.manifest("general_liability")
    ca_manifest = reg.manifest("commercial_auto")

    gl_codes = {usage.code for line in gl_manifest.lines for usage in line.coverages}
    ca_codes = {usage.code for line in ca_manifest.lines for usage in line.coverages}
    for code in ("GL_PERSONAL_ADV_INJURY", "GL_DAMAGE_RENTED_PREMISES"):
        assert code in gl_codes
        assert code in ca_codes

    assert COVERAGE_ALIAS_MAP["personal & advertising injury"] == "GL_PERSONAL_ADV_INJURY"
    assert COVERAGE_ALIAS_MAP["damage to premises rented to you"] == "GL_DAMAGE_RENTED_PREMISES"
    assert COVERAGE_ALIAS_MAP["fire damage"] == "GL_DAMAGE_RENTED_PREMISES"


def test_general_liability_profile_branches_response_schema_by_goal():
    profile = get_product_profile("general_liability")
    assert profile is not None
    assert profile.product_data_keys == ("general_liability",)

    full_schema = profile.response_schema("full_policy")
    assert "general_liability" in full_schema["properties"]
    assert "vehicles" not in full_schema["properties"]
    assert "drivers" not in full_schema["properties"]

    coi_schema = profile.response_schema("coi_summary")
    assert "policies" in coi_schema["properties"]
    assert "general_liability" not in coi_schema["properties"]

    endorsement_schema = profile.response_schema("endorsement_summary")
    assert "parent_policy_number" in endorsement_schema["properties"]
    assert "general_liability" not in endorsement_schema["properties"]


def test_resolve_policy_limits_resolves_all_six_gl_lines_truthfully():
    policy = SimpleNamespace(
        policy_type="general_liability",
        coverages=[
            {"coverage_code": "GL_OCCURRENCE", "limits": {"per_occurrence": 1_000_000}},
            {"coverage_code": "GL_AGGREGATE", "limits": {"aggregate": 2_000_000}},
            {"coverage_code": "GL_PRODUCTS_COMP_OPS", "limits": {"aggregate": 2_000_000}},
            {"coverage_code": "GL_PERSONAL_ADV_INJURY", "limits": {"per_occurrence": 1_000_000}},
            {"coverage_code": "GL_DAMAGE_RENTED_PREMISES", "limits": {"per_occurrence": 100_000}},
            {"coverage_code": "MED_PAY", "limits": {"per_person": 5_000}},
        ],
    )
    formatted = format_policy_limits(resolve_policy_limits(policy))
    assert formatted["gl_occurrence_limit"] == "$1,000,000"
    assert formatted["gl_general_aggregate"] == "$2,000,000"
    assert formatted["gl_products_completed_operations_aggregate"] == "$2,000,000"
    assert formatted["gl_personal_adv_limit"] == "$1,000,000"
    assert formatted["gl_fire_damage_limit"] == "$100,000"
    assert formatted["gl_med_exp_limit"] == "$5,000"
    assert formatted["has_general_liability"] is True


def test_resolve_policy_limits_preserves_descriptors_and_never_fabricates_or_leaks_auto_med_pay():
    gl_with_descriptors = SimpleNamespace(
        policy_type="general_liability",
        coverages=[
            {"coverage_code": "GL_OCCURRENCE", "limits": {"per_occurrence": 1_000_000}},
            {"coverage_code": "GL_PRODUCTS_COMP_OPS", "limit_descriptor": "Included"},
            {"coverage_code": "GL_PERSONAL_ADV_INJURY", "limit_descriptor": "Excluded"},
        ],
    )
    gl_formatted = format_policy_limits(resolve_policy_limits(gl_with_descriptors))
    assert gl_formatted["gl_products_completed_operations_aggregate"] == "Included"
    assert gl_formatted["gl_personal_adv_limit"] == "Excluded"
    assert gl_formatted["gl_fire_damage_limit"] == ""
    assert gl_formatted["gl_med_exp_limit"] == ""

    auto_only = SimpleNamespace(
        policy_type="commercial_auto",
        coverages=[
            {"coverage_code": "AUTO_LIAB_CSL", "limits": {"combined_single_limit": 1_000_000}},
            {"coverage_code": "MED_PAY", "limits": {"per_person": 5_000}},
        ],
    )
    auto_formatted = format_policy_limits(resolve_policy_limits(auto_only))
    assert auto_formatted["med_pay_limit"] == "$5,000"
    assert auto_formatted["gl_med_exp_limit"] == ""


def test_mixed_auto_gl_vehicle_and_unattributed_med_pay_never_leak_into_gl_med_exp():
    # 1. Mixed Commercial Auto + GL with vehicle-scoped MED_PAY (dict & ORM-style).
    mixed_vehicle_dict = SimpleNamespace(
        policy_type="commercial_auto",
        coverages=[
            {"coverage_code": "AUTO_LIAB_CSL", "limits": {"combined_single_limit": 1_000_000}},
            {"coverage_code": "GL_OCCURRENCE", "limits": {"per_occurrence": 1_000_000}},
            {
                "coverage_code": "MED_PAY",
                "limits": {"per_person": 10_000},
                "vehicle_vin": "1FUJHHDR1RL000001",
            },
        ],
    )
    mixed_vehicle_fmt = format_policy_limits(resolve_policy_limits(mixed_vehicle_dict))
    assert mixed_vehicle_fmt["med_pay_limit"] == "$10,000"
    assert mixed_vehicle_fmt["gl_med_exp_limit"] == ""

    mixed_vehicle_orm = SimpleNamespace(
        policy_type="commercial_auto",
        coverages=[
            SimpleNamespace(coverage_code="AUTO_LIAB_CSL", combined_single_limit=1_000_000),
            SimpleNamespace(coverage_code="GL_OCCURRENCE", per_occurrence=1_000_000),
            SimpleNamespace(coverage_code="MED_PAY", per_person=10_000, vehicle_id=42),
        ],
    )
    assert format_policy_limits(resolve_policy_limits(mixed_vehicle_orm))["gl_med_exp_limit"] == ""

    # 2. apply_derived_limit_display preserves repaired GL med exp ($5,000) instead of
    # overwriting it with vehicle Auto MED_PAY ($10,000).
    mixed_policy_dict = {
        "policy_type": "commercial_auto",
        "gl_med_exp_limit": "$5,000",
    }
    apply_derived_limit_display(mixed_policy_dict, mixed_vehicle_dict.coverages)
    assert mixed_policy_dict["gl_med_exp_limit"] == "$5,000"
    assert mixed_policy_dict["med_pay_limit"] == "$10,000"

    # 3. Mixed Auto + GL with unattributed policy-level MED_PAY fails closed (stays unset).
    mixed_unattributed = SimpleNamespace(
        policy_type="commercial_auto",
        coverages=[
            {"coverage_code": "AUTO_LIAB_CSL", "limits": {"combined_single_limit": 1_000_000}},
            {"coverage_code": "GL_OCCURRENCE", "limits": {"per_occurrence": 1_000_000}},
            {"coverage_code": "MED_PAY", "limits": {"per_person": 5_000}},
        ],
    )
    assert format_policy_limits(resolve_policy_limits(mixed_unattributed))["gl_med_exp_limit"] == ""

    # 4. Standalone general_liability with unattached MED_PAY resolves cleanly, while a
    # vehicle-scoped MED_PAY row is still rejected.
    standalone_gl = SimpleNamespace(
        policy_type="general_liability",
        coverages=[
            {"coverage_code": "GL_OCCURRENCE", "limits": {"per_occurrence": 1_000_000}},
            {"coverage_code": "MED_PAY", "limits": {"per_person": 5_000}},
        ],
    )
    assert (
        format_policy_limits(resolve_policy_limits(standalone_gl))["gl_med_exp_limit"] == "$5,000"
    )

    standalone_gl_vehicle_med = SimpleNamespace(
        policy_type="general_liability",
        coverages=[
            {"coverage_code": "GL_OCCURRENCE", "limits": {"per_occurrence": 1_000_000}},
            {
                "coverage_code": "MED_PAY",
                "limits": {"per_person": 10_000},
                "vehicle_vin": "1FUJHHDR1RL000001",
            },
        ],
    )
    assert (
        format_policy_limits(resolve_policy_limits(standalone_gl_vehicle_med))["gl_med_exp_limit"]
        == ""
    )


def test_gl_flat_limits_repair_and_backfill_on_standalone_cgl_declarations():
    cgl_text = "\n".join(
        [
            "COMMERCIAL GENERAL LIABILITY DECLARATIONS",
            "LIMITS OF INSURANCE",
            "Each Occurrence Limit $1,000,000",
            "General Aggregate Limit $2,000,000",
            "Products-Completed Operations Aggregate Limit $2,000,000",
            "Personal & Advertising Injury Limit $1,000,000",
            "Damage to Premises Rented to You Limit $300,000",
            "Medical Expense Limit (Any One Person) $10,000",
        ]
    )
    fake_processor = SimpleNamespace(
        get_page_count=lambda: 1,
        extract_text=lambda idxs: cgl_text if 0 in idxs else "",
    )
    final: dict[str, object] = {"policy": {}}
    apply_gl_flat_repairs(
        final, fake_processor, "general_liability", policy_data_source="full_policy"
    )
    policy = final["policy"]
    assert policy["gl_occurrence_limit"] == "$1,000,000"
    assert policy["gl_general_aggregate"] == "$2,000,000"
    assert policy["gl_products_completed_operations_aggregate"] == "$2,000,000"
    assert policy["gl_personal_adv_limit"] == "$1,000,000"
    assert policy["gl_fire_damage_limit"] == "$300,000"
    assert policy["gl_med_exp_limit"] == "$10,000"

    coverages = synthesize_missing_coverages([], policy, "general_liability")
    by_code = {row["coverage_code"]: row for row in coverages}
    assert set(by_code) == {
        "GL_OCCURRENCE",
        "GL_AGGREGATE",
        "GL_PRODUCTS_COMP_OPS",
        "GL_PERSONAL_ADV_INJURY",
        "GL_DAMAGE_RENTED_PREMISES",
        "MED_PAY",
    }
    assert by_code["GL_PERSONAL_ADV_INJURY"]["limits"]["per_occurrence"] == 1_000_000
    assert by_code["GL_DAMAGE_RENTED_PREMISES"]["limits"]["per_occurrence"] == 300_000
    assert by_code["MED_PAY"]["limits"]["per_person"] == 10_000


def test_packet_triage_keeps_cgl_schedules_and_skips_cg_00_01_boilerplate():
    pages: list[str] = [
        (
            "COMMERCIAL GENERAL LIABILITY DECLARATIONS\n"
            "Policy Number: CGL-998877\n"
            "Named Insured: Example Contractors LLC\n"
            "Effective Date: 01/01/2026 Expiration Date: 01/01/2027\n"
            "Each Occurrence Limit $1,000,000\n"
            "General Aggregate Limit $2,000,000\n"
            "Claims-Made Retroactive Date: 01/01/2020\n"
        ),
        (
            "SCHEDULE OF CLASSIFICATIONS AND PREMIUM\n"
            "Class Code 91580 - Contractors Executive Supervisors\n"
            "Location 1 - Payroll $400,000\n"
        ),
        (
            "SCHEDULE OF FORMS AND ENDORSEMENTS\n"
            "CG 00 01 04 13 Commercial General Liability Coverage Form\n"
            "CG 25 03 05 09 Designated Construction Project(s) General Aggregate Limit\n"
            "CG 20 10 Additional Insured - Owners, Lessees or Contractors\n"
            "Deductible Liability Insurance / Self-Insured Retention $2,500\n"
        ),
    ]
    # Add 12 pages of ISO CG 00 01 coverage-form boilerplate.
    for page_num in range(1, 13):
        pages.append(
            f"CG 00 01 04 13 Commercial General Liability Coverage Form Page {page_num} of 16\n"
            "SECTION I - COVERAGES\n"
            "COVERAGE A - BODILY INJURY AND PROPERTY DAMAGE LIABILITY\n"
            "COVERAGE B - PERSONAL AND ADVERTISING INJURY LIABILITY\n"
            "SECTION II - WHO IS AN INSURED\n"
            "SECTION V - DEFINITIONS\n"
            "Insurance Services Office, Inc., 2012. Various provisions in this policy restrict "
            "coverage. Read the entire policy carefully to determine rights, duties and what is "
            "and is not covered.\n"
        )

    fake_processor = SimpleNamespace(
        get_page_count=lambda: len(pages),
        document=SimpleNamespace(pages=tuple(SimpleNamespace(text=text) for text in pages)),
        extract_text=lambda idxs: "\n".join(pages[i] for i in idxs),
    )
    plan = triage_packet_pages(fake_processor, max_model_pages=10)
    assert plan.sliced is True
    assert 0 in plan.selected_indices
    assert 1 in plan.selected_indices
    assert 2 in plan.selected_indices
    assert len(plan.omitted_indices) > 0
    assert any(idx >= 3 for idx in plan.omitted_indices)


def test_flatten_product_data_to_extensions_and_content_from_normalized_payload():
    product_data = {
        "general_liability": {
            "coverage_trigger": "claims_made",
            "retroactive_date": "2020-01-01",
            "aggregate_applies_per": "project",
            "deductible_or_sir_type": "sir",
            "deductible_or_sir_amount": 5000,
            "deductible_or_sir_basis": "per_occurrence",
            "endorsements": {
                "additional_insured_ongoing_ops": True,
                "waiver_of_subrogation": True,
                "form_numbers": ["CG 20 10", "CG 24 04"],
            },
            "classifications": [
                {
                    "class_code": "91580",
                    "description": "Contractors Executive Supervisors",
                    "premium_basis": "Payroll",
                    "exposure": "250000",
                    "location_number": "1",
                }
            ],
        }
    }
    flattened = flatten_product_data_to_extensions(product_data)
    assert flattened["general_liability.coverage_trigger"] == "claims_made"
    assert flattened["general_liability.retroactive_date"] == "2020-01-01"
    assert flattened["general_liability.aggregate_applies_per"] == "project"
    assert flattened["general_liability.deductible_or_sir_type"] == "sir"
    assert flattened["general_liability.deductible_or_sir_amount"] == 5000
    assert flattened["general_liability.endorsements"]["additional_insured_ongoing_ops"] is True
    assert flattened["general_liability.endorsements"]["form_numbers"] == ["CG 20 10", "CG 24 04"]
    assert flattened["general_liability.classifications"][0]["class_code"] == "91580"

    content = content_from_normalized_payload(
        {
            "classification": {"policy_type": "general_liability"},
            "policy": {"policy_number": "CGL-100", "carrier_name": "Example Mutual"},
            "coverages": [],
            "product_data": product_data,
            "product_extensions": {
                "general_liability.aggregate_applies_per": "location",
            },
        }
    )
    assert content.product_extensions["general_liability.coverage_trigger"] == "claims_made"
    # Explicit product_extensions overrides flattened product_data cleanly.
    assert content.product_extensions["general_liability.aggregate_applies_per"] == "location"

"""General Liability full-policy prompt pieces.

``general_liability_full_policy_prompt_spec`` reads the constants below when
called so the shared prompt builder always sees this module's current values.
"""

from policyextract.prompting.prompts import FullPolicyPromptSpec

GENERAL_LIABILITY_SCOPE_BLOCK = """
    --- GENERAL LIABILITY POLICY DETAILS ---
    - Focus on Commercial General Liability declarations limits, terms, endorsements, and classifications explicitly shown.
    - Extract each GL coverage shown using the allowed registry codes:
      * GL_OCCURRENCE (Each Occurrence limit, per_occurrence)
      * GL_AGGREGATE (General Aggregate limit, aggregate)
      * GL_PRODUCTS_COMP_OPS (Products/Completed Operations Aggregate, aggregate)
      * GL_PERSONAL_ADV_INJURY (Personal & Advertising Injury limit, per_occurrence)
      * GL_DAMAGE_RENTED_PREMISES (Damage to Rented Premises / Fire Damage limit, per_occurrence)
      * MED_PAY (Medical Expense / Medical Payments limit, per_person)
    - If a coverage is explicitly printed as Excluded or Included without a dollar limit, set limit_descriptor instead of fabricating a dollar amount.
    - Populate general_liability with:
      * coverage_trigger ("occurrence", "claims_made", or "unknown") and retroactive_date when claims-made;
      * aggregate_applies_per ("policy", "project", "location", "other", or "unknown") and aggregate_applies_other_text when other;
      * deductible_or_sir_type ("deductible", "sir", "none", or "unknown"), deductible_or_sir_amount, and deductible_or_sir_basis;
      * endorsements flags (additional_insured_ongoing_ops, additional_insured_completed_ops, primary_and_noncontributory, waiver_of_subrogation, per_project_aggregate, per_location_aggregate) and listed endorsement form_numbers when clearly stated;
      * classifications (class_code, description, premium_basis, exposure, location_number) when a classification or hazard schedule is shown.
    - Do not invent missing sub-limits, endorsements, or classifications; leave unprinted values null.
    """

GENERAL_LIABILITY_CONFIDENCE_FIELDS = (
    "policy_number",
    "effective_date",
    "expiration_date",
    "premium",
    "insured_name",
    "carrier_name",
    "underwriter_name",
)

GENERAL_LIABILITY_OUTPUT_KEYS = "classification, policy, coverages, general_liability"


def general_liability_policy_scope_block() -> str:
    return GENERAL_LIABILITY_SCOPE_BLOCK


def general_liability_full_policy_prompt_spec() -> FullPolicyPromptSpec:
    return FullPolicyPromptSpec(
        scope_block=general_liability_policy_scope_block(),
        confidence_fields=GENERAL_LIABILITY_CONFIDENCE_FIELDS,
        ntl_guidance="",
        compliance_block="",
        output_keys=GENERAL_LIABILITY_OUTPUT_KEYS,
        compliance_note="",
    )

"""Personal Auto full-policy prompt pieces.

``personal_auto_full_policy_prompt_spec`` reads the constants below when it is
called, so the shared prompt builder always sees this module's current values.
Personal Auto asks for seven confidence fields, has no compliance block and no
Non-Trucking guidance, and uses the shared auto scope block unchanged.
"""

from policyextract.prompting.prompts import AUTO_POLICY_SCOPE_BLOCK, FullPolicyPromptSpec

PERSONAL_AUTO_SCOPE_BLOCK = AUTO_POLICY_SCOPE_BLOCK

PERSONAL_AUTO_CONFIDENCE_FIELDS = (
    "policy_number",
    "effective_date",
    "expiration_date",
    "premium",
    "insured_name",
    "carrier_name",
    "underwriter_name",
)

PERSONAL_AUTO_OUTPUT_KEYS = "classification, policy, coverages, vehicles, drivers"


def personal_auto_policy_scope_block() -> str:
    return PERSONAL_AUTO_SCOPE_BLOCK


def personal_auto_full_policy_prompt_spec() -> FullPolicyPromptSpec:
    return FullPolicyPromptSpec(
        scope_block=personal_auto_policy_scope_block(),
        confidence_fields=PERSONAL_AUTO_CONFIDENCE_FIELDS,
        ntl_guidance="",
        compliance_block="",
        output_keys=PERSONAL_AUTO_OUTPUT_KEYS,
        compliance_note="",
    )

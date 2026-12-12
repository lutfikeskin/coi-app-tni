"""Commercial Auto full-policy prompt scope and output contract."""

from policyextract.prompting.prompts import AUTO_POLICY_SCOPE_BLOCK, FullPolicyPromptSpec

COMMERCIAL_AUTO_SCOPE_EXTRAS = """
    - BAP: copy covered auto designation symbols to covered_auto_symbols when visible, e.g. 1,7.
    - Hired/Non-Owned: use HIRED_AUTO / NON_OWNED_AUTO; set hnoa_basis and hnoa_attached_to only when stated.
    - Copy each row's printed deductible, including schedule APD and TOWING; $0 is 0.
    - PIP/Med Pay "per person" amounts go in limits.per_person; combined_single_limit only when a CSL is printed.
    - UM/UIM with only statutory/state-minimum wording and no amount: UM_BI (UIM_BI for a separate UIM row), null limits, wording in limit_descriptor.
    - Limit wording without an amount (e.g. "Limit of liability less deductible") goes in limit_descriptor.
    - "X as Coverholder for Y": carrier_name is X, underwriter_name is Y.
    - NTL/Bobtail/Unladen: keep each occurrence and aggregate amount printed for it in its one row.
    """


def commercial_auto_policy_scope_block() -> str:
    return AUTO_POLICY_SCOPE_BLOCK + COMMERCIAL_AUTO_SCOPE_EXTRAS


# Commercial Auto's output contract: nine confidence fields, the Non-Trucking
# guidance and the compliance block. Until Milestone 3d Phase 3 these were the
# shared default spec's literals. The legacy stubs name commercial_auto as their
# schema family, so they are sent the same contract (with their own scope block)
# next to the Commercial Auto schema; an edit here reaches them too.
COMMERCIAL_AUTO_CONFIDENCE_FIELDS = (
    "policy_number",
    "effective_date",
    "expiration_date",
    "liability_limit",
    "cargo_limit",
    "premium",
    "insured_name",
    "carrier_name",
    "underwriter_name",
)
COMMERCIAL_AUTO_NTL_GUIDANCE = (
    "\n    - Separate Primary Commercial Auto Liability (AUTO_LIAB_CSL/BI/PD) from "
    "Non-Trucking/Bobtail/Unladen (NTL, BOBTAIL_LIAB, UNLADEN_LIAB; family "
    "non_trucking_liability); never map NTL/Bobtail/Unladen to AUTO_LIAB_CSL."
)
COMMERCIAL_AUTO_COMPLIANCE_BLOCK = """
    --- COMPLIANCE (optional) ---
    - If MCS-90, MC #, USDOT, or Drive Other Car (e.g. CA 99 10) is visible, set compliance and/or policy motor_carrier_id / mcs90_noted / drive_other_car_note. For multiple DOC individuals/forms, set compliance.doc_endorsements as a list of { "form_id", "named_individuals" }.
    """
COMMERCIAL_AUTO_OUTPUT_KEYS = "classification, policy, compliance, coverages, vehicles, drivers"
COMMERCIAL_AUTO_COMPLIANCE_NOTE = '\n    Use "compliance": {} if nothing applies.'


def commercial_auto_full_policy_prompt_spec() -> FullPolicyPromptSpec:
    return FullPolicyPromptSpec(
        scope_block=commercial_auto_policy_scope_block(),
        confidence_fields=COMMERCIAL_AUTO_CONFIDENCE_FIELDS,
        ntl_guidance=COMMERCIAL_AUTO_NTL_GUIDANCE,
        compliance_block=COMMERCIAL_AUTO_COMPLIANCE_BLOCK,
        output_keys=COMMERCIAL_AUTO_OUTPUT_KEYS,
        compliance_note=COMMERCIAL_AUTO_COMPLIANCE_NOTE,
    )

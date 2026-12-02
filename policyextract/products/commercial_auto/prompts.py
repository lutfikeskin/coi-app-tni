"""Commercial Auto full-policy prompt scope."""

from policyextract.prompting.prompts import (
    _DEFAULT_COMPLIANCE_BLOCK,
    _DEFAULT_COMPLIANCE_NOTE,
    _DEFAULT_CONFIDENCE_FIELDS,
    _DEFAULT_NTL_GUIDANCE,
    _DEFAULT_OUTPUT_KEYS,
    AUTO_POLICY_SCOPE_BLOCK,
    FullPolicyPromptSpec,
)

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


# Commercial Auto asks for the shared default pieces today: nine confidence fields,
# the Non-Trucking guidance and the compliance block. They are bound here, so an
# edit to a Commercial Auto value changes no other product's prompt.
COMMERCIAL_AUTO_CONFIDENCE_FIELDS = _DEFAULT_CONFIDENCE_FIELDS
COMMERCIAL_AUTO_NTL_GUIDANCE = _DEFAULT_NTL_GUIDANCE
COMMERCIAL_AUTO_COMPLIANCE_BLOCK = _DEFAULT_COMPLIANCE_BLOCK
COMMERCIAL_AUTO_OUTPUT_KEYS = _DEFAULT_OUTPUT_KEYS
COMMERCIAL_AUTO_COMPLIANCE_NOTE = _DEFAULT_COMPLIANCE_NOTE


def commercial_auto_full_policy_prompt_spec() -> FullPolicyPromptSpec:
    return FullPolicyPromptSpec(
        scope_block=commercial_auto_policy_scope_block(),
        confidence_fields=COMMERCIAL_AUTO_CONFIDENCE_FIELDS,
        ntl_guidance=COMMERCIAL_AUTO_NTL_GUIDANCE,
        compliance_block=COMMERCIAL_AUTO_COMPLIANCE_BLOCK,
        output_keys=COMMERCIAL_AUTO_OUTPUT_KEYS,
        compliance_note=COMMERCIAL_AUTO_COMPLIANCE_NOTE,
    )

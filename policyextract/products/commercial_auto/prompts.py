"""Commercial Auto full-policy prompt scope."""

from policyextract.prompting.prompts import AUTO_POLICY_SCOPE_BLOCK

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

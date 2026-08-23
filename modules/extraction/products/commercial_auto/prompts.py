"""Commercial Auto full-policy prompt scope."""

from modules.extraction.prompts import AUTO_POLICY_SCOPE_BLOCK

COMMERCIAL_AUTO_SCOPE_EXTRAS = """
    - BAP: copy covered auto designation symbols to covered_auto_symbols when visible, e.g. 1,7.
    - Hired/Non-Owned: use HIRED_AUTO / NON_OWNED_AUTO; set hnoa_basis and hnoa_attached_to only when stated.
    """


def commercial_auto_policy_scope_block() -> str:
    return AUTO_POLICY_SCOPE_BLOCK + COMMERCIAL_AUTO_SCOPE_EXTRAS

"""Prompt scope blocks of the legacy stubs.

Each legacy stub is sent its schema family's full-policy prompt with the scope
block named here; a policy type without an entry gets the shared schedule block
(``policyextract.prompting.prompts``). The texts are the ones the shared prompt
builder held before Milestone 3d Phase 3, byte for byte.
"""

_LIABILITY_SCOPE_BLOCK = """
    --- LIABILITY POLICY DETAILS ---
    - Focus on General Liability, BOP, package, or umbrella limits explicitly shown.
    - Extract vehicles/drivers only when a schedule is actually present; otherwise return empty arrays.
    - For GL: capture occurrence (GL_OCCURRENCE), aggregate (GL_AGGREGATE), products/completed operations (GL_PRODUCTS_COMP_OPS), and medical payments (MED_PAY) when visible.
    """
_MOTOR_TRUCK_CARGO_SCOPE_BLOCK = """
    --- MOTOR TRUCK CARGO DETAILS ---
    - Focus on cargo limit, cargo deductible, covered commodities, radius/territory, and scheduled vehicles when visible.
    - Capture DOT/MC/MCS-90 details only if explicitly shown.
    - Do not convert cargo endorsements into a separate auto liability policy.
    """
_UMBRELLA_SCOPE_BLOCK = """
    --- UMBRELLA / EXCESS DETAILS ---
    - Focus on umbrella/excess liability limits and underlying policy references.
    - Do not treat following-form endorsements as standalone umbrella policies unless declarations clearly say so.
    - Extract vehicles/drivers only when a schedule is actually present; otherwise return empty arrays.
    """
SCOPE_BLOCKS: dict[str, str] = {
    "general_liability": _LIABILITY_SCOPE_BLOCK,
    "bop": _LIABILITY_SCOPE_BLOCK,
    "commercial_package": _LIABILITY_SCOPE_BLOCK,
    "motor_truck_cargo": _MOTOR_TRUCK_CARGO_SCOPE_BLOCK,
    "umbrella": _UMBRELLA_SCOPE_BLOCK,
}

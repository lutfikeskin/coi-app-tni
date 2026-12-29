"""Policy-text hints of the legacy stubs, as data.

``policyextract.products.product_profiles.POLICY_LINE_HINTS`` places them in the shared hint order.
"""

from policyextract.registry.text_hints import PolicyTextHint

MOTOR_TRUCK_CARGO_HINT = PolicyTextHint(
    policy_type="motor_truck_cargo",
    phrase_groups=(("motor truck cargo", "motor carrier cargo"),),
)

COMMERCIAL_PACKAGE_HINT = PolicyTextHint(
    policy_type="commercial_package",
    phrase_groups=(("commercial package policy", "commercial package declarations"),),
)

GENERAL_LIABILITY_HINT = PolicyTextHint(
    policy_type="general_liability",
    phrase_groups=(
        (
            "general liability coverage part",
            "general liability coverage form",
            "commercial general liability",
            "cgl declarations",
        ),
    ),
)

BOP_HINT = PolicyTextHint(
    policy_type="bop",
    phrase_groups=(
        (
            "businessowners policy",
            "business owners policy",
            "businessowner policy",
            # The abbreviation only as a whole word.
            " bop ",
        ),
    ),
)

UMBRELLA_HINT = PolicyTextHint(
    policy_type="umbrella",
    phrase_groups=(
        (
            "umbrella policy",
            "umbrella liability",
            "commercial umbrella",
            "personal umbrella",
            "umbrella declarations",
            "umbrella coverage",
            "excess umbrella",
        ),
    ),
)

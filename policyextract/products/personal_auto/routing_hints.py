"""Personal Auto policy-text hints, as data.

``policyextract.products.product_profiles.POLICY_LINE_HINTS`` places them in the shared hint order:
the declaration wording right after the motor truck cargo hint, and the "your car"
wording last among the line hints. They are not profile routing hooks, which run
before every line hint and would change that order.
"""

from policyextract.registry.text_hints import PolicyTextHint

_POLICY_TYPE = "personal_auto"

PERSONAL_AUTO_DECLARATION_HINT = PolicyTextHint(
    policy_type=_POLICY_TYPE,
    phrase_groups=(("personal auto", "personal automobile", "private passenger auto"),),
)

PERSONAL_AUTO_YOUR_CAR_HINT = PolicyTextHint(
    policy_type=_POLICY_TYPE,
    phrase_groups=(("your car",), ("automobile policy", "automobile insurance")),
)

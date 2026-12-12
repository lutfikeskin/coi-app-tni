"""Policy-text hints: early-page phrases that route a document to a policy type.

A product package (or the legacy stubs) declares its hints as data; the products
layer (``policyextract.products.product_profiles.POLICY_LINE_HINTS``) puts every
package's hints in one order. Shared routing asks that order for the first hint that matches and
never names a policy type itself.

This module names no product.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class PolicyTextHint:
    """Route to ``policy_type`` when every phrase group matches the text.

    A group matches when one of its phrases occurs in the lowercased early-page
    text with one space added at each end, so a phrase written with spaces around
    it (" bop ") matches a whole word, also at the start or end of the text. A
    phrase without an outer space matches exactly where it matched in the text
    without the padding.
    """

    policy_type: str
    phrase_groups: tuple[tuple[str, ...], ...]

    def matches(self, text: str) -> bool:
        padded = f" {text} "
        return all(any(phrase in padded for phrase in group) for group in self.phrase_groups)


def first_matching_policy_type(hints: Iterable[PolicyTextHint], text: str) -> str | None:
    """The policy type of the first hint, in the given order, that matches."""
    for hint in hints:
        if hint.matches(text):
            return hint.policy_type
    return None


def hints_as_data(hints: Iterable[PolicyTextHint]) -> list[dict]:
    """The hints in order, as JSON-ready data (the cache identity hashes this)."""
    return [
        {"policy_type": hint.policy_type, "phrase_groups": [list(g) for g in hint.phrase_groups]}
        for hint in hints
    ]

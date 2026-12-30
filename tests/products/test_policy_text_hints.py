"""The policy-text hints live in the product packages (Milestone 3d Phase 3).

The early-page phrases that route a document to Personal Auto or a legacy stub
moved out of ``policyextract/routing.py`` as data. The products layer keeps the
order the shared routing module had, and the shared ``CACHE_VERSION`` hashes the
hints, because they decide which product module reads a document.
"""

from __future__ import annotations

import dataclasses

from policyextract.pipeline import cache_version
from policyextract.products import product_profiles
from policyextract.products.general_liability import routing as general_liability_hints
from policyextract.products.legacy_stubs import routing as legacy_stub_hints
from policyextract.products.personal_auto import routing_hints as personal_auto_hints
from policyextract.registry import default_registry
from policyextract.registry.text_hints import PolicyTextHint

# The order of the line hints in infer_policy_type_hint before they moved.
LEGACY_LINE_HINT_ORDER = (
    "motor_truck_cargo",
    "personal_auto",
    "commercial_package",
    "general_liability",
    "bop",
    "umbrella",
    "personal_auto",
)


def test_the_line_hints_keep_the_order_of_the_shared_routing_module():
    order = tuple(hint.policy_type for hint in product_profiles.POLICY_LINE_HINTS)
    assert order == LEGACY_LINE_HINT_ORDER


def test_each_package_declares_only_its_own_policy_types():
    registry = default_registry()
    for hint in (
        personal_auto_hints.PERSONAL_AUTO_DECLARATION_HINT,
        personal_auto_hints.PERSONAL_AUTO_YOUR_CAR_HINT,
    ):
        assert hint.policy_type == "personal_auto"
    assert general_liability_hints.GENERAL_LIABILITY_HINT.policy_type == "general_liability"
    stub_hints = [
        value for value in vars(legacy_stub_hints).values() if isinstance(value, PolicyTextHint)
    ]
    assert stub_hints
    for hint in stub_hints:
        assert registry.manifest(hint.policy_type).status == "legacy_stub", hint.policy_type
    assert set(product_profiles.POLICY_LINE_HINTS) == {
        personal_auto_hints.PERSONAL_AUTO_DECLARATION_HINT,
        personal_auto_hints.PERSONAL_AUTO_YOUR_CAR_HINT,
        general_liability_hints.GENERAL_LIABILITY_HINT,
        *stub_hints,
    }


def test_a_padded_phrase_matches_a_whole_word_only():
    hint = legacy_stub_hints.BOP_HINT
    assert hint.matches("bop")
    assert hint.matches("the bop form")
    assert not hint.matches("bopx")
    assert not hint.matches("xbop declarations")


def test_a_hint_edit_rotates_the_shared_cache_version(monkeypatch):
    before = cache_version._compute_cache_version()
    edited = dataclasses.replace(
        personal_auto_hints.PERSONAL_AUTO_DECLARATION_HINT,
        phrase_groups=(("personal auto",),),
    )
    monkeypatch.setattr(
        product_profiles,
        "POLICY_LINE_HINTS",
        (product_profiles.POLICY_LINE_HINTS[0], edited, *product_profiles.POLICY_LINE_HINTS[2:]),
    )
    phrase_edit = cache_version._compute_cache_version()
    assert phrase_edit != before
    monkeypatch.setattr(
        product_profiles,
        "POLICY_LINE_HINTS",
        tuple(reversed(product_profiles.POLICY_LINE_HINTS)),
    )
    assert cache_version._compute_cache_version() not in {before, phrase_edit}
    monkeypatch.undo()
    assert cache_version._compute_cache_version() == before

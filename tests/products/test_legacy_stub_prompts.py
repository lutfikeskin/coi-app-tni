"""The legacy stubs' prompt scope blocks live in their package (Milestone 3d Phase 3).

The shared prompt builder chose the general liability, cargo or umbrella scope
block by comparing the policy type with product ids. The blocks moved into
``policyextract.products.legacy_stubs.prompts``, keyed by stub; the scope block
each policy type gets is frozen here to its Milestone 3d Phase 2 text (SHA-256,
first 16 hex digits), so a moved, dropped or edited block fails.
"""

from __future__ import annotations

import hashlib

import pytest

from policyextract.pipeline import cache_version
from policyextract.products.legacy_stubs import prompts as stub_prompts
from policyextract.prompting import prompts
from policyextract.registry import default_registry

_SCHEDULE = "2bdcb20c8c9bf446"
_LIABILITY = "56a3d5b512cf0087"
FROZEN_SCOPE_BLOCKS = {
    "personal_auto": _SCHEDULE,
    # ab6709f84123e815 before the PR #171 Commercial Auto prompt rules.
    "commercial_auto": "c315a789a7defdd7",
    # CA-12 Phase 1 promoted general_liability from legacy_stubs to an enabled product module.
    "general_liability": "2a2e2658a49b3b0a",
    "bop": _LIABILITY,
    "commercial_package": _LIABILITY,
    "umbrella": "8c4a9a9eee241b79",
    "motor_truck_cargo": "09f668405fccf008",
    "unknown": _SCHEDULE,
    None: _SCHEDULE,
    "": _SCHEDULE,
    "unlisted_policy_type_probe": _SCHEDULE,
}


@pytest.mark.parametrize("policy_type", list(FROZEN_SCOPE_BLOCKS))
def test_each_policy_type_gets_its_phase_2_scope_block(policy_type):
    block = prompts._get_policy_scope_block(policy_type)
    digest = hashlib.sha256(block.encode()).hexdigest()[:16]
    assert digest == FROZEN_SCOPE_BLOCKS[policy_type]


def test_only_legacy_stubs_have_a_scope_block_there():
    registry = default_registry()
    for policy_type in stub_prompts.SCOPE_BLOCKS:
        assert registry.manifest(policy_type).status == "legacy_stub", policy_type


def test_a_stub_scope_block_edit_rotates_the_shared_cache_version(monkeypatch):
    before = cache_version._compute_cache_version()
    monkeypatch.setitem(
        stub_prompts.SCOPE_BLOCKS,
        "umbrella",
        stub_prompts.SCOPE_BLOCKS["umbrella"] + "    - probe edit\n",
    )
    assert cache_version._compute_cache_version() != before

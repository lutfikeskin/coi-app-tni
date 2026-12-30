"""Product isolation (Milestone 3d, Phase 2, property 1).

Editing one product module, in memory, leaves every frozen value of the other
product unchanged: its replay result hashes, request digests and usage
(``FROZEN`` in ``tests/library/test_pipeline_replay.py``) and its request-contract
hashes (``PARITY_HASHES_BY_PRODUCT`` in ``tests/test_product_profiles.py``). It
works both ways.

Each edit goes through the names the product's hooks read at call time: a module
constant of the product's prompts, the product's own schema dict, or the product's
manifest. A manifest edit rebuilds the registry from the edited manifest and
writes the regenerated coverage views into the live view objects, so every module
that imported a view sees it, the way a re-import of the edited manifest would.
The prompt registry JSON is cached, so the cache is cleared around every test.

Every edit has a positive control: the edited product's own frozen values change,
so an edit that never reached a request cannot pass as isolation. The Personal
Auto edits in ``EDITS`` also leave the legacy stub policy types unchanged;
Commercial Auto edits may reach them, because every policy type without a product
module names Commercial Auto as its schema family (its manifest's
``schema_family``), so it is sent the Commercial Auto schema and prompt output
contract.

Listing a vocabulary code in either product's manifest leaves the policy types
without a constraint (the legacy stubs and the unscoped ``unknown`` registry that
auto-scope extractions use) unchanged: they carry the codes their stub manifest
lists (``unconstrained_vocabulary_codes``, Milestone 3d Phase 3), and a policy
type no manifest names carries the ``unknown`` listing. Until Phase 3 they
allowed a code only while no product listed it, so a product listing reached
them. ``test_listing_a_new_code_in_a_product_leaves_the_policy_types_without_a_constraint_unchanged``
pins the change, and an edit of the stub listing is the positive control.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable

import pytest

from policyextract.catalog import CATALOG_VERSION, iter_families
from policyextract.ontology import normalization, vocabulary
from policyextract.ontology import registry as ontology_registry
from policyextract.pipeline import cache_version
from policyextract.pipeline.cache_version import POLICY_TYPE_ENUM
from policyextract.products.commercial_auto import prompts as commercial_auto_prompts
from policyextract.products.commercial_auto.schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
from policyextract.products.general_liability import prompts as general_liability_prompts
from policyextract.products.general_liability import schema as general_liability_schema
from policyextract.products.personal_auto import prompts as personal_auto_prompts
from policyextract.products.personal_auto import schema as personal_auto_schema
from policyextract.products.product_profiles import registered_product_types
from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.prompting.prompts import get_extract_all_prompt
from policyextract.prompting.schemas import build_complete_policy_schema
from policyextract.registry import build_registry, default_manifest_sources
from policyextract.registry.legacy_views import (
    build_alias_map,
    build_auto_policy_types,
    build_coverage_registry,
    build_extraction_vocabulary,
    build_policy_type_constraints,
    build_unconstrained_vocabulary_codes,
)
from tests.library.test_pipeline_replay import (
    CASES_BY_PRODUCT,
    FROZEN,
    _observed,
    _replay,
    replay_product_cases,
)
from tests.test_product_profiles import PARITY_HASHES_BY_PRODUCT, observed_parity_hashes

OTHER_PRODUCTS: dict[str, tuple[str, ...]] = {
    product: tuple(other for other in registered_product_types() if other != product)
    for product in registered_product_types()
}
_MISSING = object()


@pytest.fixture(autouse=True)
def fresh_prompt_registry_json():
    """Clear the prompt registry cache before the test and after monkeypatch undoes it.

    Autouse and independent of ``monkeypatch``, so it is set up first and torn down
    last, after every edit has been undone.
    """
    get_cached_registry_json.cache_clear()
    yield
    get_cached_registry_json.cache_clear()


@pytest.fixture(autouse=True)
def forget_product_digests():
    """Forget the product digests the edited replays computed, once the edits are undone.

    The runner records each result's product module identity, and the product
    digest behind it is cached for the process. A replay under an edit would leave
    the edited digest cached for every later test (the replay oracles drop it as
    volatile, but tests/products/test_new_product_scaffold.py compares it).
    """
    yield
    cache_version._product_cache_digest.cache_clear()


# --- edits ---------------------------------------------------------------------------


def _apply_in_place(monkeypatch, live: dict, generated: dict) -> list[str]:
    """Make ``live`` equal ``generated`` key by key, nested dicts in place.

    Returns the top-level keys that changed. Nested dicts stay the same objects,
    so an alias such as ``POLICY_TYPE_CONSTRAINTS['commercial_auto'] is
    COMMERCIAL_AUTO_CONSTRAINT`` survives the edit. When any key is deleted,
    keys are removed in reverse insertion order so ``monkeypatch.undo()``
    restores the exact original key order (``build_legacy_snapshot`` uses
    ``sort_keys=False``).
    """
    changed: list[str] = []
    deleted = [key for key in live if key not in generated]
    if deleted:
        original = dict(live)
        for key in reversed(list(live)):
            monkeypatch.delitem(live, key)
        for key, value in generated.items():
            prev = original.get(key, _MISSING)
            if isinstance(prev, dict) and isinstance(value, dict):
                if _apply_in_place(monkeypatch, prev, value):
                    changed.append(key)
                monkeypatch.setitem(live, key, prev)
            else:
                if prev is _MISSING or type(prev) is not type(value) or prev != value:
                    changed.append(key)
                monkeypatch.setitem(live, key, value)
        for key in deleted:
            if key not in changed:
                changed.append(key)
        return changed
    for key, value in generated.items():
        current = live.get(key, _MISSING)
        if isinstance(current, dict) and isinstance(value, dict):
            if _apply_in_place(monkeypatch, current, value):
                changed.append(key)
        elif current is _MISSING or type(current) is not type(value) or current != value:
            monkeypatch.setitem(live, key, value)
            changed.append(key)
    return changed


def _forbid_code(manifest, code: str):
    """The manifest with ``code`` forbidden, as a maintainer would edit it."""
    constraint = manifest.legacy_constraint
    return dataclasses.replace(
        manifest,
        lines=tuple(
            dataclasses.replace(
                line, coverages=tuple(usage for usage in line.coverages if usage.code != code)
            )
            for line in manifest.lines
        ),
        legacy_constraint=dataclasses.replace(
            constraint, forbidden_codes=(*(constraint.forbidden_codes or ()), code)
        ),
        legacy_vocabulary_codes=tuple(c for c in manifest.legacy_vocabulary_codes if c != code),
    )


def _edit_manifest(monkeypatch, product: str, edit) -> dict[str, list[str]]:
    """Rebuild the views from an edited manifest and write them into the live views."""
    sources = [
        (module, tuple(edit(m) if m.product_id == product else m for m in manifests))
        for module, manifests in default_manifest_sources()
    ]
    registry = build_registry(iter_families(), sources, catalog_version=CATALOG_VERSION)
    assert build_auto_policy_types(registry) == vocabulary.AUTO_POLICY_TYPES
    changed = {
        "POLICY_TYPE_CONSTRAINTS": _apply_in_place(
            monkeypatch,
            ontology_registry.POLICY_TYPE_CONSTRAINTS,
            build_policy_type_constraints(registry),
        ),
        "COVERAGE_REGISTRY": _apply_in_place(
            monkeypatch, ontology_registry.COVERAGE_REGISTRY, build_coverage_registry(registry)
        ),
        "COVERAGE_EXTRACTION_VOCABULARY": _apply_in_place(
            monkeypatch,
            vocabulary.COVERAGE_EXTRACTION_VOCABULARY,
            build_extraction_vocabulary(registry),
        ),
        "COVERAGE_ALIAS_MAP": _apply_in_place(
            monkeypatch, normalization.COVERAGE_ALIAS_MAP, build_alias_map(registry)
        ),
    }
    # The stub manifests' explicit vocabulary listings; only a stub edit moves them.
    _apply_in_place(
        monkeypatch,
        vocabulary._UNCONSTRAINED_VOCABULARY_CODES,
        build_unconstrained_vocabulary_codes(registry),
    )
    get_cached_registry_json.cache_clear()
    return changed


def _personal_auto_confidence_field(monkeypatch):
    fields = personal_auto_prompts.PERSONAL_AUTO_CONFIDENCE_FIELDS
    monkeypatch.setattr(
        personal_auto_prompts, "PERSONAL_AUTO_CONFIDENCE_FIELDS", (*fields, "probe_field")
    )


def _personal_auto_scope_block(monkeypatch):
    block = personal_auto_prompts.PERSONAL_AUTO_SCOPE_BLOCK
    monkeypatch.setattr(
        personal_auto_prompts,
        "PERSONAL_AUTO_SCOPE_BLOCK",
        block + "    - Probe line added to the Personal Auto scope.\n    ",
    )


def _personal_auto_schema(monkeypatch):
    properties = personal_auto_schema.PERSONAL_AUTO_POLICY_SCHEMA["properties"]
    monkeypatch.setitem(
        properties, "drivers", {**properties["drivers"], "description": "Probe drivers."}
    )


def _personal_auto_manifest(monkeypatch):
    changed = _edit_manifest(monkeypatch, "personal_auto", lambda m: _forbid_code(m, "MI_PPI"))
    # Only Personal Auto's slices of the views moved.
    assert changed == {
        "POLICY_TYPE_CONSTRAINTS": ["personal_auto"],
        "COVERAGE_REGISTRY": [],
        "COVERAGE_EXTRACTION_VOCABULARY": ["MI_PPI"],
        "COVERAGE_ALIAS_MAP": [],
    }
    assert vocabulary.COVERAGE_EXTRACTION_VOCABULARY["MI_PPI"]["policy_types"] == (
        "commercial_auto",
    )


def _commercial_auto_scope_extras(monkeypatch):
    extras = commercial_auto_prompts.COMMERCIAL_AUTO_SCOPE_EXTRAS
    monkeypatch.setattr(
        commercial_auto_prompts,
        "COMMERCIAL_AUTO_SCOPE_EXTRAS",
        extras + "    - Probe line added to the Commercial Auto scope.\n    ",
    )


def _commercial_auto_schema(monkeypatch):
    properties = COMMERCIAL_AUTO_FULL_POLICY_SCHEMA["properties"]
    monkeypatch.setitem(
        properties, "drivers", {**properties["drivers"], "description": "Probe drivers."}
    )


def _commercial_auto_manifest(monkeypatch):
    changed = _edit_manifest(
        monkeypatch, "commercial_auto", lambda m: _forbid_code(m, "CARGO_REEFER")
    )
    assert changed == {
        "POLICY_TYPE_CONSTRAINTS": ["commercial_auto"],
        "COVERAGE_REGISTRY": [],
        "COVERAGE_EXTRACTION_VOCABULARY": ["CARGO_REEFER"],
        "COVERAGE_ALIAS_MAP": [],
    }
    assert ontology_registry.POLICY_TYPE_CONSTRAINTS["commercial_auto"]["forbidden_codes"] == [
        "CARGO_REEFER"
    ]


def _general_liability_confidence_field(monkeypatch):
    fields = general_liability_prompts.GENERAL_LIABILITY_CONFIDENCE_FIELDS
    monkeypatch.setattr(
        general_liability_prompts,
        "GENERAL_LIABILITY_CONFIDENCE_FIELDS",
        (*fields, "probe_field"),
    )


def _general_liability_scope_block(monkeypatch):
    block = general_liability_prompts.GENERAL_LIABILITY_SCOPE_BLOCK
    monkeypatch.setattr(
        general_liability_prompts,
        "GENERAL_LIABILITY_SCOPE_BLOCK",
        block + "    - Probe line added to the General Liability scope.\n    ",
    )


def _general_liability_schema(monkeypatch):
    properties = general_liability_schema.GENERAL_LIABILITY_POLICY_SCHEMA["properties"]
    monkeypatch.setitem(
        properties,
        "general_liability",
        {**properties["general_liability"], "description": "Probe GL details."},
    )


def _general_liability_manifest(monkeypatch):
    changed = _edit_manifest(
        monkeypatch, "general_liability", lambda m: _forbid_code(m, "GL_DAMAGE_RENTED_PREMISES")
    )
    assert changed == {
        "POLICY_TYPE_CONSTRAINTS": ["general_liability"],
        "COVERAGE_REGISTRY": [],
        "COVERAGE_EXTRACTION_VOCABULARY": ["GL_DAMAGE_RENTED_PREMISES"],
        "COVERAGE_ALIAS_MAP": [],
    }
    assert ontology_registry.POLICY_TYPE_CONSTRAINTS["general_liability"]["forbidden_codes"] == [
        "GL_DAMAGE_RENTED_PREMISES"
    ]


def test_manifest_edit_undo_preserves_legacy_snapshot_key_order():
    """Undoing a manifest edit that drops a nested key must preserve dict key order."""
    from tests.catalog.test_registry_parity import build_legacy_snapshot

    before = json.dumps(
        build_legacy_snapshot(), sort_keys=False, separators=(",", ":"), ensure_ascii=False
    )
    mp = pytest.MonkeyPatch()
    try:
        _general_liability_manifest(mp)
    finally:
        mp.undo()
        get_cached_registry_json.cache_clear()
    after = json.dumps(
        build_legacy_snapshot(), sort_keys=False, separators=(",", ":"), ensure_ascii=False
    )
    assert after == before


# (edit, the edited product's parity-hash keys it must change)
EDITS: dict[str, tuple[str, Callable, frozenset[str]]] = {
    "personal_auto prompt spec constant": (
        "personal_auto",
        _personal_auto_confidence_field,
        frozenset({"full_prompt_unpinned", "full_prompt_pinned_with_hint"}),
    ),
    "personal_auto scope block": (
        "personal_auto",
        _personal_auto_scope_block,
        frozenset({"full_prompt_unpinned", "full_prompt_pinned_with_hint"}),
    ),
    "personal_auto schema composition": (
        "personal_auto",
        _personal_auto_schema,
        frozenset({"full_policy_schema"}),
    ),
    "personal_auto manifest usage": (
        "personal_auto",
        _personal_auto_manifest,
        frozenset({"compact_registry"}),
    ),
    "commercial_auto scope extras": (
        "commercial_auto",
        _commercial_auto_scope_extras,
        frozenset({"full_prompt_unpinned", "full_prompt_pinned_with_hint"}),
    ),
    "commercial_auto schema": (
        "commercial_auto",
        _commercial_auto_schema,
        frozenset({"full_policy_schema"}),
    ),
    "commercial_auto manifest usage": (
        "commercial_auto",
        _commercial_auto_manifest,
        frozenset({"compact_registry"}),
    ),
    "general_liability prompt spec constant": (
        "general_liability",
        _general_liability_confidence_field,
        frozenset({"full_prompt_unpinned", "full_prompt_pinned_with_hint"}),
    ),
    "general_liability scope block": (
        "general_liability",
        _general_liability_scope_block,
        frozenset({"full_prompt_unpinned", "full_prompt_pinned_with_hint"}),
    ),
    "general_liability schema": (
        "general_liability",
        _general_liability_schema,
        frozenset({"full_policy_schema"}),
    ),
    "general_liability manifest usage": (
        "general_liability",
        _general_liability_manifest,
        frozenset({"compact_registry"}),
    ),
}


def _edits_of(product: str) -> list[str]:
    return [name for name, (edited, _, _) in EDITS.items() if edited == product]


def _stub_request_values() -> dict[str, tuple[str, str, str, str]]:
    """The full-policy prompts, schema and prompt registry of every legacy stub type."""
    registered = set(registered_product_types())
    return {
        policy_type: (
            get_extract_all_prompt("R", scoped_policy_type=policy_type),
            get_extract_all_prompt("R", user_policy_type=policy_type, carrier_hints_suffix="H"),
            json.dumps(build_complete_policy_schema(policy_type), sort_keys=False),
            get_cached_registry_json(policy_type),
        )
        for policy_type in POLICY_TYPE_ENUM
        if policy_type not in registered
    }


def _differing_parity_keys(product: str) -> set[str]:
    observed = observed_parity_hashes(product)
    frozen = PARITY_HASHES_BY_PRODUCT[product]
    return {key for key in frozen if observed[key] != frozen[key]}


# --- one edit at a time: request contracts -------------------------------------------


def test_every_registered_product_has_edits_both_ways():
    assert set(registered_product_types()) == set(OTHER_PRODUCTS)
    for product in registered_product_types():
        assert len(_edits_of(product)) >= 3, product
        assert set(OTHER_PRODUCTS[product]) == set(registered_product_types()) - {product}


@pytest.mark.parametrize("edit", sorted(EDITS))
def test_one_product_edit_leaves_the_other_product_request_contract_unchanged(monkeypatch, edit):
    product, apply, expected_keys = EDITS[edit]
    others = OTHER_PRODUCTS[product]
    assert _differing_parity_keys(product) == set()
    stubs_before = _stub_request_values()

    apply(monkeypatch)
    get_cached_registry_json.cache_clear()

    # Positive control: the edit reached the edited product's requests.
    assert _differing_parity_keys(product) == expected_keys
    # Isolation: every other registered product's request contract is frozen.
    for other in others:
        assert observed_parity_hashes(other) == PARITY_HASHES_BY_PRODUCT[other]
    if product != "commercial_auto":
        assert _stub_request_values() == stubs_before


# --- every edit of one product: the other product's replay cases ---------------------


def _apply_every_edit(monkeypatch, product: str) -> None:
    for name in _edits_of(product):
        EDITS[name][1](monkeypatch)
    get_cached_registry_json.cache_clear()


@pytest.mark.parametrize("product", sorted(OTHER_PRODUCTS))
def test_editing_one_product_leaves_every_frozen_value_of_the_other_unchanged(
    mock_db_session, replay_env, monkeypatch, product
):
    others = OTHER_PRODUCTS[product]
    _apply_every_edit(monkeypatch, product)

    # Positive control: one of the edited product's own cases no longer matches FROZEN,
    # and its request digests are among what moved.
    own_case = CASES_BY_PRODUCT[product][0]
    observed = _observed(_replay(mock_db_session, own_case))
    assert observed.requests != FROZEN[own_case].requests

    # Isolation: every case of every other product still matches FROZEN, and its
    # request-contract hashes are unchanged.
    for other in others:
        assert replay_product_cases(mock_db_session, other, replay_env) == CASES_BY_PRODUCT[other]
        assert observed_parity_hashes(other) == PARITY_HASHES_BY_PRODUCT[other]


def test_the_edits_are_undone_after_each_test():
    for product in registered_product_types():
        assert observed_parity_hashes(product) == PARITY_HASHES_BY_PRODUCT[product]


# --- the policy types without a constraint: explicit listings ------------------------

# Policy types without a constraint; each carries its stub manifest's listing.
_UNCONSTRAINED_STUBS = {"bop", "commercial_package", "motor_truck_cargo", "umbrella", "unknown"}
# A policy type no manifest names; it carries the "unknown" listing.
_UNLISTED_POLICY_TYPE = "unlisted_policy_type_probe"


def test_the_policy_types_without_a_constraint_are_the_stub_listings():
    assert set(vocabulary._UNCONSTRAINED_VOCABULARY_CODES) == _UNCONSTRAINED_STUBS
    for policy_type in _UNCONSTRAINED_STUBS:
        assert policy_type not in ontology_registry.POLICY_TYPE_CONSTRAINTS


@pytest.mark.parametrize("product", sorted(OTHER_PRODUCTS))
def test_listing_a_new_code_in_a_product_leaves_the_policy_types_without_a_constraint_unchanged(
    monkeypatch, product
):
    """Replaces the Phase 2 pin of the default-allow coupling (see the module docstring)."""
    assert "policy_types" not in vocabulary.COVERAGE_EXTRACTION_VOCABULARY["GAP"]
    assert '"GAP"' in get_cached_registry_json("unknown")
    stubs_before = _stub_request_values()
    unlisted_before = get_cached_registry_json(_UNLISTED_POLICY_TYPE)

    _edit_manifest(
        monkeypatch,
        product,
        lambda m: dataclasses.replace(
            m, legacy_vocabulary_codes=(*m.legacy_vocabulary_codes, "GAP")
        ),
    )

    # Positive control: the product now lists GAP.
    assert vocabulary.COVERAGE_EXTRACTION_VOCABULARY["GAP"]["policy_types"] == (product,)
    # Both registered products' request contracts are unchanged ...
    for registered in registered_product_types():
        assert observed_parity_hashes(registered) == PARITY_HASHES_BY_PRODUCT[registered]
    # ... and so is every policy type without a constraint, the unscoped registry
    # and a policy type no manifest names included.
    stubs_after = _stub_request_values()
    assert stubs_after == stubs_before
    assert "gap coverage" in stubs_after["unknown"][3]
    assert get_cached_registry_json(_UNLISTED_POLICY_TYPE) == unlisted_before


def test_the_stub_listing_decides_the_vocabulary_of_a_policy_type_without_a_constraint(
    monkeypatch,
):
    """Positive control: dropping GAP from the unknown listing moves only unknown."""
    stubs_before = _stub_request_values()
    assert "gap coverage" in get_cached_registry_json(_UNLISTED_POLICY_TYPE)

    _edit_manifest(
        monkeypatch,
        "unknown",
        lambda m: dataclasses.replace(
            m,
            unconstrained_vocabulary_codes=tuple(
                code for code in m.unconstrained_vocabulary_codes if code != "GAP"
            ),
        ),
    )

    assert "GAP" not in vocabulary._UNCONSTRAINED_VOCABULARY_CODES["unknown"]
    stubs_after = _stub_request_values()
    changed = {
        policy_type
        for policy_type in stubs_before
        if stubs_after[policy_type] != stubs_before[policy_type]
    }
    assert changed == {"unknown"}
    assert "gap coverage" not in stubs_after["unknown"][3]
    # A policy type no manifest names follows the unknown listing.
    assert "gap coverage" not in get_cached_registry_json(_UNLISTED_POLICY_TYPE)
    for registered in registered_product_types():
        assert observed_parity_hashes(registered) == PARITY_HASHES_BY_PRODUCT[registered]


@pytest.mark.parametrize("stub", ("motor_truck_cargo", "unknown"))
def test_a_stub_listing_edit_rotates_the_shared_cache_version(monkeypatch, stub):
    """A stub's vocabulary listing reaches what it is sent, so CACHE_VERSION hashes it.

    The listings live in the legacy_stubs manifest, which is not a hashed file;
    the shared identity sees them only through the coverage views it hashes as
    data (each policy type's prompt registry and vocabulary slice).
    """
    assert "RENTAL" not in vocabulary._UNCONSTRAINED_VOCABULARY_CODES[stub]
    before = cache_version._compute_cache_version()
    registry_before = get_cached_registry_json(stub)

    _edit_manifest(
        monkeypatch,
        stub,
        lambda m: dataclasses.replace(
            m, unconstrained_vocabulary_codes=(*m.unconstrained_vocabulary_codes, "RENTAL")
        ),
    )

    assert "RENTAL" in vocabulary._UNCONSTRAINED_VOCABULARY_CODES[stub]
    assert get_cached_registry_json(stub) != registry_before
    assert cache_version._compute_cache_version() != before

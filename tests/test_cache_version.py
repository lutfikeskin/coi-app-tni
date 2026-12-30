"""Tests for extraction cache version derivation."""

from policyextract.contract import extraction_contract_fingerprint
from policyextract.pipeline.cache_version import CACHE_VERSION, _assembly_content_hash


def test_m8_keeps_semantic_fingerprint_but_rotates_assembly_cache_identity():
    assert extraction_contract_fingerprint() == "2dba441d993c4ebb"
    assert CACHE_VERSION != "v_auto_c1c03eb8"


def test_m9_validation_rotates_only_derived_cache_identity():
    assert extraction_contract_fingerprint() == "2dba441d993c4ebb"
    assert _assembly_content_hash() != "aa7caad9"
    assert CACHE_VERSION != "v_auto_37e3ecc0"


def test_m12_strategy_rotates_only_derived_cache_identity():
    assert extraction_contract_fingerprint() == "2dba441d993c4ebb"
    assert _assembly_content_hash() != "96487427"
    assert CACHE_VERSION != "v_auto_f54b2ea2"


# Milestone 4, the planned rotation: the runner gives the library PdfProcessor
# its config (runner.py), the PDF reader joins the shared files (pdf/ops.py) and the
# Personal Auto profile stops hashing the old validator path. Measured on Python 3.12
# and 3.14: CACHE_VERSION v_auto_fee159f3 -> v_auto_0c9b85a2 -> v_auto_361c50e3 and
# the Personal Auto digest v_4bd59324 -> v_2de2e038; Commercial Auto's v_f6a8956e did
# not move. The versioned fingerprint (contract.py, hashed) then moved CACHE_VERSION
# v_auto_361c50e3 -> v_auto_786a1127, and the classifier's document types joining it
# then moved it v_auto_786a1127 -> v_auto_b8d93257, on this unreleased branch, so a
# deployment sees one rotation, v_auto_fee159f3 -> v_auto_b8d93257.
def test_m4_reader_limits_rotate_only_derived_cache_identity():
    from policyextract.pipeline.cache_version import product_module_identity

    assert extraction_contract_fingerprint() == "2dba441d993c4ebb"
    assert CACHE_VERSION not in {
        "v_auto_fee159f3",
        "v_auto_0c9b85a2",
        "v_auto_361c50e3",
        "v_auto_786a1127",
    }
    assert product_module_identity("personal_auto")["cache_version"] != "v_4bd59324"


# Milestone 4, the public API freeze: the fingerprint gains the library, catalog and
# product versions and the classifier's policy types. Measured on Python 3.12 and
# 3.14: 75db43f33b818935 -> cc67e3fbebde2be4 (library 0.1.0, catalog 1.0.0,
# commercial_auto 1.0.0, personal_auto 1.0.0). The classifier's document types then
# moved it to 67359b84c12432e1 (the next test), and the library's 1.0.0 release
# (Milestone 9) to 9afdc9c7db474d76 with CACHE_VERSION unchanged.
def test_m4_fingerprint_names_the_library_catalog_and_product_versions():
    assert extraction_contract_fingerprint() != "75db43f33b818935"
    assert extraction_contract_fingerprint() == "2dba441d993c4ebb"


# Milestone 4, maintainer answer 3 (2026-12-04): the fingerprint also names the
# classifier's document types, sorted. Measured on Python 3.12 and 3.14:
# cc67e3fbebde2be4 -> 67359b84c12432e1; CACHE_VERSION v_auto_786a1127 -> v_auto_b8d93257
# (contract.py is hashed); the product digests did not move.
def test_m4_fingerprint_names_the_classifier_document_types():
    from policyextract.pipeline.cache_version import product_module_identity

    assert extraction_contract_fingerprint() not in {"75db43f33b818935", "cc67e3fbebde2be4"}
    assert extraction_contract_fingerprint() == "2dba441d993c4ebb"
    assert CACHE_VERSION != "v_auto_786a1127"
    # Commercial Auto moved to v_0f95ccda in CA-12 (Decision #4: admitted 2 new GL codes).
    assert product_module_identity("commercial_auto")["cache_version"] == "v_0f95ccda"
    assert product_module_identity("personal_auto")["cache_version"] == "v_4b2705e0"
    assert product_module_identity("general_liability")["cache_version"] == "v_9ca8559d"


def test_cache_version_prefix():
    assert CACHE_VERSION.startswith("v_auto_")


def test_assembly_content_hash_is_stable_hex():
    digest = _assembly_content_hash()
    assert len(digest) == 8
    assert all(ch in "0123456789abcdef" for ch in digest)


def test_cache_identity_includes_extraction_strategy_contract():
    from policyextract.pipeline.cache_version import _ASSEMBLY_HASH_FILES

    assert any(path.name == "strategy.py" for path in _ASSEMBLY_HASH_FILES)


# Milestone 4 (maintainer answer 5, bundled with the runner's config fix): the PDF
# reader's page text feeds routing hints, carrier matching and assembly's text
# repairs, so an edit to it rotates the shared CACHE_VERSION.
def test_cache_identity_includes_the_pdf_reader():
    from pathlib import Path

    from policyextract.pdf import ops
    from policyextract.pipeline.cache_version import _ASSEMBLY_HASH_FILES

    assert Path(ops.__file__).resolve() in {path.resolve() for path in _ASSEMBLY_HASH_FILES}


# Milestone 3d Phase 3: has_capability and schema_family decide which shared
# repairs, prompt sections and schema builders each policy type gets, so an
# edit to the flag lookup must rotate the shared CACHE_VERSION.
def test_cache_identity_includes_capability_lookup():
    from pathlib import Path

    from policyextract.pipeline.cache_version import _ASSEMBLY_HASH_FILES
    from policyextract.registry import capabilities

    lookup = Path(capabilities.__file__).resolve()
    assert lookup in {path.resolve() for path in _ASSEMBLY_HASH_FILES}


# Milestone 3d Phase 3 moved the policy-text hints into the product packages and
# kept the matcher (padding, every group must match, any phrase of a group) in
# registry/text_hints.py. The hints are hashed as data; the matcher only through
# this file list, so an edit to it that changes routing must rotate CACHE_VERSION.
# Every policyextract.registry module the hint path in product_profiles.py imports
# is pinned the same way.
def test_cache_identity_includes_the_policy_text_hint_matcher():
    import ast
    from pathlib import Path

    from policyextract.pipeline.cache_version import _ASSEMBLY_HASH_FILES
    from policyextract.products import product_profiles
    from policyextract.registry import text_hints

    hashed = {path.resolve() for path in _ASSEMBLY_HASH_FILES}
    assert Path(text_hints.__file__).resolve() in hashed
    tree = ast.parse(Path(product_profiles.__file__).read_text(encoding="utf-8"))
    registry_modules = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and (node.module or "").startswith("policyextract.registry.")
    }
    assert "policyextract.registry.text_hints" in registry_modules
    library_root = Path(text_hints.__file__).resolve().parents[1]
    for module in registry_modules:
        path = library_root.joinpath(*module.split(".")[1:]).with_suffix(".py")
        assert path in hashed, module


# Milestone 3d Phase 3 (maintainer decision G1, 2026-12-02) moved every product
# module input out of the shared file lists into that product's digest, so these
# two tests pin the split instead of the Phase 2 lists: before, the Commercial Auto
# schema, prompts, ontology, profile and routing modules and the Personal Auto
# validator (personal_auto.py) were listed in the shared files.
def test_commercial_auto_module_inputs_are_in_its_product_digest():
    from policyextract.pipeline.cache_version import (
        _ASSEMBLY_HASH_FILES,
        _VERIFICATION_HASH_FILES,
        _compute_cache_version,
        _product_hash_files,
    )

    shared = (*_ASSEMBLY_HASH_FILES, *_VERIFICATION_HASH_FILES)
    assert {path.name for path in shared if path.parent.name == "commercial_auto"} == set()
    module_files = {path.name for path in _product_hash_files("commercial_auto")}
    assert module_files == {
        "VERSION",
        "__init__.py",
        "manifest.py",
        "schema.py",
        "prompts.py",
        "ontology.py",
        "profile.py",
        "routing.py",
        "validators.py",
        "verification.py",
    }
    assert _compute_cache_version()
    assert CACHE_VERSION == f"v_auto_{_compute_cache_version()}"


# Milestone 4 (maintainer answer 2): the Personal Auto profile imports its validator
# from its package, so the old library path, policyextract/validation/personal_auto.py,
# left the product digest (it was the profile's external_hash_files) and became a
# removable Milestone 9 shim. Before, the last assertion was
# {"personal_auto.py", "validators.py", "profile.py"} <= personal_auto.
def test_personal_auto_validation_is_in_its_product_digest_and_profiles_stay_shared():
    from policyextract.pipeline.cache_version import _VERIFICATION_HASH_FILES, _product_hash_files

    names = {path.name for path in _VERIFICATION_HASH_FILES}
    assert {"product_profiles.py", "result.py"} <= names
    assert "personal_auto.py" not in names
    personal_auto = {path.name for path in _product_hash_files("personal_auto")}
    assert personal_auto == {
        "VERSION",
        "__init__.py",
        "manifest.py",
        "profile.py",
        "prompts.py",
        "routing_hints.py",
        "schema.py",
        "validators.py",
    }


def test_the_old_personal_auto_validator_path_is_an_unhashed_removable_shim():
    from pathlib import Path

    from policyextract.pipeline.cache_version import (
        _ASSEMBLY_HASH_FILES,
        _VERIFICATION_HASH_FILES,
        _product_hash_files,
    )
    from policyextract.products.personal_auto import validators
    from policyextract.products.personal_auto.profile import PERSONAL_AUTO_PROFILE
    from policyextract.products.product_profiles import registered_product_types
    from policyextract.validation import personal_auto

    shim = Path(personal_auto.__file__).resolve()
    source = shim.read_text(encoding="utf-8")
    assert any(_SHIM_MARKER in line for line in source.splitlines())
    assert personal_auto.validate_personal_auto is validators.validate_personal_auto
    assert not hasattr(PERSONAL_AUTO_PROFILE, "external_hash_files")
    hashed = {path.resolve() for path in (*_ASSEMBLY_HASH_FILES, *_VERIFICATION_HASH_FILES)}
    for product in registered_product_types():
        hashed |= {path.resolve() for path in _product_hash_files(product)}
    assert shim not in hashed


def test_a_profile_can_still_name_code_outside_its_package(monkeypatch):
    # No product uses external_hash_files since Milestone 4; the hook stays for code a
    # product runs from outside its package, so it keeps a test of its own.
    from policyextract.pipeline import cache_version

    class _Profile:
        external_hash_files = ("validation/rules.py",)

    own = cache_version._product_hash_files("personal_auto")
    monkeypatch.setattr(cache_version, "get_product_profile", lambda _product: _Profile())
    assert cache_version._product_hash_files("personal_auto") == (
        *own,
        cache_version._PACKAGE_ROOT / "validation" / "rules.py",
    )


def test_no_product_module_file_is_in_the_shared_file_lists():
    from policyextract.pipeline.cache_version import (
        _ASSEMBLY_HASH_FILES,
        _VERIFICATION_HASH_FILES,
        _product_hash_files,
    )
    from policyextract.products.product_profiles import registered_product_types

    shared = set(_ASSEMBLY_HASH_FILES) | set(_VERIFICATION_HASH_FILES)
    for product in registered_product_types():
        assert shared.isdisjoint(_product_hash_files(product)), product


def test_routing_inputs_of_every_product_stay_in_the_shared_identity():
    import json

    from policyextract.pipeline import cache_version

    entries = json.loads(cache_version._routing_inputs_json())
    by_product = {entry["product"]: entry for entry in entries}
    commercial_auto = by_product["commercial_auto"]
    assert set(commercial_auto["hooks"]) == {
        "matches_policy_text",
        "matches_fallback_policy_text",
    }
    assert commercial_auto["routing_module"]
    assert commercial_auto["supported_document_types"]
    assert by_product["personal_auto"] == {
        "product": "personal_auto",
        "hooks": {},
        "supported_document_types": None,
        "routing_module": None,
    }


# Milestone 3b moves hashed modules into policyextract and leaves a re-export shim at
# the old path, so a hash-list entry that still names the old path would silently hash
# the shim instead of the code. Each move replaced its entries in place. Since step 5b
# (the runner and cache_version moved) no app file is hashed: every path is under
# policyextract/ and resolves from the package itself.
_APP_HASHED_FILES: frozenset[str] = frozenset()
# Partial shims hashed on purpose because they still hold code that assembly runs.
# None since step 2: assembly calls the library refine_vehicle_type and VIN binding.
_HASHED_PARTIAL_SHIMS: frozenset[str] = frozenset()
_SHIM_MARKER = "Remove in Milestone 9 of the extraction library ExecPlan."


def test_cache_identity_hashes_code_not_compatibility_shims():
    from pathlib import Path

    from policyextract.pipeline.cache_version import (
        _ASSEMBLY_HASH_FILES,
        _VERIFICATION_HASH_FILES,
        _product_hash_files,
    )
    from policyextract.products.product_profiles import registered_product_types

    repo_root = Path(__file__).resolve().parents[1]
    hashed = [path.relative_to(repo_root).as_posix() for path in _ASSEMBLY_HASH_FILES]
    hashed += [path.relative_to(repo_root).as_posix() for path in _VERIFICATION_HASH_FILES]
    assert len(hashed) == len(set(hashed))
    # The product digests hash files too (Milestone 3d Phase 3).
    for product in registered_product_types():
        hashed += [path.relative_to(repo_root).as_posix() for path in _product_hash_files(product)]
    for relative in hashed:
        assert relative.startswith("policyextract/") or relative in _APP_HASHED_FILES, relative
        source = (repo_root / relative).read_text(encoding="utf-8")
        if relative not in _HASHED_PARTIAL_SHIMS:
            assert _SHIM_MARKER not in source, relative


# Step 2 of Milestone 3d generates the coverage views from the catalog and the
# product manifests, which are not in the hashed file lists, so the cache identity
# hashes the generated views. Each test changes one view in the namespace the cache
# version reads, never the shared objects, and expects the identity to rotate.
def _patched_view_rotates(monkeypatch, name: str, changed) -> None:
    from policyextract.pipeline import cache_version

    before_views = cache_version._coverage_views_json()
    before = cache_version._compute_cache_version()
    assert before == CACHE_VERSION.removeprefix("v_auto_")
    monkeypatch.setattr(cache_version, name, changed)
    assert cache_version._coverage_views_json() != before_views
    assert cache_version._compute_cache_version() != before


def test_cache_identity_rotates_when_a_registry_display_name_changes(monkeypatch):
    import copy

    from policyextract.pipeline import cache_version

    changed = copy.deepcopy(cache_version.COVERAGE_REGISTRY)
    code = next(iter(changed))
    changed[code]["display_name"] = changed[code]["display_name"] + " (probe)"
    _patched_view_rotates(monkeypatch, "COVERAGE_REGISTRY", changed)


def test_cache_identity_rotates_when_a_coverage_alias_changes(monkeypatch):
    from policyextract.pipeline import cache_version

    changed = dict(cache_version.COVERAGE_ALIAS_MAP)
    assert "probe alias only in this test" not in changed
    changed["probe alias only in this test"] = next(iter(cache_version.COVERAGE_REGISTRY))
    _patched_view_rotates(monkeypatch, "COVERAGE_ALIAS_MAP", changed)


def test_cache_identity_rotates_when_a_catalog_definition_changes(monkeypatch):
    import dataclasses

    from policyextract.catalog import CATALOG_VERSION, iter_families
    from policyextract.pipeline import cache_version
    from policyextract.registry import build_registry, default_manifest_sources
    from policyextract.registry.legacy_views import build_coverage_registry

    families = list(iter_families())
    module, definitions = families[0]
    first = definitions[0]
    families[0] = (
        module,
        (dataclasses.replace(first, display_name=first.display_name + " (probe)"),)
        + tuple(definitions[1:]),
    )
    registry = build_registry(families, default_manifest_sources(), catalog_version=CATALOG_VERSION)
    changed = build_coverage_registry(registry)
    assert changed != cache_version.COVERAGE_REGISTRY
    _patched_view_rotates(monkeypatch, "COVERAGE_REGISTRY", changed)


# PR #171 (Commercial Auto coverage rules) reached this branch when the stack was
# rebased onto main: new Commercial Auto prompt lines, a required nullable deductible
# in the Commercial Auto coverage schema (which the full-policy schema of the types
# without a product module also uses), and the statutory UM/UIM recode in assembly.
# Skipping verifier reassignment of unscoped coverage moved Commercial Auto to v_40dd9871.
# Enabling physical damage checks on Personal Auto memoranda moved its digest
# from v_2de2e038 to v_a48abf79. The model request contract is unchanged.
def test_commercial_auto_coverage_rules_rotate_only_derived_cache_identity():
    from policyextract.pipeline.cache_version import product_module_identity

    assert extraction_contract_fingerprint() == "2dba441d993c4ebb"
    assert CACHE_VERSION != "v_auto_b8d93257"
    assert product_module_identity("commercial_auto")["cache_version"] == "v_0f95ccda"
    assert product_module_identity("personal_auto")["cache_version"] == "v_4b2705e0"
    assert product_module_identity("general_liability")["cache_version"] == "v_9ca8559d"


def test_cache_identity_covers_postprocess_evidence_system_instruction_and_max_output_tokens(
    monkeypatch,
):
    from policyextract.pipeline import cache_version

    names = {path.name for path in cache_version._ASSEMBLY_HASH_FILES}
    assert {"extraction_postprocess.py", "extraction_evidence.py"} <= names

    before = cache_version._compute_cache_version()
    monkeypatch.setattr(cache_version, "SYSTEM_INSTRUCTION", cache_version.SYSTEM_INSTRUCTION + "!")
    assert cache_version._compute_cache_version() != before
    monkeypatch.undo()

    monkeypatch.setattr(
        cache_version, "DEFAULT_MAX_OUTPUT_TOKENS", cache_version.DEFAULT_MAX_OUTPUT_TOKENS + 1
    )
    assert cache_version._compute_cache_version() != before


def test_cache_identity_includes_provider_boundary_base():
    from pathlib import Path

    from policyextract.pipeline.cache_version import _ASSEMBLY_HASH_FILES
    from policyextract.providers import base as provider_base

    assert Path(provider_base.__file__).resolve() in {
        path.resolve() for path in _ASSEMBLY_HASH_FILES
    }

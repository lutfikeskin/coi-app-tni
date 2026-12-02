"""Tests for extraction cache version derivation."""

from core.extraction_contract import extraction_contract_fingerprint
from modules.extraction.cache_version import CACHE_VERSION, _assembly_content_hash


def test_m8_keeps_semantic_fingerprint_but_rotates_assembly_cache_identity():
    assert extraction_contract_fingerprint() == "75db43f33b818935"
    assert CACHE_VERSION != "v_auto_c1c03eb8"


def test_m9_validation_rotates_only_derived_cache_identity():
    assert extraction_contract_fingerprint() == "75db43f33b818935"
    assert _assembly_content_hash() != "aa7caad9"
    assert CACHE_VERSION != "v_auto_37e3ecc0"


def test_m12_strategy_rotates_only_derived_cache_identity():
    assert extraction_contract_fingerprint() == "75db43f33b818935"
    assert _assembly_content_hash() != "96487427"
    assert CACHE_VERSION != "v_auto_f54b2ea2"


def test_cache_version_prefix():
    assert CACHE_VERSION.startswith("v_auto_")


def test_assembly_content_hash_is_stable_hex():
    digest = _assembly_content_hash()
    assert len(digest) == 8
    assert all(ch in "0123456789abcdef" for ch in digest)


def test_cache_identity_includes_extraction_strategy_contract():
    from modules.extraction.cache_version import _ASSEMBLY_HASH_FILES

    assert any(path.name == "strategy.py" for path in _ASSEMBLY_HASH_FILES)


def test_cache_identity_includes_commercial_auto_module_inputs():
    from modules.extraction.cache_version import _ASSEMBLY_HASH_FILES, _compute_cache_version

    module_files = {
        path.name for path in _ASSEMBLY_HASH_FILES if path.parent.name == "commercial_auto"
    }
    assert module_files == {
        "schema.py",
        "prompts.py",
        "ontology.py",
        "profile.py",
        "routing.py",
    }
    assert _compute_cache_version()
    assert CACHE_VERSION == f"v_auto_{_compute_cache_version()}"


def test_cache_identity_includes_personal_auto_validation_and_profiles():
    from modules.extraction.cache_version import _VERIFICATION_HASH_FILES

    names = {path.name for path in _VERIFICATION_HASH_FILES}
    assert {"product_profiles.py", "personal_auto.py", "result.py"} <= names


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

    from modules.extraction.cache_version import _ASSEMBLY_HASH_FILES, _VERIFICATION_HASH_FILES

    repo_root = Path(__file__).resolve().parents[1]
    hashed = [path.relative_to(repo_root).as_posix() for path in _ASSEMBLY_HASH_FILES]
    hashed += [path.relative_to(repo_root).as_posix() for path in _VERIFICATION_HASH_FILES]
    assert len(hashed) == len(set(hashed))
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

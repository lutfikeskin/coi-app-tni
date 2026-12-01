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
# the shim instead of the code. Each move replaces its entries in place; these are the
# app files still hashed at this step, and the set shrinks with every move.
_APP_HASHED_FILES = frozenset(
    {
        "core/extraction_canonical.py",
        "modules/extraction/coverage_registry_minify.py",
        "modules/extraction/document_routing.py",
        "modules/extraction/extraction_assembly.py",
        "modules/extraction/gl_flat_limits.py",
        "modules/extraction/legacy_repairs.py",
        "modules/extraction/memo_cargo_reefer.py",
        "modules/extraction/memo_physical_damage.py",
        "modules/extraction/pipeline.py",
        "modules/extraction/product_profiles.py",
        "modules/extraction/products/commercial_auto/profile.py",
        "modules/extraction/products/commercial_auto/prompts.py",
        "modules/extraction/products/commercial_auto/routing.py",
        "modules/extraction/products/commercial_auto/schema.py",
        "modules/extraction/products/commercial_auto/validators.py",
        "modules/extraction/products/commercial_auto/verification.py",
        "utils/vehicle_utils.py",
    }
)
# Partial shims hashed on purpose: they still hold code that assembly runs.
_HASHED_PARTIAL_SHIMS = frozenset({"utils/vehicle_utils.py"})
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

"""Tests for extraction cache version derivation."""

from core.extraction_contract import extraction_contract_fingerprint
from modules.extraction.cache_version import CACHE_VERSION, _assembly_content_hash


def test_m8_keeps_semantic_fingerprint_but_rotates_assembly_cache_identity():
    assert extraction_contract_fingerprint() == "45ab8294c85a58d0"
    assert CACHE_VERSION != "v_auto_c1c03eb8"


def test_m9_validation_rotates_only_derived_cache_identity():
    assert extraction_contract_fingerprint() == "45ab8294c85a58d0"
    assert _assembly_content_hash() != "aa7caad9"
    assert CACHE_VERSION != "v_auto_37e3ecc0"


def test_m12_strategy_rotates_only_derived_cache_identity():
    assert extraction_contract_fingerprint() == "45ab8294c85a58d0"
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
        path.name
        for path in _ASSEMBLY_HASH_FILES
        if path.parent.name == "commercial_auto"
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

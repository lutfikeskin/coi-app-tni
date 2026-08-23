"""Tests for extraction cache version derivation."""

from modules.extraction.cache_version import CACHE_VERSION, _assembly_content_hash


def test_cache_version_prefix():
    assert CACHE_VERSION.startswith("v_auto_")


def test_assembly_content_hash_is_stable_hex():
    digest = _assembly_content_hash()
    assert len(digest) == 8
    assert all(ch in "0123456789abcdef" for ch in digest)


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

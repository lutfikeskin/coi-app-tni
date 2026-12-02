"""Product module identity with each result, and per-product cache validity.

Milestone 3d, Phase 2: each result of a registered product records
``product_module`` = {product, version, cache_version}, where ``version`` is the
product module's semver ``VERSION`` and ``cache_version`` a digest of what the
product owns. A cached result is served only while that identity is the current
one, so bumping one product's ``VERSION`` (here in memory, through the registry
the runner reads) invalidates that product's cached results and no other
product's. The cache key format is unchanged.

The replays use the Milestone 1 cases and the application pipeline with its
local file cache (``replay_env`` points it at a private directory).
"""

from __future__ import annotations

import dataclasses

import pytest

from core.application.usage_service import UsageService
from modules.extraction.pipeline import ExtractionPipeline
from policyextract.catalog import CATALOG_VERSION, iter_families
from policyextract.ontology import vocabulary
from policyextract.pipeline import cache_version
from policyextract.pipeline.cache_version import PRODUCT_MODULE_KEY, product_module_identity
from policyextract.products.commercial_auto import prompts as commercial_auto_prompts
from policyextract.products.personal_auto import prompts as personal_auto_prompts
from policyextract.products.product_profiles import registered_product_types
from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.registry import build_registry, default_manifest_sources, default_registry
from tests.library.support.replay_provider import ReplayProvider
from tests.library.support.synthetic_pdf import build_text_pdf
from tests.library.test_pipeline_replay import (
    CA_DEC,
    CASES,
    CLASSIFICATION,
    NEUTRAL_CA_LINES,
    ONE_SHOT,
    ReplayCase,
    _edited,
    _fixture_text,
)
from tests.products.test_isolation import _edit_manifest, _forbid_code

# One pinned (manual scope) and one text-hinted (auto scope) case per product. In
# the auto scope the product is not known when the cache is read, so only the
# recorded identity can tell the products' entries apart.
_CASES_OF = {
    "personal_auto": ("personal_auto_dec", "hinted_personal_auto_dec"),
    "commercial_auto": ("commercial_auto_dec", "hinted_commercial_auto_dec"),
}
OTHER_PRODUCT = {"personal_auto": "commercial_auto", "commercial_auto": "personal_auto"}
_LEGACY_STUBS = (
    "general_liability",
    "bop",
    "commercial_package",
    "umbrella",
    "motor_truck_cargo",
    "unknown",
)


@pytest.fixture(autouse=True)
def _fresh_product_digests():
    """Digests are memoized per (product, version); edits here must not leak out."""
    cache_version._product_cache_digest.cache_clear()
    get_cached_registry_json.cache_clear()
    yield
    cache_version._product_cache_digest.cache_clear()
    get_cached_registry_json.cache_clear()


def _case(case_id: str | ReplayCase) -> ReplayCase:
    return case_id if isinstance(case_id, ReplayCase) else CASES[case_id]


def _run(session, case_id: str | ReplayCase, *, provider: ReplayProvider):
    case = _case(case_id)
    pipeline = ExtractionPipeline(
        session=session, provider=provider, usage_service=UsageService(session)
    )
    return pipeline.run(
        build_text_pdf(list(case.pdf_lines)),
        force_refresh=False,
        user_policy_type=case.user_policy_type,
        user_document_type=case.user_document_type,
    )


def _extract(session, case_id: str | ReplayCase):
    """A run that must reach the provider, with the case's own responses."""
    responses: dict[str, list[str]] = {}
    for request_type, text in _case(case_id).responses:
        responses.setdefault(request_type, []).append(text)
    provider = ReplayProvider(responses)
    data, usage, error = _run(session, case_id, provider=provider)
    assert error is None, case_id
    assert provider.unexpected == [], provider.unexpected
    assert usage["source"] == "api", case_id
    assert len(provider.uploaded) == 1, case_id
    return data


def _served_from_cache(session, case_id: str | ReplayCase) -> bool:
    """Run with no provider responses; True when the cache served the result.

    On a miss the run reaches the provider, which has nothing to answer, so the
    run fails; on a hit the provider is never called.
    """
    provider = ReplayProvider({})
    data, usage, error = _run(session, case_id, provider=provider)
    if (usage or {}).get("source") == "cache":
        assert error is None and data is not None, case_id
        assert provider.uploaded == [] and provider.requests == [], case_id
        return True
    assert error is not None and provider.uploaded, case_id
    return False


def _registry_with_version(product: str, version: str):
    """The default registry with one product's manifest at another VERSION."""
    sources = []
    for module, manifests in default_manifest_sources():
        sources.append(
            (
                module,
                tuple(
                    dataclasses.replace(manifest, version=version)
                    if manifest.product_id == product
                    else manifest
                    for manifest in manifests
                ),
            )
        )
    return build_registry(iter_families(), tuple(sources), catalog_version=CATALOG_VERSION)


def _bump_version(monkeypatch, product: str) -> str:
    current = default_registry().manifest(product).version
    major, minor, patch = (int(part) for part in current.split("."))
    bumped = f"{major}.{minor}.{patch + 1}"
    registry = _registry_with_version(product, bumped)
    # The runner reads product identities through this module's registry.
    monkeypatch.setattr(cache_version, "default_registry", lambda: registry)
    return bumped


# --- the identity ------------------------------------------------------------------


def test_each_registered_product_has_an_identity_with_its_version_file():
    from importlib.resources import files

    assert set(registered_product_types()) == set(_CASES_OF)
    for product in registered_product_types():
        identity = product_module_identity(product)
        version = files(f"policyextract.products.{product}").joinpath("VERSION").read_text()
        assert identity == {
            "product": product,
            "version": version.strip(),
            "cache_version": identity["cache_version"],
        }
        assert identity["version"] == "1.0.0"
        assert identity["cache_version"].startswith("v_")


@pytest.mark.parametrize("policy_type", (*_LEGACY_STUBS, None, "", "not_a_product"))
def test_policy_types_without_a_product_module_have_no_identity(policy_type):
    assert product_module_identity(policy_type) is None


@pytest.mark.parametrize("product", sorted(_CASES_OF))
def test_a_product_digest_moves_with_its_own_module_only(monkeypatch, product):
    other = OTHER_PRODUCT[product]
    before = {name: product_module_identity(name) for name in _CASES_OF}
    if product == "personal_auto":
        monkeypatch.setattr(
            personal_auto_prompts,
            "PERSONAL_AUTO_OUTPUT_KEYS",
            personal_auto_prompts.PERSONAL_AUTO_OUTPUT_KEYS + ", probe",
        )
    else:
        monkeypatch.setattr(
            commercial_auto_prompts,
            "COMMERCIAL_AUTO_SCOPE_EXTRAS",
            commercial_auto_prompts.COMMERCIAL_AUTO_SCOPE_EXTRAS + "\nProbe line.",
        )
    cache_version._product_cache_digest.cache_clear()
    after = {name: product_module_identity(name) for name in _CASES_OF}
    assert after[product]["cache_version"] != before[product]["cache_version"]
    assert after[product]["version"] == before[product]["version"]
    assert after[other] == before[other]


def _unlist_code(manifest, code: str):
    """The manifest with ``code`` dropped from its vocabulary listing only."""
    return dataclasses.replace(
        manifest,
        legacy_vocabulary_codes=tuple(c for c in manifest.legacy_vocabulary_codes if c != code),
    )


# Manifest edits on MI_PPI, a vocabulary code both products list, so the shared
# vocabulary entry's ``policy_types`` names both products before the edit.
_SHARED_CODE_EDITS = {
    "forbid": lambda manifest: _forbid_code(manifest, "MI_PPI"),
    "unlist": lambda manifest: _unlist_code(manifest, "MI_PPI"),
}


@pytest.mark.parametrize("edit", sorted(_SHARED_CODE_EDITS))
@pytest.mark.parametrize("product", sorted(_CASES_OF))
def test_a_manifest_edit_on_a_shared_code_moves_only_that_product_digest(
    monkeypatch, product, edit
):
    other = OTHER_PRODUCT[product]
    assert set(vocabulary.COVERAGE_EXTRACTION_VOCABULARY["MI_PPI"]["policy_types"]) == {
        product,
        other,
    }
    before = {name: product_module_identity(name) for name in _CASES_OF}

    _edit_manifest(monkeypatch, product, _SHARED_CODE_EDITS[edit])
    cache_version._product_cache_digest.cache_clear()

    # The edit reached the shared vocabulary entry and the edited product's digest.
    assert vocabulary.COVERAGE_EXTRACTION_VOCABULARY["MI_PPI"]["policy_types"] == (other,)
    after = {name: product_module_identity(name) for name in _CASES_OF}
    assert after[product]["cache_version"] != before[product]["cache_version"]
    assert after[other] == before[other]


def test_a_product_digest_hashes_its_package_files_and_external_code():
    root = cache_version._PACKAGE_ROOT
    for product in _CASES_OF:
        names = {path.name for path in cache_version._product_hash_files(product)}
        assert {"VERSION", "manifest.py", "validators.py", "prompts.py"} <= names, product
    assert root / "validation" / "personal_auto.py" in cache_version._product_hash_files(
        "personal_auto"
    )
    assert root / "validation" / "personal_auto.py" not in (
        cache_version._product_hash_files("commercial_auto")
    )


@pytest.mark.parametrize("product", sorted(_CASES_OF))
def test_editing_a_product_file_moves_only_that_product_digest(monkeypatch, tmp_path, product):
    """An edit to one of the product's hashed files, seen through a copy."""
    other = OTHER_PRODUCT[product]
    before = {name: product_module_identity(name) for name in _CASES_OF}
    original = cache_version._product_hash_files
    (validators,) = [path for path in original(product) if path.name == "validators.py"]
    edited = tmp_path / "validators.py"
    probe = "\n# probe\n"
    edited.write_text(validators.read_text(encoding="utf-8") + probe, encoding="utf-8")

    def hash_files(product_id):
        files = original(product_id)
        if product_id != product:
            return files
        return tuple(edited if path == validators else path for path in files)

    monkeypatch.setattr(cache_version, "_product_hash_files", hash_files)
    cache_version._product_cache_digest.cache_clear()
    after = {name: product_module_identity(name) for name in _CASES_OF}
    assert after[product]["cache_version"] != before[product]["cache_version"]
    assert after[product]["version"] == before[product]["version"]
    assert after[other] == before[other]


@pytest.mark.parametrize("product", sorted(_CASES_OF))
def test_a_product_prompt_edit_still_rotates_the_shared_cache_version(monkeypatch, product):
    """Known scope of per-product invalidation in Phase 2 (see cache_version.py).

    The shared identity still hashes every product's prompts, schemas and files,
    which tests/test_cache_version.py pins. So a product prompt edit rotates the
    shared ``CACHE_VERSION`` and invalidates every product's entries; only a
    ``VERSION`` bump or a manifest change outside the views is one product's
    alone. Moving the product inputs out of the shared identity has to change this
    test.
    """
    before = cache_version._compute_cache_version()
    if product == "personal_auto":
        monkeypatch.setattr(
            personal_auto_prompts,
            "PERSONAL_AUTO_OUTPUT_KEYS",
            personal_auto_prompts.PERSONAL_AUTO_OUTPUT_KEYS + ", probe",
        )
    else:
        monkeypatch.setattr(
            commercial_auto_prompts,
            "COMMERCIAL_AUTO_SCOPE_EXTRAS",
            commercial_auto_prompts.COMMERCIAL_AUTO_SCOPE_EXTRAS + "\nProbe line.",
        )
    assert cache_version._compute_cache_version() != before


@pytest.mark.parametrize("product", sorted(_CASES_OF))
def test_a_version_bump_changes_only_that_product_identity(monkeypatch, product):
    before = {name: product_module_identity(name) for name in _CASES_OF}
    bumped = _bump_version(monkeypatch, product)
    after = {name: product_module_identity(name) for name in _CASES_OF}
    assert after[product]["version"] == bumped != before[product]["version"]
    assert after[product]["cache_version"] != before[product]["cache_version"]
    assert after[OTHER_PRODUCT[product]] == before[OTHER_PRODUCT[product]]


# --- recorded with each result -----------------------------------------------------


@pytest.mark.parametrize("product", sorted(_CASES_OF))
def test_each_result_records_its_product_module(mock_db_session, replay_env, product):
    for case_id in _CASES_OF[product]:
        data = _extract(mock_db_session, case_id)
        assert data[PRODUCT_MODULE_KEY] == product_module_identity(product), case_id


# --- cache validity ----------------------------------------------------------------


def test_a_cached_result_is_served_while_its_product_module_is_current(mock_db_session, replay_env):
    for case_ids in _CASES_OF.values():
        for case_id in case_ids:
            _extract(mock_db_session, case_id)
            assert _served_from_cache(mock_db_session, case_id), case_id


@pytest.mark.parametrize("product", sorted(_CASES_OF))
def test_bumping_one_product_version_invalidates_only_its_cached_results(
    mock_db_session, replay_env, monkeypatch, product
):
    other = OTHER_PRODUCT[product]
    for case_ids in _CASES_OF.values():
        for case_id in case_ids:
            _extract(mock_db_session, case_id)

    bumped = _bump_version(monkeypatch, product)

    for case_id in _CASES_OF[other]:
        assert _served_from_cache(mock_db_session, case_id), case_id
    for case_id in _CASES_OF[product]:
        assert not _served_from_cache(mock_db_session, case_id), case_id
        # Extracted again, the result records the new version and is cached again.
        data = _extract(mock_db_session, case_id)
        assert data[PRODUCT_MODULE_KEY]["version"] == bumped
        assert _served_from_cache(mock_db_session, case_id), case_id


def _set_low_confidence(payload: dict) -> None:
    payload["confidence"] = "low"


# The classifier names Commercial Auto with low confidence and the text carries
# no hint, so routing leaves the extraction unscoped. A cache read still resolves
# Commercial Auto from the classification and validates the hit with it, so the
# entry must record that product's identity to be served again.
_UNSCOPED_CLASSIFIED_CA = ReplayCase(
    NEUTRAL_CA_LINES,
    (
        ("classification", _edited(CLASSIFICATION, _set_low_confidence)),
        (ONE_SHOT, _fixture_text(CA_DEC)),
    ),
)


def test_an_unscoped_result_of_a_classified_product_is_served_again(mock_db_session, replay_env):
    data = _extract(mock_db_session, _UNSCOPED_CLASSIFIED_CA)
    assert data["classification"]["policy_type"] == "commercial_auto"
    assert data[PRODUCT_MODULE_KEY] == product_module_identity("commercial_auto")

    provider = ReplayProvider({})
    cached, usage, error = _run(mock_db_session, _UNSCOPED_CLASSIFIED_CA, provider=provider)
    assert error is None and usage["source"] == "cache"
    assert provider.uploaded == [] and provider.requests == []
    # The hit is validated with the Commercial Auto validators, as before.
    assert set(cached["validation"]) >= {"findings", "summary"}


def _validity(cached, policy_type):
    from modules.extraction.product_profiles import get_product_profile

    return ExtractionPipeline._cached_product_module_is_current(
        cached, get_product_profile(policy_type)
    )


def test_a_missing_or_other_identity_is_a_miss_for_a_product_module():
    current = product_module_identity("commercial_auto")
    assert _validity({PRODUCT_MODULE_KEY: dict(current)}, "commercial_auto") is True
    assert _validity({}, "commercial_auto") is False
    assert _validity({PRODUCT_MODULE_KEY: "1.0.0"}, "commercial_auto") is False
    assert _validity({PRODUCT_MODULE_KEY: {**current, "version": "0.9.0"}}, "commercial_auto") is (
        False
    )
    assert _validity(
        {PRODUCT_MODULE_KEY: {**current, "cache_version": "v_0"}}, "commercial_auto"
    ) is (False)
    # Recorded by one product, read by another.
    assert _validity({PRODUCT_MODULE_KEY: dict(current)}, "personal_auto") is False
    assert _validity({PRODUCT_MODULE_KEY: {**current, "product": "bop"}}, "bop") is False


@pytest.mark.parametrize("policy_type", ("general_liability", "bop", "unknown", None))
def test_a_result_no_product_module_reads_needs_no_identity(policy_type):
    assert _validity({"classification": {"policy_type": policy_type}}, policy_type) is True

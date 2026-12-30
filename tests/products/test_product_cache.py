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
from policyextract.products.general_liability import prompts as general_liability_prompts
from policyextract.products.personal_auto import prompts as personal_auto_prompts
from policyextract.products.product_profiles import registered_product_types
from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.registry import build_registry, default_manifest_sources, default_registry
from policyextract.testing.replay_provider import ReplayProvider
from policyextract.testing.synthetic_pdf import build_text_pdf
from tests.library.test_pipeline_replay import (
    CA_DEC,
    CA_DEC_LINES,
    CASES,
    CLASSIFICATION,
    NEUTRAL_CA_LINES,
    ONE_SHOT,
    ReplayCase,
    _edited,
    _fixture_text,
)
from tests.products.test_isolation import EDITS as ISOLATION_EDITS
from tests.products.test_isolation import _edit_manifest, _forbid_code, _stub_request_values

# One pinned (manual scope) and one text-hinted (auto scope) case per product. In
# the auto scope the product is not known when the cache is read, so only the
# recorded identity can tell the products' entries apart.
_CASES_OF = {
    "personal_auto": ("personal_auto_dec", "hinted_personal_auto_dec"),
    "commercial_auto": ("commercial_auto_dec", "hinted_commercial_auto_dec"),
    "general_liability": ("general_liability_dec", "hinted_general_liability_dec"),
}
OTHER_PRODUCTS: dict[str, tuple[str, ...]] = {
    product: tuple(other for other in registered_product_types() if other != product)
    for product in registered_product_types()
}
_LEGACY_STUBS = (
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

    expected_versions = {
        "commercial_auto": "1.1.0",
        "personal_auto": "1.0.0",
        "general_liability": "1.0.0",
    }
    assert set(registered_product_types()) == set(_CASES_OF)
    for product in registered_product_types():
        identity = product_module_identity(product)
        version = files(f"policyextract.products.{product}").joinpath("VERSION").read_text()
        assert identity == {
            "product": product,
            "version": version.strip(),
            "cache_version": identity["cache_version"],
        }
        assert identity["version"] == expected_versions[product]
        assert identity["cache_version"].startswith("v_")


@pytest.mark.parametrize("policy_type", (*_LEGACY_STUBS, None, "", "not_a_product"))
def test_policy_types_without_a_product_module_have_no_identity(policy_type):
    assert product_module_identity(policy_type) is None


@pytest.mark.parametrize("product", sorted(_CASES_OF))
def test_a_product_digest_moves_with_its_own_module_only(monkeypatch, product):
    others = OTHER_PRODUCTS[product]
    before = {name: product_module_identity(name) for name in _CASES_OF}
    _apply_prompt_edit(monkeypatch, product)
    cache_version._product_cache_digest.cache_clear()
    after = {name: product_module_identity(name) for name in _CASES_OF}
    assert after[product]["cache_version"] != before[product]["cache_version"]
    assert after[product]["version"] == before[product]["version"]
    for other in others:
        assert after[other] == before[other]


def _unlist_code(manifest, code: str):
    """The manifest with ``code`` dropped from its vocabulary listing only."""
    return dataclasses.replace(
        manifest,
        legacy_vocabulary_codes=tuple(c for c in manifest.legacy_vocabulary_codes if c != code),
    )


# Manifest edits on MED_PAY, a vocabulary code every registered product lists, so
# the shared vocabulary entry's ``policy_types`` names all three products before the edit.
_SHARED_CODE_EDITS = {
    "forbid": lambda manifest: _forbid_code(manifest, "MED_PAY"),
    "unlist": lambda manifest: _unlist_code(manifest, "MED_PAY"),
}


@pytest.mark.parametrize("edit", sorted(_SHARED_CODE_EDITS))
@pytest.mark.parametrize("product", sorted(_CASES_OF))
def test_a_manifest_edit_on_a_shared_code_moves_only_that_product_digest(
    monkeypatch, product, edit
):
    others = OTHER_PRODUCTS[product]
    before_policy_types = set(vocabulary.COVERAGE_EXTRACTION_VOCABULARY["MED_PAY"]["policy_types"])
    assert {product, *others} <= before_policy_types
    before = {name: product_module_identity(name) for name in _CASES_OF}

    _edit_manifest(monkeypatch, product, _SHARED_CODE_EDITS[edit])
    cache_version._product_cache_digest.cache_clear()

    # The edit reached the shared vocabulary entry and the edited product's digest.
    assert product not in vocabulary.COVERAGE_EXTRACTION_VOCABULARY["MED_PAY"]["policy_types"]
    after = {name: product_module_identity(name) for name in _CASES_OF}
    assert after[product]["cache_version"] != before[product]["cache_version"]
    for other in others:
        assert after[other] == before[other]


def test_a_product_digest_hashes_its_package_files_and_external_code():
    root = cache_version._PACKAGE_ROOT
    for product in _CASES_OF:
        names = {path.name for path in cache_version._product_hash_files(product)}
        assert {"VERSION", "manifest.py", "validators.py", "prompts.py"} <= names, product
    # Milestone 4 (maintainer answer 2): the Personal Auto profile imports its
    # validator from its package and names no external code, so the old library path
    # left its digest; it was `in _product_hash_files("personal_auto")` before.
    # tests/test_cache_version.py::test_a_profile_can_still_name_code_outside_its_package
    # keeps the external_hash_files hook tested.
    assert root / "validation" / "personal_auto.py" not in cache_version._product_hash_files(
        "personal_auto"
    )
    assert root / "validation" / "personal_auto.py" not in (
        cache_version._product_hash_files("commercial_auto")
    )


@pytest.mark.parametrize("product", sorted(_CASES_OF))
def test_editing_a_product_file_moves_only_that_product_digest(monkeypatch, tmp_path, product):
    """An edit to one of the product's hashed files, seen through a copy."""
    others = OTHER_PRODUCTS[product]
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
    for other in others:
        assert after[other] == before[other]


def _apply_prompt_edit(monkeypatch, product: str) -> None:
    if product == "personal_auto":
        monkeypatch.setattr(
            personal_auto_prompts,
            "PERSONAL_AUTO_OUTPUT_KEYS",
            personal_auto_prompts.PERSONAL_AUTO_OUTPUT_KEYS + ", probe",
        )
    elif product == "general_liability":
        monkeypatch.setattr(
            general_liability_prompts,
            "GENERAL_LIABILITY_OUTPUT_KEYS",
            general_liability_prompts.GENERAL_LIABILITY_OUTPUT_KEYS + ", probe",
        )
    else:
        monkeypatch.setattr(
            commercial_auto_prompts,
            "COMMERCIAL_AUTO_SCOPE_EXTRAS",
            commercial_auto_prompts.COMMERCIAL_AUTO_SCOPE_EXTRAS + "\nProbe line.",
        )


@pytest.mark.parametrize("product", sorted(_CASES_OF))
def test_a_product_prompt_edit_leaves_the_shared_cache_version(monkeypatch, product):
    """Milestone 3d Phase 3 (maintainer decision G1, 2026-12-02).

    A product's prompt is in its own digest only, so a prompt edit leaves the
    shared ``CACHE_VERSION`` and the other product's identity unchanged and
    invalidates only that product's entries. This replaces the Phase 2 pin
    ``test_a_product_prompt_edit_still_rotates_the_shared_cache_version``.
    """
    others = OTHER_PRODUCTS[product]
    before_shared = cache_version._compute_cache_version()
    assert before_shared == cache_version.CACHE_VERSION.removeprefix("v_auto_")
    before = {name: product_module_identity(name) for name in _CASES_OF}
    _apply_prompt_edit(monkeypatch, product)
    cache_version._product_cache_digest.cache_clear()
    after = {name: product_module_identity(name) for name in _CASES_OF}
    assert after[product]["cache_version"] != before[product]["cache_version"]
    for other in others:
        assert after[other] == before[other]
    assert cache_version._compute_cache_version() == before_shared


# The product edits whose effect reaches what a policy type without a product
# module is sent. Every policy type without a profile, and every unscoped run, is
# sent the Commercial Auto full-policy schema (the schema_family coupling), so a
# Commercial Auto schema edit must still rotate the shared CACHE_VERSION.
_EDITS_THE_SHARED_REQUESTS_SEE = frozenset({"commercial_auto schema"})


@pytest.mark.parametrize("edit", sorted(ISOLATION_EDITS))
def test_a_product_edit_rotates_the_shared_version_only_with_the_shared_requests(monkeypatch, edit):
    """Each isolation edit moves only its product's digest, never the other's.

    The shared ``CACHE_VERSION`` moves exactly when the edit changes what the
    legacy stubs and unscoped runs are sent (their prompts, schema or prompt
    registry), in both directions.
    """
    product, apply_edit, _keys = ISOLATION_EDITS[edit]
    others = OTHER_PRODUCTS[product]
    before_shared = cache_version._compute_cache_version()
    before_stubs = _stub_request_values()
    before = {name: product_module_identity(name) for name in _CASES_OF}

    apply_edit(monkeypatch)
    cache_version._product_cache_digest.cache_clear()
    get_cached_registry_json.cache_clear()

    after = {name: product_module_identity(name) for name in _CASES_OF}
    assert after[product]["cache_version"] != before[product]["cache_version"]
    assert after[product]["version"] == before[product]["version"]
    for other in others:
        assert after[other] == before[other]
    stubs_moved = _stub_request_values() != before_stubs
    assert stubs_moved is (edit in _EDITS_THE_SHARED_REQUESTS_SEE)
    assert (cache_version._compute_cache_version() != before_shared) is stubs_moved


def test_a_product_edit_that_drops_a_code_shared_normalization_reads_rotates_the_shared_version(
    monkeypatch,
):
    """Normalization reads Commercial Auto's RENTAL patterns for every result.

    So a Commercial Auto manifest edit that drops RENTAL changes how Personal Auto,
    legacy stub and unscoped results are normalized: it must rotate the shared
    ``CACHE_VERSION``, not only the Commercial Auto digest.
    """
    before_shared = cache_version._compute_cache_version()
    before = {name: product_module_identity(name) for name in _CASES_OF}
    assert vocabulary.candidate_patterns_for_code("RENTAL", "commercial_auto")

    _edit_manifest(
        monkeypatch, "commercial_auto", lambda manifest: _forbid_code(manifest, "RENTAL")
    )
    cache_version._product_cache_digest.cache_clear()

    assert vocabulary.candidate_patterns_for_code("RENTAL", "commercial_auto") == {}
    after = {name: product_module_identity(name) for name in _CASES_OF}
    assert after["commercial_auto"]["cache_version"] != before["commercial_auto"]["cache_version"]
    assert after["personal_auto"] == before["personal_auto"]
    assert cache_version._compute_cache_version() != before_shared


def _product_literal_calls_in_shared_code() -> list[tuple[str, str, tuple]]:
    """Calls in shared library code that name a registered product as a literal.

    Shared code is everything outside the product packages and the code a product
    digest hashes from outside its package.
    """
    import ast

    root = cache_version._PACKAGE_ROOT
    products = set(registered_product_types())
    product_files = {
        path for product in products for path in cache_version._product_hash_files(product)
    }
    calls = []
    for path in sorted(root.rglob("*.py")):
        if path in product_files or path.is_relative_to(root / "products"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
            if not any(
                isinstance(argument, ast.Constant) and argument.value in products
                for argument in arguments
            ):
                continue
            literals = tuple(
                argument.value if isinstance(argument, ast.Constant) else None
                for argument in arguments
            )
            calls.append(
                (
                    root.name + "/" + path.relative_to(root).as_posix(),
                    ast.unparse(node.func),
                    literals,
                )
            )
    return calls


def test_every_cross_product_lookup_in_shared_code_is_in_the_shared_identity():
    """A shared call that names one product reads that product's view for all results."""
    calls = _product_literal_calls_in_shared_code()
    assert calls, "the RENTAL lookup in normalization is expected"
    for location, function, literals in calls:
        assert function == "candidate_patterns_for_code", (location, function)
        assert literals in cache_version._SHARED_CROSS_PRODUCT_LOOKUPS, (location, literals)
    assert {literals for _, _, literals in calls} == set(
        cache_version._SHARED_CROSS_PRODUCT_LOOKUPS
    )


def _package_file_ids() -> list[tuple[str, str]]:
    root = cache_version._PACKAGE_ROOT
    return [
        (product, path.relative_to(root).as_posix())
        for product in sorted(_CASES_OF)
        for path in cache_version._product_hash_files(product)
    ]


# Routing hints decide which product module reads a document, so a product's
# routing module stays in the shared identity as well as in its own digest.
_SHARED_PACKAGE_FILES = frozenset(
    {
        "products/commercial_auto/routing.py",
        "products/general_liability/routing.py",
    }
)


@pytest.mark.parametrize(("product", "relative"), _package_file_ids())
def test_editing_any_product_file_moves_its_digest_and_not_the_other_product(
    monkeypatch, product, relative
):
    """Every file the product digest hashes, edited through ``Path.read_text``.

    The edit moves that product's digest only. It leaves the shared
    ``CACHE_VERSION`` unchanged, except for a routing module, which every
    product's results depend on.
    """
    from pathlib import Path

    others = OTHER_PRODUCTS[product]
    target = cache_version._PACKAGE_ROOT / relative
    before_shared = cache_version._compute_cache_version()
    before = {name: product_module_identity(name) for name in _CASES_OF}
    original_read_text = Path.read_text

    def read_text(self, *args, **kwargs):
        text = original_read_text(self, *args, **kwargs)
        return text + "\n# probe edit\n" if self == target else text

    monkeypatch.setattr(Path, "read_text", read_text)
    cache_version._product_cache_digest.cache_clear()

    after = {name: product_module_identity(name) for name in _CASES_OF}
    assert after[product]["cache_version"] != before[product]["cache_version"]
    for other in others:
        assert after[other] == before[other]
    shared_moved = cache_version._compute_cache_version() != before_shared
    assert shared_moved is (relative in _SHARED_PACKAGE_FILES)


def test_a_routing_hook_edit_rotates_the_shared_cache_version(monkeypatch):
    """The profile's routing hooks and supported document types are shared inputs."""
    import dataclasses

    from policyextract.products import product_profiles
    from policyextract.products.commercial_auto.profile import CommercialAutoProductProfile

    before_shared = cache_version._compute_cache_version()

    def matches_policy_text(self, text: str) -> bool:
        return "probe declaration wording" in text

    monkeypatch.setattr(CommercialAutoProductProfile, "matches_policy_text", matches_policy_text)
    hook_edit = cache_version._compute_cache_version()
    assert hook_edit != before_shared
    monkeypatch.undo()
    assert cache_version._compute_cache_version() == before_shared

    profile = product_profiles.get_product_profile("commercial_auto")
    narrowed = dataclasses.replace(
        profile,
        supported_document_types=frozenset(sorted(profile.supported_document_types)[1:]),
    )
    monkeypatch.setitem(product_profiles._PROFILES, "commercial_auto", narrowed)
    assert cache_version._compute_cache_version() not in {before_shared, hook_edit}


def test_the_product_file_list_is_derived_from_the_package_directory(monkeypatch, tmp_path):
    """Subpackages and data files are hashed; bytecode, caches and hidden files are not."""
    package = tmp_path / "probe_product"
    for relative in (
        "VERSION",
        "__init__.py",
        "manifest.py",
        "rules/__init__.py",
        "rules/limits.py",
        "rules/data/codes.json",
        "__pycache__/manifest.cpython-312.pyc",
        "rules/__pycache__/limits.cpython-312.pyc",
        ".editor/state",
        "stray.pyc",
    ):
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("probe\n", encoding="utf-8")
    monkeypatch.setattr(cache_version, "_PRODUCTS_ROOT", tmp_path)
    files = cache_version._product_hash_files("probe_product")
    assert [path.relative_to(package).as_posix() for path in files] == [
        "VERSION",
        "__init__.py",
        "manifest.py",
        "rules/__init__.py",
        "rules/data/codes.json",
        "rules/limits.py",
    ]


def test_no_file_under_a_bytecode_cache_directory_is_hashed(monkeypatch, tmp_path):
    """A source or data file inside ``__pycache__`` is skipped like the bytecode.

    The derived-list test above puts only ``.pyc`` files in ``__pycache__``, which
    the suffix rule already skips; these files would be hashed without the
    directory rule.
    """
    package = tmp_path / "probe_product"
    for relative in (
        "VERSION",
        "manifest.py",
        "__pycache__/stale.py",
        "__pycache__/notes.txt",
        "rules/__pycache__/limits.py",
        "rules/limits.py",
    ):
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("probe\n", encoding="utf-8")
    monkeypatch.setattr(cache_version, "_PRODUCTS_ROOT", tmp_path)
    files = cache_version._product_hash_files("probe_product")
    assert [path.relative_to(package).as_posix() for path in files] == [
        "VERSION",
        "manifest.py",
        "rules/limits.py",
    ]


@pytest.mark.parametrize("product", sorted(_CASES_OF))
def test_a_version_bump_changes_only_that_product_identity(monkeypatch, product):
    before = {name: product_module_identity(name) for name in _CASES_OF}
    bumped = _bump_version(monkeypatch, product)
    after = {name: product_module_identity(name) for name in _CASES_OF}
    assert after[product]["version"] == bumped != before[product]["version"]
    assert after[product]["cache_version"] != before[product]["cache_version"]
    for other in OTHER_PRODUCTS[product]:
        assert after[other] == before[other]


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
    others = OTHER_PRODUCTS[product]
    for case_ids in _CASES_OF.values():
        for case_id in case_ids:
            _extract(mock_db_session, case_id)

    bumped = _bump_version(monkeypatch, product)

    for other in others:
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
    from policyextract.validation import derive_system_review_from_payload

    data = _extract(mock_db_session, _UNSCOPED_CLASSIFIED_CA)
    assert data["classification"]["policy_type"] == "commercial_auto"
    assert data[PRODUCT_MODULE_KEY] == product_module_identity("commercial_auto")
    live_review = derive_system_review_from_payload(data)
    assert live_review.disposition == "REVIEW"
    assert live_review.reason_codes == ("VALIDATION_METADATA_UNAVAILABLE",)

    provider = ReplayProvider({})
    cached, usage, error = _run(mock_db_session, _UNSCOPED_CLASSIFIED_CA, provider=provider)
    assert error is None and usage["source"] == "cache"
    assert provider.uploaded == [] and provider.requests == []
    # The cache hit preserves the live run's unscoped disposition (never flips REVIEW -> PASS).
    cached_review = derive_system_review_from_payload(cached)
    assert cached_review == live_review
    assert "validation" not in cached


def _edit_commercial_auto_prompt(monkeypatch) -> None:
    """An edit to the Commercial Auto scoped prompt, seen through the product digest."""
    monkeypatch.setattr(
        commercial_auto_prompts,
        "COMMERCIAL_AUTO_SCOPE_EXTRAS",
        commercial_auto_prompts.COMMERCIAL_AUTO_SCOPE_EXTRAS + "\nProbe line.",
    )
    cache_version._product_cache_digest.cache_clear()


def _edit_personal_auto_prompt(monkeypatch) -> None:
    monkeypatch.setattr(
        personal_auto_prompts,
        "PERSONAL_AUTO_OUTPUT_KEYS",
        personal_auto_prompts.PERSONAL_AUTO_OUTPUT_KEYS + ", probe",
    )
    cache_version._product_cache_digest.cache_clear()


def _classified_as(policy_type: str):
    def edit(payload: dict) -> None:
        payload["classification"]["policy_type"] = policy_type

    return edit


# The text hints route the run to Commercial Auto, with no user selection, so it
# is sent the Commercial Auto prompt and schema and validated with the Commercial
# Auto validators; the model then classifies the document as another policy type,
# which postprocess adopts, so a later cache read resolves that policy type.
_SCOPED_CA_CLASSIFIED = {
    policy_type: ReplayCase(
        CA_DEC_LINES,
        ((ONE_SHOT, _edited(CA_DEC, _classified_as(policy_type))),),
    )
    for policy_type in ("personal_auto", "bop")
}


@pytest.mark.parametrize("classified", sorted(_SCOPED_CA_CLASSIFIED))
def test_a_result_scoped_to_one_product_and_classified_as_another_records_its_producer(
    mock_db_session, replay_env, classified
):
    case = _SCOPED_CA_CLASSIFIED[classified]
    data = _extract(mock_db_session, case)
    assert data["classification"]["policy_type"] == classified
    recorded = data[PRODUCT_MODULE_KEY]
    assert recorded["produced_by"] == product_module_identity("commercial_auto")
    reader = {key: value for key, value in recorded.items() if key != "produced_by"}
    assert reader == (product_module_identity(classified) or {})
    # Served while both products are current.
    assert _served_from_cache(mock_db_session, case)


@pytest.mark.parametrize("classified", sorted(_SCOPED_CA_CLASSIFIED))
def test_an_edit_to_the_product_that_produced_a_result_invalidates_it(
    mock_db_session, replay_env, monkeypatch, classified
):
    """A Commercial Auto prompt edit misses a Commercial Auto-scoped result read as another type.

    Neither the shared CACHE_VERSION nor the reading product's digest sees the
    edit, so only the recorded producer identity can.
    """
    case = _SCOPED_CA_CLASSIFIED[classified]
    _extract(mock_db_session, case)
    before = (cache_version._compute_cache_version(), product_module_identity("personal_auto"))
    _edit_commercial_auto_prompt(monkeypatch)
    assert (
        cache_version._compute_cache_version(),
        product_module_identity("personal_auto"),
    ) == before
    assert not _served_from_cache(mock_db_session, case)


def test_a_current_producer_alone_serves_a_result_no_product_module_reads():
    current = product_module_identity("commercial_auto")
    recorded = {PRODUCT_MODULE_KEY: {"produced_by": dict(current)}}
    assert _validity(recorded, "bop") is True


def test_an_unscoped_result_records_no_producer_and_survives_another_product_edit(
    mock_db_session, replay_env, monkeypatch
):
    data = _extract(mock_db_session, _UNSCOPED_CLASSIFIED_CA)
    assert "produced_by" not in data[PRODUCT_MODULE_KEY]
    _edit_personal_auto_prompt(monkeypatch)
    assert _served_from_cache(mock_db_session, _UNSCOPED_CLASSIFIED_CA)


def test_a_missing_or_stale_producer_identity_is_a_miss():
    producer = product_module_identity("commercial_auto")
    reader = product_module_identity("personal_auto")
    assert _validity({PRODUCT_MODULE_KEY: {**reader, "produced_by": producer}}, "personal_auto")
    stale = {**producer, "cache_version": "v_0"}
    assert not _validity({PRODUCT_MODULE_KEY: {**reader, "produced_by": stale}}, "personal_auto")
    assert not _validity({PRODUCT_MODULE_KEY: {"produced_by": stale}}, "bop")
    assert not _validity({PRODUCT_MODULE_KEY: {"produced_by": "1.0.0"}}, "bop")
    assert not _validity(
        {PRODUCT_MODULE_KEY: {"produced_by": {**producer, "product": "bop"}}}, "bop"
    )
    # A producer block alone is not a reader identity for a product module.
    assert not _validity({PRODUCT_MODULE_KEY: {"produced_by": producer}}, "personal_auto")


def _validity(cached, policy_type):
    from policyextract.products.product_profiles import get_product_profile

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


@pytest.mark.parametrize("policy_type", ("bop", "umbrella", "unknown", None))
def test_a_result_no_product_module_reads_needs_no_identity(policy_type):
    assert _validity({"classification": {"policy_type": policy_type}}, policy_type) is True


# --- the policy type both cache sides resolve ------------------------------------


def _contexts(user_policy_type=None):
    """A run's context at the cache write (classified) and at a later read (not yet)."""
    from policyextract.pipeline.extraction_types import ExtractionContext

    write = ExtractionContext(
        file_bytes=b"", file_hash="0" * 64, user_selected_policy_type=user_policy_type
    )
    write.classification = {
        "policy_type": "commercial_auto",
        "document_type": "declarations_page",
        "confidence": "high",
    }
    read = ExtractionContext(
        file_bytes=b"", file_hash="0" * 64, user_selected_policy_type=user_policy_type
    )
    return write, read


def _resolved(result, ctx):
    profile = ExtractionPipeline._profile_for_result(
        ExtractionPipeline.__new__(ExtractionPipeline), result, ctx
    )
    return getattr(profile, "policy_type", None)


@pytest.mark.parametrize(
    ("result", "user_policy_type", "expected"),
    (
        # No classified policy type in the result: both sides fall back to
        # "unknown" (no product module), never to the run's classification.
        ({"classification": {"document_type": "declarations_page"}}, None, None),
        ({}, None, None),
        ({"classification": "not a mapping"}, None, None),
        # The result's own classification, then the user's selection, win.
        ({"classification": {"policy_type": "personal_auto"}}, None, "personal_auto"),
        ({}, "personal_auto", "personal_auto"),
    ),
)
def test_write_and_read_resolve_the_same_product(result, user_policy_type, expected):
    """Maintainer decision Q4 (2026-12-02): the read side's fallback is explicit."""
    write_ctx, read_ctx = _contexts(user_policy_type)
    assert _resolved(result, write_ctx) == _resolved(result, read_ctx) == expected


def test_a_result_without_a_classified_policy_type_records_what_a_read_checks():
    write_ctx, read_ctx = _contexts()
    result = {"classification": {"document_type": "declarations_page"}}
    pipeline = ExtractionPipeline.__new__(ExtractionPipeline)
    ExtractionPipeline._record_product_module(
        result, pipeline._profile_for_result(result, write_ctx)
    )
    # No product module reads it, so it records no product's identity.
    assert PRODUCT_MODULE_KEY not in result
    read_profile = pipeline._profile_for_result(result, read_ctx)
    assert read_profile is None
    assert ExtractionPipeline._cached_product_module_is_current(result, read_profile) is True

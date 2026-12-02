"""The product registry contract (Milestone 3d, Phase 2, property 3).

For every product the registry enables, ``contract_problems`` checks that:

* the profile has every required hook, and the result-verification hooks
  (``verification_metadata``, ``cached_verification_metadata``) all or none; a
  product whose manifest names a verifier needs all of them. Personal Auto has
  none on purpose: adding them would write a ``verification`` block into its
  results;
* the full-policy response schema compiles: OBJECT at the top, every node a known
  type, ``required`` names only declared properties, arrays have items, and the
  schema serializes to JSON;
* every coverage code the manifest names (usages, vocabulary listing, forbidden
  codes) resolves in the catalog, and the compact prompt registry names only the
  codes the product uses;
* the manifest's validators resolve to callables and are what the profile's
  ``validate_result`` runs;
* every extractable document type resolves to the profile;
* the package ``VERSION`` file parses as MAJOR.MINOR.PATCH and is the manifest's
  version.

The negative tests break one property at a time and expect the check, or the
registry builder, to refuse it.
"""

from __future__ import annotations

import dataclasses
import importlib
import json
from collections.abc import Callable

import pytest

from policyextract.catalog import CATALOG_VERSION, iter_families
from policyextract.catalog.types import parse_semver, read_version_file
from policyextract.products import product_profiles
from policyextract.products.product_profiles import get_product_profile, registered_product_types
from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.prompting.prompts import FullPolicyPromptSpec
from policyextract.registry import (
    RegistryConflictError,
    build_registry,
    default_manifest_sources,
    default_registry,
)
from policyextract.taxonomy import DOCUMENT_TYPES

REQUIRED_HOOKS = (
    "response_schema",
    "compact_registry_json",
    "prompt_scope",
    "full_policy_prompt_spec",
    "validate_and_enrich",
    "validate_result",
    "verification_targets",
    "build_targeted_verification_request",
    "apply_targeted_verification",
    "evaluation_requirements",
)
RESULT_VERIFICATION_HOOKS = ("verification_metadata", "cached_verification_metadata")
_SCHEMA_TYPES = frozenset({"OBJECT", "ARRAY", "STRING", "INTEGER", "NUMBER", "BOOLEAN"})


def _resolve_hook(reference: str) -> Callable:
    module_name, _, attribute = reference.partition(":")
    return getattr(importlib.import_module(module_name), attribute)


def _extractable_document_types() -> list[str]:
    return [name for name, meta in DOCUMENT_TYPES.items() if meta.get("extractable") is not False]


def schema_problems(node, path: str = "$") -> list[str]:
    """Why a response schema would not compile; empty when it is well formed."""
    if not isinstance(node, dict):
        return [f"{path}: not a schema object"]
    problems: list[str] = []
    kind = node.get("type")
    if kind not in _SCHEMA_TYPES:
        problems.append(f"{path}: unknown type {kind!r}")
    if "nullable" in node and not isinstance(node["nullable"], bool):
        problems.append(f"{path}: nullable is not a boolean")
    if "enum" in node:
        enum = node["enum"]
        if (
            not isinstance(enum, list)
            or not enum
            or not all(isinstance(value, str) for value in enum)
            or len(set(enum)) != len(enum)
        ):
            problems.append(f"{path}: enum is not a list of distinct strings")
    if kind == "OBJECT":
        properties = node.get("properties")
        if not isinstance(properties, dict):
            problems.append(f"{path}: OBJECT without properties")
            properties = {}
        required = node.get("required", [])
        if not isinstance(required, list) or len(set(required)) != len(required):
            problems.append(f"{path}: required is not a list of distinct names")
        else:
            undeclared = [name for name in required if name not in properties]
            if undeclared:
                problems.append(f"{path}: required names undeclared properties {undeclared}")
        for name, child in properties.items():
            problems.extend(schema_problems(child, f"{path}.{name}"))
    elif kind == "ARRAY":
        if "items" not in node:
            problems.append(f"{path}: ARRAY without items")
        else:
            problems.extend(schema_problems(node["items"], f"{path}[]"))
    return problems


def _minimal_payload(product: str) -> dict:
    return {
        "classification": {"policy_type": product, "document_type": "declarations_page"},
        "policy": {},
        "coverages": [],
        "vehicles": [],
        "drivers": [],
    }


def contract_problems(product: str, profile, registry) -> list[str]:
    """Every way ``profile`` breaks the product registry contract."""
    problems: list[str] = []
    manifest = registry.manifest(product)
    if manifest is None or manifest.status != "enabled":
        return [f"{product}: no enabled manifest"]

    # Hooks.
    if getattr(profile, "policy_type", None) != product:
        problems.append(f"{product}: profile.policy_type is {profile.policy_type!r}")
    missing = [name for name in REQUIRED_HOOKS if not callable(getattr(profile, name, None))]
    if missing:
        problems.append(f"{product}: missing hooks {missing}")
        return problems
    present = [name for name in RESULT_VERIFICATION_HOOKS if callable(getattr(profile, name, None))]
    if present and len(present) != len(RESULT_VERIFICATION_HOOKS):
        problems.append(f"{product}: verification hooks must be all or none, has {present}")
    if manifest.verifier is not None and len(present) != len(RESULT_VERIFICATION_HOOKS):
        problems.append(f"{product}: the manifest names a verifier but the profile lacks {present}")
    if profile.prompt_scope() != product:
        problems.append(f"{product}: prompt_scope() is {profile.prompt_scope()!r}")
    if not isinstance(profile.full_policy_prompt_spec(), FullPolicyPromptSpec):
        problems.append(f"{product}: full_policy_prompt_spec() is not a FullPolicyPromptSpec")
    if profile.evaluation_requirements().get("product") != product:
        problems.append(f"{product}: evaluation_requirements() names another product")

    # Schema.
    schema = profile.response_schema("full_policy")
    if not isinstance(schema, dict) or schema.get("type") != "OBJECT":
        problems.append(f"{product}: the full-policy schema is not an OBJECT")
    problems.extend(f"{product}: {problem}" for problem in schema_problems(schema))
    try:
        json.dumps(schema, allow_nan=False)
    except (TypeError, ValueError) as error:
        problems.append(f"{product}: the schema does not serialize: {error}")

    # Coverage codes.
    used = {usage.code for usage in manifest.usages()}
    named = (
        used
        | set(manifest.legacy_vocabulary_codes)
        | set((manifest.legacy_constraint and manifest.legacy_constraint.forbidden_codes) or ())
    )
    unknown = sorted(code for code in named if registry.definition(code) is None)
    if unknown:
        problems.append(f"{product}: codes outside the catalog {unknown}")
    prompt_codes = set(json.loads(profile.compact_registry_json()))
    if not prompt_codes or not prompt_codes <= used:
        problems.append(f"{product}: prompt registry codes {sorted(prompt_codes - used)} unused")

    # Validators.
    if not manifest.validators:
        problems.append(f"{product}: no validators")
    for reference in manifest.validators:
        try:
            validator = _resolve_hook(reference)
        except (ImportError, AttributeError) as error:
            problems.append(f"{product}: validator {reference} does not resolve: {error}")
            continue
        if not callable(validator):
            problems.append(f"{product}: validator {reference} is not callable")
            continue
        payload = _minimal_payload(product)
        if validator(payload, None, None) != profile.validate_result(payload, None, None):
            problems.append(f"{product}: validate_result does not run {reference}")

    # Document types.
    for document_type in _extractable_document_types():
        if get_product_profile(product, document_type) is not profile:
            problems.append(f"{product}: document type {document_type} does not resolve")

    # Version.
    package = f"policyextract.products.{product}"
    try:
        version = read_version_file(package)
        parse_semver(version)
    except (OSError, ValueError) as error:
        problems.append(f"{product}: VERSION does not parse: {error}")
    else:
        if version != manifest.version:
            problems.append(f"{product}: VERSION {version} differs from the manifest")
    return problems


# --- every registered product ---------------------------------------------------------


def test_registered_products_are_the_enabled_manifests_in_registry_order():
    registry = default_registry()
    assert registered_product_types() == registry.enabled_product_ids()
    assert registered_product_types() == ("personal_auto", "commercial_auto")
    for manifest in registry.manifests:
        if manifest.status != "enabled":
            assert get_product_profile(manifest.product_id) is None, manifest.product_id


@pytest.mark.parametrize("product", registered_product_types())
def test_registered_product_meets_the_contract(product):
    profile = get_product_profile(product)
    assert profile is not None
    assert contract_problems(product, profile, default_registry()) == []


@pytest.mark.parametrize("product", registered_product_types())
def test_registered_product_validators_find_problems_on_an_empty_payload(product):
    # A validator that passes everything would make every result PASS.
    manifest = default_registry().manifest(product)
    for reference in manifest.validators:
        result = _resolve_hook(reference)(_minimal_payload(product), None, None)
        assert result.findings, reference


def test_personal_auto_keeps_its_hook_set():
    profile = get_product_profile("personal_auto")
    for name in RESULT_VERIFICATION_HOOKS:
        assert not hasattr(profile, name), name
    for name in ("matches_policy_text", "matches_fallback_policy_text", "build_prompt"):
        assert not hasattr(profile, name), name
    assert getattr(profile, "supported_document_types", None) is None
    assert get_product_profile("personal_auto", "quote") is profile
    assert product_profiles.AutoProductProfile is type(profile)


def test_commercial_auto_has_every_result_verification_hook():
    profile = get_product_profile("commercial_auto")
    for name in RESULT_VERIFICATION_HOOKS:
        assert callable(getattr(profile, name)), name
    assert default_registry().manifest("commercial_auto").verifier is not None


# --- each guard refuses a broken variant ----------------------------------------------


def _profile_copy(product: str, **overrides):
    """A stand-in profile: the real one's attributes, some replaced or removed."""
    real = get_product_profile(product)
    attributes = {
        name: getattr(real, name)
        for name in (*REQUIRED_HOOKS, *RESULT_VERIFICATION_HOOKS, "supported_document_types")
        if hasattr(real, name)
    }
    attributes["policy_type"] = product
    for name, value in overrides.items():
        if value is None:
            attributes.pop(name, None)
        else:
            attributes[name] = value
    return type(
        "ProbeProfile",
        (),
        {
            name: staticmethod(value) if callable(value) else value
            for name, value in attributes.items()
        },
    )()


def _problems_with(monkeypatch, product: str, profile) -> list[str]:
    monkeypatch.setitem(product_profiles._PROFILES, product, profile)
    get_cached_registry_json.cache_clear()
    try:
        return contract_problems(product, profile, default_registry())
    finally:
        get_cached_registry_json.cache_clear()


def test_the_stand_in_profile_meets_the_contract(monkeypatch):
    for product in registered_product_types():
        assert _problems_with(monkeypatch, product, _profile_copy(product)) == []


def test_a_missing_hook_is_refused(monkeypatch):
    probe = _profile_copy("personal_auto", full_policy_prompt_spec=None)
    assert any("missing hooks" in p for p in _problems_with(monkeypatch, "personal_auto", probe))


def test_half_of_the_verification_hooks_is_refused(monkeypatch):
    probe = _profile_copy("personal_auto", verification_metadata=lambda targets, **kwargs: {})
    problems = _problems_with(monkeypatch, "personal_auto", probe)
    assert any("all or none" in p for p in problems), problems


def test_a_manifest_verifier_without_verification_hooks_is_refused(monkeypatch):
    probe = _profile_copy(
        "commercial_auto", verification_metadata=None, cached_verification_metadata=None
    )
    problems = _problems_with(monkeypatch, "commercial_auto", probe)
    assert any("names a verifier" in p for p in problems), problems


def test_a_schema_requiring_an_undeclared_property_is_refused(monkeypatch):
    real = get_product_profile("personal_auto").response_schema("full_policy")
    broken = {**real, "required": [*real["required"], "compliance"]}
    probe = _profile_copy("personal_auto", response_schema=lambda goal: broken)
    problems = _problems_with(monkeypatch, "personal_auto", probe)
    assert any("undeclared properties ['compliance']" in p for p in problems), problems


@pytest.mark.parametrize(
    ("broken", "reason"),
    [
        ({"type": "ARRAY"}, "ARRAY without items"),
        ({"type": "OBJECT"}, "OBJECT without properties"),
        ({"type": "TEXT"}, "unknown type"),
        ({"type": "STRING", "enum": ["a", "a"]}, "enum"),
        ({"type": "STRING", "nullable": "yes"}, "nullable"),
        ("STRING", "not a schema object"),
    ],
)
def test_schema_problems_sees_each_broken_node(broken, reason):
    schema = {"type": "OBJECT", "properties": {"field": broken}}
    assert any(reason in problem for problem in schema_problems(schema)), schema


def test_a_schema_that_does_not_serialize_is_refused(monkeypatch):
    real = get_product_profile("personal_auto").response_schema("full_policy")
    broken = {
        **real,
        "properties": {**real["properties"], "probe": {"type": "NUMBER", "maximum": float("nan")}},
    }
    probe = _profile_copy("personal_auto", response_schema=lambda goal: broken)
    problems = _problems_with(monkeypatch, "personal_auto", probe)
    assert any("does not serialize" in p for p in problems), problems


def test_a_prompt_registry_code_outside_the_manifest_is_refused(monkeypatch):
    real = json.loads(get_product_profile("personal_auto").compact_registry_json())
    leaked = json.dumps({**real, "CARGO_REEFER": {"f": "cargo"}})
    probe = _profile_copy("personal_auto", compact_registry_json=lambda: leaked)
    problems = _problems_with(monkeypatch, "personal_auto", probe)
    assert any("['CARGO_REEFER'] unused" in p for p in problems), problems


def test_a_profile_that_skips_its_validator_is_refused(monkeypatch):
    from policyextract.validation import ValidationResult

    probe = _profile_copy(
        "personal_auto",
        validate_result=lambda result, context=None, processor=None: ValidationResult(),
    )
    problems = _problems_with(monkeypatch, "personal_auto", probe)
    assert any("does not run" in p for p in problems), problems


def test_a_document_type_that_does_not_resolve_is_refused(monkeypatch):
    probe = _profile_copy(
        "personal_auto", supported_document_types=frozenset({"declarations_page"})
    )
    problems = _problems_with(monkeypatch, "personal_auto", probe)
    assert any("certificate_of_insurance does not resolve" in p for p in problems), problems


def test_a_manifest_code_outside_the_catalog_is_refused():
    registry = default_registry()
    manifest = registry.manifest("personal_auto")
    probe_registry = dataclasses.replace(
        registry,
        manifests=tuple(
            dataclasses.replace(m, legacy_vocabulary_codes=(*m.legacy_vocabulary_codes, "NOPE"))
            if m is manifest
            else m
            for m in registry.manifests
        ),
    )
    problems = contract_problems(
        "personal_auto", get_product_profile("personal_auto"), probe_registry
    )
    assert any("codes outside the catalog ['NOPE']" in p for p in problems), problems


def test_a_validator_reference_that_does_not_resolve_is_refused():
    registry = default_registry()
    probe_registry = dataclasses.replace(
        registry,
        manifests=tuple(
            dataclasses.replace(
                m, validators=("policyextract.products.personal_auto.validators:missing",)
            )
            if m.product_id == "personal_auto"
            else m
            for m in registry.manifests
        ),
    )
    problems = contract_problems(
        "personal_auto", get_product_profile("personal_auto"), probe_registry
    )
    assert any("does not resolve" in p for p in problems), problems


def test_a_version_that_differs_from_the_manifest_is_refused():
    registry = default_registry()
    # The next major of the current version, so it differs whatever VERSION holds.
    major, _, _ = parse_semver(registry.manifest("commercial_auto").version)
    other_version = f"{major + 1}.0.0"
    probe_registry = dataclasses.replace(
        registry,
        manifests=tuple(
            dataclasses.replace(m, version=other_version)
            if m.product_id == "commercial_auto"
            else m
            for m in registry.manifests
        ),
    )
    problems = contract_problems(
        "commercial_auto", get_product_profile("commercial_auto"), probe_registry
    )
    assert any("differs from the manifest" in p for p in problems), problems


@pytest.mark.parametrize("text", ["1.0", "v1.0.0", "1.0.0-beta", "01.0.0", ""])
def test_a_version_file_that_is_not_semver_does_not_read(tmp_path, monkeypatch, text):
    package = tmp_path / "probe_version_package"
    package.mkdir()
    (package / "__init__.py").write_text('"""Probe."""\n', encoding="utf-8")
    (package / "VERSION").write_text(text + "\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(ValueError, match="MAJOR.MINOR.PATCH"):
        read_version_file("probe_version_package")


@pytest.mark.parametrize("product", registered_product_types())
def test_an_enabled_manifest_without_validators_cannot_register(product):
    sources = []
    for module, manifests in default_manifest_sources():
        sources.append(
            (
                module,
                tuple(
                    dataclasses.replace(m, validators=()) if m.product_id == product else m
                    for m in manifests
                ),
            )
        )
    with pytest.raises(RegistryConflictError, match=f"{product} in .* declares no validators"):
        build_registry(iter_families(), sources, catalog_version=CATALOG_VERSION)


# --- profiles come from the registry --------------------------------------------------


def test_profiles_dict_is_built_from_the_enabled_manifests():
    profiles = product_profiles._profiles_for_enabled_products(
        default_registry(), tuple(reversed(product_profiles._PROFILES.values()))
    )
    assert list(profiles) == list(default_registry().enabled_product_ids())
    assert profiles == product_profiles._PROFILES


def test_an_enabled_manifest_without_a_profile_is_refused():
    commercial = get_product_profile("commercial_auto")
    with pytest.raises(RegistryConflictError, match=r"without a profile \['personal_auto'\]"):
        product_profiles._profiles_for_enabled_products(default_registry(), (commercial,))


@pytest.mark.parametrize("product", ["bop", "general_liability", "workers_comp"])
def test_a_profile_without_an_enabled_manifest_is_refused(product):
    stray = _profile_copy("personal_auto", policy_type=product)
    with pytest.raises(
        RegistryConflictError, match=rf"without an enabled manifest \['{product}'\]"
    ):
        product_profiles._profiles_for_enabled_products(
            default_registry(), (*product_profiles._PROFILES.values(), stray)
        )


def test_two_profiles_for_one_product_are_refused():
    personal = get_product_profile("personal_auto")
    with pytest.raises(RegistryConflictError, match="two profiles for product personal_auto"):
        product_profiles._profiles_for_enabled_products(
            default_registry(), (*product_profiles._PROFILES.values(), personal)
        )


# --- import order ---------------------------------------------------------------------
# The Personal Auto package, the shared schema module that re-exports its schemas
# lazily, and the profile registry import in any order, in a fresh interpreter, and
# the lazy names are the package's own objects.

_IMPORT_ORDER_SCRIPTS = (
    "import policyextract.products.personal_auto.profile as profile\n"
    "from policyextract.prompting import schemas\n"
    "assert schemas.PERSONAL_AUTO_POLICY_SCHEMA is profile.schema.PERSONAL_AUTO_POLICY_SCHEMA\n"
    "print('ok')",
    "from policyextract.prompting.schemas import PERSONAL_AUTO_POLICY_SCHEMA\n"
    "from policyextract.products.personal_auto import schema\n"
    "assert PERSONAL_AUTO_POLICY_SCHEMA is schema.PERSONAL_AUTO_POLICY_SCHEMA\n"
    "print('ok')",
    "import policyextract.products.personal_auto.prompts as prompts\n"
    "from policyextract.prompting.prompts import get_extract_all_prompt\n"
    "assert prompts.PERSONAL_AUTO_SCOPE_BLOCK in get_extract_all_prompt('R', 'personal_auto')\n"
    "print('ok')",
    "from policyextract.prompting.schemas import build_complete_policy_schema\n"
    "from policyextract.products import product_profiles\n"
    "schema = build_complete_policy_schema('personal_auto')\n"
    "assert schema is product_profiles._PROFILES['personal_auto'].response_schema('full_policy')\n"
    "assert tuple(product_profiles._PROFILES) == ('personal_auto', 'commercial_auto')\n"
    "print('ok')",
    "import modules.extraction.schemas as shim\n"
    "from policyextract.products.personal_auto import schema\n"
    "assert shim.PERSONAL_AUTO_POLICY_SCHEMA is schema.PERSONAL_AUTO_POLICY_SCHEMA\n"
    "print('ok')",
)


@pytest.mark.parametrize("script", _IMPORT_ORDER_SCRIPTS)
def test_the_personal_auto_package_imports_in_any_order(script):
    from tests.test_product_profiles import _fresh_python

    result = _fresh_python(script)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "ok"

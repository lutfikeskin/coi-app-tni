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

Milestone 3d Phase 4 adds the package contract (``tests/products/package_contract.py``)
for every package under ``policyextract/products/``, found from the directory:
enabled, legacy stubs, or a disabled (scaffolded, unlisted) product. Each package
gets the checks that apply to its state; ``contract_problems`` above now lives
there and runs for every enabled package. A disabled package of this checkout is
checked in a fresh interpreter, so its validation codes are never registered in
the test session. The negative tests below scaffold a probe package with
``scripts/new_product.py``'s templates into a temporary directory added to
``policyextract.products.__path__``, break one property at a time, and expect the
package contract to name it.
"""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import policyextract.products
import policyextract.registry
from policyextract.catalog import CATALOG_VERSION, iter_families
from policyextract.catalog.types import parse_semver, read_version_file
from policyextract.products import product_profiles
from policyextract.products.product_profiles import get_product_profile, registered_product_types
from policyextract.prompting.coverage_registry_minify import get_cached_registry_json
from policyextract.registry import (
    RegistryConflictError,
    build_registry,
    default_manifest_sources,
    default_registry,
)
from tests.products.package_contract import (
    MANIFEST_IMPORTS,
    PRODUCTS_PACKAGE,
    REQUIRED_HOOKS,
    RESULT_VERIFICATION_HOOKS,
    STATES,
    contract_problems,
    discover_product_packages,
    outside_references,
    package_contract,
    routing_module_problems,
    run_package_contract,
    schema_problems,
    static_problems,
)
from tests.products.package_contract import minimal_payload as _minimal_payload
from tests.products.package_contract import resolve_hook as _resolve_hook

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


def test_a_schema_that_is_not_an_object_at_the_top_is_refused(monkeypatch):
    real = get_product_profile("personal_auto").response_schema("full_policy")
    probe = _profile_copy(
        "personal_auto", response_schema=lambda goal: {"type": "ARRAY", "items": real}
    )
    problems = _problems_with(monkeypatch, "personal_auto", probe)
    assert any("the full-policy schema is not an OBJECT" in p for p in problems), problems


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


# --- every product package (Milestone 3d Phase 4) -------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCTS_DIR = REPO_ROOT / "policyextract" / "products"
PACKAGES = discover_product_packages(PRODUCTS_DIR)


def _listed_packages() -> set[str]:
    """Packages whose manifest module ``default_manifest_sources()`` lists."""
    return {name.split(".")[2] for name, _manifests in default_manifest_sources()}


def _package_result(package: str) -> tuple[str | None, list[str]]:
    if package in _listed_packages():
        return package_contract(package)
    # A disabled package runs in a fresh interpreter: importing it would register
    # its validation codes in this session.
    result = run_package_contract(REPO_ROOT, [package])["results"][package]
    return result["state"], result["problems"]


def test_the_contract_finds_every_package_in_the_directory():
    assert {"commercial_auto", "legacy_stubs", "personal_auto"} <= set(PACKAGES)
    assert _listed_packages() <= set(PACKAGES)
    assert set(registered_product_types()) <= set(PACKAGES)


@pytest.mark.parametrize("package", PACKAGES)
def test_every_product_package_meets_the_package_contract(package):
    state, problems = _package_result(package)
    assert problems == []
    assert state in STATES
    if package in _listed_packages():
        assert state in ("enabled", "legacy_stubs"), state
    else:
        assert state == "disabled", state


def test_the_package_states_are_the_registrys():
    states = {package: package_contract(package)[0] for package in _listed_packages()}
    registry = default_registry()
    enabled = {package for package, state in states.items() if state == "enabled"}
    assert enabled == set(registered_product_types())
    stub_ids = {
        manifest.product_id
        for package, state in states.items()
        if state == "legacy_stubs"
        for manifest in importlib.import_module(f"{PRODUCTS_PACKAGE}.{package}.manifest").MANIFESTS
    }
    assert stub_ids == {m.product_id for m in registry.manifests if m.status == "legacy_stub"}


def test_every_line_hint_is_declared_by_a_registered_routing_module():
    declared = set()
    for package in _listed_packages():
        for name in ("routing", "routing_hints"):
            try:
                module = importlib.import_module(f"{PRODUCTS_PACKAGE}.{package}.{name}")
            except ModuleNotFoundError:
                continue
            declared |= {id(value) for value in vars(module).values()}
    assert all(id(hint) in declared for hint in product_profiles.POLICY_LINE_HINTS)


def test_the_manifest_import_rule_is_the_registry_builder_tests():
    from tests.catalog.test_registry_builder import _MANIFEST_IMPORTS

    assert MANIFEST_IMPORTS == _MANIFEST_IMPORTS


# --- discovery and the static checks ---------------------------------------------------


def test_discovery_finds_a_directory_without_an_init_and_skips_bytecode_leftovers(tmp_path):
    products = tmp_path / "products"
    (products / "with_init").mkdir(parents=True)
    (products / "with_init" / "__init__.py").write_text('"""Probe."""\n', encoding="utf-8")
    (products / "namespace_only").mkdir()
    (products / "namespace_only" / "schema.py").write_text("SCHEMA = {}\n", encoding="utf-8")
    (products / "version_only").mkdir()
    (products / "version_only" / "VERSION").write_text("0.1.0\n", encoding="utf-8")
    (products / "deleted" / "__pycache__").mkdir(parents=True)
    (products / "deleted" / "__pycache__" / "manifest.cpython-312.pyc").write_bytes(b"")
    (products / "__pycache__").mkdir()
    (products / "module.py").write_text("X = 1\n", encoding="utf-8")
    assert discover_product_packages(products) == ("namespace_only", "version_only", "with_init")
    assert "namespace_only: not a package (no __init__.py)" in static_problems(
        products, "namespace_only"
    )


@pytest.mark.parametrize(
    ("source", "statement"),
    [
        ("HINTS = ()\nif HINTS:\n    HINTS = ()\n", "If"),
        ("HINTS = []\nfor phrase in ('a',):\n    HINTS.append(phrase)\n", "For"),
        ("print('routing')\n", "Expr"),
        ("try:\n    import json\nexcept ImportError:\n    json = None\n", "Try"),
        ("HINTS = []\nHINTS += ['a']\n", "AugAssign"),
        ("class Hint:\n    pass\n", "ClassDef"),
    ],
)
def test_a_routing_module_that_runs_statements_is_refused(source, statement):
    problems = routing_module_problems(source, "probe/routing.py")
    assert any(f"runs a {statement} statement" in problem for problem in problems), problems


def test_declarations_and_definitions_are_declarative_routing():
    source = (
        '"""Doc."""\n'
        "from policyextract.registry.text_hints import PolicyTextHint\n"
        "import json\n"
        "HINT = PolicyTextHint(policy_type='x', phrase_groups=(('a',),))\n"
        "HINTS: tuple = (HINT,)\n"
        "def matches(text):\n    return 'a' in text\n"
    )
    assert routing_module_problems(source, "probe/routing.py") == []


_REFERENCE_SPELLINGS = {
    "pipeline/absolute.py": "from policyextract.products.contract_probe import profile\n",
    "pipeline/module.py": "import policyextract.products.contract_probe.validators\n",
    "pipeline/relative.py": "from ..products.contract_probe.schema import SCHEMA\n",
    "pipeline/relative_name.py": "def later():\n    from ..products import contract_probe\n",
    "pipeline/hook.py": 'HOOK = "policyextract.products.contract_probe.validators:validate"\n',
    "pipeline/literal.py": (
        "import importlib\nimportlib.import_module('policyextract.products.contract_probe')\n"
    ),
    "products/glue.py": "from .contract_probe import profile\n",
    "products/other/use.py": "from ..contract_probe.profile import PROFILE\n",
}


@pytest.mark.parametrize("relative", sorted(_REFERENCE_SPELLINGS))
def test_each_reference_to_a_package_from_outside_is_found(tmp_path, relative):
    library = tmp_path / "policyextract"
    (library / "products" / "contract_probe").mkdir(parents=True)
    (library / "products" / "contract_probe" / "own.py").write_text(
        "from policyextract.products.contract_probe import schema\n", encoding="utf-8"
    )
    path = library / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_REFERENCE_SPELLINGS[relative], encoding="utf-8")
    found = outside_references("contract_probe", library, library / "products")
    assert found and all(item.startswith(f"{relative}:") for item in found), found


def test_names_that_only_look_like_the_package_are_not_references(tmp_path):
    library = tmp_path / "policyextract"
    (library / "pipeline").mkdir(parents=True)
    (library / "pipeline" / "near.py").write_text(
        'A = "policyextract.products.contract_probe_two"\n'
        'B = "contract_probe"\n'
        "from policyextract.products import product_profiles\n",
        encoding="utf-8",
    )
    assert outside_references("contract_probe", library, library / "products") == []


# --- a scaffolded probe package --------------------------------------------------------

PROBE = "contract_probe"
_SCAFFOLD_SCRIPT = REPO_ROOT / "scripts" / "new_product.py"


def _scaffold_script():
    # The scaffold test loads the script under the same name; reuse that module.
    name = "new_product_script"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, _SCAFFOLD_SCRIPT)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def _forget_probe_modules() -> None:
    """Unload the probe package, and drop the attribute its import set on the parent."""
    for name in [m for m in sys.modules if m == f"{PRODUCTS_PACKAGE}.{PROBE}"]:
        del sys.modules[name]
    for name in [m for m in sys.modules if m.startswith(f"{PRODUCTS_PACKAGE}.{PROBE}.")]:
        del sys.modules[name]
    if hasattr(policyextract.products, PROBE):
        delattr(policyextract.products, PROBE)


@pytest.fixture
def probe(tmp_path, monkeypatch):
    """The scaffold's package for PROBE, importable from a temporary directory."""
    products = tmp_path / "products"
    prefix = f"policyextract/products/{PROBE}/"
    for relative, content in _scaffold_script().planned_files(PROBE).items():
        if not relative.startswith(prefix):
            continue
        if relative.endswith("validators.py"):
            # A literal code instead of a registered one: this runs in the test session.
            registration = 'register_validation_code("VALIDATORS_NOT_WRITTEN")'
            assert content.count(registration) == 1
            content = content.replace(registration, '"VALIDATORS_NOT_WRITTEN"')
        path = products / PROBE / relative[len(prefix) :]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _forget_probe_modules()
    monkeypatch.setattr(
        policyextract.products, "__path__", [*policyextract.products.__path__, str(products)]
    )
    importlib.invalidate_caches()

    def edit(relative: str, old: str | None = None, new: str = "") -> None:
        path = products / PROBE / relative
        if old is None:
            path.unlink()
            return
        text = path.read_text(encoding="utf-8")
        assert text.count(old) == 1, (relative, old)
        path.write_text(text.replace(old, new), encoding="utf-8")

    def check() -> tuple[str | None, list[str]]:
        get_cached_registry_json.cache_clear()
        try:
            return package_contract(PROBE, products_dir=products)
        finally:
            get_cached_registry_json.cache_clear()

    yield SimpleNamespace(products=products, edit=edit, check=check)
    _forget_probe_modules()
    get_cached_registry_json.cache_clear()


def test_the_scaffolded_probe_meets_the_contract_while_disabled(probe):
    assert probe.check() == ("disabled", [])


_MANIFEST_VALIDATORS = (
    f'validators=("policyextract.products.{PROBE}.validators:validate_{PROBE}",),'
)
_SCHEMA_REQUIRED = '"required": ["classification", "policy", "coverages"],'
_NO_HINTS = "POLICY_TEXT_HINTS: tuple[PolicyTextHint, ...] = ()"
_SCHEMA_CONSTANT = f"{PROBE.upper()}_POLICY_SCHEMA"


_HOOK_MODULE = f"policyextract.products.{PROBE}.validators"


def _verifier(attribute: str) -> str:
    return f'{_MANIFEST_VALIDATORS}\n    verifier="{_HOOK_MODULE}:{attribute}",'


def _hints(policy_type: str, phrase_groups: str) -> str:
    return (
        "POLICY_TEXT_HINTS: tuple[PolicyTextHint, ...] = (\n"
        f"    PolicyTextHint(policy_type={policy_type!r}, phrase_groups={phrase_groups}),\n"
        ")"
    )


# (what breaks, edits as (file, old, new) with old None to delete the file, the problem)
_BROKEN_VARIANTS = {
    "VERSION is missing": ([("VERSION", None, "")], f"{PROBE}: missing VERSION"),
    "manifest.py is missing": ([("manifest.py", None, "")], f"{PROBE}: missing manifest.py"),
    "__init__.py is missing": ([("__init__.py", None, "")], "not a package (no __init__.py)"),
    "__init__.py imports": (
        [("__init__.py", '"""\n', '"""\n\nimport json\n')],
        "__init__.py imports or runs code",
    ),
    "VERSION is not semver": ([("VERSION", "0.1.0\n", "0.1\n")], "VERSION does not parse"),
    "the manifest version differs": (
        [("manifest.py", "version=read_version_file(__package__),", 'version="0.2.0",')],
        "version 0.2.0 differs from VERSION 0.1.0",
    ),
    "the manifest imports a shared module": (
        [
            (
                "manifest.py",
                "from policyextract.catalog.types import",
                "from policyextract.validation import rules\nfrom policyextract.catalog.types import",
            )
        ],
        "manifest.py imports ['policyextract.validation']",
    ),
    "MANIFESTS is a list": (
        [("manifest.py", "MANIFESTS = (MANIFEST,)", "MANIFESTS = [MANIFEST]")],
        "MANIFESTS is not a non-empty tuple of manifests",
    ),
    "MANIFESTS holds something else": (
        [("manifest.py", "MANIFESTS = (MANIFEST,)", "MANIFESTS = (MANIFEST, PRODUCT_ID)")],
        "MANIFESTS is not a non-empty tuple of manifests",
    ),
    "MANIFESTS declares the product twice": (
        [("manifest.py", "MANIFESTS = (MANIFEST,)", "MANIFESTS = (MANIFEST, MANIFEST)")],
        "MANIFESTS declares a product twice",
    ),
    "the manifest names another product": (
        [("manifest.py", f'PRODUCT_ID = "{PROBE}"', 'PRODUCT_ID = "other_probe"')],
        f"a product package declares one manifest, for {PROBE!r}",
    ),
    "the manifest takes an enabled product's id": (
        [("manifest.py", f'PRODUCT_ID = "{PROBE}"', 'PRODUCT_ID = "personal_auto"')],
        "personal_auto is already enabled by another package",
    ),
    "the manifest takes the unscoped policy type": (
        [("manifest.py", f'PRODUCT_ID = "{PROBE}"', 'PRODUCT_ID = "unknown"')],
        "unknown is the unscoped policy type",
    ),
    "a disabled manifest is a legacy stub": (
        [("manifest.py", 'status="enabled",', 'status="legacy_stub",')],
        "a disabled package's manifest has status 'enabled'",
    ),
    "the manifest names a code outside the catalog": (
        [
            (
                "manifest.py",
                "legacy_constraint=LegacyConstraint(allowed_families=()),",
                'legacy_constraint=LegacyConstraint(allowed_families=()),\n    legacy_vocabulary_codes=("NOPE",),',
            )
        ],
        f"{PROBE} names codes outside the catalog ['NOPE']",
    ),
    "the registry does not build with it": (
        [
            (
                "manifest.py",
                "capabilities=frozenset(),",
                'capabilities=frozenset({"no_such_flag"}),',
            )
        ],
        "the registry does not build with its manifest listed",
    ),
    "no validators": (
        [("manifest.py", _MANIFEST_VALIDATORS, "validators=(),")],
        f"{PROBE}: no validators",
    ),
    "a validator that does not resolve": (
        [("manifest.py", f":validate_{PROBE}", ":missing_validator")],
        f"{PROBE}: validator {_HOOK_MODULE}:missing_validator does not resolve",
    ),
    "a validator that is not callable": (
        [("manifest.py", f":validate_{PROBE}", ":VALIDATORS_NOT_WRITTEN")],
        f"{PROBE}: validator {_HOOK_MODULE}:VALIDATORS_NOT_WRITTEN is not callable",
    ),
    "a hook reference that does not resolve": (
        [("manifest.py", _MANIFEST_VALIDATORS, _verifier("missing_verifier"))],
        f"{PROBE}: hook {_HOOK_MODULE}:missing_verifier does not resolve",
    ),
    "a hook reference that is not callable": (
        [("manifest.py", _MANIFEST_VALIDATORS, _verifier("VALIDATORS_NOT_WRITTEN"))],
        f"{PROBE}: hook {_HOOK_MODULE}:VALIDATORS_NOT_WRITTEN is not callable",
    ),
    "validators.py is missing": ([("validators.py", None, "")], f"{PROBE}: missing validators.py"),
    "profile.py is missing": ([("profile.py", None, "")], f"{PROBE}: missing profile.py"),
    "schema.py is missing": ([("schema.py", None, "")], f"{PROBE}: missing schema.py"),
    "prompts.py is missing": ([("prompts.py", None, "")], f"{PROBE}: missing prompts.py"),
    "the routing module is missing": (
        [("routing.py", None, "")],
        f"{PROBE}: missing a routing module",
    ),
    "a module does not import": (
        [("schema.py", "from policyextract", "raise RuntimeError('probe')\nfrom policyextract")],
        f"{PRODUCTS_PACKAGE}.{PROBE}.schema does not import",
    ),
    "the profile constant is missing": (
        [("profile.py", f"{PROBE.upper()}_PROFILE = ", "PROBE_PROFILE = ")],
        f"no profile {PROBE.upper()}_PROFILE in profile.py",
    ),
    "a required hook is missing": (
        [
            (
                "profile.py",
                "    def prompt_scope(self) -> str:\n        return self.policy_type\n\n",
                "",
            )
        ],
        "missing hooks ['prompt_scope']",
    ),
    "half of the verification hooks": (
        [
            (
                "profile.py",
                "    def evaluation_requirements(self) -> dict:",
                "    def verification_metadata(self, targets, **kwargs):\n        return {}\n\n"
                "    def evaluation_requirements(self) -> dict:",
            )
        ],
        "verification hooks must be all or none",
    ),
    "validate_result skips the validator": (
        [
            (
                "profile.py",
                f"return validate_{PROBE}(final_result, context, processor)",
                f"return type(validate_{PROBE}({{}}))()",
            )
        ],
        "validate_result does not run",
    ),
    "the schema requires an undeclared property": (
        [
            (
                "schema.py",
                _SCHEMA_REQUIRED,
                '"required": ["classification", "policy", "coverages", "compliance"],',
            )
        ],
        "required names undeclared properties ['compliance']",
    ),
    "the schema is not an OBJECT at the top": (
        [
            (
                "schema.py",
                f"{_SCHEMA_REQUIRED}\n}}\n",
                f"{_SCHEMA_REQUIRED}\n}}\n{_SCHEMA_CONSTANT} = "
                f'{{"type": "ARRAY", "items": {_SCHEMA_CONSTANT}}}\n',
            )
        ],
        f"{PROBE}: the full-policy schema is not an OBJECT",
    ),
    "routing runs a statement": (
        [("routing.py", _NO_HINTS, _NO_HINTS + "\nif not POLICY_TEXT_HINTS:\n    pass")],
        "routing runs a If statement at import",
    ),
    "a hint routes to another product": (
        [("routing.py", _NO_HINTS, _hints("commercial_auto", "(('probe line',),)"))],
        "routes to 'commercial_auto', which this package does not declare",
    ),
    "a hint phrase is not lowercase": (
        [("routing.py", _NO_HINTS, _hints(PROBE, "(('Probe Line',),)"))],
        "phrase 'Probe Line' is not lowercase",
    ),
    "a hint has no phrase group": (
        [("routing.py", _NO_HINTS, _hints(PROBE, "()"))],
        "phrase_groups is not a non-empty tuple",
    ),
    "a hint has an empty phrase": (
        [("routing.py", _NO_HINTS, _hints(PROBE, "(('',),)"))],
        "a phrase is not a non-empty string",
    ),
    "the manifest does not import": (
        [("manifest.py", "MANIFESTS = (MANIFEST,)", "raise RuntimeError('probe')")],
        f"{PROBE}: manifest.py does not import",
    ),
    "a hint has an empty phrase group": (
        [("routing.py", _NO_HINTS, _hints(PROBE, "((),)"))],
        "a phrase group is not a non-empty tuple",
    ),
    "a hint is declared outside a routing module": (
        [
            (
                "profile.py",
                "from dataclasses import dataclass\n",
                "from dataclasses import dataclass\n\n"
                "from policyextract.registry.text_hints import PolicyTextHint\n\n"
                f"PROBE_HINT = PolicyTextHint(policy_type={PROBE!r}, "
                "phrase_groups=(('probe line',),))\n",
            )
        ],
        "policy-text hint profile.PROBE_HINT is declared outside a routing module",
    ),
}


@pytest.mark.parametrize("variant", sorted(_BROKEN_VARIANTS))
def test_each_broken_package_property_is_refused(probe, variant):
    edits, expected = _BROKEN_VARIANTS[variant]
    for relative, old, new in edits:
        probe.edit(relative, old, new)
    _state, problems = probe.check()
    assert any(expected in problem for problem in problems), problems


def test_a_valid_hint_of_the_disabled_probe_passes(probe):
    probe.edit("routing.py", _NO_HINTS, _hints(PROBE, "(('probe line', 'probe lines'),)"))
    assert probe.check() == ("disabled", [])


def test_a_disabled_package_the_library_imported_is_refused(probe):
    importlib.import_module(f"{PRODUCTS_PACKAGE}.{PROBE}.routing")
    _state, problems = probe.check()
    assert any("the library imported the disabled package" in p for p in problems), problems


def test_a_disabled_package_named_from_outside_is_refused(probe):
    other = probe.products / "other_probe"
    other.mkdir()
    (other / "__init__.py").write_text('"""Probe."""\n', encoding="utf-8")
    (other / "glue.py").write_text(f"from ..{PROBE} import schema\n", encoding="utf-8")
    _state, problems = probe.check()
    assert f"{PROBE}: disabled, but other_probe/glue.py:1: names {PRODUCTS_PACKAGE}.{PROBE}" in (
        problems
    ), problems


def test_a_disabled_hint_in_the_line_hint_order_is_refused(probe, monkeypatch):
    probe.edit("routing.py", _NO_HINTS, _hints(PROBE, "(('probe line',),)"))
    routing = importlib.import_module(f"{PRODUCTS_PACKAGE}.{PROBE}.routing")
    monkeypatch.setattr(
        product_profiles,
        "POLICY_LINE_HINTS",
        (*product_profiles.POLICY_LINE_HINTS, *routing.POLICY_TEXT_HINTS),
    )
    _state, problems = probe.check()
    assert any("of a disabled package is in POLICY_LINE_HINTS" in p for p in problems), problems


def test_a_profile_listed_for_a_disabled_product_is_refused(probe, monkeypatch):
    monkeypatch.setitem(product_profiles._PROFILES, PROBE, _profile_copy("personal_auto"))
    _state, problems = probe.check()
    assert f"{PROBE}: a profile is listed for the disabled {PROBE}" in problems, problems


def _list_sources(monkeypatch, *extra: tuple[str, tuple]) -> None:
    sources = (*default_manifest_sources(), *extra)
    monkeypatch.setattr(policyextract.registry, "default_manifest_sources", lambda: sources)


def test_a_manifest_module_listed_twice_is_refused(probe, monkeypatch):
    manifest = importlib.import_module(f"{PRODUCTS_PACKAGE}.{PROBE}.manifest")
    _forget_probe_modules()
    entry = (manifest.__name__, manifest.MANIFESTS)
    _list_sources(monkeypatch, entry, entry)
    _state, problems = probe.check()
    assert any("is listed 2 times in the manifest sources" in p for p in problems), problems


def test_a_listed_product_without_a_listed_profile_is_refused(probe, monkeypatch):
    manifest = importlib.import_module(f"{PRODUCTS_PACKAGE}.{PROBE}.manifest")
    _forget_probe_modules()
    _list_sources(monkeypatch, (manifest.__name__, manifest.MANIFESTS))
    state, problems = probe.check()
    assert state == "enabled"
    assert f"{PROBE}: {PROBE} is not in the registry" in problems, problems
    assert f"{PROBE}: product_profiles does not list {PROBE.upper()}_PROFILE" in problems


def test_a_package_mixing_manifest_statuses_is_refused(probe, monkeypatch):
    probe.edit(
        "manifest.py",
        "MANIFESTS = (MANIFEST,)",
        "MANIFESTS = (\n    MANIFEST,\n    ProductManifest(\n"
        f'        product_id="{PROBE}_stub",\n        version=MANIFEST.version,\n'
        '        status="legacy_stub",\n        composition="monoline",\n    ),\n)',
    )
    manifest = importlib.import_module(f"{PRODUCTS_PACKAGE}.{PROBE}.manifest")
    _forget_probe_modules()
    _list_sources(monkeypatch, (manifest.__name__, manifest.MANIFESTS))
    state, problems = probe.check()
    assert state is None
    assert any("mixes manifest statuses ['enabled', 'legacy_stub']" in p for p in problems)


def test_a_stray_manifest_module_of_a_package_is_refused(monkeypatch):
    _list_sources(monkeypatch, (f"{PRODUCTS_PACKAGE}.personal_auto.extra_manifest", ()))
    _state, problems = package_contract("personal_auto")
    assert any("the manifest sources list" in p and "extra_manifest" in p for p in problems)


def test_a_registry_holding_another_manifest_is_refused(monkeypatch):
    # The package's MANIFESTS changes, not the registry: patching default_registry
    # would fill the library's caches (capability holders, views) from a probe.
    from policyextract.products.personal_auto import manifest as manifest_module

    changed = dataclasses.replace(manifest_module.MANIFEST, capabilities=frozenset())
    monkeypatch.setattr(manifest_module, "MANIFESTS", (changed,))
    _state, problems = package_contract("personal_auto")
    assert "personal_auto: the registry holds another personal_auto" in problems, problems


def test_a_legacy_stub_with_a_profile_is_refused(monkeypatch):
    stray = _profile_copy("personal_auto", policy_type="bop")
    monkeypatch.setitem(product_profiles._PROFILES, "bop", stray)
    _state, problems = package_contract("legacy_stubs")
    assert "legacy_stubs: legacy stubs ['bop'] have profiles" in problems, problems


def test_a_registered_hint_missing_from_the_line_hint_order_is_refused(monkeypatch):
    from policyextract.products.personal_auto import routing_hints

    monkeypatch.setattr(
        product_profiles,
        "POLICY_LINE_HINTS",
        tuple(
            hint
            for hint in product_profiles.POLICY_LINE_HINTS
            if hint is not routing_hints.PERSONAL_AUTO_YOUR_CAR_HINT
        ),
    )
    _state, problems = package_contract("personal_auto")
    assert any("PERSONAL_AUTO_YOUR_CAR_HINT is not in POLICY_LINE_HINTS" in p for p in problems)


def test_an_enabled_package_meets_the_full_registry_contract(monkeypatch):
    from policyextract.products.personal_auto import profile as profile_module

    broken = _profile_copy("personal_auto", full_policy_prompt_spec=None)
    monkeypatch.setattr(profile_module, "PERSONAL_AUTO_PROFILE", broken)
    monkeypatch.setitem(product_profiles._PROFILES, "personal_auto", broken)
    get_cached_registry_json.cache_clear()
    try:
        _state, problems = package_contract("personal_auto")
    finally:
        get_cached_registry_json.cache_clear()
    assert any("missing hooks ['full_policy_prompt_spec']" in p for p in problems), problems


def test_an_enabled_profile_that_is_not_the_listed_one_is_refused(monkeypatch):
    from policyextract.products.personal_auto import profile as profile_module

    monkeypatch.setattr(profile_module, "PERSONAL_AUTO_PROFILE", _profile_copy("personal_auto"))
    _state, problems = package_contract("personal_auto")
    assert "personal_auto: product_profiles does not list PERSONAL_AUTO_PROFILE" in problems

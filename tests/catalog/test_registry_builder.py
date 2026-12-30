"""The product registry builder refuses inconsistent catalogs and manifests.

Every conflict is built from small synthetic, in-memory families and manifests,
so each test shows one broken variant and the error it must raise. Errors that
involve two sources name both modules.
"""

from __future__ import annotations

import ast
import dataclasses
import importlib
from pathlib import Path

import pytest

from policyextract.catalog import CATALOG_VERSION, iter_families, shapes
from policyextract.catalog.types import (
    AttachLevel,
    CoverageDefinition,
    CoverageUsage,
    LegacyConstraint,
    LimitStructure,
    LineUsage,
    ProductManifest,
    parse_semver,
)
from policyextract.pipeline.cache_version import POLICY_TYPE_ENUM
from policyextract.products.product_profiles import registered_product_types
from policyextract.registry import (
    RegistryConflictError,
    build_registry,
    default_manifest_sources,
    default_registry,
    legacy_views,
)
from policyextract.registry.builder import shape_widening

LIBRARY_ROOT = Path(__file__).resolve().parents[2] / "policyextract"

FAMILY_A = "probe.families.alpha"
FAMILY_B = "probe.families.beta"
PRODUCT_MODULE = "probe.products.widget.manifest"
OTHER_PRODUCT_MODULE = "probe.products.gadget.manifest"
VALIDATOR = "policyextract.validation.result:ValidationResult"


def _definition(code: str, index: int, **changes) -> CoverageDefinition:
    values = {
        "code": code,
        "family": "alpha_family",
        "display_name": f"{code} display",
        "shape": shapes.OCCURRENCE,
        "line_tag": "auto",
        "legacy_registry_index": index,
    }
    values.update(changes)
    if values.get("prompt_aliases") and "legacy_vocabulary_index" not in values:
        # A vocabulary entry needs a position in the vocabulary view.
        values["legacy_vocabulary_index"] = index
    return CoverageDefinition(**values)


def _manifest(product_id: str = "widget", codes=("ALPHA",), **changes) -> ProductManifest:
    values = {
        "product_id": product_id,
        "version": "1.0.0",
        "status": "enabled",
        "composition": "monoline",
        "lines": (
            LineUsage(
                line_id="auto",
                lines_kind="commercial",
                risk_units=(AttachLevel.VEHICLE,),
                coverages=tuple(CoverageUsage(code=code) for code in codes),
            ),
        ),
        "validators": (VALIDATOR,),
    }
    values.update(changes)
    return ProductManifest(**values)


def _build(families, manifests=()):
    return build_registry(families, manifests, catalog_version="1.0.0")


def _conflict(families, manifests=()) -> RegistryConflictError:
    with pytest.raises(RegistryConflictError) as caught:
        _build(families, manifests)
    return caught.value


def _assert_names(error: RegistryConflictError, *modules: str) -> None:
    message = str(error)
    for module in modules:
        assert module in message, message
        assert module in error.modules, error.modules


# --- a clean synthetic registry builds ------------------------------------------


def test_clean_synthetic_registry_builds_in_legacy_order():
    families = [
        (FAMILY_A, (_definition("ALPHA", 1),)),
        (FAMILY_B, (_definition("BETA", 0, family="beta_family"),)),
    ]
    built = _build(families, [(PRODUCT_MODULE, (_manifest(codes=("ALPHA", "BETA")),))])
    assert [d.code for d in built.definitions] == ["BETA", "ALPHA"]
    assert built.definition_modules == {"ALPHA": FAMILY_A, "BETA": FAMILY_B}
    assert built.enabled_product_ids() == ("widget",)


# --- catalog conflicts -------------------------------------------------------------


def test_one_code_defined_differently_in_two_modules_names_both():
    error = _conflict(
        [
            (FAMILY_A, (_definition("ALPHA", 0),)),
            (FAMILY_B, (_definition("ALPHA", 1, shape=shapes.CSL),)),
        ]
    )
    assert "defined differently" in str(error)
    _assert_names(error, FAMILY_A, FAMILY_B)


def test_one_code_defined_twice_identically_is_still_refused():
    definition = _definition("ALPHA", 0)
    error = _conflict([(FAMILY_A, (definition,)), (FAMILY_B, (definition,))])
    assert "defined twice" in str(error)
    _assert_names(error, FAMILY_A, FAMILY_B)


def test_alias_resolving_to_two_codes_names_both_modules():
    error = _conflict(
        [
            (FAMILY_A, (_definition("ALPHA", 0, prompt_aliases=("Shared Words",)),)),
            (
                FAMILY_B,
                (
                    _definition(
                        "BETA",
                        1,
                        normalization_aliases=("shared  words",),
                        legacy_alias_index=0,
                    ),
                ),
            ),
        ]
    )
    assert "ALPHA" in str(error) and "BETA" in str(error)
    _assert_names(error, FAMILY_A, FAMILY_B)


def test_alias_repeated_for_the_same_code_is_allowed():
    definition = _definition(
        "ALPHA",
        0,
        prompt_aliases=("alpha words",),
        normalization_aliases=("alpha words",),
        legacy_alias_index=0,
        legacy_vocabulary_index=0,
    )
    assert _build([(FAMILY_A, (definition,))]).definition("ALPHA") == definition


def test_legacy_order_index_used_twice_names_both_modules():
    error = _conflict(
        [
            (FAMILY_A, (_definition("ALPHA", 0),)),
            (FAMILY_B, (_definition("BETA", 0),)),
        ]
    )
    assert "legacy registry index 0" in str(error)
    _assert_names(error, FAMILY_A, FAMILY_B)


def test_vocabulary_data_without_a_vocabulary_position_is_refused():
    error = _conflict([(FAMILY_A, (_definition("ALPHA", 0, requires_limit=True),))])
    assert "legacy_vocabulary_index" in str(error)
    _assert_names(error, FAMILY_A)


def test_normalization_aliases_without_an_alias_position_are_refused():
    error = _conflict([(FAMILY_A, (_definition("ALPHA", 0, normalization_aliases=("a",)),))])
    _assert_names(error, FAMILY_A)


def test_catalog_version_must_be_semver():
    with pytest.raises(RegistryConflictError, match="MAJOR.MINOR.PATCH"):
        build_registry([], [], catalog_version="2026.12.02")


# --- manifest conflicts ------------------------------------------------------------


def _alpha_family():
    return [(FAMILY_A, (_definition("ALPHA", 0, prompt_aliases=("alpha",)),))]


def test_enabled_product_without_validators_cannot_register():
    error = _conflict(_alpha_family(), [(PRODUCT_MODULE, (_manifest(validators=()),))])
    assert "declares no validators" in str(error)
    _assert_names(error, PRODUCT_MODULE)
    stub = _manifest(status="legacy_stub", validators=(), lines=())
    assert _build(_alpha_family(), [(PRODUCT_MODULE, (stub,))]).enabled_product_ids() == ()


def test_hook_reference_must_name_a_library_attribute():
    for hook in ("validate_widget", "core.widgets:validate", "policyextract.widget"):
        error = _conflict(_alpha_family(), [(PRODUCT_MODULE, (_manifest(validators=(hook,)),))])
        _assert_names(error, PRODUCT_MODULE)


def test_usage_of_an_unknown_code_is_refused():
    error = _conflict(_alpha_family(), [(PRODUCT_MODULE, (_manifest(codes=("GAMMA",)),))])
    assert "GAMMA" in str(error)
    _assert_names(error, PRODUCT_MODULE)


def test_usage_listed_twice_is_refused():
    error = _conflict(_alpha_family(), [(PRODUCT_MODULE, (_manifest(codes=("ALPHA", "ALPHA")),))])
    _assert_names(error, PRODUCT_MODULE)


def test_shape_override_may_narrow_but_never_widen():
    def manifest_with(override):
        line = LineUsage(
            line_id="auto",
            lines_kind="commercial",
            risk_units=(),
            coverages=(CoverageUsage(code="ALPHA", shape_override=override),),
        )
        return _manifest(lines=(line,))

    families = [(FAMILY_A, (_definition("ALPHA", 0, shape=shapes.CSL_OR_OCCURRENCE),))]
    _build(families, [(PRODUCT_MODULE, (manifest_with(shapes.CSL),))])
    error = _conflict(families, [(PRODUCT_MODULE, (manifest_with(shapes.SPLIT_BI),))])
    assert "widens" in str(error)
    _assert_names(error, PRODUCT_MODULE, FAMILY_A)


def test_shape_widening_reasons():
    assert shape_widening(shapes.CSL_OR_OCCURRENCE, shapes.CSL) == []
    assert shape_widening(shapes.CSL, shapes.CSL_OR_OCCURRENCE)
    assert shape_widening(shapes.OCCURRENCE, shapes.NON_TRUCKING_OCCURRENCE)
    no_deductible = dataclasses.replace(shapes.DEDUCTIBLE_ONLY, deductible_required=False)
    assert shape_widening(shapes.DEDUCTIBLE_ONLY, no_deductible) == [
        "drops the required deductible"
    ]
    required = dataclasses.replace(shapes.CSL, required=shapes.CSL.optional, optional=())
    assert shape_widening(required, shapes.CSL)
    assert shape_widening(shapes.CSL, required) == []


# Overrides that widen OCCURRENCE in exactly one way each, with the one reason.
_OCCURRENCE_NO_DESCRIPTOR = dataclasses.replace(shapes.OCCURRENCE, descriptor_allowed=False)
_SINGLE_WIDENINGS = {
    "adds a structure": (
        shapes.OCCURRENCE,
        dataclasses.replace(
            shapes.OCCURRENCE,
            legacy_allowed_structures=(LimitStructure.PER_OCCURRENCE, LimitStructure.CSL),
        ),
        "adds structures ['csl']",
    ),
    "allows a descriptor": (
        _OCCURRENCE_NO_DESCRIPTOR,
        shapes.OCCURRENCE,
        "allows a limit descriptor",
    ),
}


@pytest.mark.parametrize("widening", sorted(_SINGLE_WIDENINGS))
def test_each_single_widening_is_refused_on_its_own(widening):
    base, override, reason = _SINGLE_WIDENINGS[widening]
    assert shape_widening(base, override) == [reason]
    assert shape_widening(override, base) == []
    line = LineUsage(
        line_id="auto",
        lines_kind="commercial",
        risk_units=(),
        coverages=(CoverageUsage(code="ALPHA", shape_override=override),),
    )
    families = [(FAMILY_A, (_definition("ALPHA", 0, shape=base),))]
    error = _conflict(families, [(PRODUCT_MODULE, (_manifest(lines=(line,)),))])
    assert reason in str(error)
    _assert_names(error, PRODUCT_MODULE, FAMILY_A)


@pytest.mark.parametrize(
    "constraint",
    [
        LegacyConstraint(allowed_families=("alpha_family", "gamma_family")),
        LegacyConstraint(allowed_families=("alpha_family",), forbidden_codes=("GAMMA",)),
    ],
    ids=["unknown family", "unknown forbidden code"],
)
def test_a_legacy_constraint_naming_an_unknown_family_or_code_is_refused(constraint):
    # The constraint still admits exactly the manifest's usages (ALPHA), so only the
    # unknown name can refuse it.
    error = _conflict(
        _alpha_family(), [(PRODUCT_MODULE, (_manifest(legacy_constraint=constraint),))]
    )
    assert "legacy constraint names unknown" in str(error)
    _assert_names(error, PRODUCT_MODULE)


def test_usage_level_outside_the_definition_names_both_modules():
    line = LineUsage(
        line_id="auto",
        lines_kind="commercial",
        risk_units=(),
        coverages=(CoverageUsage(code="ALPHA", levels=(AttachLevel.VEHICLE,)),),
    )
    error = _conflict(_alpha_family(), [(PRODUCT_MODULE, (_manifest(lines=(line,)),))])
    _assert_names(error, PRODUCT_MODULE, FAMILY_A)


def test_product_alias_to_another_code_names_both_modules():
    families = [
        (FAMILY_A, (_definition("ALPHA", 0, prompt_aliases=("alpha",)),)),
        (FAMILY_B, (_definition("BETA", 1, prompt_aliases=("beta",)),)),
    ]
    line = LineUsage(
        line_id="auto",
        lines_kind="commercial",
        risk_units=(),
        coverages=(
            CoverageUsage(code="ALPHA", product_aliases=("alpha", "widget alpha")),
            CoverageUsage(code="BETA", product_aliases=("ALPHA",)),
        ),
    )
    error = _conflict(families, [(PRODUCT_MODULE, (_manifest(lines=(line,)),))])
    _assert_names(error, PRODUCT_MODULE, FAMILY_A)


def _product_alias_manifest(product_id: str, alias_code: str, alias: str) -> ProductManifest:
    line = LineUsage(
        line_id="auto",
        lines_kind="commercial",
        risk_units=(),
        coverages=tuple(
            CoverageUsage(code=code, product_aliases=(alias,) if code == alias_code else ())
            for code in ("ALPHA", "BETA")
        ),
    )
    return _manifest(product_id, lines=(line,))


def test_two_products_sending_one_product_alias_to_different_codes_names_both():
    families = [
        (FAMILY_A, (_definition("ALPHA", 0),)),
        (FAMILY_B, (_definition("BETA", 1),)),
    ]
    widget = _product_alias_manifest("widget", "ALPHA", "Probe Alias")
    gadget_same = _product_alias_manifest("gadget", "ALPHA", "probe  alias")
    gadget_other = _product_alias_manifest("gadget", "BETA", "probe alias")
    # One alias sent to the same code by two products is allowed.
    _build(families, [(PRODUCT_MODULE, (widget,)), (OTHER_PRODUCT_MODULE, (gadget_same,))])
    error = _conflict(
        families, [(PRODUCT_MODULE, (widget,)), (OTHER_PRODUCT_MODULE, (gadget_other,))]
    )
    assert "BETA" in str(error) and "ALPHA" in str(error)
    _assert_names(error, PRODUCT_MODULE, OTHER_PRODUCT_MODULE)


def test_product_declared_in_two_modules_names_both():
    error = _conflict(
        _alpha_family(),
        [(PRODUCT_MODULE, (_manifest(),)), (OTHER_PRODUCT_MODULE, (_manifest(),))],
    )
    _assert_names(error, PRODUCT_MODULE, OTHER_PRODUCT_MODULE)


def test_usages_must_match_the_legacy_constraint():
    families = [
        (FAMILY_A, (_definition("ALPHA", 0),)),
        (FAMILY_B, (_definition("BETA", 1, family="beta_family"),)),
    ]
    constraint = LegacyConstraint(allowed_families=("alpha_family",))
    _build(families, [(PRODUCT_MODULE, (_manifest(legacy_constraint=constraint),))])
    error = _conflict(
        families,
        [(PRODUCT_MODULE, (_manifest(codes=("ALPHA", "BETA"), legacy_constraint=constraint),))],
    )
    assert "extra ['BETA']" in str(error)
    _assert_names(error, PRODUCT_MODULE)
    unknown_family = LegacyConstraint(allowed_families=("gamma_family",))
    error = _conflict(families, [(PRODUCT_MODULE, (_manifest(legacy_constraint=unknown_family),))])
    _assert_names(error, PRODUCT_MODULE)


def test_vocabulary_listing_needs_a_vocabulary_entry():
    families = [
        (FAMILY_A, (_definition("ALPHA", 0, prompt_aliases=("a",), legacy_vocabulary_index=0),)),
        (FAMILY_B, (_definition("BETA", 1),)),
    ]
    both = ("ALPHA", "BETA")
    _build(
        families, [(PRODUCT_MODULE, (_manifest(codes=both, legacy_vocabulary_codes=("ALPHA",)),))]
    )
    for listing in (("BETA",), ("GAMMA",), ("ALPHA", "ALPHA")):
        error = _conflict(
            families, [(PRODUCT_MODULE, (_manifest(codes=both, legacy_vocabulary_codes=listing),))]
        )
        _assert_names(error, PRODUCT_MODULE)


def _unconstrained_stub(**changes) -> ProductManifest:
    values = {"status": "legacy_stub", "validators": (), "lines": ()}
    values.update(changes)
    return _manifest(**values)


def _two_vocabulary_families():
    return [
        (FAMILY_A, (_definition("ALPHA", 0, prompt_aliases=("a",)),)),
        (FAMILY_B, (_definition("BETA", 1, family="beta_family", prompt_aliases=("b",)),)),
        (FAMILY_B, (_definition("GAMMA", 2, family="beta_family"),)),
    ]


def test_unconstrained_vocabulary_listing_builds_when_it_names_vocabulary_codes():
    stub = _unconstrained_stub(
        legacy_vocabulary_codes=("BETA",), unconstrained_vocabulary_codes=("ALPHA", "BETA")
    )
    built = _build(_two_vocabulary_families(), [(PRODUCT_MODULE, (stub,))])
    assert built.manifest("widget").unconstrained_vocabulary_codes == ("ALPHA", "BETA")


@pytest.mark.parametrize(
    "listing",
    [("GAMMA",), ("DELTA",), ("ALPHA", "ALPHA")],
    ids=["no vocabulary entry", "unknown code", "listed twice"],
)
def test_unconstrained_vocabulary_listing_names_vocabulary_codes_once(listing):
    stub = _unconstrained_stub(unconstrained_vocabulary_codes=listing)
    error = _conflict(_two_vocabulary_families(), [(PRODUCT_MODULE, (stub,))])
    assert "unconstrained vocabulary listing names" in str(error)
    _assert_names(error, PRODUCT_MODULE)


def test_unconstrained_vocabulary_listing_must_name_the_codes_listing_the_product():
    stub = _unconstrained_stub(
        legacy_vocabulary_codes=("BETA",), unconstrained_vocabulary_codes=("ALPHA",)
    )
    error = _conflict(_two_vocabulary_families(), [(PRODUCT_MODULE, (stub,))])
    assert "leaves out ['BETA']" in str(error)
    _assert_names(error, PRODUCT_MODULE)


def test_a_constrained_manifest_cannot_also_list_unconstrained_vocabulary():
    constrained = _manifest(
        legacy_constraint=LegacyConstraint(allowed_families=("alpha_family",)),
        unconstrained_vocabulary_codes=("ALPHA",),
    )
    error = _conflict(_two_vocabulary_families(), [(PRODUCT_MODULE, (constrained,))])
    assert "has a legacy constraint and an unconstrained vocabulary listing" in str(error)
    _assert_names(error, PRODUCT_MODULE)


def test_the_unconstrained_view_needs_a_listing_for_every_manifest_without_a_constraint():
    unknown = _unconstrained_stub(product_id="unknown", unconstrained_vocabulary_codes=("ALPHA",))
    listed = _build(_two_vocabulary_families(), [(PRODUCT_MODULE, (unknown,))])
    assert legacy_views.build_unconstrained_vocabulary_codes(listed) == {
        "unknown": frozenset({"ALPHA"})
    }

    unlisted = _build(
        _two_vocabulary_families(),
        [(PRODUCT_MODULE, (unknown,)), (OTHER_PRODUCT_MODULE, (_unconstrained_stub(),))],
    )
    with pytest.raises(RegistryConflictError) as caught:
        legacy_views.build_unconstrained_vocabulary_codes(unlisted)
    assert "no legacy constraint and no unconstrained vocabulary listing" in str(caught.value)
    _assert_names(caught.value, OTHER_PRODUCT_MODULE)


def test_the_unconstrained_view_needs_the_unscoped_listing():
    only_widget = _build(
        _two_vocabulary_families(),
        [(PRODUCT_MODULE, (_unconstrained_stub(unconstrained_vocabulary_codes=("ALPHA",)),))],
    )
    with pytest.raises(RegistryConflictError) as caught:
        legacy_views.build_unconstrained_vocabulary_codes(only_widget)
    assert "'unknown'" in str(caught.value)


def test_product_version_must_be_semver():
    for version in ("1.0", "2026.12.02.1", "v1.0.0", "01.0.0"):
        error = _conflict(_alpha_family(), [(PRODUCT_MODULE, (_manifest(version=version),))])
        _assert_names(error, PRODUCT_MODULE)


# --- the real catalog and manifests -----------------------------------------------


def test_default_registry_covers_every_classifier_policy_type_once():
    built = default_registry()
    assert tuple(m.product_id for m in built.manifests) == POLICY_TYPE_ENUM
    assert built.enabled_product_ids() == registered_product_types()
    assert built.enabled_product_ids() == (
        "personal_auto",
        "commercial_auto",
        "general_liability",
    )
    assert built.catalog_version == CATALOG_VERSION == "1.1.0"
    assert parse_semver(CATALOG_VERSION) == (1, 1, 0)


def test_production_products_start_at_version_1_0_0():
    built = default_registry()
    expected = {
        "personal_auto": "1.0.0",
        "commercial_auto": "1.1.0",
        "general_liability": "1.0.0",
    }
    for product_id, version in expected.items():
        assert built.manifest(product_id).version == version
        package_dir = LIBRARY_ROOT / "products" / product_id
        assert (package_dir / "VERSION").read_text(encoding="utf-8").strip() == version


def test_manifest_hooks_resolve_to_callables():
    for manifest in default_registry().manifests:
        hooks = (*manifest.validators, *((manifest.verifier,) if manifest.verifier else ()))
        if manifest.status == "enabled":
            assert manifest.validators, manifest.product_id
        for hook in hooks:
            module_name, _, attribute = hook.partition(":")
            assert callable(getattr(importlib.import_module(module_name), attribute)), hook


def test_default_registry_rebuilds_identically():
    rebuilt = build_registry(
        iter_families(), default_manifest_sources(), catalog_version=CATALOG_VERSION
    )
    assert rebuilt == default_registry()


# --- manifests and catalog modules are data ---------------------------------------

# Manifests may import only the catalog types; family modules also the shapes.
_MANIFEST_IMPORTS = frozenset({"__future__", "policyextract.catalog.types"})
_FAMILY_IMPORTS = _MANIFEST_IMPORTS | {"policyextract.catalog"}


def _imported_modules(source: str, module_package: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = module_package.rsplit(".", node.level - 1)[0]
                names.add(f"{base}.{node.module}" if node.module else base)
            else:
                names.add(node.module or "")
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "import_module":
            names.add("<dynamic import>")
    return names


def _manifest_files() -> list[Path]:
    return sorted((LIBRARY_ROOT / "products").glob("*/manifest.py"))


def test_manifests_import_only_the_catalog_types():
    files = _manifest_files()
    assert {path.parent.name for path in files} == {
        "commercial_auto",
        "general_liability",
        "personal_auto",
        "legacy_stubs",
    }
    for path in files:
        package = f"policyextract.products.{path.parent.name}"
        imported = _imported_modules(path.read_text(encoding="utf-8"), package)
        assert imported <= _MANIFEST_IMPORTS, (path.name, imported - _MANIFEST_IMPORTS)


def test_catalog_modules_import_only_the_catalog():
    sources = sorted((LIBRARY_ROOT / "catalog").rglob("*.py"))
    assert len(sources) == 12
    for path in sources:
        relative = path.relative_to(LIBRARY_ROOT.parent).with_suffix("").parts
        package = ".".join(relative[:-1])
        imported = _imported_modules(path.read_text(encoding="utf-8"), package)
        allowed = _FAMILY_IMPORTS | {"policyextract.catalog.families", "typing"}
        if path.name == "types.py":
            allowed = {"__future__", "re", "dataclasses", "enum", "importlib.resources", "typing"}
        assert imported <= allowed, (path, imported - allowed)


@pytest.mark.parametrize(
    "source",
    [
        "from policyextract.products.commercial_auto.validators import validate\n",
        "def hook():\n    from policyextract.ontology import registry\n",
        "from .validators import validate\n",
        "import importlib\nimportlib.import_module('policyextract.validation')\n",
    ],
)
def test_manifest_import_check_sees_a_broken_manifest(source):
    imported = _imported_modules(source, "policyextract.products.widget")
    assert not imported <= _MANIFEST_IMPORTS, imported


def test_new_product_package_inits_import_nothing():
    # An eager import in a product package init would run whenever the registry
    # imports that product's manifest, and could cycle back through the ontology.
    for package in ("personal_auto", "legacy_stubs"):
        source = (LIBRARY_ROOT / "products" / package / "__init__.py").read_text(encoding="utf-8")
        body = ast.parse(source).body
        assert len(body) == 1, package
        assert isinstance(body[0], ast.Expr), package
        assert isinstance(body[0].value, ast.Constant), package
        assert isinstance(body[0].value.value, str), package


# --- capability flags and schema family (Milestone 3d Phase 3) --------------------


def test_an_unknown_capability_flag_is_refused():
    manifest = _manifest(capabilities=frozenset({"gl_backfill", "no_such_flag"}))
    error = _conflict(_alpha_family(), [(PRODUCT_MODULE, (manifest,))])
    assert "no_such_flag" in str(error)
    assert "gl_backfill" not in str(error)
    _assert_names(error, PRODUCT_MODULE)


def test_an_enabled_product_cannot_name_a_schema_family():
    manifest = _manifest(schema_family="widget")
    error = _conflict(_alpha_family(), [(PRODUCT_MODULE, (manifest,))])
    assert "owns its schema" in str(error)
    _assert_names(error, PRODUCT_MODULE)


def test_a_schema_family_must_be_an_enabled_product():
    widget = _manifest()
    for family in ("gadget", "other_stub"):
        stub = _unconstrained_stub(product_id="gadget", schema_family=family)
        other = _unconstrained_stub(product_id="other_stub")
        error = _conflict(
            _alpha_family(),
            [(PRODUCT_MODULE, (widget,)), (OTHER_PRODUCT_MODULE, (stub, other))],
        )
        assert "not an enabled product" in str(error)
        _assert_names(error, OTHER_PRODUCT_MODULE)
    stub = _unconstrained_stub(product_id="gadget", schema_family="widget")
    built = _build(_alpha_family(), [(PRODUCT_MODULE, (widget,)), (OTHER_PRODUCT_MODULE, (stub,))])
    assert built.manifest("gadget").schema_family == "widget"


def test_the_default_registry_needs_a_schema_family_on_every_stub_and_an_unscoped_type():
    from policyextract.registry.builder import require_schema_families

    assert require_schema_families(default_registry()) is default_registry()
    widget = _manifest()
    unknown = _unconstrained_stub(product_id="unknown", schema_family="widget")
    bare = _unconstrained_stub(product_id="gadget")
    registry = _build(
        _alpha_family(), [(PRODUCT_MODULE, (widget,)), (OTHER_PRODUCT_MODULE, (unknown, bare))]
    )
    with pytest.raises(RegistryConflictError) as caught:
        require_schema_families(registry)
    assert "gadget" in str(caught.value)
    _assert_names(caught.value, OTHER_PRODUCT_MODULE)
    registry = _build(_alpha_family(), [(PRODUCT_MODULE, (widget,))])
    with pytest.raises(RegistryConflictError, match="unscoped policy type 'unknown'"):
        require_schema_families(registry)

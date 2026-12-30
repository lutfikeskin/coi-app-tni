"""Capability flags replace the product-id sets shared code tested (Milestone 3d Phase 3).

Each flag's holders are frozen here to the product-id set the code tested before
the flags existed (``LEGACY_HOLDERS``; the file and the replaced test are named
next to each flag). The legacy stubs name Commercial Auto as their schema family,
which replaces "every policy type without a profile gets the Commercial Auto
schema and the Commercial Auto flavoured default prompt spec".

The site tests grant one flag to a policy type that holds none (umbrella) and take
it from every other manifest, so a site that still compares product ids, or reads
another flag, fails: the flag must open the site for umbrella and close it for
the legacy holders.
"""

from __future__ import annotations

import ast
import dataclasses
import json
from pathlib import Path

import pytest

import policyextract.registry as registry_package
from policyextract._util.premium_audit import audit_premium_vs_fleet
from policyextract.catalog import CATALOG_VERSION, iter_families
from policyextract.ontology import normalization
from policyextract.pipeline import (
    cache_version,
    coverage_backfill,
    coverage_text_candidates,
    extraction_assembly,
    extraction_response,
    gl_flat_limits,
    legacy_repairs,
    memo_cargo_reefer,
    memo_physical_damage,
)
from policyextract.pipeline.cache_version import POLICY_TYPE_ENUM
from policyextract.products.commercial_auto.schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
from policyextract.products.product_profiles import get_product_profile
from policyextract.prompting import prompts, schemas
from policyextract.registry import build_registry, default_manifest_sources, default_registry
from policyextract.registry import capabilities as caps

LIBRARY_ROOT = Path(__file__).resolve().parents[2] / "policyextract"

# flag -> the product ids the replaced comparison named.
LEGACY_HOLDERS: dict[str, frozenset[str]] = {
    # extraction_assembly.apply_auto_liability_rules: ["personal_auto", "commercial_auto"]
    caps.AUTO_LIABILITY_RULES: frozenset({"personal_auto", "commercial_auto"}),
    # legacy_repairs._AUTO_POLICY_TYPES and coverage_text_candidates
    # .extract_coverage_text_candidates: {"commercial_auto", "personal_auto"}
    caps.VEHICLE_SCHEDULE: frozenset({"personal_auto", "commercial_auto"}),
    # extraction_response.normalize_coi_result has_auto: {"personal_auto", "commercial_auto"}
    caps.COI_AUTO_LINE: frozenset({"personal_auto", "commercial_auto"}),
    # extraction_response.normalize_coi_result has_gl: == "general_liability"
    caps.COI_GENERAL_LIABILITY_LINE: frozenset({"general_liability"}),
    # normalization.apply_commercial_auto_audits: != "commercial_auto"
    caps.COVERED_AUTO_SYMBOLS: frozenset({"commercial_auto"}),
    # coverage_backfill._derive_flat_targets: ("general_liability", "commercial_package", "bop")
    caps.GL_BACKFILL: frozenset({"general_liability", "commercial_package", "bop"}),
    # coverage_backfill._derive_flat_targets: == "commercial_auto" and flat GL limits
    caps.GL_BACKFILL_FROM_FLAT_LIMITS: frozenset({"commercial_auto"}),
    # gl_flat_limits.extract_general_liability_flat_limits and legacy_repairs._GL_POLICY_TYPES
    caps.GL_FLAT_LIMIT_REPAIR: frozenset(
        {"commercial_auto", "general_liability", "bop", "commercial_package"}
    ),
    # memo_cargo_reefer and the memorandum gate of legacy_repairs
    caps.MEMO_CARGO_REEFER: frozenset({"commercial_auto", "commercial_package"}),
    # memo_physical_damage and the memorandum gate of legacy_repairs
    caps.MEMO_PHYSICAL_DAMAGE: frozenset(
        {"commercial_auto", "commercial_package", "personal_auto"}
    ),
    # _util.premium_audit.audit_premium_vs_fleet: ("commercial_auto", "commercial_package")
    caps.PREMIUM_FLEET_AUDIT: frozenset({"commercial_auto", "commercial_package"}),
}

# build_complete_policy_schema gave every policy type without a profile the
# Commercial Auto schema; the profiles own theirs.
LEGACY_SCHEMA_FAMILY: dict[str, str] = {
    "personal_auto": "personal_auto",
    "commercial_auto": "commercial_auto",
    "general_liability": "general_liability",
    "bop": "commercial_auto",
    "commercial_package": "commercial_auto",
    "umbrella": "commercial_auto",
    "motor_truck_cargo": "commercial_auto",
    "unknown": "commercial_auto",
}

LEGACY_LINES_KINDS: dict[str, frozenset[str]] = {
    "personal_auto": frozenset({"personal"}),
    "commercial_auto": frozenset({"commercial"}),
    "general_liability": frozenset({"commercial"}),
}

# Policy types beyond the classifier's: no manifest names them.
_UNNAMED = (None, "", "unlisted_policy_type_probe", "Commercial_Auto")
_PROBE = "umbrella"


# --- the recorded sets -------------------------------------------------------------


def test_every_flag_has_a_recorded_legacy_set():
    assert set(LEGACY_HOLDERS) == set(caps.CAPABILITY_FLAGS)


@pytest.mark.parametrize("flag", sorted(LEGACY_HOLDERS))
def test_each_flag_holder_set_equals_the_recorded_legacy_set(flag):
    assert caps.capability_holders(flag) == LEGACY_HOLDERS[flag]


@pytest.mark.parametrize("flag", sorted(LEGACY_HOLDERS))
def test_has_capability_is_the_legacy_membership_for_every_policy_type(flag):
    for policy_type in (*POLICY_TYPE_ENUM, *_UNNAMED):
        expected = policy_type in LEGACY_HOLDERS[flag]
        assert caps.has_capability(policy_type, flag) is expected, policy_type
    # Not a string: in none of the sets (an unhashable value no longer raises).
    assert caps.has_capability(["commercial_auto"], flag) is False


def test_an_unknown_flag_is_refused():
    with pytest.raises(KeyError, match="no_such_flag"):
        caps.has_capability("commercial_auto", "no_such_flag")


def test_every_policy_type_has_its_recorded_schema_family():
    assert set(LEGACY_SCHEMA_FAMILY) == set(POLICY_TYPE_ENUM)
    for policy_type in POLICY_TYPE_ENUM:
        assert caps.schema_family(policy_type) == LEGACY_SCHEMA_FAMILY[policy_type]
    for policy_type in _UNNAMED:
        assert caps.schema_family(policy_type) == "commercial_auto", policy_type


def test_every_policy_type_has_its_recorded_lines_kinds():
    for policy_type in (*POLICY_TYPE_ENUM, *_UNNAMED):
        assert caps.lines_kinds(policy_type) == LEGACY_LINES_KINDS.get(policy_type, frozenset()), (
            policy_type
        )


def test_capabilities_module_names_no_product():
    source = (LIBRARY_ROOT / "registry" / "capabilities.py").read_text(encoding="utf-8")
    product_ids = {manifest.product_id for manifest in default_registry().manifests}
    literals = {
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    # The unscoped policy type is the one product id the module needs.
    assert literals & product_ids == {caps.UNSCOPED_POLICY_TYPE}


# --- schema family: schema and prompt output contract --------------------------------


def test_policy_types_without_a_profile_get_their_schema_familys_schema_and_contract():
    for policy_type in (*POLICY_TYPE_ENUM, *_UNNAMED):
        if get_product_profile(policy_type) is not None:
            continue
        family = get_product_profile(caps.schema_family(policy_type))
        schema = schemas.build_complete_policy_schema(policy_type)
        assert schema is family.response_schema("full_policy"), policy_type
        assert schema is COMMERCIAL_AUTO_FULL_POLICY_SCHEMA, policy_type
        spec = prompts._full_policy_prompt_spec(policy_type or "unknown")
        family_spec = family.full_policy_prompt_spec()
        assert spec == dataclasses.replace(
            family_spec, scope_block=prompts._get_policy_scope_block(policy_type or "unknown")
        ), policy_type


def _registry_with(edit):
    sources = [
        (module, tuple(edit(manifest) for manifest in manifests))
        for module, manifests in default_manifest_sources()
    ]
    return build_registry(iter_families(), sources, catalog_version=CATALOG_VERSION)


def _use_registry(monkeypatch, registry) -> None:
    # capabilities reads policyextract.registry.default_registry when called.
    monkeypatch.setattr(registry_package, "default_registry", lambda: registry)


def test_the_schema_and_prompt_builders_read_the_schema_family(monkeypatch):
    """Naming another family moves a stub's schema and output contract, nothing else."""
    pa = get_product_profile("personal_auto")
    before_scope = prompts._get_policy_scope_block("umbrella")
    _use_registry(
        monkeypatch,
        _registry_with(
            lambda m: (
                dataclasses.replace(m, schema_family="personal_auto")
                if m.product_id in {"umbrella", "unknown"}
                else m
            )
        ),
    )
    assert schemas.build_complete_policy_schema("umbrella") is pa.response_schema("full_policy")
    assert schemas.build_complete_policy_schema(None) is pa.response_schema("full_policy")
    assert schemas.build_complete_policy_schema("bop") is COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
    spec = prompts._full_policy_prompt_spec("umbrella")
    assert spec == dataclasses.replace(pa.full_policy_prompt_spec(), scope_block=before_scope)
    assert "compliance" not in spec.output_keys


# --- each site reads its flag ------------------------------------------------------


class _RecordingProcessor:
    """Counts reads of the document; a site that passed its gate reads it."""

    def __init__(self) -> None:
        self.reads = 0

    def get_page_count(self) -> int:
        self.reads += 1
        return 0

    def extract_text(self, pages) -> str:
        self.reads += 1
        return ""


def _reads(run) -> bool:
    processor = _RecordingProcessor()
    run(processor)
    return processor.reads > 0


def _auto_liability_rules(policy_type) -> bool:
    coverages = [
        {"family": "auto_liability", "limit_structure": "csl"},
        {"family": "auto_liability", "limit_structure": "split"},
    ]
    extraction_assembly.apply_auto_liability_rules(coverages, policy_type)
    return len(coverages) == 1


def _coverage_text_candidates(policy_type) -> bool:
    return _reads(
        lambda processor: coverage_text_candidates.extract_coverage_text_candidates(
            processor, policy_type, []
        )
    )


def _legacy_full_policy_gate(policy_type) -> bool:
    return _reads(
        lambda processor: legacy_repairs.apply_legacy_repairs(
            {},
            processor,
            policy_type=policy_type,
            document_type="declarations_page",
            policy_data_source="full_policy",
        )
    )


def _coi_policy(policy_type) -> dict:
    return extraction_response.normalize_coi_result(
        {"classification": {"policy_type": policy_type}}, {}
    )["policy"]


def _coi_auto_line(policy_type) -> bool:
    return _coi_policy(policy_type)["has_auto_liability"]


def _coi_general_liability_line(policy_type) -> bool:
    return _coi_policy(policy_type)["has_general_liability"]


def _covered_auto_symbols(policy_type) -> bool:
    _flags, notes = normalization.apply_commercial_auto_audits(
        [{"covered_auto_symbols": "1"}], policy_type
    )
    return len(notes) == 1


def _gl_backfill(policy_type) -> bool:
    rows = coverage_backfill.synthesize_missing_coverages(
        [], {"gl_occurrence_limit": "1000000"}, policy_type
    )
    return any(row["coverage_code"] == "GL_OCCURRENCE" for row in rows)


def _gl_flat_limits(policy_type) -> bool:
    return _reads(
        lambda processor: gl_flat_limits.extract_general_liability_flat_limits(
            processor, policy_type
        )
    )


def _legacy_gl_gate(policy_type) -> bool:
    return _reads(
        lambda processor: legacy_repairs.apply_legacy_repairs(
            {},
            processor,
            policy_type=policy_type,
            document_type="certificate_of_insurance",
            policy_data_source="coi_summary",
        )
    )


def _memo_cargo_reefer(policy_type) -> bool:
    return _reads(
        lambda processor: memo_cargo_reefer.apply_memo_cargo_reefer_repairs(
            {},
            processor,
            policy_data_source="coi_summary",
            policy_type=policy_type,
            document_type="memorandum",
        )
    )


def _memo_physical_damage(policy_type) -> bool:
    return _reads(
        lambda processor: memo_physical_damage.apply_memo_physical_damage_repairs(
            {"vehicles": [{"vin": "1HGCM82633A004352"}]},
            processor,
            policy_data_source="coi_summary",
            policy_type=policy_type,
            document_type="memorandum",
        )
    )


def _legacy_memo_gate(policy_type) -> bool:
    final: dict = {}
    legacy_repairs.apply_legacy_repairs(
        final,
        _RecordingProcessor(),
        policy_type=policy_type,
        document_type="memorandum",
        policy_data_source="coi_summary",
    )
    # Without a policy row to attribute to, both memo repairs record a skip.
    return "memo_cargo_reefer" in final.get("extraction_audit", {})


def _premium_fleet_audit(policy_type) -> bool:
    return audit_premium_vs_fleet("$50,000", 5, policy_type)["flag"] != "SKIP"


# flag -> the sites that test it
SITES = {
    caps.AUTO_LIABILITY_RULES: (_auto_liability_rules,),
    caps.VEHICLE_SCHEDULE: (_coverage_text_candidates, _legacy_full_policy_gate),
    caps.COI_AUTO_LINE: (_coi_auto_line,),
    caps.COI_GENERAL_LIABILITY_LINE: (_coi_general_liability_line,),
    caps.COVERED_AUTO_SYMBOLS: (_covered_auto_symbols,),
    caps.GL_BACKFILL: (_gl_backfill,),
    caps.GL_BACKFILL_FROM_FLAT_LIMITS: (_gl_backfill,),
    caps.GL_FLAT_LIMIT_REPAIR: (_gl_flat_limits, _legacy_gl_gate),
    caps.MEMO_CARGO_REEFER: (_memo_cargo_reefer, _legacy_memo_gate),
    caps.MEMO_PHYSICAL_DAMAGE: (_memo_physical_damage, _legacy_memo_gate),
    caps.PREMIUM_FLEET_AUDIT: (_premium_fleet_audit,),
}


def test_every_flag_has_a_site_test():
    assert set(SITES) == set(caps.CAPABILITY_FLAGS)


@pytest.mark.parametrize("flag", sorted(SITES))
def test_each_site_opens_for_the_legacy_holders_of_its_flag(flag):
    for site in SITES[flag]:
        for policy_type in LEGACY_HOLDERS[flag]:
            assert site(policy_type) is True, (site.__name__, policy_type)
        assert site(_PROBE) is False, site.__name__


@pytest.mark.parametrize("flag", sorted(SITES))
def test_each_site_follows_its_flag_not_a_product_id(monkeypatch, flag):
    assert _PROBE not in LEGACY_HOLDERS[flag]
    _use_registry(
        monkeypatch,
        _registry_with(
            lambda m: dataclasses.replace(
                m, capabilities=frozenset({flag}) if m.product_id == _PROBE else frozenset()
            )
        ),
    )
    assert caps.capability_holders(flag) == {_PROBE}
    for site in SITES[flag]:
        assert site(_PROBE) is True, site.__name__
        for policy_type in LEGACY_HOLDERS[flag]:
            assert site(policy_type) is False, (site.__name__, policy_type)


# --- the shared ontology no longer imports a product --------------------------------


def _imported_modules(source: str) -> set[str]:
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    return imported


def _product_imports(source: str) -> set[str]:
    return {
        module
        for module in _imported_modules(source)
        if module.startswith("policyextract.products")
    }


def test_the_shared_ontology_imports_no_product_module():
    sources = sorted((LIBRARY_ROOT / "ontology").glob("*.py"))
    assert {path.name for path in sources} >= {"registry.py", "normalization.py"}
    for path in sources:
        assert not _product_imports(path.read_text(encoding="utf-8")), path.name


def test_the_schema_and_prompt_builders_name_no_product_package():
    """They reach products only through product_profiles and the schema family."""
    for module, function in (
        (schemas, "build_complete_policy_schema"),
        (prompts, "_full_policy_prompt_spec"),
    ):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        (node,) = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == function]
        imported = _product_imports(ast.unparse(node))
        assert imported == {"policyextract.products.product_profiles"}, (function, imported)


@pytest.mark.parametrize(
    "source",
    [
        "from policyextract.products.commercial_auto.ontology import X\n",
        "def f():\n    import policyextract.products.commercial_auto.schema\n",
        "from policyextract.products.commercial_auto import ontology\n",
    ],
)
def test_a_product_import_in_shared_code_is_detected(source):
    assert _product_imports(source)


# --- the stubs' flags are in the shared cache identity ------------------------------


def test_a_stub_flag_edit_rotates_the_shared_cache_version(monkeypatch):
    before = cache_version._compute_cache_version()
    before_json = cache_version._shared_capabilities_json()
    assert json.loads(before_json)["bop"] == {
        "capabilities": ["gl_backfill", "gl_flat_limit_repair"],
        "schema_family": "commercial_auto",
    }
    _use_registry(
        monkeypatch,
        _registry_with(
            lambda m: (
                dataclasses.replace(m, capabilities=frozenset({caps.GL_BACKFILL}))
                if m.product_id == "bop"
                else m
            )
        ),
    )
    assert cache_version._shared_capabilities_json() != before_json
    assert cache_version._compute_cache_version() != before


def test_a_product_flag_edit_leaves_the_shared_cache_version(monkeypatch):
    """A product's flags are in its manifest, a file of its own digest."""
    before = cache_version._compute_cache_version()
    _use_registry(
        monkeypatch,
        _registry_with(
            lambda m: (
                dataclasses.replace(m, capabilities=frozenset())
                if m.product_id == "commercial_auto"
                else m
            )
        ),
    )
    assert not caps.has_capability("commercial_auto", caps.PREMIUM_FLEET_AUDIT)
    assert cache_version._compute_cache_version() == before
    manifest = LIBRARY_ROOT / "products" / "commercial_auto" / "manifest.py"
    assert manifest in cache_version._product_hash_files("commercial_auto")

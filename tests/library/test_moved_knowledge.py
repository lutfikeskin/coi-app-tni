"""Milestone 2 and 3b moves: packaged resources and the compatibility shims.

The carrier hints exist twice. Since Milestone 3b ``CarrierKnowledgeBase`` reads the
packaged copy ``policyextract/resources/carrier_hints.json``, which the contract
fingerprint also digests; ``data/carrier_hints.json`` stays until the maintainer
approves its removal. The two must stay byte-identical, so the app copy never drifts
from the hints the pipeline uses and the fingerprint describes.
"""

from __future__ import annotations

import ast
import hashlib
import logging
from importlib.resources import files
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.needs_app
def test_packaged_carrier_hints_match_the_app_copy_byte_for_byte() -> None:
    app_copy = (REPO_ROOT / "data" / "carrier_hints.json").read_bytes()
    packaged = files("policyextract.resources").joinpath("carrier_hints.json").read_bytes()
    assert packaged == app_copy


def test_carrier_hints_digest_reads_the_packaged_resource() -> None:
    from policyextract.contract import static_carrier_hints_digest

    packaged = files("policyextract.resources").joinpath("carrier_hints.json").read_bytes()
    assert static_carrier_hints_digest() == hashlib.sha256(packaged).hexdigest()[:12]


@pytest.mark.needs_app
def test_contract_shims_re_export_the_library_objects() -> None:
    import core.extraction_contract as core_contract
    import modules.extraction.extraction_contract as module_contract
    import policyextract.contract as library_contract

    names = (
        "EXTRACTION_CONTRACT_VERSION",
        "EXTRACTION_MODEL",
        "ROUTING_MODEL",
        "THINKING_LEVEL",
        "extraction_contract_fingerprint",
        "static_carrier_hints_digest",
    )
    for name in names:
        assert getattr(core_contract, name) is getattr(library_contract, name), name
        assert getattr(module_contract, name) is getattr(library_contract, name), name
    assert library_contract.LIBRARY_VERSION == __import__("policyextract").__version__


@pytest.mark.needs_app
def test_taxonomy_shim_re_exports_the_library_objects() -> None:
    import core.document_taxonomy as core_taxonomy
    import policyextract.taxonomy as library_taxonomy

    assert core_taxonomy.DOCUMENT_TYPES is library_taxonomy.DOCUMENT_TYPES
    assert core_taxonomy.EXTRACTION_GOAL_GROUPS is library_taxonomy.EXTRACTION_GOAL_GROUPS


@pytest.mark.needs_app
def test_telemetry_re_exports_the_library_redaction_helpers() -> None:
    import policyextract._redaction as redaction
    from core import telemetry

    names = (
        "API_KEY_RE",
        "EMAIL_RE",
        "NUMERIC_ID_MIN_DIGITS",
        "NUMERIC_ID_RE",
        "PHONE_RE",
        "POLICY_LIKE_RE",
        "SENSITIVE_KEYS",
        "VIN_RE",
        "error_summary",
        "private_hash",
        "redact_payload",
        "redact_value",
        "short_hash",
    )
    for name in names:
        assert getattr(telemetry, name) is getattr(redaction, name), name


@pytest.mark.needs_app
def test_policy_type_helper_is_one_object_for_every_caller() -> None:
    from core.application import policy_normalization
    from modules.extraction import document_routing, extraction_postprocess
    from modules.extraction.policy_types import is_unset_policy_type

    assert policy_normalization.is_unset_policy_type is is_unset_policy_type
    assert document_routing.is_unset_policy_type is is_unset_policy_type
    assert extraction_postprocess.is_unset_policy_type is is_unset_policy_type


def _assert_shim_re_exports(shim, library) -> None:
    assert shim.__all__
    for name in shim.__all__:
        assert getattr(shim, name) is getattr(library, name), name


def _ontology_shim_pairs():
    import core.coverage_extraction_vocabulary as core_vocabulary
    import core.coverage_normalization as core_normalization
    import core.coverage_ontology as core_registry
    import core.display_format as core_display
    import modules.extraction.products.commercial_auto.ontology as module_product
    import policyextract.products.commercial_auto.ontology as product
    from policyextract.ontology import display, normalization, registry, vocabulary

    return (
        (core_registry, registry),
        (core_vocabulary, vocabulary),
        (core_normalization, normalization),
        (core_display, display),
        (module_product, product),
    )


@pytest.mark.needs_app
def test_ontology_shims_re_export_the_library_objects() -> None:
    for shim, library in _ontology_shim_pairs():
        _assert_shim_re_exports(shim, library)


@pytest.mark.needs_app
def test_ontology_shims_cover_every_public_library_name() -> None:
    for shim, library in _ontology_shim_pairs():
        tree = ast.parse(Path(library.__file__).read_text(encoding="utf-8"))
        defined: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.FunctionDef | ast.ClassDef):
                defined.add(node.name)
            elif isinstance(node, ast.Assign):
                defined.update(t.id for t in node.targets if isinstance(t, ast.Name))
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                defined.add(node.target.id)
        public = {name for name in defined if not name.startswith("_")} - {"logger"}
        missing = sorted(public - set(shim.__all__))
        assert not missing, (shim.__name__, missing)


@pytest.mark.needs_app
def test_commercial_auto_constraint_is_one_object_on_every_path() -> None:
    import core.coverage_ontology as core_registry
    from modules.extraction.products.commercial_auto import (
        COMMERCIAL_AUTO_CONSTRAINT as package_constraint,
    )
    from policyextract.ontology.registry import POLICY_TYPE_CONSTRAINTS
    from policyextract.products.commercial_auto.ontology import COMMERCIAL_AUTO_CONSTRAINT

    assert POLICY_TYPE_CONSTRAINTS["commercial_auto"] is COMMERCIAL_AUTO_CONSTRAINT
    assert core_registry.POLICY_TYPE_CONSTRAINTS["commercial_auto"] is COMMERCIAL_AUTO_CONSTRAINT
    assert core_registry.COMMERCIAL_AUTO_CONSTRAINT is COMMERCIAL_AUTO_CONSTRAINT
    assert package_constraint is COMMERCIAL_AUTO_CONSTRAINT


@pytest.mark.needs_app
def test_policy_limits_keeps_the_orm_helpers_and_re_exports_the_library_ones() -> None:
    import core.coverage_persistence as persistence
    import core.policy_limits as app_limits
    from policyextract.ontology import limits

    app_only = {
        "COI_ROW_FLAT_LIMIT_KEYS",
        "build_limit_field_diff_changes",
        "derive_coverage_flags",
        "overlay_coi_policy_row",
    }
    for name in app_limits.__all__:
        if name in app_only:
            assert not hasattr(limits, name), name
        else:
            assert getattr(app_limits, name) is getattr(limits, name), name
    assert persistence.coverage_to_dict is limits.coverage_to_dict


def test_unknown_coverage_code_logs_through_the_library_logger(caplog) -> None:
    from policyextract.ontology.normalization import enrich_coverage_from_registry

    row = {"coverage_code": "NOT_A_REGISTRY_CODE"}
    with caplog.at_level(logging.DEBUG, logger="policyextract"):
        assert enrich_coverage_from_registry(row) is row
    messages = [r.getMessage() for r in caplog.records if r.name == "policyextract"]
    assert messages == ["coverage_normalization: unknown coverage_code=NOT_A_REGISTRY_CODE"]


# --- Milestone 2, batch C: canonical content model and small utilities -------------


def _model_and_util_shim_pairs():
    import core.canonical_policy._support as core_support
    import core.canonical_policy.adapters as core_adapters
    import core.canonical_policy.contract as core_contract
    import core.canonical_policy.serialize as core_serialize
    import core.collection_compare as core_collection_compare
    import core.premium_metadata as core_premium_metadata
    import utils.naic_utils as app_naic
    import utils.policy_number_utils as app_policy_number
    import utils.premium_audit as app_premium_audit
    import utils.text_utils as app_text
    import utils.vehicle_utils as app_vehicle
    from policyextract._util import (
        naic,
        nullish,
        policy_number,
        premium,
        premium_audit,
        text,
        vehicle,
    )
    from policyextract.model import _support, content, from_payload

    return (
        (core_contract, content),
        (core_support, _support),
        (core_adapters, from_payload),
        (core_serialize, from_payload),
        (core_collection_compare, nullish),
        (core_premium_metadata, premium),
        (app_vehicle, vehicle),
        (app_naic, naic),
        (app_policy_number, policy_number),
        (app_premium_audit, premium_audit),
        (app_text, text),
    )


# The one app name that is not a re-export: it wraps the library function to add
# the NHTSA decoder, which may not live in the library.
_APP_WRAPPERS = {("utils.vehicle_utils", "refine_vehicle_type")}


@pytest.mark.needs_app
def test_model_and_util_shims_re_export_the_library_objects() -> None:
    shared = 0
    for shim, library in _model_and_util_shim_pairs():
        assert shim.__all__
        for name in shim.__all__:
            if not hasattr(library, name) or (shim.__name__, name) in _APP_WRAPPERS:
                continue
            assert getattr(shim, name) is getattr(library, name), (shim.__name__, name)
            shared += 1
    assert shared >= 50, shared


@pytest.mark.needs_app
def test_model_and_util_shims_cover_every_public_library_name() -> None:
    for shim, library in _model_and_util_shim_pairs():
        tree = ast.parse(Path(library.__file__).read_text(encoding="utf-8"))
        public = {
            node.name
            for node in tree.body
            if isinstance(node, ast.FunctionDef | ast.ClassDef) and not node.name.startswith("_")
        }
        for node in tree.body:
            if isinstance(node, ast.Assign):
                public.update(
                    t.id for t in node.targets if isinstance(t, ast.Name) and t.id[0] != "_"
                )
        if library.__name__ == "policyextract.model.from_payload":
            # The record builders are private; only the adapter is public.
            assert public == {"content_from_normalized_payload"}
        missing = sorted(public - set(shim.__all__) - {"__all__"})
        if shim.__name__ == "core.canonical_policy.serialize":
            missing = [name for name in missing if name != "content_from_normalized_payload"]
        assert not missing, (shim.__name__, missing)


@pytest.mark.needs_app
def test_content_types_are_one_object_on_every_path() -> None:
    import core.canonical_policy as package
    from policyextract.model import _support, content

    for name in (
        "CanonicalAdditionalInterest",
        "CanonicalCoverage",
        "CanonicalDriver",
        "CanonicalNamedInsured",
        "CanonicalPolicyContent",
        "CanonicalPolicyIdentity",
        "CanonicalPolicyTerm",
        "CanonicalPremium",
        "CanonicalVehicle",
    ):
        assert getattr(package, name) is getattr(content, name), name
    assert package.CanonicalPolicyError is _support.CanonicalPolicyError


@pytest.mark.needs_app
def test_app_refine_vehicle_type_passes_the_patchable_nhtsa_decoder(monkeypatch) -> None:
    import utils.vehicle_utils as app_vehicle
    from policyextract._util import vehicle

    calls: list[str] = []

    def fake_decode(vin):
        calls.append(vin)
        return {"Make": "FORD", "Model": "TRANSIT", "Body Class": "Van"}

    monkeypatch.setattr(app_vehicle, "decode_vin_nhtsa", fake_decode)
    vin = "1HGCM82633A004352"

    refined = app_vehicle.refine_vehicle_type(2020, None, None, vin.lower())
    assert calls == [vin]
    assert (refined["make"], refined["model"], refined["final_type"]) == (
        "FORD",
        "TRANSIT",
        "Cargo Van",
    )

    # skip_nhtsa, an invalid VIN and the library default never decode.
    app_vehicle.refine_vehicle_type(2020, None, None, vin, skip_nhtsa=True)
    app_vehicle.refine_vehicle_type(2020, None, None, "not-a-vin")
    # Synthetic VIN with a WMI-mapped prefix: the make comes from the WMI table.
    offline = vehicle.refine_vehicle_type(2020, None, None, "1FT0000000A000001")
    assert calls == [vin]
    assert offline["make"] == "FORD"

    # As before the move, a GVW that cannot be parsed fails before any decode.
    try:
        app_vehicle.refine_vehicle_type(2020, None, None, vin, gvw=float("inf"))
    except OverflowError:
        pass
    else:  # pragma: no cover - the pre-move code raised here too
        raise AssertionError("expected OverflowError")
    assert calls == [vin]


@pytest.mark.needs_app
def test_library_model_and_utils_hold_no_app_state() -> None:
    import utils.vehicle_utils as app_vehicle
    from policyextract._util import vehicle

    # NHTSA decoding, its cache and the VIN_DECODE_ENABLED switch stay in the app.
    for name in ("decode_vin_nhtsa", "_decode_vin_nhtsa_cached", "vin_decode_enabled", "logger"):
        assert hasattr(app_vehicle, name), name
        assert not hasattr(vehicle, name), name


@pytest.mark.needs_app
def test_provider_contract_shim_re_exports_the_library_objects() -> None:
    import modules.extraction.provider as shim
    from policyextract import providers
    from policyextract.providers import base

    assert shim.__all__ == base.__all__
    for name in base.__all__:
        assert getattr(shim, name) is getattr(base, name), name
        assert getattr(providers, name) is getattr(base, name), name
    assert base.TokenUsage.__module__ == "policyextract.providers.base"


@pytest.mark.needs_app
def test_pdf_shims_re_export_the_library_objects() -> None:
    import core.platform.pdf_sandbox as sandbox_shim
    import modules.extraction.pdf_ops as ops_shim
    from policyextract import errors as library_errors
    from policyextract import pdf
    from policyextract.pdf import ops, sandbox

    for name in ("PAGE_TEXT_CHAR_BUDGET", "UNSAFE_PDF_MESSAGE", "PdfPage", "SandboxedPdf"):
        assert getattr(sandbox_shim, name) is getattr(sandbox, name), name
        assert getattr(pdf, name) is getattr(sandbox, name), name
    assert sandbox_shim._CHILD_SCRIPT is sandbox._CHILD_SCRIPT
    assert sandbox._CHILD_SCRIPT.name == "_sandbox_child.py"
    assert sandbox._CHILD_SCRIPT.parent == Path(sandbox.__file__).parent
    assert ops_shim.EXTRACTED_TEXT_CHAR_BUDGET is ops.EXTRACTED_TEXT_CHAR_BUDGET
    assert pdf.PdfProcessor is ops.PdfProcessor
    assert sandbox.SandboxedPdf.__module__ == "policyextract.pdf.sandbox"
    # Partial shims, the only ones that are not identity re-exports: the application keeps
    # its reader (PDF_SANDBOX_* limits, whitelisted child environment) and its error
    # classes, which the library cannot import. Milestone 3b must hand the moved pipeline
    # the application's reader instead of letting it read with the library defaults.
    assert ops_shim.PdfProcessor is not ops.PdfProcessor
    assert issubclass(ops_shim.PdfProcessor, ops.PdfProcessor)
    assert sandbox_shim.read_pdf is not sandbox.read_pdf
    assert sandbox_shim.UnsafePdfError is not library_errors.UnsafePdfError
    assert issubclass(sandbox_shim.UnsafePdfError, library_errors.UnsafePdfError)
    assert not (REPO_ROOT / "core" / "platform" / "pdf_sandbox_child.py").exists()


# --- Milestone 3b, step 1: leaf pipeline helpers and the validation package ---------


def _pipeline_leaf_shim_pairs():
    import modules.extraction.coverage_backfill as shim_coverage_backfill
    import modules.extraction.coverage_signal_audit as shim_coverage_signal_audit
    import modules.extraction.coverage_text_candidates as shim_coverage_text_candidates
    import modules.extraction.extraction_evidence as shim_extraction_evidence
    import modules.extraction.extraction_postprocess as shim_extraction_postprocess
    import modules.extraction.extraction_response as shim_extraction_response
    import modules.extraction.extraction_types as shim_extraction_types
    import modules.extraction.memo_text as shim_memo_text
    import modules.extraction.policy_types as shim_policy_types
    import modules.extraction.strategy as shim_strategy
    import modules.extraction.validation as shim_validation
    import modules.extraction.validation.personal_auto as shim_personal_auto
    import modules.extraction.validation.result as shim_result
    from policyextract import validation
    from policyextract.pipeline import (
        coverage_backfill,
        coverage_signal_audit,
        coverage_text_candidates,
        extraction_evidence,
        extraction_postprocess,
        extraction_response,
        extraction_types,
        memo_text,
        policy_types,
        strategy,
    )
    from policyextract.validation import personal_auto, result

    return (
        (shim_coverage_backfill, coverage_backfill),
        (shim_coverage_signal_audit, coverage_signal_audit),
        (shim_coverage_text_candidates, coverage_text_candidates),
        (shim_extraction_evidence, extraction_evidence),
        (shim_extraction_postprocess, extraction_postprocess),
        (shim_extraction_response, extraction_response),
        (shim_extraction_types, extraction_types),
        (shim_memo_text, memo_text),
        (shim_policy_types, policy_types),
        (shim_strategy, strategy),
        (shim_validation, validation),
        (shim_personal_auto, personal_auto),
        (shim_result, result),
    )


@pytest.mark.needs_app
def test_pipeline_leaf_shims_re_export_the_library_objects() -> None:
    for shim, library in _pipeline_leaf_shim_pairs():
        _assert_shim_re_exports(shim, library)


@pytest.mark.needs_app
def test_pipeline_leaf_shims_cover_every_public_library_name() -> None:
    for shim, library in _pipeline_leaf_shim_pairs():
        if hasattr(library, "__all__"):
            public = set(library.__all__)
        else:
            tree = ast.parse(Path(library.__file__).read_text(encoding="utf-8"))
            public = set()
            for node in tree.body:
                if isinstance(node, ast.FunctionDef | ast.ClassDef):
                    public.add(node.name)
                elif isinstance(node, ast.Assign):
                    public.update(t.id for t in node.targets if isinstance(t, ast.Name))
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    public.add(node.target.id)
            public = {name for name in public if not name.startswith("_")} - {"logger"}
        missing = sorted(public - set(shim.__all__))
        assert not missing, (shim.__name__, missing)


@pytest.mark.needs_app
def test_pipeline_leaf_shims_keep_the_names_callers_reach_through_them() -> None:
    import modules.extraction.coverage_text_candidates as shim_candidates
    import modules.extraction.extraction_postprocess as shim_postprocess
    from policyextract.pipeline import coverage_text_candidates, policy_types

    # The old module exposed the helper it imports; callers may still read it there.
    assert shim_postprocess.is_unset_policy_type is policy_types.is_unset_policy_type
    # Step 2 moved gl_flat_limits and the memo_* modules, the last outside users of these
    # private helpers, so the shim no longer re-exports them; the library keeps them.
    for name in ("_money_display", "_money_value", "_page_lines"):
        assert not hasattr(shim_candidates, name), name
        assert callable(getattr(coverage_text_candidates, name)), name


@pytest.mark.needs_app
def test_validation_shim_package_shares_the_library_code_registry() -> None:
    import modules.extraction.validation as shim_validation
    import modules.extraction.validation.result as shim_result
    from policyextract import validation
    from policyextract.validation import result

    # The old package keeps its submodules, as shims of the library modules.
    assert shim_result is not result
    assert shim_validation.registered_validation_codes is result.registered_validation_codes
    assert shim_result.register_validation_code is validation.register_validation_code
    assert shim_validation.registered_validation_codes() == result.registered_validation_codes()


def test_library_pipeline_package_init_imports_nothing() -> None:
    import policyextract.pipeline as package

    tree = ast.parse(Path(package.__file__).read_text(encoding="utf-8"))
    assert len(tree.body) == 1
    assert isinstance(tree.body[0], ast.Expr)
    assert isinstance(tree.body[0].value, ast.Constant)
    assert isinstance(tree.body[0].value.value, str)


# --- Milestone 3b, step 2: assembly, the legacy repairs and the VIN binding ---------


def _assembly_shim_pairs():
    import core.extraction_canonical as core_canonical
    import modules.extraction.extraction_assembly as shim_extraction_assembly
    import modules.extraction.gl_flat_limits as shim_gl_flat_limits
    import modules.extraction.legacy_repairs as shim_legacy_repairs
    import modules.extraction.memo_cargo_reefer as shim_memo_cargo_reefer
    import modules.extraction.memo_physical_damage as shim_memo_physical_damage
    from policyextract.pipeline import (
        canonical,
        extraction_assembly,
        gl_flat_limits,
        legacy_repairs,
        memo_cargo_reefer,
        memo_physical_damage,
    )

    return (
        (shim_extraction_assembly, extraction_assembly),
        (shim_gl_flat_limits, gl_flat_limits),
        (shim_legacy_repairs, legacy_repairs),
        (shim_memo_cargo_reefer, memo_cargo_reefer),
        (shim_memo_physical_damage, memo_physical_damage),
        (core_canonical, canonical),
    )


@pytest.mark.needs_app
def test_assembly_shims_re_export_the_library_objects() -> None:
    for shim, library in _assembly_shim_pairs():
        if shim.__name__ == "core.extraction_canonical":
            # Partial shim: canonicalize_extraction_payload stays in the app.
            assert (
                shim.bind_single_vehicle_coverage_vins is library.bind_single_vehicle_coverage_vins
            )
            continue
        _assert_shim_re_exports(shim, library)


@pytest.mark.needs_app
def test_assembly_shims_cover_every_public_library_name() -> None:
    for shim, library in _assembly_shim_pairs():
        if hasattr(library, "__all__"):
            public = set(library.__all__)
        else:
            tree = ast.parse(Path(library.__file__).read_text(encoding="utf-8"))
            public = set()
            for node in tree.body:
                if isinstance(node, ast.FunctionDef | ast.ClassDef):
                    public.add(node.name)
                elif isinstance(node, ast.Assign):
                    public.update(t.id for t in node.targets if isinstance(t, ast.Name))
            public = {name for name in public if not name.startswith("_")} - {"logger"}
        missing = sorted(public - set(shim.__all__))
        assert not missing, (shim.__name__, missing)


@pytest.mark.needs_app
def test_assembly_shims_keep_the_entry_points_tests_and_the_runner_import() -> None:
    import modules.extraction.extraction_assembly as shim_assembly
    import modules.extraction.gl_flat_limits as shim_gl
    import modules.extraction.memo_cargo_reefer as shim_cargo
    import modules.extraction.memo_physical_damage as shim_damage
    from policyextract.pipeline import (
        extraction_assembly,
        gl_flat_limits,
        memo_cargo_reefer,
        memo_physical_damage,
    )

    pairs = (
        (shim_assembly, extraction_assembly, "apply_auto_liability_rules"),
        (shim_assembly, extraction_assembly, "assemble_extraction_result"),
        (shim_gl, gl_flat_limits, "extract_general_liability_flat_limits"),
        (shim_gl, gl_flat_limits, "apply_gl_flat_repairs"),
        (shim_cargo, memo_cargo_reefer, "extract_memo_cargo_reefer_limits"),
        (shim_damage, memo_physical_damage, "extract_memo_physical_damage_schedule"),
    )
    for shim, library, name in pairs:
        assert name in shim.__all__, name
        assert getattr(shim, name) is getattr(library, name), name


@pytest.mark.needs_app
def test_assembly_uses_the_library_vehicle_refinement_and_vin_binding() -> None:
    import utils.vehicle_utils as app_vehicle
    from policyextract._util import vehicle
    from policyextract.pipeline import canonical, extraction_assembly

    # Assembly calls the offline library function (the call passes skip_nhtsa=True), not
    # the app wrapper that adds the NHTSA decoder; tests patch it on the library module.
    assert extraction_assembly.refine_vehicle_type is vehicle.refine_vehicle_type
    assert extraction_assembly.refine_vehicle_type is not app_vehicle.refine_vehicle_type
    assert (
        extraction_assembly.bind_single_vehicle_coverage_vins
        is canonical.bind_single_vehicle_coverage_vins
    )


@pytest.mark.needs_app
def test_core_extraction_canonical_keeps_its_canonicalization() -> None:
    import core.extraction_canonical as core_canonical

    assert core_canonical.canonicalize_extraction_payload.__module__ == "core.extraction_canonical"
    assert set(core_canonical.__all__) == {
        "bind_single_vehicle_coverage_vins",
        "canonicalize_extraction_payload",
    }
    payload = {
        "coverages": [{"family": "physical_damage"}],
        "vehicles": [{"vin": "1hgcm82633a004352"}],
        "policy": {},
    }
    canonical = core_canonical.canonicalize_extraction_payload(payload)
    assert canonical["coverages"][0]["vehicle_vin"] == "1HGCM82633A004352"
    assert "vehicle_vin" not in payload["coverages"][0]


# --- Milestone 3b, step 3: prompting, schemas, the product registry and Commercial Auto


def _prompting_and_product_shim_pairs():
    import modules.extraction.coverage_registry_minify as shim_minify
    import modules.extraction.product_profiles as shim_product_profiles
    import modules.extraction.products.commercial_auto.profile as shim_profile
    import modules.extraction.products.commercial_auto.prompts as shim_ca_prompts
    import modules.extraction.products.commercial_auto.routing as shim_routing
    import modules.extraction.products.commercial_auto.schema as shim_ca_schema
    import modules.extraction.products.commercial_auto.validators as shim_validators
    import modules.extraction.products.commercial_auto.verification as shim_verification
    import modules.extraction.prompts as shim_prompts
    import modules.extraction.schemas as shim_schemas
    from policyextract.products import product_profiles
    from policyextract.products.commercial_auto import profile, routing, validators, verification
    from policyextract.products.commercial_auto import prompts as ca_prompts
    from policyextract.products.commercial_auto import schema as ca_schema
    from policyextract.prompting import coverage_registry_minify, prompts, schemas

    return (
        (shim_minify, coverage_registry_minify),
        (shim_schemas, schemas),
        (shim_prompts, prompts),
        (shim_product_profiles, product_profiles),
        (shim_ca_schema, ca_schema),
        (shim_ca_prompts, ca_prompts),
        (shim_routing, routing),
        (shim_validators, validators),
        (shim_verification, verification),
        (shim_profile, profile),
    )


@pytest.mark.needs_app
def test_prompting_and_product_shims_re_export_the_library_objects() -> None:
    for shim, library in _prompting_and_product_shim_pairs():
        _assert_shim_re_exports(shim, library)


@pytest.mark.needs_app
def test_prompting_and_product_shims_cover_every_public_library_name() -> None:
    for shim, library in _prompting_and_product_shim_pairs():
        if hasattr(library, "__all__"):
            public = set(library.__all__)
        else:
            tree = ast.parse(Path(library.__file__).read_text(encoding="utf-8"))
            public = set()
            for node in tree.body:
                if isinstance(node, ast.FunctionDef | ast.ClassDef):
                    public.add(node.name)
                elif isinstance(node, ast.Assign):
                    public.update(t.id for t in node.targets if isinstance(t, ast.Name))
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    public.add(node.target.id)
            public = {name for name in public if not name.startswith("_")} - {"logger"}
        missing = sorted(public - set(shim.__all__))
        assert not missing, (shim.__name__, missing)


@pytest.mark.needs_app
def test_product_registry_is_one_state_on_every_path() -> None:
    import modules.extraction.product_profiles as shim_product_profiles
    from modules.extraction.products import commercial_auto as app_package
    from policyextract.products import product_profiles
    from policyextract.products.commercial_auto import profile
    from policyextract.products.commercial_auto.schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA

    # The registry dictionary is module state: the shim must hand out the same dict.
    assert shim_product_profiles._PROFILES is product_profiles._PROFILES
    assert product_profiles._PROFILES["commercial_auto"] is profile.COMMERCIAL_AUTO_PROFILE
    # The old registry module exposed the Commercial Auto profile it imports.
    assert shim_product_profiles.COMMERCIAL_AUTO_PROFILE is profile.COMMERCIAL_AUTO_PROFILE
    assert (
        shim_product_profiles.get_product_profile("commercial_auto")
        is profile.COMMERCIAL_AUTO_PROFILE
    )
    assert shim_product_profiles.registered_product_types() == (
        product_profiles.registered_product_types()
    )
    # The app package keeps its lazy names, now resolved to the library objects.
    assert app_package.COMMERCIAL_AUTO_PROFILE is profile.COMMERCIAL_AUTO_PROFILE
    assert app_package.CommercialAutoProductProfile is profile.CommercialAutoProductProfile
    assert app_package.COMMERCIAL_AUTO_FULL_POLICY_SCHEMA is COMMERCIAL_AUTO_FULL_POLICY_SCHEMA


@pytest.mark.needs_app
def test_schemas_shim_keeps_the_lazy_complete_policy_schema() -> None:
    import modules.extraction.schemas as shim_schemas
    from policyextract.products.commercial_auto.schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
    from policyextract.prompting import schemas

    assert shim_schemas.COMPLETE_POLICY_SCHEMA is COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
    assert schemas.COMPLETE_POLICY_SCHEMA is COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
    assert "COMPLETE_POLICY_SCHEMA" in dir(shim_schemas)
    assert shim_schemas.build_complete_policy_schema("commercial_auto") is (
        COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
    )
    assert shim_schemas.build_complete_policy_schema("personal_auto") is (
        schemas.PERSONAL_AUTO_POLICY_SCHEMA
    )


@pytest.mark.needs_app
def test_compact_registry_json_keeps_one_lru_cache() -> None:
    import modules.extraction.coverage_registry_minify as shim_minify
    from policyextract.prompting.coverage_registry_minify import get_cached_registry_json

    assert shim_minify.get_cached_registry_json is get_cached_registry_json
    before = get_cached_registry_json.cache_info()
    first = shim_minify.get_cached_registry_json("commercial_auto")
    second = get_cached_registry_json("commercial_auto")
    after = get_cached_registry_json.cache_info()
    assert first is second
    assert after.hits + after.misses == before.hits + before.misses + 2


def test_library_prompting_and_product_package_inits_import_nothing() -> None:
    import policyextract.products as products_package
    import policyextract.products.commercial_auto as commercial_auto_package
    import policyextract.prompting as prompting_package

    # An eager import in the Commercial Auto package would cycle through
    # policyextract.ontology.registry, which imports the product ontology.
    for package in (prompting_package, products_package, commercial_auto_package):
        tree = ast.parse(Path(package.__file__).read_text(encoding="utf-8"))
        assert len(tree.body) == 1, package.__name__
        assert isinstance(tree.body[0], ast.Expr), package.__name__
        assert isinstance(tree.body[0].value, ast.Constant), package.__name__
        assert isinstance(tree.body[0].value.value, str), package.__name__


def test_moved_prompting_and_product_modules_keep_their_lazy_imports_lazy() -> None:
    # Each import that broke a cycle in the app package stays inside its function and
    # now names the library module.
    from policyextract.products.commercial_auto import profile
    from policyextract.products.personal_auto import profile as personal_auto_profile
    from policyextract.prompting import prompts, schemas

    # Milestone 3d step 3 moved Personal Auto's profile, and its lazy validator
    # import, from product_profiles to the Personal Auto package. The generic
    # fallback that imported policyextract.validation for other policy types went
    # with it: only personal_auto ever constructed that profile. The same step gave
    # schemas.py two more lazy imports: the product profiles, which own each
    # registered product's schema, and the Personal Auto schema module behind the
    # PERSONAL_AUTO_* names. Milestone 4 (maintainer answer 2) points the profile's
    # lazy validator import at the package's validators module instead of the old
    # library path, policyextract.validation.personal_auto, now a removable shim.
    expected = {
        schemas: {
            "policyextract.products.commercial_auto.schema",
            "policyextract.products.product_profiles",
            "policyextract.products.personal_auto",
        },
        prompts: {"policyextract.products.product_profiles"},
        personal_auto_profile: {"policyextract.products.personal_auto.validators"},
        profile: {"policyextract.prompting.prompts"},
    }
    for module, lazy_targets in expected.items():
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        top_level = {
            node.module
            for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.level == 0
        }
        nested = {
            node.module
            for function in ast.walk(tree)
            if isinstance(function, ast.FunctionDef)
            for node in ast.walk(function)
            if isinstance(node, ast.ImportFrom)
        }
        assert lazy_targets <= nested, (module.__name__, nested)
        assert not lazy_targets & top_level, (module.__name__, top_level)


# --- Milestone 3b, step 4: routing, the carrier knowledge base, hints and invocation


def _routing_and_hint_shim_pairs():
    import modules.extraction.document_routing as shim_routing
    import modules.extraction.extraction_hints as shim_hints
    import modules.extraction.extraction_invoke as shim_invoke
    import modules.extraction.knowledge_base as shim_knowledge_base
    from policyextract import routing
    from policyextract.pipeline import extraction_invoke
    from policyextract.prompting import extraction_hints, knowledge_base

    return (
        (shim_routing, routing),
        (shim_knowledge_base, knowledge_base),
        (shim_hints, extraction_hints),
        (shim_invoke, extraction_invoke),
    )


@pytest.mark.needs_app
def test_routing_and_hint_shims_re_export_the_library_objects() -> None:
    for shim, library in _routing_and_hint_shim_pairs():
        _assert_shim_re_exports(shim, library)


@pytest.mark.needs_app
def test_routing_and_hint_shims_cover_every_public_library_name() -> None:
    for shim, library in _routing_and_hint_shim_pairs():
        tree = ast.parse(Path(library.__file__).read_text(encoding="utf-8"))
        public = set()
        for node in tree.body:
            if isinstance(node, ast.FunctionDef | ast.ClassDef):
                public.add(node.name)
            elif isinstance(node, ast.Assign):
                public.update(t.id for t in node.targets if isinstance(t, ast.Name))
        public = {name for name in public if not name.startswith("_")}
        missing = sorted(public - set(shim.__all__))
        assert not missing, (shim.__name__, missing)


@pytest.mark.needs_app
def test_routing_shim_keeps_the_policy_type_helper_it_imported() -> None:
    import modules.extraction.document_routing as shim_routing
    from policyextract import routing
    from policyextract.pipeline.policy_types import is_unset_policy_type

    assert "is_unset_policy_type" in shim_routing.__all__
    assert routing.is_unset_policy_type is is_unset_policy_type


def test_moved_routing_keeps_the_product_registry_import_lazy() -> None:
    from policyextract import routing

    tree = ast.parse(Path(routing.__file__).read_text(encoding="utf-8"))
    top_level = {
        node.module for node in tree.body if isinstance(node, ast.ImportFrom) and node.level == 0
    }
    nested = {
        node.module
        for function in ast.walk(tree)
        if isinstance(function, ast.FunctionDef)
        for node in ast.walk(function)
        if isinstance(node, ast.ImportFrom)
    }
    assert "policyextract.products.product_profiles" in nested
    assert "policyextract.products.product_profiles" not in top_level


def test_carrier_knowledge_base_defaults_to_the_packaged_hints(tmp_path, monkeypatch) -> None:
    import json

    from policyextract.prompting.knowledge_base import CarrierKnowledgeBase

    # A working directory without data/: the old default path created data/ there and
    # wrote DEFAULT_HINTS into it. The packaged default reads and writes nothing.
    monkeypatch.chdir(tmp_path)
    kb = CarrierKnowledgeBase()
    packaged = files("policyextract.resources").joinpath("carrier_hints.json").read_bytes()
    assert kb.kb_path is None
    assert kb.hints == json.loads(packaged)
    assert list(tmp_path.iterdir()) == []


def test_carrier_knowledge_base_loads_through_load_hints(monkeypatch) -> None:
    from policyextract.prompting.knowledge_base import CarrierKnowledgeBase

    # The replay oracle swaps the hints in memory by patching _load_hints, so the
    # packaged default must go through it.
    sentinel = {"EXAMPLE MUTUAL": ["Synthetic hint."]}
    monkeypatch.setattr(CarrierKnowledgeBase, "_load_hints", lambda self: sentinel)
    assert CarrierKnowledgeBase().hints is sentinel
    assert CarrierKnowledgeBase("unused.json").hints is sentinel


def test_carrier_knowledge_base_reads_an_explicit_path_without_writing(
    tmp_path, monkeypatch
) -> None:
    import json

    from policyextract.prompting.knowledge_base import DEFAULT_HINTS, CarrierKnowledgeBase

    monkeypatch.chdir(tmp_path)
    hints_path = tmp_path / "hints.json"
    hints_path.write_text(json.dumps({"EXAMPLE MUTUAL": ["Synthetic hint."]}), encoding="utf-8")
    assert CarrierKnowledgeBase(str(hints_path)).hints == {"EXAMPLE MUTUAL": ["Synthetic hint."]}

    # A missing explicit file falls back to DEFAULT_HINTS, as before, but nothing is
    # created: no data/ directory and no hints file.
    missing = tmp_path / "data" / "carrier_hints.json"
    assert CarrierKnowledgeBase(str(missing)).hints is DEFAULT_HINTS
    assert sorted(p.name for p in tmp_path.iterdir()) == ["hints.json"]


# --- Milestone 3b, step 5a: the runner's app-side helpers ------------------------


@pytest.mark.needs_app
def test_telemetry_re_exports_the_library_correlation_id() -> None:
    from core import telemetry
    from core.application import extraction_runs
    from modules.extraction import gemini_transport, pipeline
    from policyextract._util import ids

    assert "new_correlation_id" in telemetry.__all__
    assert telemetry.new_correlation_id is ids.new_correlation_id
    assert extraction_runs.new_correlation_id is ids.new_correlation_id
    assert gemini_transport.new_correlation_id is ids.new_correlation_id
    assert pipeline.new_correlation_id is ids.new_correlation_id


def test_library_correlation_id_keeps_its_format() -> None:
    import re

    from policyextract._util.ids import new_correlation_id

    assert re.fullmatch(r"extract_[0-9a-f]{12}", new_correlation_id("extract"))
    assert re.fullmatch(r"evt_[0-9a-f]{12}", new_correlation_id())
    assert new_correlation_id("llm") != new_correlation_id("llm")


@pytest.mark.needs_app
def test_local_cache_re_exports_the_library_cache_scope() -> None:
    from modules.extraction import extraction_local_cache, pipeline
    from policyextract.pipeline import cache_keys

    assert "extraction_result_cache_scope" in extraction_local_cache.__all__
    scope = cache_keys.extraction_result_cache_scope
    assert extraction_local_cache.extraction_result_cache_scope is scope
    assert pipeline.extraction_result_cache_scope is scope
    assert scope(None) == "auto"
    assert scope(None, None) == "auto"
    assert scope("commercial_auto") == "manual_commercial_auto"
    assert scope(None, "declarations_page") == "manual_auto_declarations_page"
    assert scope("personal_auto", "coi") == "manual_personal_auto_coi"


@pytest.mark.needs_app
def test_library_result_cache_key_matches_the_app_cache_key() -> None:
    from modules.extraction.cache_version import CACHE_VERSION
    from modules.extraction.extraction_local_cache import ExtractionCache
    from policyextract.pipeline.cache_keys import extraction_result_cache_scope, result_cache_key

    file_hash = "a" * 64
    for policy_type, document_type in (
        (None, None),
        ("commercial_auto", None),
        (None, "declarations_page"),
        ("personal_auto", "coi"),
    ):
        scope = extraction_result_cache_scope(policy_type, document_type)
        expected = ExtractionCache._result_storage_key(file_hash, scope)
        assert result_cache_key(CACHE_VERSION, scope, file_hash) == expected


@pytest.mark.needs_app
def test_soft_time_limit_is_one_object_across_the_app_extraction_modules() -> None:
    import inspect

    from modules.extraction import host_config, host_hooks, pipeline

    soft_limit = host_config.SoftTimeLimitExceeded
    assert soft_limit.__name__ == "SoftTimeLimitExceeded"
    assert "SoftTimeLimitExceeded" in host_config.__all__
    assert pipeline.SoftTimeLimitExceeded is soft_limit
    assert host_hooks.SoftTimeLimitExceeded is soft_limit
    reraise = inspect.signature(host_hooks.DatabaseRunObserver).parameters["reraise"]
    assert reraise.default == (soft_limit,)
    assert host_config.app_extractor_config({}).reraise == (soft_limit,)


@pytest.mark.needs_app
def test_host_config_and_host_hooks_do_not_import_the_pipeline() -> None:
    from modules.extraction import host_config, host_hooks

    for module in (host_config, host_hooks):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)} | {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        assert "modules.extraction.pipeline" not in imported, module.__name__


@pytest.mark.needs_app
def test_extraction_context_carries_an_optional_run_handle() -> None:
    from modules.extraction.extraction_types import ExtractionContext

    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="h")
    assert ctx.run_handle is None
    handle = object()
    assert ExtractionContext(file_bytes=b"", file_hash="h", run_handle=handle).run_handle is handle


# --- Milestone 3b, step 5b: the runner, its outcomes and the cache version ----------


def _runner_shim_pairs():
    import modules.extraction.cache_version as shim_cache_version
    import modules.extraction.extraction_outcomes as shim_extraction_outcomes
    from policyextract.pipeline import cache_version, extraction_outcomes

    return (
        (shim_cache_version, cache_version),
        (shim_extraction_outcomes, extraction_outcomes),
    )


@pytest.mark.needs_app
def test_runner_shims_re_export_the_library_objects() -> None:
    for shim, library in _runner_shim_pairs():
        _assert_shim_re_exports(shim, library)


@pytest.mark.needs_app
def test_runner_shims_cover_every_public_library_name() -> None:
    for shim, library in _runner_shim_pairs():
        tree = ast.parse(Path(library.__file__).read_text(encoding="utf-8"))
        public = set()
        for node in tree.body:
            if isinstance(node, ast.FunctionDef | ast.ClassDef):
                public.add(node.name)
            elif isinstance(node, ast.Assign):
                public.update(t.id for t in node.targets if isinstance(t, ast.Name))
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                public.add(node.target.id)
        public = {name for name in public if not name.startswith("_")}
        missing = sorted(public - set(shim.__all__))
        assert not missing, (shim.__name__, missing)


@pytest.mark.needs_app
def test_cache_version_shim_keeps_the_private_names_tests_read() -> None:
    import modules.extraction.cache_version as shim
    from policyextract.pipeline import cache_version

    for name in (
        "_ASSEMBLY_HASH_FILES",
        "_VERIFICATION_HASH_FILES",
        "_assembly_content_hash",
        "_verification_content_hash",
        "_compute_cache_version",
        "_content_hash",
    ):
        assert name in shim.__all__, name
        assert getattr(shim, name) is getattr(cache_version, name), name


def test_cache_version_hashes_only_files_inside_the_package() -> None:
    import policyextract
    from policyextract.pipeline import cache_version

    package_root = Path(policyextract.__file__).resolve().parent
    hashed = cache_version._ASSEMBLY_HASH_FILES + cache_version._VERIFICATION_HASH_FILES
    for path in hashed:
        assert path.is_relative_to(package_root), path
        assert path.is_file(), path
    # The runner replaced modules/extraction/pipeline.py in place, second in the list.
    assert cache_version._ASSEMBLY_HASH_FILES[1] == package_root / "pipeline" / "runner.py"


@pytest.mark.needs_app
def test_app_pipeline_is_a_partial_shim_over_the_library_runner() -> None:
    from modules.extraction import extraction_local_cache, host_config, pdf_ops
    from modules.extraction import pipeline as adapter
    from policyextract.pdf import ops
    from policyextract.pipeline import runner

    assert adapter.ExtractionPipeline is not runner.ExtractionPipeline
    assert issubclass(adapter.ExtractionPipeline, runner.ExtractionPipeline)
    # The adapter builds the application's reader and cache from these module names,
    # which the pipeline tests patch.
    assert adapter.PdfProcessor is pdf_ops.PdfProcessor
    assert issubclass(adapter.PdfProcessor, ops.PdfProcessor)
    assert adapter.ExtractionCache is extraction_local_cache.ExtractionCache
    assert adapter.SoftTimeLimitExceeded is host_config.SoftTimeLimitExceeded
    assert not hasattr(runner, "SoftTimeLimitExceeded")
    assert not hasattr(runner, "process_pdf")
    assert callable(adapter.process_pdf)


@pytest.mark.needs_app
def test_app_pipeline_wires_the_application_hooks() -> None:
    from unittest.mock import MagicMock

    from core.application.usage_service import UsageService
    from modules.extraction import pipeline as adapter
    from modules.extraction.host_config import SoftTimeLimitExceeded, app_extractor_config
    from modules.extraction.host_hooks import DatabaseRunObserver, DatabaseUsageMeter

    session = MagicMock()
    pipeline = adapter.ExtractionPipeline(session, provider=MagicMock())
    assert pipeline.session is session
    assert isinstance(pipeline.usage_service, UsageService)
    assert pipeline._config == app_extractor_config()
    assert pipeline._reraise == (SoftTimeLimitExceeded,)
    assert isinstance(pipeline._observer, DatabaseRunObserver)
    assert pipeline._observer.session is session
    # One source for the soft limit: the observer re-raises the config's tuple.
    assert pipeline._observer.reraise == pipeline._config.reraise
    assert isinstance(pipeline._usage_meter, DatabaseUsageMeter)
    assert pipeline._usage_meter.usage_service is pipeline.usage_service
    assert pipeline._cache is None

    service = MagicMock()
    assert (
        adapter.ExtractionPipeline(
            session, provider=MagicMock(), usage_service=service
        )._usage_meter.usage_service
        is service
    )


@pytest.mark.needs_app
def test_app_pipeline_reads_through_the_application_reader_and_cache(monkeypatch) -> None:
    from unittest.mock import MagicMock

    from modules.extraction import pipeline as adapter

    pipeline = adapter.ExtractionPipeline(MagicMock(), provider=MagicMock())
    processor_cls = MagicMock()
    cache_cls = MagicMock()
    monkeypatch.setattr(adapter, "PdfProcessor", processor_cls)
    monkeypatch.setattr(adapter, "ExtractionCache", cache_cls)

    document = object()
    assert pipeline._open_pdf(b"%PDF", document) is processor_cls.return_value
    processor_cls.assert_called_once_with(b"%PDF", document=document)
    cache = pipeline._open_result_cache()
    assert cache is cache_cls.return_value
    pipeline._cache_get(cache, "h" * 64, "auto")
    cache.get.assert_called_once_with("h" * 64, "auto")
    pipeline._cache_put(cache, "h" * 64, "auto", {"k": 1})
    cache.save.assert_called_once_with("h" * 64, {"k": 1}, "auto")


@pytest.mark.needs_app
def test_app_pipeline_imports_no_gemini_adapter_or_redaction() -> None:
    from modules.extraction import pipeline as adapter

    tree = ast.parse(Path(adapter.__file__).read_text(encoding="utf-8"))
    imported = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    imported |= {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert not any(name.endswith("gemini_transport") for name in imported), imported
    assert "policyextract._redaction" not in imported


def test_library_runner_defaults_to_in_process_hooks() -> None:
    from unittest.mock import MagicMock

    from policyextract.config import ExtractorConfig
    from policyextract.hooks import NullObserver, UnlimitedUsageMeter
    from policyextract.pipeline.runner import ExtractionPipeline

    provider = MagicMock()
    pipeline = ExtractionPipeline(provider)
    assert pipeline._provider is provider
    assert isinstance(pipeline._observer, NullObserver)
    assert isinstance(pipeline._usage_meter, UnlimitedUsageMeter)
    assert pipeline._cache is None
    assert pipeline._config == ExtractorConfig()
    assert pipeline._reraise == ()
    assert pipeline._open_result_cache() is None
    assert pipeline._cache_get(None, "h", "auto") is None
    assert pipeline._cache_put(None, "h", "auto", {}) is None


@pytest.mark.needs_app
def test_library_runner_cache_key_matches_the_app_cache_key() -> None:
    from unittest.mock import MagicMock

    from modules.extraction.extraction_local_cache import ExtractionCache
    from policyextract.pipeline.runner import ExtractionPipeline

    class DictCache:
        def __init__(self) -> None:
            self.store: dict[str, dict] = {}

        def get(self, key: str) -> dict | None:
            return self.store.get(key)

        def put(self, key: str, value: dict) -> None:
            self.store[key] = value

    cache = DictCache()
    pipeline = ExtractionPipeline(MagicMock(), cache=cache)
    assert pipeline._open_result_cache() is cache
    file_hash = "b" * 64
    for scope in ("auto", "manual_commercial_auto", "manual_auto_declarations_page"):
        pipeline._cache_put(cache, file_hash, scope, {"scope": scope})
        assert ExtractionCache._result_storage_key(file_hash, scope) in cache.store
        assert pipeline._cache_get(cache, file_hash, scope) == {"scope": scope}


def test_library_runner_re_raises_only_the_configured_types() -> None:
    from unittest.mock import MagicMock

    import pytest

    from policyextract.config import ExtractorConfig
    from policyextract.pipeline.runner import ExtractionPipeline

    class HostLimit(Exception):
        pass

    pipeline = ExtractionPipeline(MagicMock(), config=ExtractorConfig(reraise=(HostLimit,)))
    assert pipeline._reraise == (HostLimit,)
    with pipeline._best_effort():
        raise RuntimeError("bookkeeping failed")
    with pytest.raises(HostLimit), pipeline._best_effort():
        raise HostLimit()
    with ExtractionPipeline(MagicMock())._best_effort():
        raise HostLimit()


def test_moved_runner_modules_hold_no_app_persistence() -> None:
    from policyextract.pipeline import cache_version, extraction_outcomes, runner

    for module in (runner, extraction_outcomes, cache_version):
        source = Path(module.__file__).read_text(encoding="utf-8")
        for word in (
            "SoftTimeLimitExceeded",
            "ExtractionRunService",
            "persist_event",
            "UsageService",
            "session",
            "celery",
        ):
            assert word not in source, (module.__name__, word)


# --- Milestone 3c: the Gemini adapter --------------------------------------------------


@pytest.mark.needs_app
def test_gemini_transport_is_a_partial_shim_over_the_library_provider() -> None:
    from unittest.mock import MagicMock

    from core.constants import GEMINI_MAX_OUTPUT_TOKENS
    from modules.extraction import gemini_transport
    from modules.extraction.host_hooks import DatabaseUsageMeter
    from policyextract import errors
    from policyextract.providers import gemini

    assert issubclass(gemini_transport.GeminiTransport, gemini.GeminiProvider)
    assert gemini_transport.GeminiTransport is not gemini.GeminiProvider
    assert gemini_transport.GeminiTransportError is gemini.GeminiTransportError
    assert gemini_transport.SYSTEM_INSTRUCTION is gemini.SYSTEM_INSTRUCTION
    assert gemini_transport.__all__ == ["GeminiTransport"]
    # Run records and job logs store the class name; a budget refusal is still
    # recorded as GeminiTransportError.
    assert gemini.GeminiTransportError.__name__ == "GeminiTransportError"
    assert issubclass(gemini.GeminiTransportError, errors.ProviderBudgetExceeded)
    assert not issubclass(gemini.GeminiTransportError, errors.UnsupportedMediaError)

    usage_service = MagicMock()
    transport = gemini_transport.GeminiTransport(client=object(), usage_service=usage_service)
    assert transport.usage_service is usage_service
    assert isinstance(transport._usage_meter, DatabaseUsageMeter)
    assert transport._usage_meter.usage_service is usage_service
    assert transport._daily_budget_usd == transport._usage_meter.daily_limit
    assert transport._max_output_tokens == GEMINI_MAX_OUTPUT_TOKENS


# The older guards (tests/test_architecture_boundaries.py, tests/test_extraction_strategy.py
# and test_app_pipeline_imports_no_gemini_adapter_or_redaction above) match the old module
# name ``gemini_transport`` and the class ``GeminiTransport``. This one also names the
# adapter's new home, so the runner, the strategy selector and the application pipeline
# adapter stay free of the Gemini adapter after the move.
_GEMINI_ADAPTER_FREE_FILES = (
    "policyextract/pipeline/runner.py",
    "policyextract/pipeline/strategy.py",
    "modules/extraction/pipeline.py",
)
_GEMINI_ADAPTER_MODULES = ("policyextract.providers.gemini", "modules.extraction.gemini_transport")
_GEMINI_ADAPTER_CLASSES = frozenset({"GeminiProvider", "GeminiTransport"})


def _imported_and_called_names(path: Path) -> tuple[set[str], set[str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    called: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            imported.add(module)
            # ``from policyextract.providers import gemini`` imports the adapter too.
            imported.update(f"{module}.{alias.name}" for alias in node.names)
            called.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                called.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                called.add(node.func.attr)
    return imported, called


@pytest.mark.needs_app
def test_runner_strategy_and_app_pipeline_neither_import_nor_build_the_gemini_adapter() -> None:
    for relative in _GEMINI_ADAPTER_FREE_FILES:
        path = REPO_ROOT / relative
        assert path.is_file(), relative
        imported, called = _imported_and_called_names(path)
        adapter_imports = sorted(
            name
            for name in imported
            if any(
                name == module or name.startswith(f"{module}.")
                for module in _GEMINI_ADAPTER_MODULES
            )
            or name.endswith(("gemini", "gemini_transport"))
        )
        assert not adapter_imports, (relative, adapter_imports)
        assert not sorted(called & _GEMINI_ADAPTER_CLASSES), relative


# --- Milestone 9 marker --------------------------------------------------------------

# Milestone 9 finds the shims with ``git grep -n "Milestone 9" -- core modules utils``;
# the full sentence must also sit on one line so a grep for it finds every shim.
SHIM_MARKER = "Remove in Milestone 9 of the extraction library ExecPlan."
_SHIM_ROOTS = ("core", "modules", "utils")
_MARKED_SHIMS = frozenset(
    {
        "core/application/policy_normalization.py",
        "core/canonical_policy/_support.py",
        "core/canonical_policy/adapters.py",
        "core/canonical_policy/contract.py",
        "core/canonical_policy/serialize.py",
        "core/collection_compare.py",
        "core/coverage_extraction_vocabulary.py",
        "core/coverage_normalization.py",
        "core/coverage_ontology.py",
        "core/coverage_persistence.py",
        "core/display_format.py",
        "core/document_taxonomy.py",
        "core/extraction_canonical.py",
        "core/extraction_contract.py",
        "core/platform/pdf_sandbox.py",
        "core/policy_limits.py",
        "core/premium_metadata.py",
        "core/telemetry.py",
        "modules/extraction/cache_version.py",
        "modules/extraction/coverage_backfill.py",
        "modules/extraction/coverage_registry_minify.py",
        "modules/extraction/coverage_signal_audit.py",
        "modules/extraction/coverage_text_candidates.py",
        "modules/extraction/document_routing.py",
        "modules/extraction/extraction_contract.py",
        "modules/extraction/extraction_assembly.py",
        "modules/extraction/extraction_evidence.py",
        "modules/extraction/extraction_hints.py",
        "modules/extraction/extraction_invoke.py",
        "modules/extraction/extraction_local_cache.py",
        "modules/extraction/extraction_outcomes.py",
        "modules/extraction/extraction_postprocess.py",
        "modules/extraction/extraction_response.py",
        "modules/extraction/extraction_types.py",
        "modules/extraction/gemini_transport.py",
        "modules/extraction/gl_flat_limits.py",
        "modules/extraction/knowledge_base.py",
        "modules/extraction/legacy_repairs.py",
        "modules/extraction/memo_cargo_reefer.py",
        "modules/extraction/memo_physical_damage.py",
        "modules/extraction/memo_text.py",
        "modules/extraction/pdf_ops.py",
        "modules/extraction/pipeline.py",
        "modules/extraction/policy_types.py",
        "modules/extraction/product_profiles.py",
        "modules/extraction/products/commercial_auto/ontology.py",
        "modules/extraction/products/commercial_auto/profile.py",
        "modules/extraction/products/commercial_auto/prompts.py",
        "modules/extraction/products/commercial_auto/routing.py",
        "modules/extraction/products/commercial_auto/schema.py",
        "modules/extraction/products/commercial_auto/validators.py",
        "modules/extraction/products/commercial_auto/verification.py",
        "modules/extraction/prompts.py",
        "modules/extraction/provider.py",
        "modules/extraction/schemas.py",
        "modules/extraction/strategy.py",
        "modules/extraction/validation/__init__.py",
        "modules/extraction/validation/personal_auto.py",
        "modules/extraction/validation/result.py",
        "utils/naic_utils.py",
        "utils/policy_number_utils.py",
        "utils/premium_audit.py",
        "utils/text_utils.py",
        "utils/vehicle_utils.py",
    }
)


def _has_one_line_marker(source: str) -> bool:
    return any(SHIM_MARKER in line for line in source.splitlines())


@pytest.mark.needs_app
def test_every_shim_carries_the_one_line_milestone_9_marker() -> None:
    for relative in sorted(_MARKED_SHIMS):
        source = (REPO_ROOT / relative).read_text(encoding="utf-8")
        assert _has_one_line_marker(source), relative


@pytest.mark.needs_app
def test_no_app_module_wraps_the_milestone_9_marker() -> None:
    mentions = set()
    for root in _SHIM_ROOTS:
        for path in (REPO_ROOT / root).rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            if "Milestone 9" in source:
                relative = path.relative_to(REPO_ROOT).as_posix()
                mentions.add(relative)
                assert _has_one_line_marker(source), relative
    assert mentions >= _MARKED_SHIMS, sorted(_MARKED_SHIMS - mentions)


@pytest.mark.needs_app
def test_marked_shim_list_is_exactly_the_app_files_carrying_the_marker() -> None:
    # The other direction of the check above: an app file that carries the marker but
    # is missing from _MARKED_SHIMS would escape the Milestone 9 inventory.
    marked = set()
    for root in _SHIM_ROOTS:
        for path in (REPO_ROOT / root).rglob("*.py"):
            if _has_one_line_marker(path.read_text(encoding="utf-8")):
                marked.add(path.relative_to(REPO_ROOT).as_posix())
    assert marked == _MARKED_SHIMS, (sorted(marked - _MARKED_SHIMS), sorted(_MARKED_SHIMS - marked))


# The application's extraction adapter layer after Milestone 3c: the composition root,
# the host hooks and configuration, the evaluation harness (until Milestone 5) and the
# package inits that keep lazy names. Every other module under modules/extraction/ is a
# compatibility shim; the Gemini adapter became one in Milestone 3c.
_EXTRACTION_ADAPTER_LAYER = frozenset(
    {
        "modules/extraction/__init__.py",
        "modules/extraction/entry.py",
        "modules/extraction/host_config.py",
        "modules/extraction/host_hooks.py",
        "modules/extraction/products/__init__.py",
        "modules/extraction/products/commercial_auto/__init__.py",
    }
)

# Old paths of the modules Milestone 3b moved, plus its partial shims.
_MILESTONE_3B_SHIMS = frozenset(
    {
        # Step 1: leaf pipeline helpers and the validation package.
        "modules/extraction/coverage_backfill.py",
        "modules/extraction/coverage_signal_audit.py",
        "modules/extraction/coverage_text_candidates.py",
        "modules/extraction/extraction_evidence.py",
        "modules/extraction/extraction_postprocess.py",
        "modules/extraction/extraction_response.py",
        "modules/extraction/extraction_types.py",
        "modules/extraction/memo_text.py",
        "modules/extraction/policy_types.py",
        "modules/extraction/strategy.py",
        "modules/extraction/validation/__init__.py",
        "modules/extraction/validation/personal_auto.py",
        "modules/extraction/validation/result.py",
        # Step 2: assembly and the legacy repairs; the VIN binding (partial shim).
        "core/extraction_canonical.py",
        "modules/extraction/extraction_assembly.py",
        "modules/extraction/gl_flat_limits.py",
        "modules/extraction/legacy_repairs.py",
        "modules/extraction/memo_cargo_reefer.py",
        "modules/extraction/memo_physical_damage.py",
        # Step 3: prompting, schemas, the product registry and Commercial Auto.
        "modules/extraction/coverage_registry_minify.py",
        "modules/extraction/product_profiles.py",
        "modules/extraction/products/commercial_auto/profile.py",
        "modules/extraction/products/commercial_auto/prompts.py",
        "modules/extraction/products/commercial_auto/routing.py",
        "modules/extraction/products/commercial_auto/schema.py",
        "modules/extraction/products/commercial_auto/validators.py",
        "modules/extraction/products/commercial_auto/verification.py",
        "modules/extraction/prompts.py",
        "modules/extraction/schemas.py",
        # Step 4: routing, the knowledge base, hints and invocation.
        "modules/extraction/document_routing.py",
        "modules/extraction/extraction_hints.py",
        "modules/extraction/extraction_invoke.py",
        "modules/extraction/knowledge_base.py",
        # Step 5a: correlation ids and the cache scope (partial shims).
        "core/telemetry.py",
        "modules/extraction/extraction_local_cache.py",
        # Step 5b: the runner (the app adapter, a partial shim), outcomes, cache version.
        "modules/extraction/cache_version.py",
        "modules/extraction/extraction_outcomes.py",
        "modules/extraction/pipeline.py",
    }
)


@pytest.mark.needs_app
def test_every_milestone_3b_old_path_is_a_marked_shim() -> None:
    assert _MILESTONE_3B_SHIMS <= _MARKED_SHIMS, sorted(_MILESTONE_3B_SHIMS - _MARKED_SHIMS)
    extraction = REPO_ROOT / "modules" / "extraction"
    unmarked = []
    for path in sorted(extraction.rglob("*.py")):
        relative = path.relative_to(REPO_ROOT).as_posix()
        if "__pycache__" in path.parts or relative.startswith("modules/extraction/evaluation/"):
            continue
        if relative not in _EXTRACTION_ADAPTER_LAYER and relative not in _MARKED_SHIMS:
            unmarked.append(relative)
    assert not unmarked, unmarked
    for relative in _EXTRACTION_ADAPTER_LAYER:
        assert (REPO_ROOT / relative).is_file(), relative
        assert relative not in _MARKED_SHIMS, relative


# Library modules of the checked packages (pipeline, prompting, validation, products,
# and policyextract.routing) that have no identity-shim pair, with the test that
# covers them instead. A new product package lists its modules here in the change
# that adds it.
_LIBRARY_MODULES_WITHOUT_A_PAIR = {
    # Docstring-only package inits: test_library_pipeline_package_init_imports_nothing
    # and test_library_prompting_and_product_package_inits_import_nothing.
    "policyextract.pipeline": "docstring-only package",
    "policyextract.prompting": "docstring-only package",
    "policyextract.products": "docstring-only package",
    "policyextract.products.commercial_auto": "docstring-only package",
    # test_local_cache_re_exports_the_library_cache_scope.
    "policyextract.pipeline.cache_keys": "scope re-exported by the local cache",
    # test_app_pipeline_is_a_partial_shim_over_the_library_runner.
    "policyextract.pipeline.runner": "subclassed by the app adapter",
    # New in Milestone 3d, with no old app path to pair: the product manifests and the
    # docstring-only product package inits. tests/catalog/test_registry_builder.py
    # covers them (test_manifests_import_only_the_catalog_types,
    # test_new_product_package_inits_import_nothing, and the registry built from them).
    "policyextract.products.commercial_auto.manifest": "new data-only manifest",
    "policyextract.products.personal_auto": "docstring-only package",
    "policyextract.products.personal_auto.manifest": "new data-only manifest",
    "policyextract.products.legacy_stubs": "docstring-only package",
    "policyextract.products.legacy_stubs.manifest": "new data-only manifest",
    # Step 3 of Milestone 3d: the Personal Auto package. Its pieces were cut out of
    # paired modules (prompting.prompts, prompting.schemas, product_profiles), which
    # keep re-exporting them; the old app path of the profile is the product_profiles
    # shim. tests/products/test_registry_contract.py and test_isolation.py cover them.
    "policyextract.products.personal_auto.schema": "moved out of prompting.schemas",
    "policyextract.products.personal_auto.prompts": "moved out of prompting.prompts",
    "policyextract.products.personal_auto.profile": "moved out of product_profiles",
    # Step 5 of Milestone 3d Phase 3 moved the Personal Auto validator here from
    # policyextract.validation.personal_auto (still paired with its app shim, and
    # now a re-export of this module, a removable shim since Milestone 4) and added the shared rules both product
    # validators compose. tests/products/test_validation_rules.py covers them.
    "policyextract.products.personal_auto.validators": "moved out of validation",
    "policyextract.validation.rules": "new shared validation rules",
    # Step 4 of Milestone 3d Phase 3: the policy-text hints, cut out of the paired
    # policyextract.routing as data. tests/products/test_policy_text_hints.py covers
    # them, and test_document_routing.py the routing they feed.
    "policyextract.products.personal_auto.routing_hints": "moved out of routing",
    "policyextract.products.legacy_stubs.routing": "moved out of routing",
    # The legacy stubs' scope blocks, cut out of the paired prompting.prompts;
    # tests/products/test_legacy_stub_prompts.py covers them.
    "policyextract.products.legacy_stubs.prompts": "moved out of prompting.prompts",
    # The classifier's closed questions. tests/library/test_decisions.py covers them.
    "policyextract.prompting.decision_questions": "new, never an application module",
}


@pytest.mark.needs_app
def test_every_moved_library_module_has_an_identity_test() -> None:
    import policyextract

    package_dir = Path(policyextract.__file__).resolve().parent
    library_modules = {"policyextract.routing"}
    for package in ("pipeline", "prompting", "validation", "products"):
        for path in (package_dir / package).rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            parts = path.relative_to(package_dir).with_suffix("").parts
            if parts[-1] == "__init__":
                parts = parts[:-1]
            library_modules.add(".".join(("policyextract", *parts)))

    pairs = (
        *_pipeline_leaf_shim_pairs(),
        *_assembly_shim_pairs(),
        *_prompting_and_product_shim_pairs(),
        *_routing_and_hint_shim_pairs(),
        *_runner_shim_pairs(),
        *_ontology_shim_pairs(),
    )
    paired = {library.__name__ for _, library in pairs}
    for shim, _ in pairs:
        relative = Path(shim.__file__).resolve().relative_to(REPO_ROOT).as_posix()
        assert relative in _MARKED_SHIMS, relative

    covered = paired | set(_LIBRARY_MODULES_WITHOUT_A_PAIR)
    assert not sorted(library_modules - covered), sorted(library_modules - covered)
    # No stale exemption: each one names a module that exists and has no pair.
    assert set(_LIBRARY_MODULES_WITHOUT_A_PAIR) <= library_modules
    assert not paired & set(_LIBRARY_MODULES_WITHOUT_A_PAIR)

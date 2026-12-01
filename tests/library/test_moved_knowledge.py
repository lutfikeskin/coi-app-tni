"""Milestone 2 moves: packaged resources and the compatibility shims.

The carrier hints exist twice until Milestone 3b: ``CarrierKnowledgeBase`` reads
``data/carrier_hints.json``, and the contract fingerprint digests the packaged copy
``policyextract/resources/carrier_hints.json``. The two must stay byte-identical, or
the fingerprint would describe hints the pipeline does not use.
"""

from __future__ import annotations

import ast
import hashlib
import logging
from importlib.resources import files
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_packaged_carrier_hints_match_the_app_copy_byte_for_byte() -> None:
    app_copy = (REPO_ROOT / "data" / "carrier_hints.json").read_bytes()
    packaged = files("policyextract.resources").joinpath("carrier_hints.json").read_bytes()
    assert packaged == app_copy


def test_carrier_hints_digest_reads_the_packaged_resource() -> None:
    from policyextract.contract import static_carrier_hints_digest

    packaged = files("policyextract.resources").joinpath("carrier_hints.json").read_bytes()
    assert static_carrier_hints_digest() == hashlib.sha256(packaged).hexdigest()[:12]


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


def test_taxonomy_shim_re_exports_the_library_objects() -> None:
    import core.document_taxonomy as core_taxonomy
    import policyextract.taxonomy as library_taxonomy

    assert core_taxonomy.DOCUMENT_TYPES is library_taxonomy.DOCUMENT_TYPES
    assert core_taxonomy.EXTRACTION_GOAL_GROUPS is library_taxonomy.EXTRACTION_GOAL_GROUPS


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


def test_ontology_shims_re_export_the_library_objects() -> None:
    for shim, library in _ontology_shim_pairs():
        _assert_shim_re_exports(shim, library)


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

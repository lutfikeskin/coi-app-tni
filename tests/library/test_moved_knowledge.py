"""Milestone 2 moves: packaged resources and the compatibility shims.

The carrier hints exist twice until Milestone 3b: ``CarrierKnowledgeBase`` reads
``data/carrier_hints.json``, and the contract fingerprint digests the packaged copy
``policyextract/resources/carrier_hints.json``. The two must stay byte-identical, or
the fingerprint would describe hints the pipeline does not use.
"""

from __future__ import annotations

import hashlib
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

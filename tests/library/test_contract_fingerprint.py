"""What the extraction contract fingerprint covers (Milestone 4).

The fingerprint names the library version, the catalog version, every enabled
product's version and the classifier's policy types and document types, besides
the contract version, the models, the thinking level and the packaged carrier
hints. Each test changes one input in memory and checks that the fingerprint
moves (or, for a reordering of the document types, that it does not).
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

import policyextract.catalog
import policyextract.prompting.schemas
import policyextract.registry
from policyextract import contract
from policyextract.registry import default_registry

# cc67e3fbebde2be4 -> 67359b84c12432e1 when the classifier's document types joined the
# fingerprint (maintainer answer 3 of 2026-12-04), measured on Python 3.12 and 3.14.
# 67359b84c12432e1 -> 9afdc9c7db474d76 when the library reached 1.0.0 (Milestone 9).
# 9afdc9c7db474d76 -> a6c68b5659849efb when commercial_auto reached 1.1.0 (#194 required fields).
# a6c68b5659849efb -> 2dba441d993c4ebb when catalog reached 1.1.0 (+GL_PERSONAL_ADV_INJURY,
# +GL_DAMAGE_RENTED_PREMISES) and general_liability was enabled at 1.0.0 (CA-12).
FROZEN_FINGERPRINT = "2dba441d993c4ebb"


def test_the_fingerprint_is_frozen() -> None:
    assert contract.extraction_contract_fingerprint() == FROZEN_FINGERPRINT


def test_the_versioned_parts_are_the_catalog_products_and_classifier_enums() -> None:
    assert contract.LIBRARY_VERSION == "1.0.0"
    assert contract._catalog_and_product_versions() == (
        "1.1.0",
        "commercial_auto=1.1.0,general_liability=1.0.0,personal_auto=1.0.0",
        "personal_auto,commercial_auto,general_liability,bop,commercial_package,"
        "umbrella,motor_truck_cargo,unknown",
        # Sorted, not in the order the classifier is sent.
        "application,certificate_of_insurance,declarations_page,endorsement,memorandum,"
        "quote,renewal_declarations,unknown",
    )


def test_a_library_version_bump_changes_the_fingerprint(monkeypatch) -> None:
    monkeypatch.setattr(contract, "LIBRARY_VERSION", "0.1.1")
    assert contract.extraction_contract_fingerprint() != FROZEN_FINGERPRINT


def test_a_catalog_version_bump_changes_the_fingerprint(monkeypatch) -> None:
    monkeypatch.setattr(policyextract.catalog, "CATALOG_VERSION", "1.0.1")
    assert contract.extraction_contract_fingerprint() != FROZEN_FINGERPRINT


def _registry_with(versions: dict[str, str]) -> SimpleNamespace:
    """A stand-in registry whose enabled products have the given versions."""
    manifests = {product_id: SimpleNamespace(version=v) for product_id, v in versions.items()}
    return SimpleNamespace(
        enabled_product_ids=lambda: tuple(manifests),
        manifest=manifests.get,
    )


def _enabled_versions() -> dict[str, str]:
    registry = default_registry()
    return {
        product_id: registry.manifest(product_id).version
        for product_id in registry.enabled_product_ids()
    }


def test_the_stand_in_registry_gives_the_frozen_fingerprint(monkeypatch) -> None:
    # Guards the two tests below: the stand-in alone does not move the fingerprint.
    registry = _registry_with(_enabled_versions())
    monkeypatch.setattr(policyextract.registry, "default_registry", lambda: registry)
    assert contract.extraction_contract_fingerprint() == FROZEN_FINGERPRINT


def test_a_product_version_bump_changes_the_fingerprint(monkeypatch) -> None:
    versions = _enabled_versions()
    versions["personal_auto"] = "1.0.1"
    registry = _registry_with(versions)
    monkeypatch.setattr(policyextract.registry, "default_registry", lambda: registry)
    assert contract.extraction_contract_fingerprint() != FROZEN_FINGERPRINT


def test_enabling_another_product_changes_the_fingerprint(monkeypatch) -> None:
    versions = _enabled_versions()
    versions["bop"] = "0.1.0"
    registry = _registry_with(versions)
    monkeypatch.setattr(policyextract.registry, "default_registry", lambda: registry)
    assert contract.extraction_contract_fingerprint() != FROZEN_FINGERPRINT


@pytest.mark.parametrize("position", ["end", "before_unknown"])
def test_a_new_classifier_policy_type_changes_the_fingerprint(monkeypatch, position) -> None:
    # Maintainer question 8 (Phase 4): a policy type added to the classifier enum
    # versions the contract on its own, with or without an enabled product module.
    schema = copy.deepcopy(policyextract.prompting.schemas.CLASSIFICATION_SCHEMA)
    enum = schema["properties"]["policy_type"]["enum"]
    if position == "end":
        enum.append("synthetic_new_product")
    else:
        enum.insert(enum.index("unknown"), "synthetic_new_product")
    monkeypatch.setattr(policyextract.prompting.schemas, "CLASSIFICATION_SCHEMA", schema)
    assert contract.extraction_contract_fingerprint() != FROZEN_FINGERPRINT


def _with_document_types(monkeypatch, document_types: list[str]) -> None:
    """Swap in a copy of the classifier schema whose document_type enum is given."""
    schema = copy.deepcopy(policyextract.prompting.schemas.CLASSIFICATION_SCHEMA)
    schema["properties"]["document_type"]["enum"] = document_types
    monkeypatch.setattr(policyextract.prompting.schemas, "CLASSIFICATION_SCHEMA", schema)


def _live_document_types() -> list[str]:
    schema = policyextract.prompting.schemas.CLASSIFICATION_SCHEMA
    return list(schema["properties"]["document_type"]["enum"])


def test_the_live_document_types_in_a_copy_give_the_frozen_fingerprint(monkeypatch) -> None:
    # Guards the tests below: swapping in an equal copy does not move the fingerprint.
    _with_document_types(monkeypatch, _live_document_types())
    assert contract.extraction_contract_fingerprint() == FROZEN_FINGERPRINT


@pytest.mark.parametrize("position", ["end", "before_unknown"])
def test_a_new_classifier_document_type_changes_the_fingerprint(monkeypatch, position) -> None:
    # Maintainer answer 3 (2026-12-04): a document type added to the classifier enum
    # versions the contract, as a new policy type does.
    document_types = _live_document_types()
    if position == "end":
        document_types.append("synthetic_new_document")
    else:
        document_types.insert(document_types.index("unknown"), "synthetic_new_document")
    _with_document_types(monkeypatch, document_types)
    assert contract.extraction_contract_fingerprint() != FROZEN_FINGERPRINT


def test_removing_a_classifier_document_type_changes_the_fingerprint(monkeypatch) -> None:
    document_types = [value for value in _live_document_types() if value != "quote"]
    _with_document_types(monkeypatch, document_types)
    assert contract.extraction_contract_fingerprint() != FROZEN_FINGERPRINT


@pytest.mark.parametrize("order", ["reversed", "sorted"])
def test_reordering_the_classifier_document_types_keeps_the_fingerprint(monkeypatch, order) -> None:
    # The document types are hashed sorted; a reordering still reaches CACHE_VERSION
    # and the request digests, because the classifier is sent the schema as written.
    live = _live_document_types()
    document_types = list(reversed(live)) if order == "reversed" else sorted(live)
    assert document_types != live
    _with_document_types(monkeypatch, document_types)
    assert contract.extraction_contract_fingerprint() == FROZEN_FINGERPRINT


def test_the_in_memory_copy_leaves_the_live_classifier_schema_alone() -> None:
    enum = policyextract.prompting.schemas.CLASSIFICATION_SCHEMA["properties"]["policy_type"][
        "enum"
    ]
    assert "synthetic_new_product" not in enum
    assert "synthetic_new_document" not in _live_document_types()
    assert contract.extraction_contract_fingerprint() == FROZEN_FINGERPRINT

import ast
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from core.document_intelligence_contracts import (
    BaselineAttempt, DocumentPage, DocumentRegion, DocumentRepresentation, ExtractionContext,
    ExtractionPlan, FieldCandidate, ProcessingOptions, SourceDocument,
)


def test_contracts_are_immutable_and_copy_mapping_inputs():
    metadata = {"source": {"kind": "test"}}
    options = ProcessingOptions(metadata=metadata)
    metadata["source"]["kind"] = "changed"

    assert options.metadata == {"source": {"kind": "test"}}
    with pytest.raises(TypeError):
        options.metadata["new"] = "value"
    with pytest.raises(FrozenInstanceError):
        options.force_refresh = True


def test_empty_document_and_candidate_contracts_are_valid():
    source = SourceDocument(sha256="abc")
    representation = DocumentRepresentation(source=source)
    candidate = FieldCandidate("policy_number", None, "baseline")

    assert representation.pages == ()
    assert candidate.evidence_refs == ()
    assert ExtractionPlan().extractor_ids == ()
    assert ExtractionContext(source=source).options.force_refresh is False


def test_contracts_normalize_mutable_container_inputs():
    bounds = [0.0, 0.0, 1.0, 1.0]
    regions = [DocumentRegion(page_number=1, kind="text", bounds=bounds)]
    pages = [DocumentPage(number=1, regions=regions)]
    extractor_ids = ["baseline"]
    evidence_refs = ["region:1"]
    value = {"raw": ["P-1"]}

    representation = DocumentRepresentation(source=SourceDocument(sha256="abc"), pages=pages)
    plan = ExtractionPlan(extractor_ids=extractor_ids)
    candidate = FieldCandidate("policy_number", value, "baseline", evidence_refs)
    regions.append("later")
    pages.append(DocumentPage(number=2))
    extractor_ids.append("later")
    evidence_refs.append("later")
    value["raw"].append("later")
    bounds.append(2.0)

    assert representation.pages[0].regions[0].bounds == (0.0, 0.0, 1.0, 1.0)
    assert plan.extractor_ids == ("baseline",)
    assert candidate.evidence_refs == ("region:1",)
    assert candidate.value == {"raw": ("P-1",)}


def test_baseline_attempt_is_non_authoritative_and_source_safe_mapping():
    data = {"policy_number": {"value": "123"}}
    result = BaselineAttempt(data=data, usage_metadata={"cost": 0}, error_message=None)
    data["policy_number"]["value"] = "changed"

    assert result.authoritative is False
    assert result.data == {"policy_number": {"value": "123"}}


def test_contract_module_does_not_import_provider_or_runtime_layers():
    path = Path(__file__).resolve().parents[1] / "core/document_intelligence_contracts.py"
    modules = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)

    forbidden = ("google", "sqlalchemy", "alembic", "modules", "web", "core.application")
    assert not [module for module in modules if module.startswith(forbidden)]

"""Provider-free ONE_SHOT extraction strategy contract tests."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from core.database import AppEvent, ExtractionRun
from core.extraction_contract import extraction_contract_fingerprint
from modules.extraction.document_routing import RoutingDecision
from modules.extraction.pipeline import ExtractionPipeline
from modules.extraction.products.commercial_auto.profile import COMMERCIAL_AUTO_PROFILE
from modules.extraction.provider import OpaqueDocumentReference, StructuredGenerationResult
from modules.extraction.strategy import (
    DEFAULT_STRATEGY_REASON_CODE,
    DocumentKindHint,
    ExtractionStrategy,
    PreflightSignals,
    bounded_strategy_metadata,
    collect_preflight_signals,
    enforce_one_shot_only,
    select_extraction_strategy,
    StrategyDecision,
)


ROOT = Path(__file__).resolve().parents[1]
STRATEGY_PATH = ROOT / "modules" / "extraction" / "strategy.py"


class _Processor:
    def __init__(self, page_count: int, texts: dict[int, str] | None = None):
        self._page_count = page_count
        self._texts = texts or {}

    def get_page_count(self) -> int:
        return self._page_count

    def extract_text(self, page_indices: list[int]) -> str:
        parts = [self._texts.get(index, "") for index in page_indices]
        return "\n\n".join(part for part in parts if part)


def _signals(**overrides) -> PreflightSignals:
    values = dict(
        file_valid=True,
        file_size_bytes=2048,
        page_count=4,
        native_text_available=True,
        native_text_char_count=80,
        document_kind_hint=DocumentKindHint.NATIVE.value,
    )
    values.update(overrides)
    return PreflightSignals(**values)


def test_strategy_module_has_no_provider_imports():
    tree = ast.parse(STRATEGY_PATH.read_text(encoding="utf-8"))
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    assert not any(
        name == "google.genai"
        or name.startswith("google.genai")
        or name.endswith("gemini_transport")
        or name.endswith("provider")
        for name in imported
    )


def test_explicit_strategy_types_exist():
    assert ExtractionStrategy.ONE_SHOT.value == "ONE_SHOT"
    assert ExtractionStrategy.TARGETED.value == "TARGETED"


def test_select_strategy_defaults_every_route_to_one_shot():
    cases = [
        _signals(page_count=1, native_text_available=True),
        _signals(
            page_count=400,
            native_text_available=False,
            document_kind_hint=DocumentKindHint.SCANNED.value,
        ),
        _signals(
            page_count=80,
            native_text_available=True,
            document_kind_hint=DocumentKindHint.MIXED.value,
        ),
        _signals(file_valid=False, page_count=0, native_text_available=False),
    ]
    for signals in cases:
        decision = select_extraction_strategy(
            signals,
            user_selected_product="commercial_auto",
            resolved_product="personal_auto",
            document_type="declarations_page",
            model_confidence="high",
        )
        assert decision.strategy is ExtractionStrategy.ONE_SHOT
        assert decision.reason_code == DEFAULT_STRATEGY_REASON_CODE
        assert decision.mapping_pass_enabled is False
        assert decision.mapping_pass_call_count == 0


def test_targeted_is_reserved_and_never_selected():
    decision = select_extraction_strategy(_signals(page_count=1000))
    assert decision.strategy is not ExtractionStrategy.TARGETED
    metadata = bounded_strategy_metadata(decision)
    assert metadata["extraction_strategy"] == "ONE_SHOT"
    assert metadata["mapping_pass_enabled"] is False
    assert metadata["mapping_pass_call_count"] == 0


@pytest.mark.parametrize(
    "decision",
    [
        StrategyDecision(
            strategy=ExtractionStrategy.TARGETED,
            reason_code=DEFAULT_STRATEGY_REASON_CODE,
            signals=_signals(),
        ),
        StrategyDecision(
            strategy=ExtractionStrategy.ONE_SHOT,
            reason_code=DEFAULT_STRATEGY_REASON_CODE,
            signals=_signals(),
            mapping_pass_enabled=True,
        ),
        StrategyDecision(
            strategy=ExtractionStrategy.ONE_SHOT,
            reason_code=DEFAULT_STRATEGY_REASON_CODE,
            signals=_signals(),
            mapping_pass_call_count=1,
        ),
    ],
)
def test_deferred_strategy_guard_rejects_targeted_or_mapping(decision):
    with pytest.raises(ValueError):
        enforce_one_shot_only(decision)
    with pytest.raises(ValueError):
        bounded_strategy_metadata(decision)


@pytest.mark.parametrize(
    "decision",
    [
        StrategyDecision(
            strategy=ExtractionStrategy.ONE_SHOT,
            reason_code="insured@example.com; policy 12345; VIN 1HGCM82633A004352",
            signals=_signals(),
        ),
        StrategyDecision(
            strategy=ExtractionStrategy.ONE_SHOT,
            reason_code=DEFAULT_STRATEGY_REASON_CODE,
            signals=_signals(document_kind_hint="Jane Doe, 123 Main Street"),
        ),
    ],
)
def test_bounded_metadata_rejects_arbitrary_strategy_strings(decision):
    with pytest.raises(ValueError):
        bounded_strategy_metadata(decision)


def test_preflight_signals_use_existing_page_and_text_utilities():
    processor = _Processor(
        page_count=5,
        texts={0: "declarations page", 2: "", 4: "schedule of vehicles"},
    )
    signals = collect_preflight_signals(processor, b"%PDF-native-sample")
    assert signals.file_valid is True
    assert signals.file_size_bytes == len(b"%PDF-native-sample")
    assert signals.page_count == 5
    assert signals.native_text_available is True
    assert signals.document_kind_hint == DocumentKindHint.MIXED.value
    assert signals.native_text_char_count == len("declarations page") + len(
        "schedule of vehicles"
    )


def test_blank_pdf_is_scanned_hint_without_storing_text():
    processor = _Processor(page_count=2, texts={})
    signals = collect_preflight_signals(processor, b"%PDF-blank")
    metadata = bounded_strategy_metadata(select_extraction_strategy(signals))
    assert signals.document_kind_hint == DocumentKindHint.SCANNED.value
    assert signals.native_text_available is False
    serialized = str(metadata)
    assert "secret" not in serialized
    assert "VIN" not in serialized
    assert not any(isinstance(value, str) and len(value) > 40 for value in metadata.values())


def test_bounded_metadata_has_only_declared_keys():
    metadata = bounded_strategy_metadata(select_extraction_strategy(_signals()))
    assert set(metadata) == {
        "extraction_strategy",
        "strategy_reason_code",
        "file_valid",
        "file_size_bytes",
        "page_count",
        "native_text_available",
        "native_text_char_count",
        "document_kind_hint",
        "mapping_pass_enabled",
        "mapping_pass_call_count",
    }


def _processor_mock():
    processor = MagicMock()
    processor.get_hash.return_value = "strategy-pipeline-hash"
    processor.get_page_count.return_value = 3
    processor.early_page_text_lower.return_value = "carrier declarations page"
    processor.early_page_text.return_value = "carrier declarations page"
    processor.extract_text.return_value = "carrier declarations page"
    return processor


def _decision():
    return RoutingDecision(
        classification={
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
            "confidence": "high",
        },
        scoped_policy_type="commercial_auto",
        extraction_goal="full_policy",
        extractable=True,
        skip_reason="text_hints",
    )


def test_pipeline_uses_bounded_metadata_as_runtime_guard(
    mock_db_session, passthrough_identifier_protection
):
    processor = _processor_mock()
    transport = MagicMock()
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)
    deferred = StrategyDecision(
        strategy=ExtractionStrategy.TARGETED,
        reason_code=DEFAULT_STRATEGY_REASON_CODE,
        signals=_signals(),
    )

    with patch("modules.extraction.pipeline.PdfProcessor", return_value=processor):
        with patch(
            "modules.extraction.pipeline.select_extraction_strategy",
            return_value=deferred,
        ):
            with pytest.raises(ValueError, match="TARGETED extraction is deferred"):
                pipeline.run(b"%PDF-strategy", force_refresh=True)

    transport.upload_document.assert_not_called()
    transport.generate_structured.assert_not_called()
    assert (
        mock_db_session.query(AppEvent)
        .filter(AppEvent.event_name == "extraction_started")
        .count()
        == 0
    )


def test_pipeline_persists_one_shot_metadata_without_extra_provider_call(
    mock_db_session, passthrough_identifier_protection
):
    cache = MagicMock()
    cache.get.return_value = None
    cache.is_marked_non_cacheable.return_value = False
    processor = _processor_mock()
    transport = MagicMock()
    transport.get_reusable_cache.return_value = None
    transport.upload_document.return_value = OpaqueDocumentReference("document-ref")
    transport.create_cache.return_value = None
    transport.last_call_retries.return_value = 0
    transport.retries_for.return_value = 0
    pipeline = ExtractionPipeline(session=mock_db_session, provider=transport)

    patches = [
        patch("modules.extraction.pipeline.ExtractionCache", return_value=cache),
        patch("modules.extraction.pipeline.PdfProcessor", return_value=processor),
        patch("modules.extraction.pipeline.resolve_routing", return_value=_decision()),
        patch("modules.extraction.pipeline.routing_needs_llm_classifier", return_value=False),
        patch(
            "modules.extraction.pipeline.get_product_profile",
            return_value=COMMERCIAL_AUTO_PROFILE,
        ),
        patch("modules.extraction.pipeline.get_cached_registry_json", return_value="{}"),
        patch(
            "modules.extraction.pipeline.build_carrier_context",
            return_value=SimpleNamespace(carrier_hint_block="", unreliable_fields=[]),
        ),
        patch(
            "modules.extraction.pipeline.invoke_extraction",
            return_value=StructuredGenerationResult(text="{}"),
        ),
        patch("modules.extraction.pipeline.parse_json_response", return_value={"policy": {}}),
        patch("modules.extraction.pipeline.apply_parsed_extraction", return_value=None),
        patch("modules.extraction.pipeline.VariantTracker"),
        patch(
            "modules.extraction.pipeline.assemble_extraction_result",
            return_value={
                "classification": _decision().classification,
                "policy": {},
                "coverages": [],
                "vehicles": [],
                "extraction_audit": {},
            },
        ),
        patch("modules.extraction.pipeline.collect_coverage_text_signals", return_value=[]),
        patch("modules.extraction.pipeline.audit_coverage_signal_gaps", return_value=[]),
        patch("modules.extraction.pipeline.build_field_evidence", return_value={}),
    ]
    for context in patches:
        context.__enter__()
    try:
        data, usage, error = pipeline.run(b"%PDF-strategy", force_refresh=True)
    finally:
        for context in reversed(patches):
            context.__exit__(None, None, None)

    assert error is None
    assert usage["extraction_strategy"] == "ONE_SHOT"
    assert usage["strategy_reason_code"] == DEFAULT_STRATEGY_REASON_CODE
    assert usage["mapping_pass_enabled"] is False
    assert usage["mapping_pass_call_count"] == 0
    transport.generate_structured.assert_not_called()

    saved = mock_db_session.get(ExtractionRun, data["_extraction_run_id"])
    assert saved.quality_flags_json["strategy"]["extraction_strategy"] == "ONE_SHOT"
    assert saved.quality_flags_json["strategy"]["mapping_pass_call_count"] == 0
    strategy_steps = [step for step in saved.steps_json if step["name"] == "strategy"]
    assert strategy_steps[0]["metadata"]["extraction_strategy"] == "ONE_SHOT"

    started = (
        mock_db_session.query(AppEvent)
        .filter(AppEvent.event_name == "extraction_started")
        .one()
    )
    assert started.metadata_json["extraction_strategy"] == "ONE_SHOT"
    assert started.metadata_json["mapping_pass_enabled"] is False
    assert started.metadata_json["mapping_pass_call_count"] == 0


def test_semantic_extraction_fingerprint_is_unchanged():
    assert extraction_contract_fingerprint() == "45ab8294c85a58d0"

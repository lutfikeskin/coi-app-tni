from unittest.mock import MagicMock
from pathlib import Path

from core.document_intelligence_contracts import ExtractionContext, ProcessingOptions, SourceDocument
from modules.extraction.gemini_baseline_adapter import GeminiBaselineAdapter


def test_adapter_delegates_without_becoming_authoritative():
    pipeline = MagicMock()
    pipeline.run.return_value = ({"policy_number": "P-1"}, {"cost": 0}, None)
    adapter = GeminiBaselineAdapter(lambda: pipeline)
    context = ExtractionContext(
        source=SourceDocument(sha256="abc"),
        options=ProcessingOptions(requested_policy_type="commercial", force_refresh=True),
        correlation_id="m02",
    )

    result = adapter.attempt(b"pdf", context)

    pipeline.run.assert_called_once_with(
        b"pdf", None, force_refresh=True, user_policy_type="commercial", correlation_id="m02"
    )
    assert result.data == {"policy_number": "P-1"}
    assert result.usage_metadata == {"cost": 0}
    assert result.authoritative is False


def test_adapter_preserves_baseline_error_boundary():
    pipeline = MagicMock()
    pipeline.run.return_value = (None, {"source": "error"}, "Invalid policy type")
    result = GeminiBaselineAdapter(lambda: pipeline).attempt(
        b"pdf", ExtractionContext(source=SourceDocument(sha256="abc"))
    )

    assert result.data is None
    assert result.error_message == "Invalid policy type"


def test_adapter_has_no_production_call_sites():
    root = Path(__file__).resolve().parents[1]
    matches = []
    for path in [*root.joinpath("core").rglob("*.py"), *root.joinpath("modules").rglob("*.py")]:
        if path.name == "gemini_baseline_adapter.py":
            continue
        if "gemini_baseline_adapter" in path.read_text(encoding="utf-8"):
            matches.append(path.relative_to(root))
    assert matches == []

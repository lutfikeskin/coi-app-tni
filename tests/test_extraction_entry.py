from unittest.mock import MagicMock, patch

from core.extraction_contract import get_extraction_config
from modules.extraction import entry


def test_entry_composes_provider_and_independent_session_factory(mock_db_session):
    provider = MagicMock()
    pipeline = MagicMock()
    pipeline.run.return_value = ({"ok": True}, {"cost": 0}, None)
    independent_session = MagicMock()
    model_config = get_extraction_config({"EXTRACTION_PROVIDER": "gemini"})

    with (
        patch.object(entry, "GeminiTransport", return_value=provider) as provider_cls,
        patch.object(entry, "ExtractionPipeline", return_value=pipeline) as pipeline_cls,
        patch.object(entry, "get_session", return_value=independent_session) as get_session,
    ):
        result = entry.process_pdf(
            b"%PDF", "test-key", session=mock_db_session, model_config=model_config
        )
        provider_kwargs = provider_cls.call_args.kwargs
        assert provider_kwargs["session_factory"]() is independent_session

    assert result == ({"ok": True}, {"cost": 0}, None)
    assert provider_kwargs["api_key"] == "test-key"
    get_session.assert_called_once_with(mock_db_session.get_bind())
    pipeline_cls.assert_called_once_with(
        session=mock_db_session,
        provider=provider,
        usage_service=provider_kwargs["usage_service"],
        model_config=model_config,
    )
    pipeline.run.assert_called_once()


def test_entry_defaults_to_luna_and_closes_provider_on_pipeline_failure(
    mock_db_session, monkeypatch
):
    import pytest

    monkeypatch.delenv("EXTRACTION_PROVIDER", raising=False)
    monkeypatch.delenv("EXTRACTION_MODEL", raising=False)
    monkeypatch.delenv("EXTRACTION_ROUTING_MODEL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "openai-test-key")
    provider = MagicMock()
    pipeline = MagicMock()
    pipeline.run.side_effect = RuntimeError("synthetic failure")
    with (
        patch.object(entry, "OpenAITransport", return_value=provider) as provider_cls,
        patch.object(entry, "GeminiTransport") as gemini_cls,
        patch.object(entry, "ExtractionPipeline", return_value=pipeline) as pipeline_cls,
        pytest.raises(RuntimeError, match="synthetic failure"),
    ):
        entry.process_pdf(b"%PDF", session=mock_db_session)
    assert provider_cls.call_args.kwargs["api_key"] == "openai-test-key"
    assert provider_cls.call_args.kwargs["pdf_detail"] == "auto"
    assert pipeline_cls.call_args.kwargs["model_config"].extraction_model == "gpt-6-luna"
    provider.close.assert_called_once_with()
    gemini_cls.assert_not_called()

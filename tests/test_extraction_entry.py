from unittest.mock import MagicMock, patch

from modules.extraction import entry


def test_entry_composes_provider_and_independent_session_factory(mock_db_session):
    provider = MagicMock()
    pipeline = MagicMock()
    pipeline.run.return_value = ({"ok": True}, {"cost": 0}, None)
    independent_session = MagicMock()

    with patch.object(entry, "GeminiTransport", return_value=provider) as provider_cls, patch.object(
        entry, "ExtractionPipeline", return_value=pipeline
    ) as pipeline_cls, patch.object(
        entry, "get_session", return_value=independent_session
    ) as get_session:
        result = entry.process_pdf(b"%PDF", "test-key", session=mock_db_session)
        provider_kwargs = provider_cls.call_args.kwargs
        assert provider_kwargs["session_factory"]() is independent_session

    assert result == ({"ok": True}, {"cost": 0}, None)
    assert provider_kwargs["api_key"] == "test-key"
    get_session.assert_called_once_with(mock_db_session.get_bind())
    pipeline_cls.assert_called_once_with(
        session=mock_db_session,
        provider=provider,
        usage_service=provider_kwargs["usage_service"],
    )
    pipeline.run.assert_called_once()

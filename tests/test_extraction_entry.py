import dataclasses
from unittest.mock import MagicMock, patch

from modules.extraction import entry
from modules.extraction.host_config import app_extractor_config
from modules.extraction.host_hooks import DatabaseRunObserver, DatabaseUsageMeter


def test_entry_composes_provider_and_independent_session_factory(mock_db_session):
    provider = MagicMock()
    pipeline = MagicMock()
    pipeline.run.return_value = ({"ok": True}, {"cost": 0}, None)
    independent_session = MagicMock()
    pdf = b"%PDF"

    with (
        patch.object(entry, "GeminiTransport", return_value=provider) as provider_cls,
        patch.object(entry, "ExtractionPipeline", return_value=pipeline) as pipeline_cls,
        patch.object(entry, "get_session", return_value=independent_session) as get_session,
    ):
        result = entry.process_pdf(pdf, "test-key", session=mock_db_session, actor_user_id=3)
        provider_kwargs = provider_cls.call_args.kwargs
        assert provider_kwargs["session_factory"]() is independent_session

    assert result == ({"ok": True}, {"cost": 0}, None)
    assert provider_kwargs["api_key"] == "test-key"
    get_session.assert_called_once_with(mock_db_session.get_bind())

    # Milestone 4: the application's runner, built by the library Extractor with the
    # application's hooks. The provider it gets is the Extractor's per-call recording
    # wrapper around the Gemini adapter.
    pipeline_cls.assert_called_once()
    pipeline_kwargs = pipeline_cls.call_args.kwargs
    assert set(pipeline_kwargs) == {
        "session",
        "provider",
        "usage_service",
        "config",
        "usage_meter",
        "observer",
    }
    assert pipeline_kwargs["session"] is mock_db_session
    assert pipeline_kwargs["usage_service"] is provider_kwargs["usage_service"]
    wrapped = pipeline_kwargs["provider"]
    wrapped.upload_document(pdf)
    provider.upload_document.assert_called_once_with(pdf)
    assert pipeline_kwargs["config"] == dataclasses.replace(
        app_extractor_config(), allow_unevaluated_routes=True
    )
    meter = pipeline_kwargs["usage_meter"]
    assert isinstance(meter, DatabaseUsageMeter)
    assert meter.usage_service is provider_kwargs["usage_service"]
    observer = pipeline_kwargs["observer"]
    assert isinstance(observer, DatabaseRunObserver)
    assert observer.session is mock_db_session
    assert observer.reraise == pipeline_kwargs["config"].reraise

    pipeline.run.assert_called_once()
    run_args, run_kwargs = pipeline.run.call_args
    assert run_args == (pdf, None)
    assert run_kwargs == {
        "actor_user_id": 3,
        "pdf_document": None,
        "force_refresh": False,
        "user_policy_type": None,
        "user_document_type": None,
        "correlation_id": None,
    }

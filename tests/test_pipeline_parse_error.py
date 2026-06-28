from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from modules.extraction.pipeline import GeminiExtractionPipeline


@pytest.fixture
def pipeline(mock_db_session):
    return GeminiExtractionPipeline(api_key="dummy", session=mock_db_session)


class TestPipelineParseError:
    @patch("modules.extraction.pipeline.ExtractionCache")
    @patch("modules.extraction.pipeline.PdfProcessor")
    @patch("modules.extraction.pipeline.resolve_routing")
    @patch("modules.extraction.pipeline.GeminiTransport")
    def test_parse_error_returns_tuple_without_exception(
        self,
        mock_transport_cls,
        mock_resolve_routing,
        mock_pdf_cls,
        mock_cache_cls,
        pipeline,
    ):
        from modules.extraction.document_routing import RoutingDecision

        mock_processor = MagicMock()
        mock_processor.get_hash.return_value = "abc123"
        mock_processor.get_page_count.return_value = 2
        mock_processor.early_page_text_lower.return_value = "carrier text"
        mock_processor.early_page_text.return_value = "carrier text"
        mock_pdf_cls.return_value = mock_processor

        mock_cache = MagicMock()
        mock_cache.get.return_value = None
        mock_cache_cls.return_value = mock_cache

        mock_resolve_routing.return_value = RoutingDecision(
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

        transport = mock_transport_cls.return_value
        transport.get_reusable_cache.return_value = None
        transport.upload_to_gemini.return_value = SimpleNamespace(name="files/mock")
        transport.create_cache.return_value = None
        transport._last_call_retries = 0
        transport.call_gemini.return_value = SimpleNamespace(
            text="not valid json",
            usage_metadata=SimpleNamespace(
                prompt_token_count=10,
                cached_content_token_count=0,
                candidates_token_count=5,
                total_token_count=15,
            ),
        )

        pipeline._transport = transport
        pipeline.client = MagicMock()

        with patch.object(pipeline, "_should_attempt_cache", return_value=False):
            data, usage, error_msg = pipeline.run(
                b"%PDF-mock-bytes",
                force_refresh=True,
            )

        assert data is None
        assert error_msg == "Extraction Parse Error"
        assert usage is not None
        assert usage.get("duration_ms") is not None

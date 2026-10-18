from dataclasses import replace

import pytest

from core.application.usage_service import UsageService
from core.extraction_contract import ExtractionModelConfig, get_extraction_config


def test_default_luna_and_explicit_gemini_use_the_same_model_for_all_pipeline_calls():
    luna = get_extraction_config({})
    assert luna.provider == "openai"
    assert luna.api_key_env_var == "OPENAI_API_KEY"
    assert luna.extraction_model == luna.routing_model == "gpt-6-luna"
    assert luna.thinking_level == "none"
    gemini = get_extraction_config({"EXTRACTION_PROVIDER": "gemini"})
    assert gemini.api_key_env_var == "GEMINI_API_KEY"
    assert gemini.extraction_model == gemini.routing_model == "gemini-3.1-flash-lite"
    assert gemini.thinking_level == "minimal"
    assert luna.fingerprint() != gemini.fingerprint()


def test_model_effort_and_pdf_detail_each_isolate_extraction_cache_identity():
    config = ExtractionModelConfig()
    variants = [
        config,
        replace(config, thinking_level="low"),
        replace(config, pdf_detail="low"),
        replace(config, routing_model="gpt-6-sol"),
    ]
    assert len({variant.fingerprint() for variant in variants}) == len(variants)


@pytest.mark.parametrize("status", ["success", "incomplete", "refused"])
def test_luna_standard_cost_counts_cached_input_and_all_output_tokens(status):
    service = UsageService(None)
    # output_tokens includes provider-reported reasoning tokens.
    cost = service._cost_for("gpt-6-luna", 1_000_000, 1_000_000, 400_000, status)
    assert cost == pytest.approx(0.564)
    assert service._cost_for("gpt-6-luna", 0, 0, 0, "failure") == 0


def test_unpriced_openai_model_is_rejected_before_provider_composition(mock_db_session):
    from unittest.mock import patch

    from modules.extraction import entry

    config = replace(ExtractionModelConfig(), extraction_model="gpt-custom")
    with (
        patch.object(entry, "OpenAITransport") as provider,
        pytest.raises(ValueError, match="pricing"),
    ):
        entry.process_pdf(b"%PDF", "test-key", session=mock_db_session, model_config=config)
    provider.assert_not_called()


def test_gemini_cache_modes_isolate_results_without_changing_openai_identity():
    gemini = get_extraction_config({"EXTRACTION_PROVIDER": "gemini"})
    assert gemini.gemini_cache_mode == "off"
    assert (
        len(
            {
                replace(gemini, gemini_cache_mode=m).fingerprint()
                for m in ("off", "implicit", "explicit")
            }
        )
        == 3
    )
    luna = ExtractionModelConfig()
    assert replace(luna, gemini_cache_mode="off").fingerprint() == luna.fingerprint()
    with pytest.raises(ValueError, match="CACHE_MODE"):
        replace(gemini, gemini_cache_mode="unknown")


def test_explicit_gemini_cache_cost_includes_creation_and_full_ttl_storage(mock_db_session):
    service = UsageService(mock_db_session)
    reservation = service.reserve_usage(
        model_name="gemini-3.1-flash-lite",
        request_type="gemini_cache_create_and_storage",
        correlation_id="cache-cost",
        daily_limit=1,
        reserved_cost=0.01,
    )
    row = service.settle_gemini_cache_usage(
        reservation.id,
        model_name="gemini-3.1-flash-lite",
        input_tokens=2000,
        ttl_seconds=60,
        correlation_id="cache-cost",
    )
    assert row.cost == pytest.approx(0.0005 + 2000 / 1_000_000 / 60)
    assert row.request_type == "gemini_cache_create_and_storage"
    assert row.status == "success"
    assert row.input_tokens == 2000
    with pytest.raises(ValueError, match="storage pricing"):
        service.gemini_cache_storage_rate("unpriced-model")

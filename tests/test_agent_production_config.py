"""The assistant's and the Bitrix bot's production settings (core.application.agent.plugin)."""

import pytest

from core.application.agent.settings import AgentSettings
from core.platform.production import validate_production_environment
from tests import test_production_config

# The shared production settings every role starts from.
production_env = test_production_config.production_env


def test_enabled_assistant_needs_model_and_credential(production_env):
    production_env.update({"AGENT_ENABLED": "true", "AGENT_MODEL": ""})
    with pytest.raises(ValueError, match="OPENAI_API_KEY on the web service"):
        validate_production_environment(production_env)
    production_env["OPENAI_API_KEY"] = "configured"
    validate_production_environment(production_env)
    production_env["AGENT_PROVIDER"] = "gemini"
    with pytest.raises(ValueError, match="AGENT_MODEL"):
        validate_production_environment(production_env)
    production_env["AGENT_MODEL"] = "gemini-model"
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        validate_production_environment(production_env)
    production_env["GEMINI_API_KEY"] = "configured"
    validate_production_environment(production_env)
    production_env.update({"AGENT_PROVIDER": "anthropic", "AGENT_MODEL": "claude-haiku-5-5"})
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        validate_production_environment(production_env)
    production_env["ANTHROPIC_API_KEY"] = "configured"
    validate_production_environment(production_env)
    production_env["AGENT_PROVIDER"] = "mistral"
    with pytest.raises(ValueError, match="AGENT_PROVIDER"):
        validate_production_environment(production_env)
    production_env.update({"AGENT_PROVIDER": "gemini", "AGENT_MODEL": "gemini-model"})
    production_env["AGENT_MAX_REQUESTS"] = "999"
    with pytest.raises(ValueError, match="AGENT_MAX_REQUESTS"):
        validate_production_environment(production_env)
    # A budget below one turn's reservation would refuse every message.
    production_env["AGENT_MAX_REQUESTS"] = "8"
    production_env["AGENT_DAILY_TOKENS"] = "100000"
    with pytest.raises(ValueError, match="AGENT_DAILY_TOKENS"):
        validate_production_environment(production_env)
    # So would a per-user limit below one reservation.
    production_env["AGENT_DAILY_TOKENS"] = "2000000"
    production_env["AGENT_USER_DAILY_TOKENS"] = "100000"
    with pytest.raises(ValueError, match="AGENT_USER_DAILY_TOKENS"):
        validate_production_environment(production_env)


def test_luna_defaults_and_reasoning_validation():
    settings = AgentSettings.from_env({})
    assert not settings.enabled
    assert (settings.provider, settings.model, settings.api_key_env) == (
        "openai",
        "gpt-6-luna",
        "OPENAI_API_KEY",
    )
    assert settings.reasoning_effort == "low"
    for effort in ("none", "low", "medium", "high", "xhigh", "max"):
        assert AgentSettings.from_env({"AGENT_REASONING_EFFORT": effort}).reasoning_effort == effort
    with pytest.raises(ValueError, match="AGENT_REASONING_EFFORT"):
        AgentSettings.from_env({"AGENT_REASONING_EFFORT": "minimal"})
    with pytest.raises(ValueError, match="AGENT_PROVIDER=openai"):
        AgentSettings.from_env({"AGENT_PROVIDER": "anthropic", "AGENT_MODEL": "gpt-6-luna"})
    with pytest.raises(ValueError, match="AGENT_PROVIDER=anthropic"):
        AgentSettings.from_env({"AGENT_MODEL": "claude-haiku-5-5"})


def test_model_prefix_check_ignores_case_and_preserves_model_id():
    with pytest.raises(ValueError, match="AGENT_PROVIDER=openai"):
        AgentSettings.from_env({"AGENT_PROVIDER": "gemini", "AGENT_MODEL": "GPT-6-LUNA"})
    assert AgentSettings.from_env({"AGENT_MODEL": "GPT-6-LUNA"}).model == "GPT-6-LUNA"


@pytest.fixture
def bot_env(production_env):
    production_env.update(
        {
            "SERVICE_ROLE": "bitrix-bot",
            "BITRIX_BOT_WEBHOOK_URL": "https://tni.bitrix24.com/rest/7/bot-webhook-secret/",
            "BITRIX_BOT_TOKEN": "bot-token-secret",
            "BITRIX_BOT_ID": "676",
            "WEB_PUBLIC_ORIGIN": "https://ops.example.test",
        }
    )
    return production_env


def test_the_bot_role_needs_its_bitrix_settings_but_no_assistant_while_off(bot_env):
    validate_production_environment(bot_env, role="bitrix-bot")
    for name in ("BITRIX_BOT_WEBHOOK_URL", "BITRIX_BOT_TOKEN", "BITRIX_BOT_ID"):
        missing = {**bot_env, name: ""}
        with pytest.raises(ValueError, match="BITRIX_BOT_WEBHOOK_URL") as caught:
            validate_production_environment(missing, role="bitrix-bot")
        assert "bot-webhook-secret" not in str(caught.value)
    plain = {**bot_env, "BITRIX_BOT_WEBHOOK_URL": "http://tni.bitrix24.com/rest/7/secret/"}
    with pytest.raises(ValueError, match="BITRIX_BOT_WEBHOOK_URL must be an HTTPS") as caught:
        validate_production_environment(plain, role="bitrix-bot")
    assert "secret" not in str(caught.value)
    with pytest.raises(ValueError, match="WEB_PUBLIC_ORIGIN"):
        validate_production_environment({**bot_env, "WEB_PUBLIC_ORIGIN": ""}, role="bitrix-bot")
    with pytest.raises(ValueError, match="does not match"):
        validate_production_environment(bot_env, role="web")


def test_a_running_bot_needs_the_assistant_and_its_key(bot_env):
    bot_env["BITRIX_BOT_ENABLED"] = "true"
    with pytest.raises(ValueError, match="AGENT_ENABLED=true"):
        validate_production_environment(bot_env, role="bitrix-bot")
    bot_env["AGENT_ENABLED"] = "true"
    with pytest.raises(ValueError, match="OPENAI_API_KEY on the bitrix-bot service"):
        validate_production_environment(bot_env, role="bitrix-bot")
    bot_env["OPENAI_API_KEY"] = "configured"
    validate_production_environment(bot_env, role="bitrix-bot")
    bot_env.update({"AGENT_PROVIDER": "anthropic", "AGENT_MODEL": "m"})
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY on the bitrix-bot service"):
        validate_production_environment(bot_env, role="bitrix-bot")
    bot_env["ANTHROPIC_API_KEY"] = "configured"
    validate_production_environment(bot_env, role="bitrix-bot")


def test_budget_reservation_is_enforced_at_startup_even_when_assistant_is_disabled(production_env):
    """M6: startup validation enforces BOTH token budgets against the 4096 reservation even while off."""
    production_env["AGENT_ENABLED"] = "false"
    # OpenAI and Gemini default reservation: 8 * (24000 + 4096) = 224,768.
    with pytest.raises(ValueError, match="AGENT_DAILY_TOKENS.*224768"):
        validate_production_environment({**production_env, "AGENT_DAILY_TOKENS": "224767"})
    with pytest.raises(ValueError, match="AGENT_USER_DAILY_TOKENS.*224768"):
        validate_production_environment({**production_env, "AGENT_USER_DAILY_TOKENS": "224767"})
    validate_production_environment(
        {**production_env, "AGENT_DAILY_TOKENS": "224768", "AGENT_USER_DAILY_TOKENS": "224768"}
    )

    # Anthropic default reservation: 8 * (48000 + 4096) = 416,768.
    anthropic_off = {**production_env, "AGENT_PROVIDER": "anthropic"}
    with pytest.raises(ValueError, match="AGENT_DAILY_TOKENS.*416768"):
        validate_production_environment({**anthropic_off, "AGENT_DAILY_TOKENS": "416767"})
    with pytest.raises(ValueError, match="AGENT_USER_DAILY_TOKENS.*416768"):
        validate_production_environment({**anthropic_off, "AGENT_USER_DAILY_TOKENS": "416767"})
    validate_production_environment(
        {**anthropic_off, "AGENT_DAILY_TOKENS": "416768", "AGENT_USER_DAILY_TOKENS": "416768"}
    )

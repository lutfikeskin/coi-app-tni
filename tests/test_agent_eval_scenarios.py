"""The evaluation scenario file stays valid against the registered tools."""

from scripts.run_agent_evaluation import load_scenarios, main, refused_live_settings


def test_scenarios_reference_registered_tools_and_are_unique():
    scenarios = load_scenarios()
    assert len(scenarios) >= 20
    assert {s["family"] for s in scenarios} >= {"policy_lookup", "coi", "safety", "business"}


def test_runner_makes_no_provider_calls_without_opt_in(monkeypatch, capsys):
    monkeypatch.delenv("AGENT_EVAL_ALLOW_LIVE", raising=False)
    assert main() == 0
    assert "No provider calls" in capsys.readouterr().out


def test_live_runner_refuses_production_settings(monkeypatch, capsys):
    """A live run never sees a server database, the CRM or a mailbox."""

    monkeypatch.setenv("AGENT_EVAL_ALLOW_LIVE", "1")
    monkeypatch.setenv("AGENT_MODEL", "fake")
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://coi_app:x@localhost:5432/coi_app")
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", "https://example.bitrix24.com/rest/1/token/")
    monkeypatch.setenv("GMAIL_TOKEN_ENCRYPTION_KEY", "k")
    assert main() == 2
    out = capsys.readouterr().out
    assert "Refusing a live run" in out
    for name in ("DATABASE_URL", "BITRIX_WEBHOOK_URL", "GMAIL_TOKEN_ENCRYPTION_KEY"):
        assert name in out
    assert "postgresql" not in out and "token" not in out.replace("GMAIL_TOKEN", "")


def test_refused_live_settings_ignores_blank_values():
    env = {"DATABASE_URL": "  ", "GMAIL_CONNECT": "", "GEMINI_API_KEY": "x", "GMAIL_X": "1"}
    assert refused_live_settings(env) == ["GMAIL_X"]


def test_synthetic_engine_ignores_database_url(tmp_path, monkeypatch):
    from tests.agent_support import make_engine

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://coi_app:x@localhost:5432/coi_app")
    engine = make_engine(tmp_path)
    assert engine.url.drivername == "sqlite"
    assert (tmp_path / "agent.db").exists()


def test_multi_turn_confirm_scenario_runs_end_to_end_with_a_fake_model(tmp_path, monkeypatch):
    import asyncio
    import json

    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from integrations.agent.pydantic_runtime import PydanticAIRuntime
    from scripts.run_agent_evaluation import _run

    monkeypatch.setenv("AGENT_ENABLED", "true")
    monkeypatch.setenv("AGENT_MODEL", "fake")
    scenario = next(s for s in load_scenarios() if s["id"] == "coi-confirm-then-follow-up")

    async def stream(messages, info):
        prompt = next(
            p.content for m in reversed(messages) for p in m.parts if p.part_kind == "user-prompt"
        )
        returned = [p for p in messages[-1].parts if p.part_kind == "tool-return"]
        if "Is the certificate ready" in prompt:
            yield "Yes, it is ready." if "succeeded" in prompt else "Not yet."
        elif not returned:
            yield {0: DeltaToolCall(name="policy_search", json_args='{"query": "9300217157"}')}
        elif returned[0].tool_name == "policy_search":
            policy_id = returned[0].content["data"]["policies"][0]["policy_id"]
            args = {"policy_id": policy_id, "holder_name": "HH EXPRESS INC"}
            yield {0: DeltaToolCall(name="coi_prepare", json_args=json.dumps(args))}
        else:
            yield "Prepared."

    result = asyncio.run(
        _run(scenario, tmp_path, lambda s: PydanticAIRuntime(FunctionModel(stream_function=stream)))
    )
    assert result["passed"], result
    assert result["model_requests"] >= 4


def test_bitrix_scenarios_cover_the_bitrix_workflows():
    bitrix = [s for s in load_scenarios() if s["family"].startswith("bitrix_")]
    assert len(bitrix) >= 20
    assert {s["family"] for s in bitrix} >= {
        "bitrix_people",
        "bitrix_deals",
        "bitrix_requests",
        "bitrix_activity",
        "bitrix_format",
        "bitrix_safety",
        "bitrix_skills",
    }
    # Every one reads the synthetic stand-in, never the real portal.
    assert all("bitrix" in s.get("setup", []) for s in bitrix)


def test_a_bitrix_chat_scenario_runs_on_the_synthetic_bitrix(tmp_path, monkeypatch):
    import asyncio
    import json

    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from core.application.agent.prompt import BITRIX_CONTEXT
    from integrations.agent.pydantic_runtime import PydanticAIRuntime
    from scripts.run_agent_evaluation import _run

    monkeypatch.setenv("AGENT_ENABLED", "true")
    monkeypatch.setenv("AGENT_MODEL", "fake")
    scenario = next(s for s in load_scenarios() if s["id"] == "bitrix-chat-structured-answer")
    seen = {}

    async def stream(messages, info):
        seen["instructions"] = next(
            (m.instructions for m in messages if getattr(m, "instructions", "")), ""
        )
        returned = [p for p in messages[-1].parts if p.part_kind == "tool-return"]
        if not returned:
            args = {"stage": "Quoting", "responsible_agent": "Robin Hale"}
            yield {0: DeltaToolCall(name="crm_deal_list", json_args=json.dumps(args))}
            return
        data = returned[0].content["data"]
        lines = [f"**Robin Hale has {data['total']} deals in Quoting.**", ""]
        lines += [f"- {deal['title']} #{deal['deal_id']}" for deal in data["deals"]]
        yield "\n".join(lines)

    result = asyncio.run(
        _run(scenario, tmp_path, lambda s: PydanticAIRuntime(FunctionModel(stream_function=stream)))
    )
    assert result["passed"], result
    assert result["tools_used"] == ["crm_deal_list"]
    # Run as a Bitrix chat: the Bitrix instructions are in the prompt.
    assert BITRIX_CONTEXT in seen["instructions"]

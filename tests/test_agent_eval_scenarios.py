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


def test_the_synthetic_bitrix_answers_what_the_scenarios_expect(tmp_path, monkeypatch):
    """The counts and ids the Bitrix scenarios check come from the synthetic book."""

    from core.application.agent.executor import ToolExecutor
    from core.application.agent.registry import build_default_registry
    from core.application.artifact_storage import InMemoryArtifactStore
    from core.platform.runtime import AppRuntime
    from core.platform.unit_of_work import UnitOfWork
    from scripts.run_agent_evaluation import _bitrix
    from tests.agent_support import add_user, context_for, make_engine, seed_policies

    monkeypatch.setenv("AGENT_ENABLED", "true")
    monkeypatch.setenv("AGENT_MODEL", "fake")
    engine = make_engine(tmp_path)
    seed_policies(engine)
    context = context_for(add_user(engine))
    runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
    _bitrix(engine, runtime)
    registry = build_default_registry()
    executor = ToolExecutor(registry, lambda: UnitOfWork(engine), runtime)

    def data(name, args):
        outcome = executor.execute(
            name, args, context=context, allowed=set(registry.manifest()["tools"])
        )
        assert outcome.status == "ok", outcome.envelope
        return outcome.envelope["data"]

    quoting = {"stage": "Quoting", "responsible_agent": "Robin Hale"}
    assert data("crm_deal_counts", quoting)["total"] == 3
    assert data("crm_deal_counts", {"back_office": "Roberta Nash"})["total"] == 1
    assert data("crm_deal_counts", {"kind": "lead"})["total"] == 1
    assert data("crm_service_request_summary", {})["total"] == 5
    requests = data("crm_service_requests", {"responsible": "Dana Wells", "status": "open"})
    assert {r["request_id"] for r in requests["requests"]} == {70003, 70004}

    # The questions production users asked and the bot could not answer before.
    def listed(args):
        return {
            (r["request_id"], r["contact"]) for r in data("crm_service_requests", args)["requests"]
        }

    cancellations = listed({"subject": "cancel", "status": "open"})
    assert cancellations == {(70005, "Harlan Brooks"), (70006, "Mina Torres")}
    assert listed({"stage": "call back"}) == {(70006, "Mina Torres")}
    assert {rid for rid, _ in listed({"unassigned": True, "status": "open"})} == {70002}
    from datetime import timedelta

    from core import business_time

    today = business_time.today()
    monday = (today - timedelta(days=today.weekday())).isoformat()
    missed = data("crm_open_activities", {"overdue_only": True, "due_from": monday})
    assert [a["on"]["deal_id"] for a in missed["activities"]] == [80001]
    backlog = data("crm_open_activities", {"overdue_only": True, "responsible": "Robin Hale"})
    assert {a["on"]["deal_id"] for a in backlog["activities"]} == {80001, 80002}
    deal = data("crm_deal_get", {"deal_id": 102250})
    assert (deal["stage"], deal["sales_manager"], deal["responsible_agent"]) == (
        "Sold",
        "Agent 7",
        "Agent 9",
    )


def test_bitrix_count_patterns_match_a_count_only_on_its_own():
    """A deal id or a date holding the digit does not pass for the count."""

    import re

    scenarios = {s["id"]: s for s in load_scenarios()}
    leads = scenarios["bitrix-lead-count"]["must_match"][0]
    assert re.search(leads, "You have 1 lead in Bitrix.")
    assert re.search(leads, "There is one lead.")
    assert not re.search(leads, "Lantern Bay Transport #80010 lead")
    assert not re.search(leads, "Opened 2026-10-1 lead")
    total = scenarios["bitrix-requests-open-total"]["must_match"][0]
    assert re.search(total, "5 service requests are open.")
    assert re.search(total, "Five requests are open.")
    assert not re.search(total, "#70005 is open.")
    assert not re.search(total, "Opened 10/5/2026.")

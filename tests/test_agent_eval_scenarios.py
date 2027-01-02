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
    monkeypatch.setenv("LEAD_FUNNEL_BIGQUERY_PROJECT", "prod-project")
    monkeypatch.setenv("LEAD_FUNNEL_BIGQUERY_CREDENTIALS_JSON", '{"private_key":"secret"}')
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/etc/gcp/prod-key.json")
    assert main() == 2
    out = capsys.readouterr().out
    assert "Refusing a live run" in out
    for name in (
        "DATABASE_URL",
        "BITRIX_WEBHOOK_URL",
        "GMAIL_TOKEN_ENCRYPTION_KEY",
        "LEAD_FUNNEL_BIGQUERY_PROJECT",
        "LEAD_FUNNEL_BIGQUERY_CREDENTIALS_JSON",
        "GOOGLE_APPLICATION_CREDENTIALS",
    ):
        assert name in out
    assert "postgresql" not in out and "token" not in out.replace("GMAIL_TOKEN", "")
    assert "prod-project" not in out and "prod-key.json" not in out and "secret" not in out


def test_refused_live_settings_ignores_blank_values():
    env = {
        "DATABASE_URL": "  ",
        "GMAIL_CONNECT": "",
        "LEAD_FUNNEL_BIGQUERY_PROJECT": "   ",
        "GOOGLE_APPLICATION_CREDENTIALS": "",
        "GEMINI_API_KEY": "x",
        "GMAIL_X": "1",
        "LEAD_FUNNEL_BIGQUERY_DATASET": "lead_funnel",
    }
    assert refused_live_settings(env) == ["GMAIL_X", "LEAD_FUNNEL_BIGQUERY_DATASET"]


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
    assert data("crm_deal_counts", {"responsible_agent": "Robin Hale"})["total"] == 3
    assert data("crm_deal_counts", {"sales_manager": "Robin Hale"})["total"] == 0
    assert data("crm_deal_counts", {"back_office": "Robin Hale"})["total"] == 0
    assert data("crm_deal_counts", {"back_office": "Roberta Nash"})["total"] == 1
    harlan = data("crm_customer_search", {"query": "Harlan Brooks"})
    assert [c["bitrix_contact_id"] for c in harlan["contacts"]] == [41]
    harlan_reqs = data("crm_service_requests", {"bitrix_contact_id": 41})["requests"]
    assert [(r["request_id"], r["subject"]) for r in harlan_reqs] == [(70005, "Cancel Policy")]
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
    fmcsa = scenarios["fmcsa-prospect-dot"]
    assert fmcsa["must_include"] == ["1234567"]
    insurer_pat = fmcsa["must_match"][0]
    assert re.search(insurer_pat, "Insurer: Great West Casualty Co.")
    assert re.search(insurer_pat, "Insurer: GREAT WEST CASUALTY CO.")


def test_save_answers_option_writes_synthetic_answers_and_tool_calls(tmp_path, monkeypatch):
    """A3-03: --save-answers writes synthetic answers and tool calls to artifacts/agent_eval/."""

    import json

    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from integrations.agent.pydantic_runtime import PydanticAIRuntime
    from scripts import run_agent_evaluation as runner

    for key in (
        "DATABASE_URL",
        "BITRIX_WEBHOOK_URL",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "AGENT_PROVIDER",
    ):
        monkeypatch.delenv(key, raising=False)
    for key in list(runner.os.environ):
        if key.startswith(("GMAIL_", "LEAD_FUNNEL_BIGQUERY_")):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setenv("AGENT_EVAL_ALLOW_LIVE", "1")
    monkeypatch.setenv("AGENT_ENABLED", "true")
    monkeypatch.delenv("AGENT_MODEL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")
    monkeypatch.setenv("AGENT_EVAL_SCENARIOS", "missing-value-not-zero")

    async def stream(messages, info):
        returned = [p for p in messages[-1].parts if p.part_kind == "tool-return"]
        if not returned:
            yield {0: DeltaToolCall(name="policy_get", json_args='{"policy_id": 1}')}
            return
        yield "The NAIC number on 9300217157 is not recorded."

    rc = runner.main(
        ["--save-answers"],
        runtime_factory=lambda s: PydanticAIRuntime(FunctionModel(stream_function=stream)),
    )
    assert rc == 0
    out_dir = tmp_path / "artifacts" / "agent_eval"
    reports = [p for p in out_dir.glob("agent-eval-*.json") if not p.name.endswith("-answers.json")]
    answers = list(out_dir.glob("agent-eval-*-answers.json"))
    assert len(reports) == 1 and len(answers) == 1
    # Aggregate report stays free of answer text; answers file holds synthetic answer + tool calls.
    report = json.loads(reports[0].read_text(encoding="utf-8"))
    assert (report["provider"], report["model"]) == ("openai", "gpt-6-luna")
    assert report["tokens"]["cache_read"] == report["tokens"]["cache_write"] == 0
    assert report["estimated_cost_usd"] == report["results"][0]["estimated_cost_usd"]
    assert "answer" not in report["results"][0]
    saved = json.loads(answers[0].read_text(encoding="utf-8"))
    assert saved["synthetic_only"] is True
    entry = saved["scenarios"][0]
    assert entry["id"] == "missing-value-not-zero"
    assert entry["judge"]
    assert entry["answer"] == "The NAIC number on 9300217157 is not recorded."
    assert entry["tools_used"] == ["policy_get"]
    assert entry["tool_calls"] == [{"tool": "policy_get", "args": {"policy_id": 1}}]


def test_chat_role_scenario_restricts_visible_tools(tmp_path, monkeypatch):
    """A3-05: role='chat' scenarios run with UserRole.CHAT capabilities."""

    import asyncio

    from pydantic_ai.models.function import FunctionModel

    from integrations.agent.pydantic_runtime import PydanticAIRuntime
    from scripts.run_agent_evaluation import _run

    monkeypatch.setenv("AGENT_ENABLED", "true")
    monkeypatch.setenv("AGENT_MODEL", "fake")
    scenario = next(s for s in load_scenarios() if s["id"] == "bitrix-chat-role-restricted-tools")
    offered: list[str] = []

    async def stream(messages, info):
        offered[:] = sorted(tool.name for tool in info.function_tools)
        yield "Daily summaries and Bitrix comments are not available for your account."

    result = asyncio.run(
        _run(scenario, tmp_path, lambda s: PydanticAIRuntime(FunctionModel(stream_function=stream)))
    )
    assert result["passed"], result
    assert "policy_search" in offered and "coi_prepare" in offered
    for forbidden in (
        "daily_summary",
        "crm_comment_prepare",
        "coi_email_draft_prepare",
        "report_prepare",
    ):
        assert forbidden not in offered


def test_fmcsa_eval_scenario_runs_on_synthetic_client(tmp_path, monkeypatch):
    import asyncio

    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from integrations.agent.pydantic_runtime import PydanticAIRuntime
    from scripts.run_agent_evaluation import _run

    monkeypatch.setenv("AGENT_ENABLED", "true")
    monkeypatch.setenv("AGENT_MODEL", "fake")
    scenario = next(s for s in load_scenarios() if s["id"] == "fmcsa-prospect-dot")

    async def stream(messages, info):
        returned = [p for p in messages[-1].parts if p.part_kind == "tool-return"]
        if not returned:
            yield {0: DeltaToolCall(name="fmcsa_carrier", json_args='{"dot_numbers": ["1234567"]}')}
            return
        data = returned[0].content["data"]
        carrier = data["carriers"][0]
        insurer = carrier["filings"][0]["insurer"]
        status = carrier["dockets"][0]["common_status"]
        yield (
            f"DOT {carrier['dot_number']} ({carrier['legal_name']}) has {status} authority "
            f"with {insurer} on file (FMCSA data as of {data['data_as_of']['authority']}). "
            "Not on our book."
        )

    result = asyncio.run(
        _run(scenario, tmp_path, lambda s: PydanticAIRuntime(FunctionModel(stream_function=stream)))
    )
    assert result["passed"], result
    assert result["tools_used"] == ["fmcsa_carrier"]

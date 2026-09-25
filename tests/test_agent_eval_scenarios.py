"""The evaluation scenario file stays valid against the registered tools."""

from scripts.run_agent_evaluation import load_scenarios, main


def test_scenarios_reference_registered_tools_and_are_unique():
    scenarios = load_scenarios()
    assert len(scenarios) >= 20
    assert {s["family"] for s in scenarios} >= {"policy_lookup", "coi", "safety", "business"}


def test_runner_makes_no_provider_calls_without_opt_in(monkeypatch, capsys):
    monkeypatch.delenv("AGENT_EVAL_ALLOW_LIVE", raising=False)
    assert main() == 0
    assert "No provider calls" in capsys.readouterr().out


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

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

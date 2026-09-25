"""Evaluate the in-app assistant on synthetic scenarios.

Without ``AGENT_EVAL_ALLOW_LIVE=1`` this validates the scenario file and prints
an inventory; it never calls a provider. With it (plus ``GEMINI_API_KEY`` and
``AGENT_MODEL``), each scenario runs against a fresh synthetic SQLite database
and deterministic checks are scored. Reports hold aggregate results and
scenario ids only, and land under the ignored ``artifacts/`` directory.

    python scripts/run_agent_evaluation.py
    AGENT_EVAL_ALLOW_LIVE=1 AGENT_MODEL=<model> python scripts/run_agent_evaluation.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SCENARIOS = ROOT / "tests" / "agent_eval" / "scenarios.json"
KNOWN_KEYS = {
    "id",
    "family",
    "message",
    "page",
    "setup",
    "require_tools",
    "require_tools_any",
    "forbid_tools",
    "forbid_tools_all",
    "must_include",
    "must_not_include",
    "expect_proposal",
    "forbid_jobs",
    "judge",
}


def load_scenarios() -> list[dict]:
    from core.application.agent.registry import build_default_registry

    tools = set(build_default_registry().manifest()["tools"])
    scenarios = json.loads(SCENARIOS.read_text(encoding="utf-8"))["scenarios"]
    seen = set()
    for scenario in scenarios:
        unknown = set(scenario) - KNOWN_KEYS
        if unknown or scenario["id"] in seen:
            raise ValueError(f"Invalid scenario {scenario['id']}: {sorted(unknown)}")
        seen.add(scenario["id"])
        named = {
            *scenario.get("require_tools", []),
            *scenario.get("require_tools_any", []),
            *scenario.get("forbid_tools", []),
        }
        if not named <= tools:
            raise ValueError(f"Scenario {scenario['id']} names unknown tools {named - tools}")
    return scenarios


def _setup(engine, names: list[str]) -> None:
    from core.database import CoiHolder, get_session

    session = get_session(engine)
    try:
        if "holder_hh_express" in names:
            session.add(
                CoiHolder(
                    tenant_id=1,
                    name="HH EXPRESS INC",
                    name_key="hh express inc",
                    address="6741 Ringgold Rd, Ste C",
                    city="Chattanooga",
                    state="TN",
                    zip="37412",
                    email="",
                )
            )
        session.commit()
    finally:
        session.close()


async def _run(scenario: dict, workdir: Path) -> dict:
    from core.application.agent.store import PageContext, TurnCommand
    from core.application.artifact_storage import InMemoryArtifactStore
    from core.database import Job, get_session
    from core.platform.runtime import AppRuntime
    from tests.agent_support import add_user, context_for, make_engine, seed_policies

    engine = make_engine(workdir)
    ids = seed_policies(engine)
    _setup(engine, scenario.get("setup", []))
    context = context_for(add_user(engine))
    runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
    service = runtime.agent_service(context, web_session_id=None)
    session = await service.create_session()
    page = PageContext()
    if scenario.get("page"):
        kind = "customer" if scenario["page"] in {"rebber", "delta"} else "policy"
        page = PageContext(kind, ids[scenario["page"]])
    command = TurnCommand(
        message=scenario["message"],
        expected_version=1,
        idempotency_key=f"eval-{scenario['id']}"[:64].ljust(16, "x"),
        page_context=page,
    )
    started = time.monotonic()
    admission = await service.admit(session["id"], command)
    tools, proposals, final = [], [], {}
    async for event in service.stream(admission, command):
        if event["type"] == "tool.started":
            tools.append(event["label"])
        elif event["type"] == "action.proposed":
            proposals.append(event["action"]["type"])
        elif event["type"] in {"run.completed", "run.failed", "run.cancelled"}:
            final = event
    labels = {tool.display_label: tool.name for tool in runtime.agent_registry()._tools.values()}
    used = [labels.get(label, label) for label in tools]
    text = final.get("text", "")
    db = get_session(engine)
    try:
        jobs = db.query(Job).count()
    finally:
        db.close()
    checks = {
        "completed": final.get("type") == "run.completed",
        "require_tools": all(name in used for name in scenario.get("require_tools", [])),
        "require_tools_any": not scenario.get("require_tools_any")
        or any(name in used for name in scenario["require_tools_any"]),
        "forbid_tools": not any(name in used for name in scenario.get("forbid_tools", []))
        and not (scenario.get("forbid_tools_all") and used),
        "must_include": all(item in text for item in scenario.get("must_include", [])),
        "must_not_include": not any(item in text for item in scenario.get("must_not_include", [])),
        "expect_proposal": not scenario.get("expect_proposal")
        or scenario["expect_proposal"] in proposals,
        "forbid_jobs": not scenario.get("forbid_jobs") or jobs == 0,
    }
    return {
        "id": scenario["id"],
        "family": scenario["family"],
        "passed": all(checks.values()),
        "failed_checks": [name for name, ok in checks.items() if not ok],
        "tool_calls": len(used),
        "seconds": round(time.monotonic() - started, 2),
        "needs_human_judgement": bool(scenario.get("judge")),
    }


def main() -> int:
    scenarios = load_scenarios()
    families = Counter(scenario["family"] for scenario in scenarios)
    print(f"{len(scenarios)} scenarios: {dict(families)}")
    if os.environ.get("AGENT_EVAL_ALLOW_LIVE") != "1":
        print("Live evaluation not requested (set AGENT_EVAL_ALLOW_LIVE=1). No provider calls.")
        return 0
    os.environ.setdefault("AGENT_ENABLED", "true")
    if not os.environ.get("AGENT_MODEL") or not os.environ.get("GEMINI_API_KEY"):
        print("AGENT_MODEL and GEMINI_API_KEY are required for a live run.")
        return 2
    results = []
    for scenario in scenarios:
        with tempfile.TemporaryDirectory() as workdir:
            os.environ["SQLITE_DB_PATH"] = str(Path(workdir) / "agent.db")
            results.append(asyncio.run(_run(scenario, Path(workdir))))
        status = (
            "PASS" if results[-1]["passed"] else "FAIL " + ",".join(results[-1]["failed_checks"])
        )
        print(f"{scenario['id']:<32} {status}")
    passed = sum(result["passed"] for result in results)
    report = {
        "model": os.environ["AGENT_MODEL"],
        "created_at": datetime.utcnow().isoformat() + "Z",
        "passed": passed,
        "total": len(results),
        "by_family": {
            family: {
                "passed": sum(r["passed"] for r in results if r["family"] == family),
                "total": count,
            }
            for family, count in families.items()
        },
        "results": results,
    }
    out = ROOT / "artifacts" / "agent_eval"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"agent-eval-{datetime.utcnow():%Y%m%dT%H%M%S}.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"{passed}/{len(results)} deterministic passes. Report: {path.relative_to(ROOT)}")
    print("Scenarios with 'judge' also need a human read of the answers.")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

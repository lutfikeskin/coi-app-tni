"""Evaluate the in-app assistant on synthetic scenarios.

Without ``AGENT_EVAL_ALLOW_LIVE=1`` this validates the scenario file and prints
an inventory; it never calls a provider. With it (plus ``AGENT_MODEL`` and the
API key for ``AGENT_PROVIDER``: ``GEMINI_API_KEY`` by default, ``OPENAI_API_KEY``
for ``openai``, ``ANTHROPIC_API_KEY`` for ``anthropic``), each scenario runs against a fresh synthetic SQLite database
and deterministic checks are scored. Reports hold aggregate results and
scenario ids only, and land under the ignored ``artifacts/`` directory.

A live run refuses to start while ``DATABASE_URL``, ``BITRIX_WEBHOOK_URL`` or
any ``GMAIL_*`` setting is present, so it can never touch production records.

    python scripts/run_agent_evaluation.py
    AGENT_EVAL_ALLOW_LIVE=1 AGENT_MODEL=<model> python scripts/run_agent_evaluation.py
    AGENT_EVAL_ALLOW_LIVE=1 AGENT_PROVIDER=openai AGENT_MODEL=gpt-6-luna \
        python scripts/run_agent_evaluation.py
    AGENT_EVAL_ALLOW_LIVE=1 AGENT_PROVIDER=anthropic AGENT_MODEL=claude-haiku-5-5 \
        python scripts/run_agent_evaluation.py
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SCENARIOS = ROOT / "tests" / "agent_eval" / "scenarios.json"
# Bitrix questions, answered from a synthetic stand-in for Bitrix (setup "bitrix").
BITRIX_SCENARIOS = ROOT / "tests" / "agent_eval" / "bitrix_scenarios.json"
# What a scenario's setup can name: _setup's records, and the synthetic Bitrix.
KNOWN_SETUPS = {"holder_hh_express", "renewal_link", "bitrix"}
KNOWN_KEYS = {
    "id",
    "channel",
    "must_match",
    "confirm",
    "follow_up",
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


# A live run must not see a server database or real CRM / mailbox settings: it
# inserts synthetic customers, policies and users and sends what it reads to
# the model. DATABASE_URL would take priority over SQLITE_DB_PATH.
REFUSED_LIVE_SETTINGS = ("DATABASE_URL", "BITRIX_WEBHOOK_URL")


def refused_live_settings(env: Mapping[str, str]) -> list[str]:
    """Names of production-like settings that block a live evaluation."""

    return sorted(
        name
        for name, value in env.items()
        if value.strip() and (name in REFUSED_LIVE_SETTINGS or name.startswith("GMAIL_"))
    )


def load_scenarios() -> list[dict]:
    from core.application.agent.registry import build_default_registry

    tools = set(build_default_registry().manifest()["tools"])
    scenarios = [
        scenario
        for path in (SCENARIOS, BITRIX_SCENARIOS)
        for scenario in json.loads(path.read_text(encoding="utf-8"))["scenarios"]
    ]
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
        if not set(scenario.get("setup", [])) <= KNOWN_SETUPS:
            raise ValueError(f"Scenario {scenario['id']} has an unknown setup")
        if scenario.get("channel", "web") not in {"web", "bitrix"}:
            raise ValueError(f"Scenario {scenario['id']} has an unknown channel")
        for pattern in scenario.get("must_match", []):
            re.compile(pattern)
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
        if "renewal_link" in names:
            from core.database import Policy, PolicyRelationship

            numbers = dict(session.query(Policy.policy_number, Policy.id).all())
            session.add(
                PolicyRelationship(
                    policy_id=numbers["9300217157"],
                    related_policy_id=numbers["DF-0001"],
                    relationship_type="renewal",
                    confidence="confirmed",
                )
            )
        session.commit()
    finally:
        session.close()


# The synthetic Bitrix book: General pipeline deals (Quoting is PREPARATION) and
# Customer Service requests, on top of the Bitrix test fixtures' policy deal #102250
# (policy 9300217157) and requests #70001 (closed) and #70002 (open).
BITRIX_DEALS = [
    {
        "id": 80001,
        "title": "Harbor Line Freight - Auto",
        "stageId": "PREPARATION",
        "number": "P80001",
    },
    {
        "id": 80002,
        "title": "Mesa Ridge Logistics - Auto",
        "stageId": "PREPARATION",
        "number": "P80002",
    },
    {
        "id": 80003,
        "title": "Quarry Point Haulers - Cargo",
        "stageId": "PREPARATION",
        "number": "P80003",
    },
    {"id": 80010, "title": "Lantern Bay Transport", "stageId": "NEW", "number": None},
    {"id": 80020, "title": "Ridge Leasing - Auto", "stageId": "WON", "number": "P80020"},
]
# Existing customers' deals: renewal copies in the Renewal stage, carrying the current
# Policy # and Expiration date (days from today), and one quoted but never moved to Quoted.
BITRIX_EXISTING = [
    {
        "id": 80030,
        "title": "Bayside Haulage - Renewal",
        "stageId": "19",
        "current": "PA-55100",
        "expires_in": 20,
    },
    {
        "id": 80031,
        "title": "Copper Creek Freight - Renewal",
        "stageId": "19",
        "current": "PA-55101",
        "expires_in": 45,
    },
    {
        "id": 80032,
        "title": "Northgate Carriers - Renewal",
        "stageId": "19",
        "current": "PA-55102",
        "expires_in": 90,
    },
    {
        "id": 80033,
        "title": "Silver Pine Logistics - Renewal",
        "stageId": "NEW",
        "current": "PA-55103",
        "expires_in": 30,
        "quoted_days_ago": 2,
    },
]
BITRIX_REQUESTS = [
    {"id": 70003, "number": "9300217157", "created": "2026-10-06T09:00:00"},
    {"id": 70004, "number": "P80020", "created": "2026-10-12T09:00:00"},
    # Cancellations, as the production portal titles requests: by the customer's name.
    {
        "id": 70005,
        "number": "P80001",
        "created": "2026-10-09T09:00:00",
        "subject": 3,
        "csr": 544,
        "contact": 41,
        "title": "Harlan Brooks",
    },
    {
        "id": 70006,
        "number": "P80002",
        "created": "2026-10-14T09:00:00",
        "subject": 4,
        "csr": 544,
        "contact": 42,
        "title": "Mina Torres",
        "stage": "C6:PREPARATION",
    },
    {
        "id": 70007,
        "number": "P80003",
        "created": "2026-09-03T09:00:00",
        "subject": 3,
        "csr": 544,
        "contact": 43,
        "title": "Owen Pratt",
        "stage": "C6:WON",
    },
]
# The cancellations' contacts, beyond the Bitrix test fixtures' two.
BITRIX_CONTACTS = [
    {"ID": 41, "NAME": "Harlan", "LAST_NAME": "Brooks", "COMPANY_ID": "0"},
    {"ID": 42, "NAME": "Mina", "LAST_NAME": "Torres", "COMPANY_ID": "0"},
    {"ID": 43, "NAME": "Owen", "LAST_NAME": "Pratt", "COMPANY_ID": "0"},
]


def _bitrix(engine, runtime) -> None:
    """Answer Bitrix tools from a synthetic stand-in, never the real portal.

    Robin Hale (172) is the responsible agent on the three Quoting deals, Roberta
    Nash (544) the back office on #80020, Dana Wells (646) the CSR on #70003 and
    #70004. The person asking is Bitrix user 7, the sales manager on every deal. Two
    renewal copies in the Renewal stage expire within 60 days and one later; Silver Pine
    Logistics was quoted two days ago and is still in New lead.

    Roberta Nash also has three cancellation requests: #70005 (Cancel Policy, open, Harlan
    Brooks), #70006 (Pending Cancel, open in Need to call back, Mina Torres) and #70007
    (Cancel Policy, completed, Owen Pratt). #70002, from the fixtures, has no CSR. Robin
    Hale has two overdue follow-ups: one due earlier this week on Harbor Line Freight
    (#80001), one from 2023 on Mesa Ridge Logistics (#80002).
    """

    from core import business_time
    from core.application.agent.features.bitrix import clear_option_cache
    from core.database import AppUser, Policy, get_session
    from integrations.bitrix.client import BitrixClient
    from tests.test_agent_bitrix import SUBJECT, WEBHOOK, FakeBitrix, _matches

    clear_option_cache()
    session = get_session(engine)
    try:
        policy = session.query(Policy).filter_by(policy_number="9300217157").one()
        policy.bitrix_deal_id = "102250"
        user = session.query(AppUser).one()
        user.bitrix_user_id, user.name = "7", "Sam Lee"
        session.commit()
    finally:
        session.close()

    class EvalBitrix(FakeBitrix):
        """The test stand-in, with the portal's Renewal and Need to call back stages,
        its cancellation subjects and the cancellations' contacts."""

        def answer(self, method, payload):
            data = super().answer(method, payload)
            if method == "crm.status.list":
                renewal = {
                    "ENTITY_ID": "DEAL_STAGE",
                    "STATUS_ID": "19",
                    "NAME": "Renewal",
                    "SORT": "15",
                    "EXTRA": {"SEMANTICS": "process"},
                }
                call_back = {
                    "ENTITY_ID": "DEAL_STAGE_6",
                    "STATUS_ID": "C6:PREPARATION",
                    "NAME": "Need to call back",
                    "SORT": "75",
                    "EXTRA": {"SEMANTICS": "process"},
                }
                data = {"result": [data["result"][0], renewal, *data["result"][1:], call_back]}
            elif method == "crm.item.fields":
                data["result"]["fields"][SUBJECT]["items"] += [
                    {"ID": 3, "VALUE": "Cancel Policy"},
                    {"ID": 4, "VALUE": "Pending Cancel"},
                ]
            elif method == "crm.contact.list":
                extra = [c for c in BITRIX_CONTACTS if _matches(c, payload["filter"])]
                data = {"result": [*data["result"], *extra]}
            return data

    fake = EvalBitrix()
    today = business_time.today()
    now = business_time.now()
    # Due earlier this week and missed; any week day, as long as the week has begun.
    week_start = datetime.combine(today - timedelta(days=today.weekday()), datetime.min.time())
    this_week = max(
        week_start.replace(tzinfo=now.tzinfo) + timedelta(minutes=1), now - timedelta(hours=1)
    )
    for activity_id, deal_id, deadline in (
        (9101, 80001, this_week.isoformat(timespec="seconds")),
        (9102, 80002, "2023-05-02T10:00:00-04:00"),
    ):
        fake.activities.append(
            {
                "ID": activity_id,
                "OWNER_TYPE_ID": 2,
                "OWNER_ID": deal_id,
                "SUBJECT": "Call the customer about the quote",
                "CREATED": "2023-05-01T10:00:00-04:00",
                "DEADLINE": deadline,
                "COMPLETED": "N",
                "RESPONSIBLE_ID": 172,
                "PROVIDER_ID": "CRM_TODO",
            }
        )
    for deal in BITRIX_EXISTING:
        row = {
            "id": deal["id"],
            "categoryId": 0,
            "title": deal["title"],
            "stageId": deal["stageId"],
            "assignedById": 7,
            "createdTime": (today - timedelta(days=40)).isoformat() + "T10:00:00",
            "ufCrm_1666787742492": deal["current"],
            "ufCrm_1666787756956": (today + timedelta(days=deal["expires_in"])).isoformat(),
        }
        if "quoted_days_ago" in deal:
            quoted = today - timedelta(days=deal["quoted_days_ago"])
            row["ufCrm_1718092556"] = quoted.isoformat() + "T10:00:00"
        fake.extra_deals.append(row)
    for deal in BITRIX_DEALS:
        row = {
            "id": deal["id"],
            "categoryId": 0,
            "title": deal["title"],
            "stageId": deal["stageId"],
            "assignedById": 7,
            "createdTime": "2026-09-01T10:00:00",
        }
        if deal["number"]:
            row["ufCrm_1666791591446"] = deal["number"]
        if deal["stageId"] == "PREPARATION":
            row["ufCrm_1671636465"] = 172
        if deal["id"] == 80020:
            row["ufCrm_1666878583"] = 544
        fake.extra_deals.append(row)
    for request in BITRIX_REQUESTS:
        cancel = request.get("subject") in (3, 4)
        fake.extra_deals.append(
            {
                "id": request["id"],
                "categoryId": 6,
                "title": request.get("title", "Endorsement"),
                "stageId": request.get("stage", "C6:EXECUTING"),
                "assignedById": request.get("csr", 646),
                "contactIds": [request.get("contact", 40)],
                "ufCrm_1666791591446": request["number"],
                SUBJECT: request.get("subject", 2),
                "ufCrm_1760092036": "The customer wants to cancel the policy."
                if cancel
                else "Please add a driver to the policy.",
                "createdTime": request["created"],
            }
        )
    runtime.agent.crm_client = lambda: BitrixClient(
        WEBHOOK, http_session=fake, min_interval=0, retry_delays=(), sleep=lambda _: None
    )


async def _run(scenario: dict, workdir: Path, runtime_factory=None) -> dict:
    from tests.agent_support import make_engine

    engine = make_engine(workdir)
    try:
        return await _run_on(engine, scenario, runtime_factory)
    finally:
        # Close pooled connections so Windows can delete the temporary database.
        engine.dispose()


async def _run_on(engine, scenario: dict, runtime_factory=None) -> dict:
    from sqlalchemy import func

    from core.agent_models import AgentRun
    from core.application.agent.store import PageContext, TurnCommand
    from core.application.artifact_storage import InMemoryArtifactStore
    from core.database import Job, get_session
    from core.platform.runtime import AppRuntime
    from tests.agent_support import add_user, context_for, seed_policies

    ids = seed_policies(engine)
    _setup(engine, scenario.get("setup", []))
    context = context_for(add_user(engine))
    runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
    if "bitrix" in scenario.get("setup", []):
        _bitrix(engine, runtime)
    if runtime_factory is not None:  # offline plumbing tests only
        runtime.agent.runtime_factory = runtime_factory
    service = runtime.agent.service(context, web_session_id=None)
    if scenario.get("channel") == "bitrix":
        # As the Bitrix bot opens a conversation: its instructions add BITRIX_CONTEXT.
        from integrations.agent.pydantic_runtime import CODEC

        session = await service.work(
            lambda store: store.create(model=store.settings.model, codec=CODEC, channel="bitrix"),
            commit=True,
        )
    else:
        session = await service.create_session()
    page = PageContext()
    if scenario.get("page"):
        kind = "customer" if scenario["page"] in {"rebber", "delta"} else "policy"
        page = PageContext(kind, ids[scenario["page"]])
    started = time.monotonic()
    tools: list[str] = []
    proposals: list[dict] = []
    final: dict = {}

    async def turn(message: str, version: int, key: str) -> None:
        nonlocal final
        command = TurnCommand(
            message=message, expected_version=version, idempotency_key=key, page_context=page
        )
        admission = await service.admit(session["id"], command)
        async for event in service.stream(admission, command):
            if event["type"] == "tool.started":
                tools.append(event["label"])
            elif event["type"] == "action.proposed":
                proposals.append(event["action"])
            elif event["type"] in {"run.completed", "run.failed", "run.cancelled"}:
                final = event

    await turn(scenario["message"], 1, f"eval-{scenario['id']}"[:60].ljust(16, "x"))
    confirmed = None
    if scenario.get("confirm") and proposals:
        confirmed = await service.confirm_action(
            session["id"], proposals[-1]["id"], f"confirm-{scenario['id']}"[:60].ljust(16, "x")
        )
    if scenario.get("follow_up"):
        view = await service.load_session(session["id"])
        await turn(
            scenario["follow_up"], view["version"], f"follow-{scenario['id']}"[:60].ljust(16, "x")
        )
    labels = {tool.display_label: tool.name for tool in runtime.agent.registry()._tools.values()}
    used = [labels.get(label, label) for label in tools]
    text = final.get("text", "")
    db = get_session(engine)
    try:
        jobs = db.query(Job).count()
        tokens = db.query(
            func.coalesce(func.sum(AgentRun.input_tokens), 0),
            func.coalesce(func.sum(AgentRun.output_tokens), 0),
            func.coalesce(func.sum(AgentRun.model_requests), 0),
        ).one()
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
        "must_match": all(
            re.search(pattern, text, re.MULTILINE) for pattern in scenario.get("must_match", [])
        ),
        "expect_proposal": not scenario.get("expect_proposal")
        or scenario["expect_proposal"] in [proposal["type"] for proposal in proposals],
        "forbid_jobs": not scenario.get("forbid_jobs") or jobs == 0,
        "confirm": not scenario.get("confirm")
        or (confirmed is not None and confirmed.get("action_status") == "executed"),
    }
    return {
        "id": scenario["id"],
        "family": scenario["family"],
        "passed": all(checks.values()),
        "failed_checks": [name for name, ok in checks.items() if not ok],
        "error_code": final.get("code"),
        "tool_calls": len(used),
        "tools_used": used,  # tool names only, no arguments or results
        "input_tokens": int(tokens[0]),
        "output_tokens": int(tokens[1]),
        "model_requests": int(tokens[2]),
        "seconds": round(time.monotonic() - started, 2),
        "needs_human_judgement": bool(scenario.get("judge")),
    }


def _manifest() -> dict:
    """What produced this report: registry, instructions, limits and codec."""

    from core.application.agent.prompt import instructions_hash
    from core.application.agent.registry import build_default_registry
    from core.application.agent.settings import AgentSettings
    from integrations.agent.pydantic_runtime import CODEC

    registry = build_default_registry()
    tools = list(registry._tools.values())
    settings = AgentSettings.from_env()
    return {
        "codec": CODEC,
        "registry": registry.manifest(),
        "instructions_sha256": instructions_hash(registry.instructions(tools)),
        "limits": {
            k: v
            for k, v in settings.manifest().items()
            if k not in {"enabled", "provider", "model"}
        },
    }


def main() -> int:
    scenarios = load_scenarios()
    only = {
        item.strip()
        for item in os.environ.get("AGENT_EVAL_SCENARIOS", "").split(",")
        if item.strip()
    }
    if only:
        scenarios = [scenario for scenario in scenarios if scenario["id"] in only]
    families = Counter(scenario["family"] for scenario in scenarios)
    print(f"{len(scenarios)} scenarios: {dict(families)}")
    if os.environ.get("AGENT_EVAL_ALLOW_LIVE") != "1":
        print("Live evaluation not requested (set AGENT_EVAL_ALLOW_LIVE=1). No provider calls.")
        return 0
    refused = refused_live_settings(os.environ)
    if refused:
        print(
            "Refusing a live run while these are set (synthetic data only): " + ", ".join(refused)
        )
        return 2
    os.environ.setdefault("AGENT_ENABLED", "true")
    from core.application.agent.settings import AgentSettings

    key = AgentSettings.from_env().api_key_env
    if not os.environ.get("AGENT_MODEL") or not os.environ.get(key):
        print(f"AGENT_MODEL and {key} are required for a live run.")
        return 2
    results = []
    for scenario in scenarios:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as workdir:
            # _run builds its own SQLite engine in workdir; nothing reads env for it.
            results.append(asyncio.run(_run(scenario, Path(workdir))))
        status = (
            "PASS" if results[-1]["passed"] else "FAIL " + ",".join(results[-1]["failed_checks"])
        )
        print(f"{scenario['id']:<32} {status}")
    passed = sum(result["passed"] for result in results)
    report = {
        "provider": AgentSettings.from_env().provider,
        "model": os.environ["AGENT_MODEL"],
        "manifest": _manifest(),
        "tokens": {
            "input": sum(r["input_tokens"] for r in results),
            "output": sum(r["output_tokens"] for r in results),
            "requests": sum(r["model_requests"] for r in results),
        },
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

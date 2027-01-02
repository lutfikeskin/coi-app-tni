"""Evaluate the in-app assistant on synthetic scenarios (dry-run unless AGENT_EVAL_ALLOW_LIVE=1)."""

from __future__ import annotations

import argparse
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
BITRIX_SCENARIOS = ROOT / "tests" / "agent_eval" / "bitrix_scenarios.json"
KNOWN_SETUPS = {"holder_hh_express", "renewal_link", "bitrix", "fmcsa"}
KNOWN_KEYS = (
    {"id", "channel", "role", "must_match", "confirm", "follow_up", "family", "message", "page"}
    | {"setup", "require_tools", "require_tools_any", "forbid_tools", "forbid_tools_all"}
    | {"must_include", "must_not_include", "expect_proposal", "forbid_jobs", "judge"}
)


def refused_live_settings(env: Mapping[str, str]) -> list[str]:
    bad = {"DATABASE_URL", "BITRIX_WEBHOOK_URL", "GOOGLE_APPLICATION_CREDENTIALS"}
    pfx = ("GMAIL_", "LEAD_FUNNEL_BIGQUERY_")
    return sorted(k for k, v in env.items() if v.strip() and (k in bad or k.startswith(pfx)))


def load_scenarios() -> list[dict]:
    from core.application.agent.registry import build_default_registry

    tools = set(build_default_registry().manifest()["tools"])
    scenarios = [
        s
        for p in (SCENARIOS, BITRIX_SCENARIOS)
        for s in json.loads(p.read_text(encoding="utf-8"))["scenarios"]
    ]
    seen: set[str] = set()
    for s in scenarios:
        sid = s["id"]
        if (unk := set(s) - KNOWN_KEYS) or sid in seen:
            raise ValueError(f"Invalid scenario {sid}: {sorted(unk)}")
        seen.add(sid)
        named = {
            *s.get("require_tools", []),
            *s.get("require_tools_any", []),
            *s.get("forbid_tools", []),
        }
        if not named <= tools:
            raise ValueError(f"Scenario {sid} names unknown tools {named - tools}")
        if not set(s.get("setup", [])) <= KNOWN_SETUPS:
            raise ValueError(f"Scenario {sid} has an unknown setup")
        if s.get("channel", "web") not in {"web", "bitrix"}:
            raise ValueError(f"Scenario {sid} has an unknown channel")
        if s.get("role", "admin") not in {"admin", "chat"}:
            raise ValueError(f"Scenario {sid} has an unknown role")
        for pat in s.get("must_match", []):
            re.compile(pat)
    return scenarios


def _setup(engine, names: set[str]) -> None:
    from core.database import CoiHolder, Policy, PolicyRelationship, get_session

    with get_session(engine) as s:
        if "holder_hh_express" in names:
            s.add(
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
            nums = dict(s.query(Policy.policy_number, Policy.id).all())
            s.add(
                PolicyRelationship(
                    policy_id=nums["9300217157"],
                    related_policy_id=nums["DF-0001"],
                    relationship_type="renewal",
                    confidence="confirmed",
                )
            )
        s.commit()


def _bitrix(engine, runtime) -> None:
    from core import business_time
    from core.application.agent.features.bitrix import clear_option_cache
    from core.database import AppUser, Policy, get_session
    from integrations.bitrix.client import BitrixClient
    from tests.test_agent_bitrix import SUBJECT, WEBHOOK, FakeBitrix, _matches

    clear_option_cache()
    with get_session(engine) as s:
        s.query(Policy).filter_by(policy_number="9300217157").one().bitrix_deal_id = "102250"
        u = s.query(AppUser).one()
        u.bitrix_user_id, u.name = "7", "Sam Lee"
        s.commit()

    c_rows = ((41, "Harlan", "Brooks"), (42, "Mina", "Torres"), (43, "Owen", "Pratt"))
    contacts = [
        {"ID": cid, "NAME": first, "LAST_NAME": last, "COMPANY_ID": "0"}
        for cid, first, last in c_rows
    ]

    def st(entity_id: str, status_id: str, name: str, sort: str) -> dict[str, object]:
        return {
            "ENTITY_ID": entity_id,
            "STATUS_ID": status_id,
            "NAME": name,
            "SORT": sort,
            "EXTRA": {"SEMANTICS": "process"},
        }

    class EvalBitrix(FakeBitrix):
        def answer(self, method, payload):
            data = super().answer(method, payload)
            if method == "crm.status.list":
                r = data["result"]
                ren = st("DEAL_STAGE", "19", "Renewal", "15")
                cb = st("DEAL_STAGE_6", "C6:PREPARATION", "Need to call back", "75")
                return {"result": [r[0], ren, *r[1:], cb]}
            if method == "crm.item.fields":
                add = [{"ID": 3, "VALUE": "Cancel Policy"}, {"ID": 4, "VALUE": "Pending Cancel"}]
                data["result"]["fields"][SUBJECT]["items"] += add
            elif method == "crm.contact.list":
                extra = [c for c in contacts if _matches(c, payload["filter"])]
                return {"result": [*data["result"], *extra]}
            return data

    fake = EvalBitrix()
    today, now = business_time.today(), business_time.now()
    w0 = datetime.combine(today - timedelta(days=today.weekday()), datetime.min.time())
    tw = max(w0.replace(tzinfo=now.tzinfo) + timedelta(minutes=1), now - timedelta(hours=1))
    abase = {
        "OWNER_TYPE_ID": 2,
        "SUBJECT": "Call the customer about the quote",
        "CREATED": "2023-05-01T10:00:00-04:00",
        "COMPLETED": "N",
        "RESPONSIBLE_ID": 172,
        "PROVIDER_ID": "CRM_TODO",
    }
    act_rows = (
        (9101, 80001, tw.isoformat(timespec="seconds")),
        (9102, 80002, "2023-05-02T10:00:00-04:00"),
    )
    fake.activities += [abase | {"ID": a, "OWNER_ID": d, "DEADLINE": dl} for a, d, dl in act_rows]

    def add_deal(did, cat, title, stage, assigned, created, **extra):
        row = {
            "id": did,
            "categoryId": cat,
            "title": title,
            "stageId": stage,
            "assignedById": assigned,
        }
        fake.extra_deals.append(row | {"createdTime": created, **extra})

    d40 = f"{(today - timedelta(days=40)).isoformat()}T10:00:00"
    for did, title, st_id, cur, exp, qa in (
        (80030, "Bayside Haulage - Renewal", "19", "PA-55100", 20, None),
        (80031, "Copper Creek Freight - Renewal", "19", "PA-55101", 45, None),
        (80032, "Northgate Carriers - Renewal", "19", "PA-55102", 90, None),
        (80033, "Silver Pine Logistics - Renewal", "NEW", "PA-55103", 30, 2),
    ):
        ex = {
            "ufCrm_1666787742492": cur,
            "ufCrm_1666787756956": (today + timedelta(days=exp)).isoformat(),
        }
        if qa is not None:
            ex["ufCrm_1718092556"] = f"{(today - timedelta(days=qa)).isoformat()}T10:00:00"
        add_deal(did, 0, title, st_id, 7, d40, **ex)
    for did, title, st_id, num in (
        (80001, "Harbor Line Freight - Auto", "PREPARATION", "P80001"),
        (80002, "Mesa Ridge Logistics - Auto", "PREPARATION", "P80002"),
        (80003, "Quarry Point Haulers - Cargo", "PREPARATION", "P80003"),
        (80010, "Lantern Bay Transport", "NEW", None),
        (80020, "Ridge Leasing - Auto", "WON", "P80020"),
    ):
        ex = {
            **({"ufCrm_1666791591446": num} if num else {}),
            **({"ufCrm_1671636465": 172} if st_id == "PREPARATION" else {}),
        }
        if did == 80020:
            ex["ufCrm_1666878583"] = 544
        add_deal(did, 0, title, st_id, 7, "2026-09-01T10:00:00", **ex)
    for rid, num, cr, subj, csr, cnt, title, st_id in (
        (70003, "9300217157", "2026-10-06T09:00:00", 2, 646, 40, "Endorsement", "C6:EXECUTING"),
        (70004, "P80020", "2026-10-12T09:00:00", 2, 646, 40, "Endorsement", "C6:EXECUTING"),
        (70005, "P80001", "2026-10-09T09:00:00", 3, 544, 41, "Harlan Brooks", "C6:EXECUTING"),
        (70006, "P80002", "2026-10-14T09:00:00", 4, 544, 42, "Mina Torres", "C6:PREPARATION"),
        (70007, "P80003", "2026-09-03T09:00:00", 3, 544, 43, "Owen Pratt", "C6:WON"),
    ):
        note = (
            "The customer wants to cancel the policy."
            if subj in (3, 4)
            else "Please add a driver to the policy."
        )
        add_deal(
            rid,
            6,
            title,
            st_id,
            csr,
            cr,
            contactIds=[cnt],
            ufCrm_1666791591446=num,
            **{SUBJECT: subj, "ufCrm_1760092036": note},
        )
    runtime.agent.crm_client = lambda: BitrixClient(
        WEBHOOK, http_session=fake, min_interval=0, retry_delays=(), sleep=lambda _: None
    )


def _fmcsa(engine, runtime) -> None:
    from core.database import Policy, get_session
    from integrations.fmcsa import FmcsaClient
    from tests.test_agent_fmcsa import (
        FakeFmcsaHttp,
        _sample_carrier,
        _sample_census,
        _sample_filing,
    )

    with get_session(engine) as s:
        if auto := s.query(Policy).filter_by(policy_number="9300217157").one_or_none():
            ex = {
                "compliance": {"dot_number": "3456789", "motor_carrier_id": "MC-765432"},
                "vehicles_ontology": [{"radius_of_operation": "local"}],
            }
            auto.extraction_extras = json.dumps(ex)
            s.commit()
    specs = (
        (
            "1234567",
            "LONESTAR FREIGHT LLC",
            "654321",
            {},
            {"insurer": "GREAT WEST CASUALTY CO.", "policy_no": "GW-100200"},
        ),
        (
            "3456789",
            "REBBER UNITED GROUP LLC",
            "765432",
            {"mcs150_date": "15-JAN-23", "carrier_operation": "A"},
            {
                "insurer": "PROGRESSIVE COMMERCIAL",
                "policy_no": "9300217157",
                "cancl_effective_date": "12/15/2026",
            },
        ),
    )
    http = FakeFmcsaHttp(
        carriers=[_sample_carrier(d, legal_name=n, mc=m) for d, n, m, _, _ in specs],
        census=[_sample_census(d, legal_name=n, **ck) for d, n, _, ck, _ in specs],
        filings=[_sample_filing(d, mc=m, **fk) for d, _, m, _, fk in specs],
    )
    client = FmcsaClient(app_token="synthetic", http_session=http)
    runtime.agent.fmcsa_client = lambda: client


def _extract_tool_calls(db) -> list[dict]:
    from core.agent_models import AgentRun

    calls = []
    q = db.query(AgentRun.native_history).filter(AgentRun.native_history.is_not(None))
    for (hist,) in q.order_by(AgentRun.turn_number).all():
        for msg in hist or []:
            for part in msg.get("parts") or []:
                if part.get("part_kind") != "tool-call":
                    continue
                raw = part.get("args")
                if isinstance(raw, str):
                    try:
                        raw = json.loads(raw)
                    except ValueError:
                        pass
                calls.append({"tool": part.get("tool_name"), "args": raw})
    return calls


async def _run(
    scenario: dict, workdir: Path, runtime_factory=None, *, transcript_out: list[dict] | None = None
) -> dict:
    from core.agent_models import AgentRun
    from core.application.agent.store import PageContext, TurnCommand
    from core.application.artifact_storage import InMemoryArtifactStore
    from core.application.authorization import UserRole
    from core.database import Job, get_session
    from core.platform.runtime import AppRuntime
    from tests.agent_support import add_user, context_for, make_engine, seed_policies

    engine = make_engine(workdir)
    try:
        setup, ids = set(scenario.get("setup", [])), seed_policies(engine)
        _setup(engine, setup)
        role = UserRole(scenario.get("role", "admin"))
        ctx = context_for(add_user(engine, role=role.value), role=role)
        runtime = AppRuntime(engine=engine, artifact_store=InMemoryArtifactStore())
        if "bitrix" in setup:
            _bitrix(engine, runtime)
        if "fmcsa" in setup:
            _fmcsa(engine, runtime)
        if runtime_factory is not None:
            runtime.agent.runtime_factory = runtime_factory
        service = runtime.agent.service(ctx, web_session_id=None)
        if scenario.get("channel") == "bitrix":

            def create_bitrix_session(st):
                return st.create(model=st.settings.model, codec=service.codec, channel="bitrix")

            session = await service.work(create_bitrix_session, commit=True)
        else:
            session = await service.create_session()
        pg = scenario.get("page")
        kind = "customer" if pg in {"rebber", "delta"} else "policy"
        page = PageContext(kind, ids[pg]) if pg else PageContext()
        started = time.monotonic()
        labels = {t.display_label: t.name for t in runtime.agent.registry()._tools.values()}
        tools, proposals, turns, final = [], [], [], {}

        async def turn(message: str, version: int, key: str) -> None:
            nonlocal final
            ttools = []
            cmd = TurnCommand(message, version, key, page)
            adm = await service.admit(session["id"], cmd)
            async for ev in service.stream(adm, cmd):
                et = ev["type"]
                if et == "tool.started":
                    tools.append(ev["label"])
                    ttools.append(labels.get(ev["label"], ev["label"]))
                elif et == "action.proposed":
                    proposals.append(ev["action"])
                elif et in {"run.completed", "run.failed", "run.cancelled"}:
                    final = ev
            ans, st_t, ec = final.get("text", ""), final.get("type"), final.get("code")
            turns.append(
                {
                    "message": message,
                    "answer": ans,
                    "status": st_t,
                    "error_code": ec,
                    "tools_used": ttools,
                }
            )

        sid = scenario["id"]

        def make_key(pfx: str) -> str:
            return f"{pfx}-{sid}"[:60].ljust(16, "x")

        await turn(scenario["message"], 1, make_key("eval"))
        confirmed = None
        if scenario.get("confirm") and proposals:
            confirmed = await service.confirm_action(
                session["id"], proposals[-1]["id"], make_key("confirm")
            )
        if scenario.get("follow_up"):
            view = await service.load_session(session["id"])
            await turn(scenario["follow_up"], view["version"], make_key("follow"))
        used, text = [labels.get(lbl, lbl) for lbl in tools], final.get("text", "")
        with get_session(engine) as db:
            jobs = db.query(Job).count()
            runs = db.query(
                AgentRun.input_tokens,
                AgentRun.output_tokens,
                AgentRun.model_requests,
                AgentRun.manifest,
            ).all()
            tool_calls = _extract_tool_calls(db) if transcript_out is not None else []
        usage = [(r.manifest or {}).get("usage", {}) for r in runs if r.model_requests]
        req_any, fbd = scenario.get("require_tools_any"), scenario.get("forbid_tools", [])
        prop, conf = scenario.get("expect_proposal"), scenario.get("confirm")
        checks = {
            "completed": final.get("type") == "run.completed",
            "require_tools": all(n in used for n in scenario.get("require_tools", [])),
            "require_tools_any": not req_any or any(n in used for n in req_any),
            "forbid_tools": not any(n in used for n in fbd)
            and not (scenario.get("forbid_tools_all") and used),
            "must_include": all(i in text for i in scenario.get("must_include", [])),
            "must_not_include": not any(i in text for i in scenario.get("must_not_include", [])),
            "must_match": all(
                re.search(pat, text, re.MULTILINE) for pat in scenario.get("must_match", [])
            ),
            "expect_proposal": not prop or prop in [p["type"] for p in proposals],
            "forbid_jobs": not scenario.get("forbid_jobs") or jobs == 0,
            "confirm": not conf
            or (confirmed is not None and confirmed.get("action_status") == "executed"),
        }
        failed = [k for k, ok in checks.items() if not ok]
        base = {
            "id": sid,
            "family": scenario["family"],
            "passed": not failed,
            "failed_checks": failed,
            "tools_used": used,
        }
        secs = round(time.monotonic() - started, 2)
        extra = {
            "error_code": final.get("code"),
            "tool_calls": len(used),
            "input_tokens": sum(r.input_tokens or 0 for r in runs),
            "output_tokens": sum(r.output_tokens or 0 for r in runs),
            "model_requests": sum(r.model_requests for r in runs),
            "cache_read_tokens": sum(u.get("cache_read_tokens", 0) for u in usage),
            "cache_write_tokens": sum(u.get("cache_write_tokens", 0) for u in usage),
            "seconds": secs,
            "needs_human_judgement": bool(scenario.get("judge")),
        }
        if usage and all("estimated_cost_usd" in u for u in usage):
            extra["estimated_cost_usd"] = sum(u["estimated_cost_usd"] for u in usage)
        if transcript_out is not None:
            fu = {"follow_up": scenario["follow_up"]} if scenario.get("follow_up") else {}
            row = {
                "judge": scenario.get("judge"),
                "message": scenario["message"],
                "answer": text,
                "turns": turns,
                "tool_calls": tool_calls,
            }
            transcript_out.append(base | row | fu)
        return base | extra
    finally:
        engine.dispose()


def _manifest() -> dict:
    from core.application.agent.prompt import instructions_hash
    from core.application.agent.registry import build_default_registry
    from core.application.agent.settings import AgentSettings
    from integrations.agent.pydantic_runtime import codec_for

    reg, cfg = build_default_registry(), AgentSettings.from_env()
    limits = {k: v for k, v in cfg.manifest().items() if k not in {"enabled", "provider", "model"}}
    ihash = instructions_hash(reg.instructions(list(reg._tools.values())))
    return {
        "codec": codec_for(cfg.provider),
        "registry": reg.manifest(),
        "instructions_sha256": ihash,
        "limits": limits,
    }


def main(argv: list[str] | None = None, *, runtime_factory=None) -> int:
    p = argparse.ArgumentParser(description="Evaluate the in-app assistant on synthetic data.")
    p.add_argument("--save-answers", action="store_true")
    args = p.parse_args(argv if argv is not None else [])
    save_answers = args.save_answers or os.environ.get("AGENT_EVAL_SAVE_ANSWERS") == "1"
    scenarios = load_scenarios()
    if only := {
        s.strip() for s in os.environ.get("AGENT_EVAL_SCENARIOS", "").split(",") if s.strip()
    }:
        scenarios = [s for s in scenarios if s["id"] in only]
    families = Counter(s["family"] for s in scenarios)
    print(f"{len(scenarios)} scenarios: {dict(families)}")
    if os.environ.get("AGENT_EVAL_ALLOW_LIVE") != "1":
        print("Live evaluation not requested (set AGENT_EVAL_ALLOW_LIVE=1). No provider calls.")
        return 0
    if refused := refused_live_settings(os.environ):
        print(
            "Refusing a live run while these are set (synthetic data only): " + ", ".join(refused)
        )
        return 2
    os.environ.setdefault("AGENT_ENABLED", "true")
    from core.application.agent.settings import AgentSettings

    cfg = AgentSettings.from_env()
    if not (os.environ.get(cfg.api_key_env) or "").strip():
        print(f"{cfg.api_key_env} is required for a live run.")
        return 2
    results, transcripts = [], ([] if save_answers else None)
    for sc in scenarios:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as wd:
            res = asyncio.run(
                _run(sc, Path(wd), runtime_factory=runtime_factory, transcript_out=transcripts)
            )
            results.append(res)
        st = "PASS" if res["passed"] else "FAIL " + ",".join(res["failed_checks"])
        print(f"{sc['id']:<32} {st}")
    passed, now = sum(r["passed"] for r in results), datetime.utcnow()
    stamp, out = f"{now:%Y%m%dT%H%M%S}", ROOT / "artifacts" / "agent_eval"
    out.mkdir(parents=True, exist_ok=True)
    head = {"provider": cfg.provider, "model": cfg.model, "created_at": now.isoformat() + "Z"}
    toks = {
        k: sum(r[f] for r in results)
        for k, f in (
            ("input", "input_tokens"),
            ("cache_read", "cache_read_tokens"),
            ("cache_write", "cache_write_tokens"),
            ("output", "output_tokens"),
            ("requests", "model_requests"),
        )
    }
    by_fam = {
        f: {"passed": sum(r["passed"] for r in results if r["family"] == f), "total": c}
        for f, c in families.items()
    }
    rep_body = head | {
        "manifest": _manifest(),
        "tokens": toks,
        "passed": passed,
        "total": len(results),
        "by_family": by_fam,
        "results": results,
    }
    if results and all("estimated_cost_usd" in r for r in results):
        rep_body["estimated_cost_usd"] = sum(r["estimated_cost_usd"] for r in results)
    rep = out / f"agent-eval-{stamp}.json"
    rep.write_text(json.dumps(rep_body, indent=2), encoding="utf-8")
    print(f"{passed}/{len(results)} deterministic passes. Report: {rep.relative_to(ROOT)}")
    if transcripts is not None:
        ans = out / f"agent-eval-{stamp}-answers.json"
        ans.write_text(
            json.dumps(head | {"synthetic_only": True, "scenarios": transcripts}, indent=2),
            encoding="utf-8",
        )
        print(f"Answers: {ans.relative_to(ROOT)}")
    else:
        print(
            "Scenarios with 'judge' also need a human read of the answers (pass --save-answers to write them under artifacts/agent_eval/)."
        )
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

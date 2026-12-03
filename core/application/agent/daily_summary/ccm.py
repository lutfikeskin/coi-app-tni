"""The CCM report: each CCM's work from the teams' sheets and from Bitrix.

A CCM is also the Bitrix sales manager (a deal's Responsible), so the report
has two halves, matched by person only where each source names them:

- the teams' sheets (BigQuery): intakes and sales on the summarized days and
  month to date, the month's conversion (sales / intakes) and intake sources;
- Bitrix, live: the open deals each sales manager holds, by stage, and how many
  have not changed in a week; overdue follow-up activities; and deals with a
  quote date still in a stage before Quoted.

The Bitrix half reuses the assistant's own counts (``crm_deal_counts``,
``crm_open_activities``), so the report and an answer to "how many..." agree.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from core import business_time
from core.application.agent.contracts import RemoteStep, ToolCall
from core.application.agent.features.bitrix import (
    PORTAL_ZONE,
    DealCountsInput,
    OpenActivitiesInput,
    _batch_all,
    _batch_command,
    _general_stages,
    _people,
    crm_deal_counts,
    crm_open_activities,
)
from integrations.bigquery import BigQueryError
from integrations.bitrix.client import (
    DEAL_ENTITY_TYPE_ID,
    GENERAL_CATEGORY_ID,
    SALES_MANAGER_FIELD,
    BitrixApiError,
    BitrixClient,
)

# An open deal not changed in Bitrix for this many days is idle (as crm_deal_counts'
# inactive_days counts it).
STALE_DAYS = 7
# Open stages that park a deal rather than work it, left out of the pipeline: in Oct
# 2026 they held about 23,600 of the 24,150 open General deals.
PARKED_STAGES = ("not interested for now", "expired & archived")
# Active open deals read per report (about 560 in Oct 2026), 50 to a page.
PIPELINE_LIMIT = 2000
PAGE = 50
SOURCES_SHOWN = 3
# Sales managers listed one by one in the card; the rest are summed.
PEOPLE_SHOWN = 12
_IDENTIFIER = re.compile(r"^[A-Za-z0-9_-]+$")

CCM_INTAKES_SQL = """
SELECT ccm, source_group, intake_date BETWEEN @day_from AND @day_to AS on_days,
  intake_date >= @month_from AS in_month, COUNT(*) AS n
FROM `{project}.{dataset}.v_intakes_clean`
WHERE intake_date BETWEEN @start AND @day_to
GROUP BY ccm, source_group, on_days, in_month
"""
CCM_SALES_SQL = """
SELECT ccm, sale_date BETWEEN @day_from AND @day_to AS on_days,
  sale_date >= @month_from AS in_month, COUNT(*) AS n, SUM(premium_price) AS premium
FROM `{project}.{dataset}.v_sales_clean`
WHERE sale_date BETWEEN @start AND @day_to
GROUP BY ccm, on_days, in_month
"""


def _percent(part: int, whole: int) -> int | None:
    return round(100 * part / whole) if whole else None


def ccm_sheets(client: Any, project: str, dataset: str, first: date, last: date) -> dict:
    """Intakes, sales and premium per CCM on the days and month to date, and sources."""

    if not (_IDENTIFIER.match(project) and _IDENTIFIER.match(dataset)):
        raise BigQueryError("The BigQuery project or dataset name is not valid.")
    month_from = last.replace(day=1)
    params = {
        "day_from": first,
        "day_to": last,
        "month_from": month_from,
        # A range across a month's start still counts its first days.
        "start": min(first, month_from),
    }
    where = {"project": project, "dataset": dataset}
    rows: dict[str, Counter] = defaultdict(Counter)
    premium: dict[str, dict[str, Decimal]] = defaultdict(
        lambda: {"days": Decimal(0), "month": Decimal(0)}
    )
    sources: dict[str, Counter] = defaultdict(Counter)
    for row in client.query(CCM_INTAKES_SQL.format(**where), params):
        name, n = row["ccm"] or "Unknown", int(row["n"])
        if row["on_days"]:
            rows[name]["intakes"] += n
        if row["in_month"]:
            rows[name]["intakes_month"] += n
            sources[name][row["source_group"] or "Unknown"] += n
    for row in client.query(CCM_SALES_SQL.format(**where), params):
        name, n, amount = row["ccm"] or "Unknown", int(row["n"]), row["premium"] or Decimal(0)
        if row["on_days"]:
            rows[name]["sales"] += n
            premium[name]["days"] += amount
        if row["in_month"]:
            rows[name]["sales_month"] += n
            premium[name]["month"] += amount

    def line(name: str) -> dict[str, Any]:
        counts = rows[name]
        return {
            "name": name,
            "intakes": counts["intakes"],
            "intakes_month": counts["intakes_month"],
            "sales": counts["sales"],
            "premium": premium[name]["days"],
            "sales_month": counts["sales_month"],
            "premium_month": premium[name]["month"],
            "conversion": _percent(counts["sales_month"], counts["intakes_month"]),
            "sources": [
                {"name": source, "count": n}
                for source, n in sorted(sources[name].items(), key=lambda p: (-p[1], p[0]))[
                    :SOURCES_SHOWN
                ]
            ],
        }

    people = sorted(
        (line(name) for name in rows),
        key=lambda row: (-row["intakes_month"], -row["sales_month"], row["name"]),
    )
    totals = {
        key: sum((row[key] for row in people), Decimal(0) if "premium" in key else 0)
        for key in ("intakes", "intakes_month", "sales", "premium", "sales_month", "premium_month")
    }
    totals["conversion"] = _percent(totals["sales_month"], totals["intakes_month"])
    return {"month_from": month_from.isoformat(), "totals": totals, "by_ccm": people}


def _pipeline_command(stage_ids: list[str], start: int = 0) -> str:
    return _batch_command(
        "crm.item.list",
        {
            "entityTypeId": DEAL_ENTITY_TYPE_ID,
            "select": ["id", "stageId", SALES_MANAGER_FIELD, "updatedTime"],
            "filter": {"categoryId": GENERAL_CATEGORY_ID, "@stageId": stage_ids},
            "order": {"id": "ASC"},
            "start": start,
        },
    )


def _items(found: dict[str, Any], key: str) -> list[dict[str, Any]]:
    page = found["result"].get(key)
    items = page.get("items") if isinstance(page, dict) else page
    return list(items) if isinstance(items, list) else []


def person_label(names: dict[str, str], raw: Any) -> str | None:
    """Display name for a Bitrix user id, ``User #<id>`` when lookup failed, None if unassigned."""

    uid = str(raw or "").strip()
    if not uid.isdigit() or uid == "0":
        return None
    return names.get(uid) or f"User #{uid}"


def _changed_on(value: Any) -> date | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=PORTAL_ZONE)
    return business_time.eastern_date(moment)


def ccm_pipeline(client: BitrixClient, today: date) -> dict[str, Any]:
    """The open General deals each sales manager holds now, by stage, and the idle ones."""

    stages = [
        stage
        for stage in _general_stages(client)
        if stage["semantics"] == "process" and stage["name"].strip().casefold() not in PARKED_STAGES
    ]
    if not stages:
        raise BitrixApiError("Bitrix did not list the General pipeline stages.")
    stage_ids = [stage["id"] for stage in stages]
    first = _batch_all(client, {"open": _pipeline_command(stage_ids)})
    if first["failed"]:
        raise BitrixApiError("Bitrix refused the open deals.")
    items = _items(first, "open")
    total = first["total"].get("open") or len(items)
    pages = {
        f"open@{start}": _pipeline_command(stage_ids, start)
        for start in range(PAGE, min(total, PIPELINE_LIMIT), PAGE)
    }
    if pages:
        found = _batch_all(client, pages)
        if found["failed"]:
            raise BitrixApiError("Bitrix refused the open deals.")
        for key in pages:
            items += _items(found, key)
    names = _people(client, [item.get(SALES_MANAGER_FIELD) for item in items])
    stage_names = {stage["id"]: stage["name"] or stage["id"] for stage in stages}
    idle_before = today - timedelta(days=STALE_DAYS)
    by_stage: Counter = Counter()
    by_person: dict[str, Counter] = defaultdict(Counter)
    idle: Counter = Counter()
    for item in items:
        name = person_label(names, item.get(SALES_MANAGER_FIELD)) or "Unassigned"
        stage = stage_names.get(str(item.get("stageId")), str(item.get("stageId")))
        by_stage[stage] += 1
        by_person[name][stage] += 1
        changed = _changed_on(item.get("updatedTime"))
        idle[name] += changed is not None and changed < idle_before
    order = list(stage_names.values())
    return {
        "total": total,
        "idle": sum(idle.values()),
        "idle_days": STALE_DAYS,
        "by_stage": [{"name": name, "count": by_stage[name]} for name in order if by_stage[name]],
        "by_person": sorted(
            (
                {
                    "name": name,
                    "count": sum(counts.values()),
                    "idle": idle[name],
                    "stages": [
                        {"name": stage, "count": counts[stage]} for stage in order if counts[stage]
                    ],
                }
                for name, counts in by_person.items()
            ),
            key=lambda row: (-row["count"], row["name"]),
        ),
        "parked_left_out": [stage for stage in PARKED_STAGES],
        "incomplete": total > PIPELINE_LIMIT,
    }


def ccm_steps(call: ToolCall) -> tuple[RemoteStep, RemoteStep]:
    """The two counts read through the assistant's own tools; built while the database
    session is open, run later with the Bitrix calls."""

    quoted = crm_deal_counts(call, DealCountsInput(quoted_not_moved=True, group_by="sales_manager"))
    overdue = crm_open_activities(
        call, OpenActivitiesInput(overdue_only=True, by_responsible=True, limit=1)
    )
    return quoted, overdue


def _people_rows(rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    return [
        {"name": row.get(key) or "Other", "count": row["count"]} for row in rows if row.get("count")
    ]


def ccm_quoted(step: RemoteStep) -> dict[str, Any]:
    data = step.run().data
    return {
        "total": data.get("total"),
        "by_person": _people_rows(data.get("groups") or [], "sales_manager"),
    }


def ccm_overdue(step: RemoteStep) -> dict[str, Any]:
    data = step.run().data
    return {
        "total": data.get("total"),
        "by_person": _people_rows(data.get("by_responsible") or [], "responsible"),
    }


# The card -----------------------------------------------------------------------


def _money(value: Any) -> str:
    return f"${Decimal(value or 0):,.0f}"


def _joined(rows: list[dict[str, Any]], limit: int = 12) -> str:
    shown = [f"{row['name']} {row['count']}" for row in rows[:limit]]
    if len(rows) > limit:
        shown.append(f"{len(rows) - limit} more")
    return ", ".join(shown)


def ccm_lines(ccm: dict[str, Any], days: str, one_day: bool) -> list[str]:
    """The CCM report's card sections, in the chat clients' Markdown subset."""

    out: list[str] = []
    on = "on the day" if one_day else f"on {days}"
    sheets = ccm.get("sheets") or {}
    if "totals" not in sheets:
        out += [f"**From the teams' sheets:** not available. {sheets.get('unavailable')}", ""]
    else:
        totals = sheets["totals"]
        month = date.fromisoformat(sheets["month_from"]).strftime("%B")
        conversion = totals["conversion"]
        out.append(f"**From the teams' sheets** ({month} to date)")
        out.append(f"- Intakes: {totals['intakes']} {on}, {totals['intakes_month']} this month")
        out.append(
            f"- Sales: {totals['sales']} ({_money(totals['premium'])}) {on}, "
            f"{totals['sales_month']} ({_money(totals['premium_month'])}) this month"
            + (f", conversion {conversion}%" if conversion is not None else "")
        )
        if sheets["by_ccm"]:
            out.append(f"Per CCM: intakes {on} / this month; sales and conversion this month")
        for row in sheets["by_ccm"]:
            sales = f"sales {row['sales_month']}"
            if row["sales_month"]:
                sales += f" ({_money(row['premium_month'])})"
            parts = [f"intakes {row['intakes']} / {row['intakes_month']}", sales]
            if row["conversion"] is not None:
                parts.append(f"conversion {row['conversion']}%")
            if row["sources"]:
                parts.append(f"sources {_joined(row['sources'])}")
            out.append(f"- {row['name']}: " + ", ".join(parts))
        out.append("")

    out.append("**Bitrix now, as sales manager**")
    pipeline = ccm.get("pipeline") or {}
    if "total" in pipeline:
        out.append(
            f"- Open deals: {pipeline['total']}, {pipeline['idle']} unchanged for "
            f"{pipeline['idle_days']}+ days ({_joined(pipeline['by_stage'])})"
        )
        people = pipeline["by_person"]
        for row in people[:PEOPLE_SHOWN]:
            idle = f", {row['idle']} idle" if row["idle"] else ""
            out.append(f"- {row['name']} {row['count']}{idle}: {_joined(row['stages'])}")
        if len(people) > PEOPLE_SHOWN:
            rest = people[PEOPLE_SHOWN:]
            out.append(
                f"- {len(rest)} more people: {sum(row['count'] for row in rest)} deals, "
                f"{sum(row['idle'] for row in rest)} idle"
            )
    else:
        out.append(f"- Open deals: not available. {pipeline.get('unavailable')}")
    for key, label in (
        ("follow_ups", "Overdue follow-ups"),
        ("quoted_not_moved", "Quote date set, not moved to Quoted"),
    ):
        part = ccm.get(key) or {}
        if "total" in part:
            people = _joined(part["by_person"])
            total = "unknown" if part["total"] is None else part["total"]
            out.append(f"- {label}: {total}" + (f" ({people})" if people else ""))
        else:
            out.append(f"- {label}: not available. {part.get('unavailable')}")
    out.append("")
    return out

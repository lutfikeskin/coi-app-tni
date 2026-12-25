"""The daily summary tool: sheets from a fake BigQuery, Bitrix from the fake portal."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pymupdf
import pytest

from core import business_time
from core.application.agent.daily_summary import feature as ds
from core.application.agent.daily_summary.report import render_pdf, render_png
from core.application.agent.skills import skill_catalog_text
from core.application.bitrix_bot.formatting import linked_card
from core.application.errors import ResourceNotFoundError
from core.database import DocumentIssuance, Policy, PolicyRelationship
from core.platform.unit_of_work import UnitOfWork
from integrations.bigquery import BigQueryClient, BigQueryError, load_credentials
from integrations.bigquery.client import SCOPES
from integrations.bitrix.client import QUOTED_AT_FIELD
from tests import test_agent_bitrix
from tests.test_agent_bitrix import FakeBitrix, execute

# The Bitrix tools' world: SQLite data and the fake portal.
bitrix_world = test_agent_bitrix.world

DAY = "2026-10-23"
AGENT = "ufCrm_1671636465"
SUBJECT = "ufCrm_1760091956"
# Deals on the fake portal for Fri Oct 23, stored the way the production portal stores them.
DEALS = [
    {
        "id": 200001,
        "categoryId": 0,
        "title": "Quoted On The Day",
        "stageId": "18",
        "assignedById": 7,
        AGENT: 172,
        QUOTED_AT_FIELD: "2026-10-23T00:00:00+03:00",
    },
    {
        "id": 200002,
        "categoryId": 0,
        "title": "Quoted The Day Before",
        "stageId": "18",
        AGENT: 172,
        QUOTED_AT_FIELD: "2026-10-22T00:00:00+03:00",
    },
    {
        # Moved to Quoted that day, its quote date never set.
        "id": 200003,
        "categoryId": 0,
        "title": "Moved To Quoted",
        "stageId": "18",
        AGENT: 646,
    },
    {
        "id": 200004,
        "categoryId": 0,
        "title": "Canceled Customer",
        "stageId": "LOSE",
        "assignedById": 544,
    },
    {
        "id": 200005,
        "categoryId": 0,
        "title": "Rejected Customer",
        "stageId": "JUNK",
        "assignedById": 646,
    },
    {
        # Moved to Canceled that day, then back: not a cancellation.
        "id": 200006,
        "categoryId": 0,
        "title": "Cancel Undone",
        "stageId": "NEW",
        "assignedById": 7,
    },
    # Customer Service requests closed that day.
    {
        "id": 70011,
        "categoryId": 6,
        "title": "Completed Request",
        "stageId": "C6:WON",
        "assignedById": 646,
        SUBJECT: 2,
        "createdTime": "2026-10-20T09:00:00",
    },
    {
        "id": 70012,
        "categoryId": 6,
        "title": "Failed Request",
        "stageId": "C6:LOSE",
        "assignedById": 544,
        SUBJECT: 1,
        "createdTime": "2026-10-20T09:00:00",
    },
    # Requests open on Monday morning, Oct 26 (NOW), opened outside the summarized week.
    {
        "id": 70021,
        "categoryId": 6,
        "title": "Waiting Request",
        "stageId": "C6:EXECUTING",
        "assignedById": 544,
        "createdTime": "2026-10-16T10:00:00",  # 6 working days
    },
    {
        "id": 70022,
        "categoryId": 6,
        "title": "Weekend Request",
        "stageId": "C6:EXECUTING",
        "assignedById": 646,
        "createdTime": "2026-10-24T10:00:00",  # Saturday: 1 working day
    },
    {
        "id": 70023,
        "categoryId": 6,
        "title": "Unassigned Request",
        "stageId": "C6:EXECUTING",
        "createdTime": "2026-10-25T10:00:00",
    },
]
# The summary runs on Monday morning, US Eastern: open requests and renewals are as of now.
NOW = datetime(2026, 10, 26, 9, 0, tzinfo=business_time.EASTERN)
# Moves on Fri Oct 23, US Eastern, as stage history records them.
MOVES = [
    (50, 200003, "18", "2026-10-23T10:00:00-04:00"),
    (51, 200004, "LOSE", "2026-10-23T11:00:00-04:00"),
    (52, 200006, "LOSE", "2026-10-23T12:00:00-04:00"),
    (53, 200005, "JUNK", "2026-10-23T13:00:00-04:00"),
    (54, 70011, "C6:WON", "2026-10-23T14:00:00-04:00"),
    (55, 70012, "C6:LOSE", "2026-10-23T15:00:00-04:00"),
]


class FakeFunnel:
    """Answers the summary's three queries with rows like the BigQuery views give."""

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.params: list[dict] = []

    def query(self, sql, params=None):
        if self.fail:
            raise BigQueryError("BigQuery did not answer.")
        self.params.append(params)
        if "in_month" in sql and "v_intakes_clean" in sql:
            # The CCM report: the summarized day, and the rest of the month.
            return [
                {"ccm": "Keily", "source_group": "Expedite", "on_days": True, "in_month": True,
                 "n": 1},
                {"ccm": "Riley", "source_group": "Recommendation", "on_days": True,
                 "in_month": True, "n": 1},
                {"ccm": "Amir", "source_group": "Fleet", "on_days": True, "in_month": True,
                 "n": 1},
                {"ccm": "Keily", "source_group": "Expedite", "on_days": False, "in_month": True,
                 "n": 9},
                {"ccm": "Keily", "source_group": "Fleet", "on_days": False, "in_month": True,
                 "n": 4},
                {"ccm": "Riley", "source_group": "Fleet", "on_days": False, "in_month": True,
                 "n": 3},
            ]  # fmt: skip
        if "in_month" in sql and "v_sales_clean" in sql:
            return [
                {"ccm": "Jennie", "on_days": True, "in_month": True, "n": 1,
                 "premium": Decimal(6841)},
                {"ccm": "Keily", "on_days": False, "in_month": True, "n": 3,
                 "premium": Decimal(15000)},
                {"ccm": "Jennie", "on_days": False, "in_month": True, "n": 2,
                 "premium": Decimal(9000)},
            ]  # fmt: skip
        if "UNION ALL" in sql:
            # The 7-day window: per day and CCM, intakes then sales.
            return [
                {"kind": "intake", "day": date(2026, 10, 22), "ccm": "Keily", "n": 4,
                 "premium": None},
                {"kind": "intake", "day": date(2026, 10, 23), "ccm": "Keily", "n": 1,
                 "premium": None},
                {"kind": "intake", "day": date(2026, 10, 23), "ccm": "Riley", "n": 2,
                 "premium": None},
                {"kind": "sale", "day": date(2026, 10, 22), "ccm": "Jennie", "n": 2,
                 "premium": Decimal(9000)},
                {"kind": "sale", "day": date(2026, 10, 23), "ccm": "Jennie", "n": 1,
                 "premium": Decimal(6841)},
            ]  # fmt: skip
        if "v_intakes_clean" in sql:
            return [
                {"team": "Anwar", "ccm": "Keily", "source_group": "Expedite",
                 "returning_customer": False, "n": 1},
                {"team": "Ayaz", "ccm": "Riley", "source_group": "Recommendation",
                 "returning_customer": False, "n": 1},
                {"team": "Ayaz", "ccm": "Amir", "source_group": "Fleet",
                 "returning_customer": True, "n": 1},
            ]  # fmt: skip
        if "v_sales_clean" in sql:
            return [
                {"team": "Anwar", "ccm": "Jennie", "carrier": "Amwins",
                 "product_group": "Commercial", "canceled": False, "n": 1,
                 "premium": Decimal(6841)},
            ]  # fmt: skip
        return [{"copied_ms": 1792888929883}]


def stock_portal(runtime, fake, monkeypatch) -> FakeFunnel:
    """Oct 23's deals on the fake portal, and the sheets connected to a fake BigQuery."""

    fake.extra_deals = [dict(deal) for deal in DEALS]
    fake.stage_history += [
        {"ID": n, "OWNER_ID": deal, "STAGE_ID": stage, "CREATED_TIME": moved}
        for n, deal, stage, moved in MOVES
    ]
    monkeypatch.setattr(
        test_agent_bitrix,
        "STAGES",
        [*test_agent_bitrix.STAGES, ("DEAL_STAGE_6", "C6:LOSE", "Fail", "failure")],
    )
    answer = FakeBitrix.answer

    def with_profile(self, method, payload):
        if method == "profile":
            return {"result": {"ID": "1", "TIME_ZONE": "America/New_York"}}
        return answer(self, method, payload)

    monkeypatch.setattr(FakeBitrix, "answer", with_profile)
    monkeypatch.setattr(ds, "_ZONES", {})
    funnel = FakeFunnel()
    monkeypatch.setattr(ds, "funnel_client", lambda settings: funnel)
    monkeypatch.setenv("LEAD_FUNNEL_BIGQUERY_PROJECT", "lead-funnel-tni")
    return funnel


@pytest.fixture
def day(bitrix_world, monkeypatch):
    engine, ids, _, runtime, fake = bitrix_world
    funnel = stock_portal(runtime, fake, monkeypatch)
    monkeypatch.setattr(business_time, "now", lambda: NOW)
    with UnitOfWork(engine) as uow:
        # Renewals from Mon Oct 26: one to do this week, one with its renewal recorded,
        # one to do within 30 days.
        auto, cargo, other = (uow.session.get(Policy, ids[k]) for k in ("auto", "cargo", "other"))
        auto.expiration_date, auto.bitrix_responsible_agent_name = date(2026, 10, 29), "Robin Hale"
        other.expiration_date = date(2026, 11, 1)
        cargo.expiration_date = date(2026, 11, 15)
        uow.session.add(
            PolicyRelationship(
                policy_id=cargo.id, related_policy_id=other.id, relationship_type="renewal"
            )
        )
        for issued_at, tenant in (
            (datetime(2026, 10, 23, 14, 0), 1),  # 10 AM Eastern: counted
            (datetime(2026, 10, 24, 3, 30), 1),  # 11:30 PM Eastern on the 23rd: counted
            (datetime(2026, 10, 24, 5, 0), 1),  # 1 AM Eastern on the 24th: not
            (datetime(2026, 10, 23, 14, 0), 2),  # another tenant: not
        ):
            uow.session.add(
                DocumentIssuance(
                    tenant_id=tenant,
                    issued_at=issued_at,
                    holder_name="Holder",
                    holder_name_key="holder",
                    delivery_channel="single_pdf",
                )
            )
        uow.commit()
    return bitrix_world, fake, funnel


def test_a_day_counts_the_sheets_and_bitrix_and_formats_one_card(day):
    world, _, funnel = day
    outcome = execute(world, "daily_summary", {"day_from": DAY})
    assert outcome.status == "ok", outcome.envelope
    data = outcome.envelope["data"]

    assert data["intakes"]["total"] == 3
    assert data["intakes"]["returning"] == 1
    assert data["sales"]["total"] == 1
    assert funnel.params[0] == {"day_from": date(2026, 10, 23), "day_to": date(2026, 10, 23)}
    # Moved to Quoted that day, and a quote date with no move; not the day before.
    assert [d["deal_id"] for d in data["quoted"]["deals"]] == [200003, 200001]
    assert data["quoted"]["total"] == 2
    # Still canceled: the cancellation undone the same day does not count.
    assert [d["deal_id"] for d in data["canceled"]["deals"]] == [200004]
    assert [d["deal_id"] for d in data["rejected"]["deals"]] == [200005]
    requests = data["service_requests"]
    assert requests["closed"] == 2
    assert requests["closed_by_result"] == [
        {"name": "failed", "count": 1},
        {"name": "succeeded", "count": 1},
    ]
    # Who closed them, succeeded and failed: most first, then by name. Opened Tue 2 AM
    # and closed Fri afternoon, Eastern: 84 and 85 hours.
    assert requests["closed_by_responsible"] == [
        {"name": "Dana Wells", "count": 1, "succeeded": 1, "failed": 0, "median_hours": 84.0},
        {"name": "Roberta Nash", "count": 1, "succeeded": 0, "failed": 1, "median_hours": 85.0},
    ]
    assert requests["median_hours_to_close"] == 84.5
    assert requests["failed"] == [
        {
            "request_id": 70012,
            "title": "Failed Request",
            "subject": "Request documents",
            "responsible": "Roberta Nash",
        }
    ]
    assert data["certificates_issued"] == 2

    assert "card" not in data
    card = ds.format_card(data)
    assert card.startswith("**Daily summary: Fri, Oct 23, 2026**")
    assert "**Intakes: 3** (Ayaz 2, Anwar 1)" in card
    assert "- New 2, returning 1" in card
    assert "**Sales: 1** · $6,841 premium" in card
    assert "- By CCM: Jennie 1 ($6,841)" in card
    assert "- Quoted On The Day #200001 (Robin Hale)" in card
    assert "- Canceled Customer #200004 (Roberta Nash)" in card
    assert "**COIs issued: 2**" in card
    assert "Sheets as of Oct 24, 8:42 PM ET." in card
    assert "- Closed: 2 (failed 1, succeeded 1)" in card
    assert "- Median time to close: 3.5 days (weekends left out)" in card
    assert (
        "- By responsible: Dana Wells 1 (median 3.5 days), "
        "Roberta Nash 1 (1 failed, median 3.5 days)"
    ) in card
    assert "- Failed: Failed Request #70012, Request documents (Roberta Nash)" in card
    linked = {e["id"] for e in outcome.envelope["evidence"] if e["kind"] == "crm_deal"}
    # The deals in the lists, and the deal of the renewal due this week.
    assert linked == {200001, 200003, 200004, 200005, 102250}
    assert {"kind": "crm_service_request", "id": 70012} in outcome.envelope["evidence"]


def test_open_requests_and_renewals_are_as_of_now(day):
    """Open requests per responsible and renewals to do, whatever day is summarized."""

    world, _, _ = day
    outcome = execute(world, "daily_summary", {"day_from": "2026-10-20"})
    data = outcome.envelope["data"]
    # With the fake portal's own request, open since Sep 20 and unassigned.
    assert data["service_requests"]["open_now"] == {
        "total": 4,
        "waiting": 2,
        "by_responsible": [
            {"name": "Unassigned", "count": 2, "waiting": 1},
            {"name": "Dana Wells", "count": 1, "waiting": 0},
            {"name": "Roberta Nash", "count": 1, "waiting": 1},
        ],
        "incomplete": False,
    }
    renewals = data["renewals"]
    assert (renewals["due_soon"], renewals["renewed_soon"]) == (1, 1)
    assert (renewals["due"], renewals["renewed"]) == (2, 1)
    assert renewals["by_agent"] == [
        {"name": "Robin Hale", "count": 1},
        {"name": "Unassigned", "count": 1},
    ]
    assert renewals["policies"] == [
        {
            "policy_id": world[1]["auto"],
            "customer": "Rebber United Group LLC",
            "carrier": "Progressive",
            "expires": "2026-10-29",
            "agent": "Robin Hale",
            "deal_id": 102250,
        }
    ]
    by_day = {row["day"]: row["count"] for row in renewals["by_day"]}
    assert len(by_day) == 31 and by_day["2026-10-29"] == 1 and by_day["2026-11-15"] == 1
    assert by_day["2026-11-01"] == 0  # its renewal is recorded

    assert "card" not in data
    card = ds.format_card(data)
    assert "- Open now: 4, 2 of them open 3+ working days" in card
    assert (
        "- Open by responsible: Unassigned 2 (1 waiting), Dana Wells 1, Roberta Nash 1 (1 waiting)"
    ) in card
    assert "**Renewals to do: 1 in 7 days, 2 in 30**" in card
    assert "- Renewal already recorded (not counted): 1 in 7 days, 1 in 30" in card
    assert "- By agent, 30 days: Robin Hale 1, Unassigned 1" in card
    assert "- Rebber United Group LLC #102250, Progressive, ends Thu, Oct 29 (Robin Hale)" in card
    assert {"kind": "crm_deal", "id": 102250} in outcome.envelope["evidence"]


@pytest.mark.parametrize(
    ("opened", "closed", "hours"),
    [
        # Friday 4 PM to Monday 10 AM, Eastern: the weekend is left out.
        (datetime(2026, 10, 23, 16), datetime(2026, 10, 26, 10), 18),
        (datetime(2026, 10, 20, 9), datetime(2026, 10, 20, 15), 6),
        (datetime(2026, 10, 24, 12), datetime(2026, 10, 25, 12), 0),  # all weekend
        # Monday to Monday across the end of daylight saving: its extra hour is on Sunday.
        (datetime(2026, 10, 26, 9), datetime(2026, 11, 2, 9), 120),
    ],
)
def test_time_to_close_leaves_out_weekends(opened, closed, hours):
    eastern = business_time.EASTERN
    assert ds._weekday_hours(opened.replace(tzinfo=eastern), closed.replace(tzinfo=eastern)) == (
        hours
    )


@pytest.mark.parametrize(
    ("opened", "today", "workdays"),
    [
        (date(2026, 10, 21), date(2026, 10, 26), 3),  # Wed to Mon: Thu, Fri, Mon
        (date(2026, 10, 23), date(2026, 10, 26), 1),  # Fri to Mon
        (date(2026, 10, 26), date(2026, 10, 26), 0),
    ],
)
def test_waiting_counts_working_days(opened, today, workdays):
    assert ds._workdays(opened, today) == workdays


@pytest.mark.parametrize(
    ("part", "reads_bitrix", "reads_sheets", "sections", "pages"),
    [
        ("renewals", False, False, {"renewals"}, ["Renewals to do"]),
        ("intakes", False, True, {"intakes", "sales"}, ["Intakes and sales: Fri, Oct 23, 2026"]),
        ("quotes", True, False, {"quoted", "canceled", "rejected"}, ["Quotes and cancellations"]),
        (
            "requests",
            True,
            False,
            {"service_requests"},
            ["Service requests: Fri, Oct 23, 2026", "Service requests now"],
        ),
    ],
)
def test_a_part_reads_and_shows_only_that_part(
    day, part, reads_bitrix, reads_sheets, sections, pages
):
    world, fake, funnel = day
    calls = len(fake.calls)
    outcome = execute(world, "daily_summary", {"day_from": DAY, "with_trend": True, "part": part})
    assert outcome.status == "ok", outcome.envelope
    data = outcome.envelope["data"]
    shown = set(data) & {
        "intakes", "sales", "quoted", "canceled", "rejected", "service_requests", "renewals",
        "certificates_issued",
    }  # fmt: skip
    assert shown == sections and data["part"] == part
    assert (len(fake.calls) > calls) == reads_bitrix
    assert bool(funnel.params) == reads_sheets
    with pymupdf.open(stream=render_pdf(data), filetype="pdf") as document:
        texts = [page.get_text() for page in document]
    assert len(texts) == len(pages)
    for text, title in zip(texts, pages, strict=True):
        assert title in text, title
    assert "card" not in data and "COIs issued" not in ds.format_card(data)


def _ccm_portal(fake, monkeypatch):
    """A parked stage with a deal in it, and a deal unchanged since Oct 1."""

    monkeypatch.setattr(
        test_agent_bitrix,
        "STAGES",
        [*test_agent_bitrix.STAGES, ("DEAL_STAGE", "C0:PARK", "Not interested for now", "process")],
    )
    fake.extra_deals += [
        {"id": 200010, "categoryId": 0, "title": "Parked", "stageId": "C0:PARK",
         "assignedById": 544},
        {"id": 200011, "categoryId": 0, "title": "Idle", "stageId": "NEW", "assignedById": 544,
         "updatedTime": "2026-10-01T10:00:00+03:00"},
    ]  # fmt: skip


def test_the_ccm_report_reads_the_sheets_and_the_open_bitrix_deals(day, monkeypatch):
    world, fake, funnel = day
    _ccm_portal(fake, monkeypatch)
    outcome = execute(world, "daily_summary", {"day_from": DAY, "part": "ccm"})
    assert outcome.status == "ok", outcome.envelope
    data = outcome.envelope["data"]
    assert not {"intakes", "quoted", "service_requests", "renewals", "trend"} & set(data)

    sheets = data["ccm"]["sheets"]
    # Month to date from Oct 1, the day itself counted in both.
    assert funnel.params[0]["month_from"] == date(2026, 10, 1)
    totals = sheets["totals"]
    assert (totals["intakes"], totals["intakes_month"]) == (3, 19)
    assert (totals["sales"], totals["sales_month"], totals["conversion"]) == (1, 6, 32)
    assert [row["name"] for row in sheets["by_ccm"]] == ["Keily", "Riley", "Amir", "Jennie"]
    keily = sheets["by_ccm"][0]
    assert (keily["intakes"], keily["intakes_month"], keily["sales_month"]) == (1, 14, 3)
    assert keily["conversion"] == 21
    assert keily["sources"] == [{"name": "Expedite", "count": 10}, {"name": "Fleet", "count": 4}]
    assert sheets["by_ccm"][3]["conversion"] is None  # Jennie: sales, no intakes

    pipeline = data["ccm"]["pipeline"]
    # The parked deal is left out; the deal unchanged since Oct 1 is idle.
    assert (pipeline["total"], pipeline["idle"]) == (5, 1)
    assert pipeline["by_stage"] == [
        {"name": "New lead", "count": 2},
        {"name": "Quoted", "count": 3},
    ]
    roberta = next(row for row in pipeline["by_person"] if row["name"] == "Roberta Nash")
    assert roberta == {
        "name": "Roberta Nash",
        "count": 1,
        "idle": 1,
        "stages": [{"name": "New lead", "count": 1}],
    }
    assert "total" in data["ccm"]["follow_ups"] and "total" in data["ccm"]["quoted_not_moved"]

    assert "card" not in data
    card = ds.format_card(data)
    assert card.startswith("**CCM report: Fri, Oct 23, 2026**")
    assert "- Intakes: 3 on the day, 19 this month" in card
    assert "- Sales: 1 ($6,841) on the day, 6 ($30,841) this month, conversion 32%" in card
    assert (
        "- Keily: intakes 1 / 14, sales 3 ($15,000), conversion 21%, sources Expedite 10, Fleet 4"
    ) in card
    assert "- Riley: intakes 1 / 4, sales 0, conversion 0%" in card
    assert "- Open deals: 5, 1 unchanged for 7+ days (New lead 2, Quoted 3)" in card
    assert "- Roberta Nash 1, 1 idle: New lead 1" in card

    with pymupdf.open(stream=render_pdf(data), filetype="pdf") as document:
        assert document.page_count == 1
        text = document[0].get_text()
    for expected in (
        "CCM report: Fri, Oct 23, 2026",
        "Intakes this month",
        "Conversion by CCM",
        "21%",
        "Open deals by sales manager",
        "Roberta Nash",
        "Quoted, not moved to Quoted",
    ):
        assert expected in text, expected


def test_the_ccm_report_is_for_full_summaries_only(day):
    world, fake, funnel = day
    engine, ids, _, runtime, _ = world
    manager = _chat_member(engine, "agent_manager")
    calls = len(fake.calls)
    outcome = execute(
        (engine, ids, manager, runtime, fake), "daily_summary", {"day_from": DAY, "part": "ccm"}
    )
    assert outcome.status == "unavailable"
    assert len(fake.calls) == calls and funnel.params == []


def test_the_ccm_counts_name_each_person():
    from core.application.agent.daily_summary import ccm

    class Step:
        def __init__(self, data):
            self.data = data

        def run(self):
            return SimpleNamespace(data=self.data)

    overdue = Step(
        {
            "total": 3,
            "by_responsible": [
                {"responsible": "Roberta Nash", "bitrix_user_id": 544, "count": 2},
                {"responsible": None, "count": 1},
                {"responsible": "Dana Wells", "bitrix_user_id": 646, "count": 0},
            ],
        }
    )
    assert ccm.ccm_overdue(overdue) == {
        "total": 3,
        "by_person": [{"name": "Roberta Nash", "count": 2}, {"name": "Other", "count": 1}],
    }
    quoted = Step({"total": 1, "groups": [{"sales_manager": "Dana Wells", "count": 1}]})
    assert ccm.ccm_quoted(quoted) == {
        "total": 1,
        "by_person": [{"name": "Dana Wells", "count": 1}],
    }


def test_bitrix_days_are_us_eastern(day):
    """Stage history is asked for Eastern midnights; a quote date for its own date."""

    world, fake, _ = day
    execute(world, "daily_summary", {"day_from": DAY})
    commands = [
        command
        for method, payload in fake.calls
        if method == "batch"
        for command in payload["cmd"].values()
    ]
    history = [c for c in commands if c.startswith("crm.stagehistory.list")]
    assert history and all("-04%3A00" in c and "%2B03" not in c for c in history)
    assert any("CREATED_TIME%5D=2026-10-23T00%3A00%3A00-04%3A00" in c for c in history)
    # The quote date holds the portal's midnight (UTC+3); crm.item.list reads filter
    # times in the webhook user's zone, so Oct 23 is 5 PM Oct 22 to 5 PM Oct 23 there.
    listed = [payload for method, payload in fake.calls if method == "crm.item.list"]
    quoted = next(p["filter"] for p in listed if f">={QUOTED_AT_FIELD}" in p["filter"])
    assert quoted[f">={QUOTED_AT_FIELD}"] == "2026-10-22T17:00:00"
    assert quoted[f"<{QUOTED_AT_FIELD}"] == "2026-10-23T17:00:00"


@pytest.mark.parametrize(
    ("moved", "eastern_day"),
    [
        ("2026-10-24T02:00:00+03:00", date(2026, 10, 23)),  # 7 PM Eastern on the 23rd
        ("2026-10-23T05:00:00+03:00", date(2026, 10, 22)),  # 10 PM Eastern on the 22nd
        ("2026-11-02T03:00:00+00:00", date(2026, 11, 1)),  # after the switch to EST
        # No offset is the portal's own time, as for time to close (_moment).
        ("2026-10-22T05:00:00", date(2026, 10, 21)),  # 10 PM Eastern on the 21st
    ],
)
def test_a_bitrix_time_counts_on_its_eastern_day(moved, eastern_day):
    assert ds._eastern_day(moved) == eastern_day


def test_ccm_report_counts_same_day_portal_midnight_quotes(day, monkeypatch):
    """Same-day date-only quote dates (00:00+03:00) count in CCM quoted_not_moved."""

    world, fake, _ = day
    _ccm_portal(fake, monkeypatch)
    fake.extra_deals.append(
        {
            "id": 200012,
            "categoryId": 0,
            "title": "Same Day Quote",
            "stageId": "NEW",
            "assignedById": 544,
            "createdTime": "2026-10-23T14:30:00+03:00",
            QUOTED_AT_FIELD: "2026-10-23T00:00:00+03:00",
        }
    )
    outcome = execute(world, "daily_summary", {"day_from": DAY, "part": "ccm"})
    assert outcome.status == "ok", outcome.envelope
    quoted = outcome.envelope["data"]["ccm"]["quoted_not_moved"]
    assert quoted["total"] == 1
    assert quoted["by_person"] == [{"name": "Roberta Nash", "count": 1}]


def test_empty_profile_timezone_falls_back_to_portal_zone(day, monkeypatch):
    """Empty TIME_ZONE from Bitrix profile means the portal default (UTC+3), not Eastern."""

    world, fake, _ = day
    answer = FakeBitrix.answer

    def empty_tz(self, method, payload):
        if method == "profile":
            return {"result": {"ID": "1", "TIME_ZONE": ""}}
        return answer(self, method, payload)

    monkeypatch.setattr(FakeBitrix, "answer", empty_tz)
    monkeypatch.setattr(ds, "_ZONES", {})
    execute(world, "daily_summary", {"day_from": DAY})
    listed = [payload for method, payload in fake.calls if method == "crm.item.list"]
    quoted = next(p["filter"] for p in listed if f">={QUOTED_AT_FIELD}" in p["filter"])
    # Portal midnight in UTC+3 is 00:00:00, not shifted by -7 hours to Eastern.
    assert quoted[f">={QUOTED_AT_FIELD}"] == "2026-10-23T00:00:00"
    assert quoted[f"<{QUOTED_AT_FIELD}"] == "2026-10-24T00:00:00"


def test_the_bitrix_parts_stay_when_the_sheets_are_not_connected(day, monkeypatch):
    world, _, _ = day

    def missing(settings):
        raise ResourceNotFoundError(
            "The sales sheets are not connected.", error_code="funnel.not_configured"
        )

    monkeypatch.setattr(ds, "funnel_client", missing)
    outcome = execute(world, "daily_summary", {"day_from": DAY})
    data = outcome.envelope["data"]
    assert outcome.status == "ok"
    assert data["intakes"] == {"unavailable": "The sales sheets are not connected."}
    assert "card" not in data
    assert (
        "**Intakes and sales:** not available. The sales sheets are not connected."
        in ds.format_card(data)
    )
    assert data["quoted"]["total"] == 2


def test_the_sheets_stay_when_bitrix_does_not_answer(day):
    world, fake, _ = day
    fake.fail = True
    data = execute(world, "daily_summary", {"day_from": DAY}).envelope["data"]
    assert data["intakes"]["total"] == 3
    assert "card" not in data
    card = ds.format_card(data)
    assert "**Quoted:** not available." in card
    assert "**Service requests:** not available." in card


def test_failed_user_lookups_show_user_id_instead_of_unassigned(day, monkeypatch):
    """When user.get fails, real Bitrix user ids show as 'User #<id>', never 'Unassigned'."""

    world, fake, _ = day
    fake.refused.add("user.get")
    outcome = execute(world, "daily_summary", {"day_from": DAY, "with_trend": True})
    assert outcome.status == "ok", outcome.envelope
    data = outcome.envelope["data"]
    assert data["quoted"]["by_person"] == [
        {"name": "User #172", "count": 1},
        {"name": "User #646", "count": 1},
    ]
    assert {d["person"] for d in data["quoted"]["deals"]} == {"User #172", "User #646"}
    assert data["canceled"]["by_person"] == [{"name": "User #544", "count": 1}]
    assert data["rejected"]["by_person"] == [{"name": "User #646", "count": 1}]
    assert [r["name"] for r in data["service_requests"]["closed_by_responsible"]] == [
        "User #544",
        "User #646",
    ]
    assert data["service_requests"]["failed"][0]["responsible"] == "User #544"
    # Open requests include genuinely unassigned ones (kept as Unassigned) and failed lookups.
    open_names = {r["name"] for r in data["service_requests"]["open_now"]["by_responsible"]}
    assert open_names == {"Unassigned", "User #544", "User #646"}
    assert {r["name"] for r in data["trend"]["quotes_by_agent"]} == {"User #172", "User #646"}

    # CCM pipeline also distinguishes failed user lookups from unassigned deals.
    _ccm_portal(fake, monkeypatch)
    ccm_data = execute(world, "daily_summary", {"day_from": DAY, "part": "ccm"}).envelope["data"]
    pipeline_names = {r["name"] for r in ccm_data["ccm"]["pipeline"]["by_person"]}
    assert "User #544" in pipeline_names
    assert "User #7" in pipeline_names


def _chat_member(engine, profile=None, bitrix_user_id="77"):
    """A Bitrix-only person on the bot, with this daily summary profile (None: default).

    Their context is the one the assistant gives them (AgentHost.service): the
    profile is their daily_summary.read.
    """

    from core.application.agent.daily_summary.profiles import person_context
    from core.application.authorization import UserRole
    from core.application.bitrix_bot.links import add_chat_member, set_summary_profile
    from core.bitrix_bot_models import BitrixBotLink
    from tests.agent_support import context_for

    admin = context_for(1)
    with UnitOfWork(engine) as uow:
        add_chat_member(uow.session, admin, bitrix_user_id=bitrix_user_id, name="Ayse Agent")
        uow.session.flush()
        user_id = (
            uow.session.query(BitrixBotLink).filter_by(bitrix_user_id=bitrix_user_id).one().user_id
        )
        if profile is not None:
            set_summary_profile(uow.session, admin, user_id, profile)
        uow.commit()
    with UnitOfWork(engine) as uow:
        return person_context(uow.session, context_for(user_id, role=UserRole.CHAT))


def test_people_without_a_summary_profile_get_nothing_and_nothing_is_read(day):
    """The default for everyone but admins is no summary; an admin can also turn theirs off.

    Without a profile the person has no daily_summary.read; a context from before the
    profile was taken away still reads nothing.
    """

    from core.application.agent.daily_summary.profiles import person_context
    from core.application.authorization import Capability
    from core.application.bitrix_bot.links import set_summary_profile

    world, fake, funnel = day
    engine, ids, admin, runtime, _ = world
    member = _chat_member(engine)
    assert Capability.DAILY_SUMMARY_READ not in member.capabilities
    calls = len(fake.calls)
    outcome = execute((engine, ids, member, runtime, fake), "daily_summary", {"day_from": DAY})
    assert outcome.status == "unavailable"
    assert len(fake.calls) == calls and funnel.params == []

    from core.bitrix_bot_models import BitrixBotLink

    with UnitOfWork(engine) as uow:
        uow.session.add(BitrixBotLink(tenant_id=1, user_id=admin.user_id, bitrix_user_id="1295"))
        uow.session.flush()
        set_summary_profile(uow.session, admin, admin.user_id, "none")
        uow.commit()
    with UnitOfWork(engine) as uow:
        assert Capability.DAILY_SUMMARY_READ not in person_context(uow.session, admin).capabilities
    # The admin's own context still holds it from the role: the tool refuses anyway.
    assert execute(world, "daily_summary", {"day_from": DAY}).status == "unavailable"
    assert len(fake.calls) == calls and funnel.params == []


def test_an_agent_manager_gets_the_intake_total_but_no_sales_or_team_figures(day):
    world, fake, _ = day
    engine, ids, _, runtime, _ = world
    member = _chat_member(engine, "agent_manager")
    outcome = execute(
        (engine, ids, member, runtime, fake),
        "daily_summary",
        {"day_from": DAY, "with_trend": True},
    )
    assert outcome.status == "ok", outcome.envelope
    data = outcome.envelope["data"]
    assert data["profile"] == "agent_manager"
    assert data["intakes"] == {"total": 3}
    assert "sales" not in data
    assert "by_ccm" not in data["trend"]
    assert all("sales" not in row and "premium" not in row for row in data["trend"]["days"])
    assert data["trend"]["days"][-1]["intakes"] == 3
    assert data["quoted"]["total"] == 2 and data["canceled"]["total"] == 1
    # Requests succeeded and failed, but not per responsible.
    requests = data["service_requests"]
    assert requests["closed"] == 2 and "closed_by_responsible" not in requests
    assert requests["median_hours_to_close"] == 84.5
    assert requests["open_now"] == {"total": 4, "waiting": 2, "incomplete": False}
    assert data["renewals"]["due"] == 2  # renewals are the agents' work: kept
    assert requests["failed"] == [
        {"request_id": 70012, "title": "Failed Request", "subject": "Request documents"}
    ]

    assert "card" not in data
    card = ds.format_card(data)
    assert "**Intakes: 3**" in card
    hidden_names = ("Keily", "Riley", "Jennie", "Anwar", "Ayaz")
    for hidden in ("Sales", "premium", "By CCM", "By responsible", "Open by", *hidden_names):
        assert hidden not in card, hidden
    assert "- Quoted On The Day #200001 (Robin Hale)" in card
    # The failed request without who handled it (Roberta Nash).
    assert "- Failed: Failed Request #70012, Request documents" in card.splitlines()

    with pymupdf.open(stream=render_pdf(data), filetype="pdf") as document:
        text = document[0].get_text()
    assert "Intakes from the teams' sheets" in text
    for hidden in ("Sales", "Premium", "By CCM", "Jennie", "Keily", "by responsible", "Roberta"):
        assert hidden not in text, hidden
    assert "Quotes by agent" in text and "Requests opened by subject" in text
    assert "Requests closed" in text and "1 failed" in text


def test_an_admin_gets_the_full_summary_by_default(day):
    world, _, _ = day
    data = execute(world, "daily_summary", {"day_from": DAY}).envelope["data"]
    assert data["profile"] == "full"
    assert data["sales"]["total"] == 1 and "by_ccm" in data["intakes"]


def test_only_people_with_a_summary_profile_are_offered_the_tool_and_its_skill(day):
    """Nobody is told the summary exists unless they get one: no tool, no skill."""

    from core.application.agent.registry import build_default_registry

    world, _, _ = day
    engine = world[0]
    registry = build_default_registry()
    without = _chat_member(engine)
    manager = _chat_member(engine, "agent_manager", bitrix_user_id="78")
    assert "daily_summary" not in {tool.name for tool in registry.visible_tools(without)}
    assert "daily_summary" in {tool.name for tool in registry.visible_tools(manager)}
    with UnitOfWork(engine) as uow:
        assert "daily-summary" not in skill_catalog_text(uow.session, without)
        assert "daily-summary" in skill_catalog_text(uow.session, manager)


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (date(2026, 10, 27), (date(2026, 10, 26), date(2026, 10, 26))),  # Tuesday
        (date(2026, 10, 26), (date(2026, 10, 23), date(2026, 10, 25))),  # Monday
        (date(2026, 10, 25), (date(2026, 10, 24), date(2026, 10, 24))),  # Sunday
    ],
)
def test_the_default_is_yesterday_and_monday_covers_the_weekend(today, expected):
    assert ds.default_days(today) == expected


def test_a_summary_covers_at_most_seven_days():
    ds.DailySummaryInput(day_from="2026-10-19", day_to="2026-10-25")
    with pytest.raises(ValueError):
        ds.DailySummaryInput(day_from="2026-10-19", day_to="2026-10-26")
    with pytest.raises(ValueError):
        ds.DailySummaryInput(day_from="2026-10-23", day_to="2026-10-22")


def test_the_week_counts_each_day_the_way_the_summary_counts_its_day(day):
    world, fake, _ = day
    fake.extra_deals.append(
        {"id": 70010, "categoryId": 6, "title": "Request", "stageId": "C6:EXECUTING",
         "createdTime": "2026-10-23T10:00:00"}
    )  # fmt: skip
    outcome = execute(world, "daily_summary", {"day_from": DAY, "with_trend": True})
    data = outcome.envelope["data"]
    days = {row["day"]: row for row in data["trend"]["days"]}

    assert list(days) == [f"2026-10-{n}" for n in range(17, 24)]
    assert days[DAY] == {
        "day": DAY,
        "intakes": 3,
        "sales": 1,
        "premium": "6841",
        "quoted": 2,
        "canceled": 1,
        "requests": 1,
    }
    # The quote date's day, and the deal moved to Quoted without one, as in the headline.
    assert days[DAY]["quoted"] == data["quoted"]["total"]
    assert days["2026-10-22"]["quoted"] == 1
    assert days["2026-10-22"]["intakes"] == 4
    assert days["2026-10-17"] == {
        "day": "2026-10-17",
        "intakes": 0,
        "sales": 0,
        "premium": "0",
        "quoted": 0,
        "canceled": 0,
        "requests": 0,
    }
    assert data["trend"]["quotes_by_agent"] == [
        {"name": "Robin Hale", "count": 2},
        {"name": "Dana Wells", "count": 1},
    ]
    assert data["trend"]["by_ccm"][0] == {
        "name": "Jennie",
        "intakes": 0,
        "sales": 3,
        "premium": "15841",
    }


def test_the_week_is_left_out_unless_asked_for(day):
    world, _, funnel = day
    data = execute(world, "daily_summary", {"day_from": DAY}).envelope["data"]
    assert "trend" not in data
    assert not any("UNION ALL" in str(params) for params in funnel.params)


def test_the_chart_pages_have_the_day_then_requests_and_renewals(day):
    world, _, _ = day
    data = execute(world, "daily_summary", {"day_from": DAY, "with_trend": True}).envelope["data"]
    # A name Helvetica cannot draw is replaced, not a crash.
    data["trend"]["quotes_by_agent"][0]["name"] = "Şükrü Ağa"
    pdf = render_pdf(data)
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        assert document.page_count == 2
        day_page, now_page = document[0].get_text(), document[1].get_text()
    for expected in (
        "Daily summary: Fri, Oct 23, 2026",
        "Weekday avg: the other weekdays of the last 7 days.",
        "$6,841",
        "Requests closed",
        "1 failed",
        "Requests closed by responsible",
        "Roberta Nash",
        "By CCM",
        "Jennie",
        "Quotes by agent",
        "?ükrü A?a",
        "Requests opened by subject",
        "Oct 24, 8:42 PM ET",
    ):
        assert expected in day_page, expected
    for expected in (
        "Requests and renewals",
        "as of Mon, Oct 26",
        "Open requests now",
        "2 open 3+ working days",
        "Median time to close",
        "3.5 days",
        "Renewals to do, 7 days",
        "1 more with renewal recorded",
        "Renewals to do per day",
        "Open requests by responsible",
        "Renewals to do by agent",
        "Robin Hale",
    ):
        assert expected in now_page, expected
    # The page holds counts and staff names: no customer's.
    assert "Rebber" not in day_page + now_page
    # One image, the two pages one under the other.
    png = render_png(pdf)
    image = pymupdf.Pixmap(png)
    assert png.startswith(b"\x89PNG") and image.height > 1.3 * image.width


def test_the_chart_page_says_what_is_missing(day, monkeypatch):
    world, _, _ = day
    monkeypatch.setattr(ds, "funnel_client", lambda settings: FakeFunnel(fail=True))
    data = execute(world, "daily_summary", {"day_from": DAY, "with_trend": True}).envelope["data"]
    assert data["trend"]["days"][-1]["intakes"] is None
    assert data["trend"]["days"][-1]["quoted"] == 2
    with pymupdf.open(stream=render_pdf(data), filetype="pdf") as document:
        text = document[0].get_text()
    assert "Not available" in text and "Quoted" in text


def test_bigquery_rows_become_python_values_and_slow_jobs_are_polled():
    answers = [
        {"jobComplete": False, "jobReference": {"jobId": "job1"}},
        {
            "jobComplete": True,
            "schema": {
                "fields": [
                    {"name": "n", "type": "INTEGER"},
                    {"name": "premium", "type": "NUMERIC"},
                    {"name": "returning_customer", "type": "BOOLEAN"},
                    {"name": "day", "type": "DATE"},
                    {"name": "ccm", "type": "STRING"},
                ]
            },
            "rows": [{"f": [{"v": "3"}, {"v": "6841.5"}, {"v": "true"}, {"v": DAY}, {"v": None}]}],
        },
    ]
    sent = []

    class Session:
        def request(self, method, url, **kwargs):
            sent.append((method, url, kwargs))
            body = answers.pop(0)
            return SimpleNamespace(status_code=200, json=lambda: body)

    client = BigQueryClient("lead-funnel-tni", location="EU", session=Session())
    rows = client.query("SELECT 1", {"day_from": date(2026, 10, 23), "tables": ["a"]})
    assert rows == [
        {"n": 3, "premium": Decimal("6841.5"), "returning_customer": True,
         "day": date(2026, 10, 23), "ccm": None}
    ]  # fmt: skip
    method, url, kwargs = sent[0]
    assert (method, url) == (
        "POST",
        "https://bigquery.googleapis.com/bigquery/v2/projects/lead-funnel-tni/queries",
    )
    assert kwargs["json"]["location"] == "EU"
    assert kwargs["json"]["queryParameters"][0] == {
        "name": "day_from",
        "parameterType": {"type": "DATE"},
        "parameterValue": {"value": DAY},
    }
    assert sent[1][0] == "GET" and sent[1][1].endswith("/queries/job1")


def test_a_list_parameter_reaches_bigquery_as_an_array():
    # The sheets' copy time reads ``table_id IN UNNEST(@tables)``; BigQuery refuses a
    # STRING there ("Second argument of IN UNNEST must be an array"), failing the sheets.
    sent = []

    class Session:
        def request(self, method, url, **kwargs):
            sent.append(kwargs)
            body = {"jobComplete": True, "schema": {"fields": []}, "rows": []}
            return SimpleNamespace(status_code=200, json=lambda: body)

    client = BigQueryClient("lead-funnel-tni", location="EU", session=Session())
    client.query(ds.COPIED_SQL, {"tables": list(ds.SHEET_COPIES)})
    assert sent[0]["json"]["queryParameters"] == [
        {
            "name": "tables",
            "parameterType": {"type": "ARRAY", "arrayType": {"type": "STRING"}},
            "parameterValue": {"arrayValues": [{"value": name} for name in ds.SHEET_COPIES]},
        }
    ]


# The scopes the BigQuery API accepts for jobs.query and jobs.getQueryResults, from its
# discovery document (checked 2026-10-26). bigquery.readonly is not one of them: a token
# with only that scope has every summary query refused (PERMISSION_DENIED).
QUERY_SCOPES = {
    "https://www.googleapis.com/auth/bigquery",
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/cloud-platform.read-only",
}


def test_the_key_asks_for_a_scope_that_may_run_queries():
    assert set(SCOPES) <= QUERY_SCOPES
    # The narrowest of them: the account's roles still decide what it may read.
    assert SCOPES == ("https://www.googleapis.com/auth/cloud-platform.read-only",)


def test_a_persons_own_google_login_works_as_the_bigquery_key():
    # The file ``gcloud auth application-default login`` writes, pasted whole.
    login = {
        "type": "authorized_user",
        "client_id": "fake-client.apps.googleusercontent.com",
        "client_secret": "fake-secret",
        "refresh_token": "fake-refresh-token",
    }
    credentials = load_credentials(json.dumps(login))
    assert credentials.refresh_token == "fake-refresh-token"
    assert tuple(credentials.scopes) == SCOPES


def test_a_service_account_key_still_works_and_other_kinds_are_refused():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    pem = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )
    key = {
        "type": "service_account",
        "client_email": "summary@lead-funnel-tni.iam.gserviceaccount.com",
        "private_key": pem,
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    credentials = load_credentials(json.dumps(key))
    assert credentials.service_account_email == key["client_email"]
    assert tuple(credentials.scopes) == SCOPES
    # Only the two kinds above: no external or impersonated configuration.
    for refused in ({"type": "external_account"}, {"type": "service_account"}, ["x"]):
        with pytest.raises(BigQueryError, match=r"^The BigQuery key"):
            load_credentials(json.dumps(refused))


def test_a_bigquery_refusal_is_a_safe_error():
    class Session:
        def request(self, method, url, **kwargs):
            body = {"error": {"status": "PERMISSION_DENIED", "message": "user x@y lacks access"}}
            return SimpleNamespace(status_code=403, json=lambda: body)

    client = BigQueryClient("p", location="EU", session=Session())
    with pytest.raises(
        BigQueryError, match=r"^BigQuery refused the query \(PERMISSION_DENIED\)\.$"
    ):
        client.query("SELECT 1")


def test_bigquery_http_200_warnings_in_errors_field_return_rows():
    """BigQuery HTTP 200 ``errors`` can hold non-fatal warnings; keep returning rows."""

    class Session:
        def request(self, method, url, **kwargs):
            body = {
                "jobComplete": True,
                "errors": [{"reason": "warning", "message": "Non-fatal warning"}],
                "schema": {"fields": [{"name": "n", "type": "INTEGER"}]},
                "rows": [{"f": [{"v": "4"}]}],
            }
            return SimpleNamespace(status_code=200, json=lambda: body)

    client = BigQueryClient("p", location="EU", session=Session())
    assert client.query("SELECT 4 AS n") == [{"n": 4}]


def test_bigquery_query_keeps_http_timeout_above_server_timeout_ms():
    answers = [
        {"jobComplete": False, "jobReference": {"jobId": "job1"}},
        {"jobComplete": True, "schema": {"fields": []}, "rows": []},
    ]
    calls = []
    now = [0.0]

    class Session:
        def request(self, method, url, **kwargs):
            calls.append((method, kwargs))
            now[0] += 5.0
            body = answers.pop(0)
            return SimpleNamespace(status_code=200, json=lambda: body)

    client = BigQueryClient(
        "p", location="EU", session=Session(), timeout=20.0, clock=lambda: now[0]
    )
    assert client.query("SELECT 1") == []
    assert len(calls) == 2
    post_timeout_ms = calls[0][1]["json"]["timeoutMs"]
    post_http_timeout = calls[0][1]["timeout"]
    assert post_timeout_ms < 20_000
    assert post_http_timeout > post_timeout_ms / 1000.0
    get_timeout_ms = calls[1][1]["params"]["timeoutMs"]
    get_http_timeout = calls[1][1]["timeout"]
    assert get_timeout_ms <= 5_000
    assert get_http_timeout > get_timeout_ms / 1000.0


def test_only_listed_records_become_links_and_card_text_stays_inert():
    links = {"200001": "https://tni.bitrix24.com/crm/deal/details/200001/"}
    (message,) = linked_card(
        "**Quoted: 2**\n- [url=https://evil.example]Click[/url] #200001\n- Other #999", links
    )
    assert "[url=https://tni.bitrix24.com/crm/deal/details/200001/]#200001[/url]" in message
    assert "#999" in message and "details/999" not in message
    assert "[url=hxxps" not in message and "(url=hxxps://evil.example)Click(/url)" in message


def stock_large_day(engine, fake, monkeypatch):
    """A busy week with full-cap deal, request, renewal and breakdown lists."""

    from core.database import Policy

    long_title = "Commercial Auto Fleet Renewal Prospect Transportation Group LLC"
    deals = []
    moves = []
    move_id = 5000
    for idx in range(30):
        agent_id = 1000 + (idx % 18)
        mgr_id = 2000 + (idx % 18)
        # Quoted
        qid = 310_000 + idx
        deals.append(
            {
                "id": qid,
                "categoryId": 0,
                "title": f"{long_title} Quoted #{idx:02d}",
                "stageId": "18",
                "assignedById": mgr_id,
                AGENT: agent_id,
            }
        )
        moves.append(
            {
                "ID": move_id,
                "OWNER_ID": qid,
                "STAGE_ID": "18",
                "CREATED_TIME": "2026-10-23T10:00:00-04:00",
            }
        )
        move_id += 1
        # Canceled
        cid = 320_000 + idx
        deals.append(
            {
                "id": cid,
                "categoryId": 0,
                "title": f"{long_title} Canceled #{idx:02d}",
                "stageId": "LOSE",
                "assignedById": mgr_id,
            }
        )
        moves.append(
            {
                "ID": move_id,
                "OWNER_ID": cid,
                "STAGE_ID": "LOSE",
                "CREATED_TIME": "2026-10-23T11:00:00-04:00",
            }
        )
        move_id += 1
        # Rejected
        jid = 330_000 + idx
        deals.append(
            {
                "id": jid,
                "categoryId": 0,
                "title": f"{long_title} Rejected #{idx:02d}",
                "stageId": "JUNK",
                "assignedById": mgr_id,
            }
        )
        moves.append(
            {
                "ID": move_id,
                "OWNER_ID": jid,
                "STAGE_ID": "JUNK",
                "CREATED_TIME": "2026-10-23T12:00:00-04:00",
            }
        )
        move_id += 1
        # Failed service request
        rid = 340_000 + idx
        deals.append(
            {
                "id": rid,
                "categoryId": 6,
                "title": f"{long_title} Failed Request #{idx:02d}",
                "stageId": "C6:LOSE",
                "assignedById": mgr_id,
                SUBJECT: 1,
                "createdTime": "2026-10-20T09:00:00+03:00",
            }
        )
        moves.append(
            {
                "ID": move_id,
                "OWNER_ID": rid,
                "STAGE_ID": "C6:LOSE",
                "CREATED_TIME": "2026-10-23T14:00:00-04:00",
            }
        )
        move_id += 1
    fake.extra_deals = deals
    fake.stage_history = moves

    class BusyFunnel:
        def query(self, sql, params=None):
            if "in_month" in sql and "v_intakes_clean" in sql:
                return [
                    {
                        "ccm": f"CCM Person {i:02d}",
                        "source_group": f"Marketing Source {i:02d}",
                        "on_days": True,
                        "in_month": True,
                        "n": 4,
                    }
                    for i in range(20)
                ]
            if "in_month" in sql and "v_sales_clean" in sql:
                return [
                    {
                        "ccm": f"CCM Person {i:02d}",
                        "on_days": True,
                        "in_month": True,
                        "n": 2,
                        "premium": Decimal(14500),
                    }
                    for i in range(20)
                ]
            if "UNION ALL" in sql:
                return [
                    {
                        "kind": "intake",
                        "day": date(2026, 10, 17 + (i % 7)),
                        "ccm": f"CCM Person {i:02d}",
                        "n": 5,
                        "premium": None,
                    }
                    for i in range(20)
                ] + [
                    {
                        "kind": "sale",
                        "day": date(2026, 10, 17 + (i % 7)),
                        "ccm": f"CCM Person {i:02d}",
                        "n": 2,
                        "premium": Decimal(12500),
                    }
                    for i in range(20)
                ]
            if "v_intakes_clean" in sql:
                return [
                    {
                        "team": f"Team {i % 5}",
                        "ccm": f"CCM Person {i:02d}",
                        "source_group": f"Marketing Source {i:02d}",
                        "returning_customer": i % 2 == 0,
                        "n": 4,
                    }
                    for i in range(20)
                ]
            if "v_sales_clean" in sql:
                return [
                    {
                        "team": f"Team {i % 5}",
                        "ccm": f"CCM Person {i:02d}",
                        "carrier": f"National Commercial Insurance Carrier {i:02d}",
                        "product_group": f"Commercial Product {i:02d}",
                        "canceled": False,
                        "n": 2,
                        "premium": Decimal(14500),
                    }
                    for i in range(20)
                ]
            return [{"copied_ms": 1792888929883}]

    monkeypatch.setattr(ds, "funnel_client", lambda settings: BusyFunnel())
    with UnitOfWork(engine) as uow:
        for idx in range(18):
            uow.session.add(
                Policy(
                    policy_number=f"BUSY-{idx:04d}",
                    insured_name=f"Heavy Haul Logistics Transport Corp #{idx:02d}",
                    business_name=f"Heavy Haul Logistics Transport Corp #{idx:02d}",
                    carrier_name=f"Progressive Commercial Insurance #{idx:02d}",
                    policy_type="commercial_auto",
                    status="active",
                    effective_date=date(2025, 10, 29),
                    expiration_date=date(2026, 10, 29),
                    bitrix_deal_id=str(350_000 + idx),
                    bitrix_responsible_agent_name=f"Renewal Agent {idx:02d}",
                )
            )
        uow.commit()


def test_large_synthetic_day_stays_compact_for_model_and_full_for_direct_summary(day, monkeypatch):
    """A busy week fits under the 32 KiB model limit while direct_summary renders the full card."""

    world, fake, _ = day
    engine, _, admin, runtime, _ = world
    stock_large_day(engine, fake, monkeypatch)

    # Model-facing tool call: full counts and breakdowns, capped itemized lists, no card.
    outcome = execute(
        world, "daily_summary", {"day_from": "2026-10-17", "day_to": DAY, "with_trend": True}
    )
    assert outcome.status == "ok", outcome.envelope
    raw_size = len(json.dumps(outcome.envelope, ensure_ascii=False).encode("utf-8"))
    assert raw_size <= 32_768
    data = outcome.envelope["data"]
    assert "card" not in data
    assert data["quoted"]["total"] == 30 and len(data["quoted"]["deals"]) == ds.MODEL_LIST_LIMIT
    assert data["canceled"]["total"] == 30 and len(data["canceled"]["deals"]) == ds.MODEL_LIST_LIMIT
    assert data["rejected"]["total"] == 30 and len(data["rejected"]["deals"]) == ds.MODEL_LIST_LIMIT
    assert len(data["service_requests"]["failed"]) == ds.MODEL_LIST_LIMIT
    assert len(data["renewals"]["policies"]) == ds.MODEL_LIST_LIMIT
    # Every person and group remains in the breakdowns so follow-up questions never miss anyone.
    assert len(data["intakes"]["by_ccm"]) == 20
    assert len(data["sales"]["by_ccm"]) == 20
    assert len(data["quoted"]["by_person"]) == 18
    assert len(data["canceled"]["by_person"]) == 18
    assert len(data["service_requests"]["closed_by_responsible"]) == 18
    assert len(data["renewals"]["by_agent"]) == 20  # 18 busy agents + Robin Hale + Unassigned
    assert len(data["trend"]["by_ccm"]) == 20
    assert len(data["trend"]["quotes_by_agent"]) == 18

    # CCM report through the model also keeps every person.
    ccm_outcome = execute(world, "daily_summary", {"day_from": DAY, "part": "ccm"})
    assert ccm_outcome.status == "ok", ccm_outcome.envelope
    ccm_size = len(json.dumps(ccm_outcome.envelope, ensure_ascii=False).encode("utf-8"))
    assert ccm_size <= 32_768
    assert "card" not in ccm_outcome.envelope["data"]
    assert len(ccm_outcome.envelope["data"]["ccm"]["sheets"]["by_ccm"]) == 20
    assert len(ccm_outcome.envelope["data"]["ccm"]["pipeline"]["by_person"]) == 18

    # Direct /summary path: renders the full card (25 deals/section, 15 renewals) without overflow.
    service = runtime.agent.service(admin, web_session_id=None)
    direct = ds.direct_summary(
        service, {"day_from": "2026-10-17", "day_to": DAY, "with_trend": True}
    )
    assert direct.status == "ok", direct.envelope
    full = direct.envelope["data"]
    assert len(full["quoted"]["deals"]) == ds.LIST_LIMIT
    assert len(full["canceled"]["deals"]) == ds.LIST_LIMIT
    assert len(full["rejected"]["deals"]) == ds.LIST_LIMIT
    assert len(full["service_requests"]["failed"]) == ds.LIST_LIMIT
    assert len(full["renewals"]["policies"]) == ds.RENEWAL_LIST_LIMIT
    assert "card" in full and full["card"].startswith("**Daily summary:")
    assert "- and 5 more" in full["card"]
    assert "#310029" in full["card"] and "#310005" in full["card"]


def test_40_person_week_with_trend_stays_under_limit_with_others_row(day, monkeypatch):
    """At 40 people per breakdown on a 7-day trend summary, top 25 + 'others' fits under 32 KiB."""

    from core.database import Policy

    world, fake, _ = day
    engine = world[0]
    people = 40
    deals = []
    moves = []
    move_id = 9000
    deal_id = 400_000

    def add_deal(item, stage_id, moved_at):
        nonlocal move_id, deal_id
        deal_id += 1
        item["id"] = deal_id
        deals.append(item)
        if stage_id is not None:
            move_id += 1
            moves.append(
                {
                    "ID": move_id,
                    "OWNER_ID": deal_id,
                    "STAGE_ID": stage_id,
                    "CREATED_TIME": moved_at,
                }
            )

    for idx in range(people):
        agent_id = 1000 + idx
        mgr_id = 2000 + idx
        # Top 25 people get 2 deals each; the remaining 15 get 1 each.
        copies = 2 if idx < 25 else 1
        for copy in range(copies):
            add_deal(
                {
                    "categoryId": 0,
                    "title": f"Quoted Deal {idx:02d}-{copy}",
                    "stageId": "18",
                    "assignedById": mgr_id,
                    AGENT: agent_id,
                },
                "18",
                "2026-10-23T10:00:00-04:00",
            )
            add_deal(
                {
                    "categoryId": 0,
                    "title": f"Canceled Deal {idx:02d}-{copy}",
                    "stageId": "LOSE",
                    "assignedById": mgr_id,
                },
                "LOSE",
                "2026-10-23T11:00:00-04:00",
            )
            add_deal(
                {
                    "categoryId": 0,
                    "title": f"Rejected Deal {idx:02d}-{copy}",
                    "stageId": "JUNK",
                    "assignedById": mgr_id,
                },
                "JUNK",
                "2026-10-23T12:00:00-04:00",
            )
        # Closed requests: everyone gets 1 failed; top 25 also get 1 succeeded.
        add_deal(
            {
                "categoryId": 6,
                "title": f"Failed Request {idx:02d}",
                "stageId": "C6:LOSE",
                "assignedById": mgr_id,
                SUBJECT: 1,
                "createdTime": "2026-10-20T09:00:00+03:00",
            },
            "C6:LOSE",
            "2026-10-23T14:00:00-04:00",
        )
        if idx < 25:
            add_deal(
                {
                    "categoryId": 6,
                    "title": f"Won Request {idx:02d}",
                    "stageId": "C6:WON",
                    "assignedById": mgr_id,
                    SUBJECT: 2,
                    "createdTime": "2026-10-20T09:00:00+03:00",
                },
                "C6:WON",
                "2026-10-23T15:00:00-04:00",
            )
        # Open requests now: 1 waiting per person (2 for top 25).
        for copy in range(copies):
            add_deal(
                {
                    "categoryId": 6,
                    "title": f"Open Request {idx:02d}-{copy}",
                    "stageId": "C6:EXECUTING",
                    "assignedById": mgr_id,
                    "createdTime": "2026-10-16T10:00:00+03:00",
                },
                None,
                None,
            )

    fake.extra_deals = deals
    fake.stage_history = moves

    class FortyFunnel:
        def query(self, sql, params=None):
            if "UNION ALL" in sql:
                return [
                    {
                        "kind": "intake",
                        "day": date(2026, 10, 17 + (i % 7)),
                        "ccm": f"CCM Person {i:02d}",
                        "n": people - i,
                        "premium": None,
                    }
                    for i in range(people)
                ] + [
                    {
                        "kind": "sale",
                        "day": date(2026, 10, 17 + (i % 7)),
                        "ccm": f"CCM Person {i:02d}",
                        "n": people - i,
                        "premium": Decimal((people - i) * 1000),
                    }
                    for i in range(people)
                ]
            if "v_intakes_clean" in sql:
                return [
                    {
                        "team": f"Team {i % 8}",
                        "ccm": f"CCM Person {i:02d}",
                        "source_group": f"Marketing Source {i:02d}",
                        "returning_customer": i % 2 == 0,
                        "n": people - i,
                    }
                    for i in range(people)
                ]
            if "v_sales_clean" in sql:
                return [
                    {
                        "team": f"Team {i % 8}",
                        "ccm": f"CCM Person {i:02d}",
                        "carrier": f"Commercial Insurance Carrier {i:02d}",
                        "product_group": f"Commercial Product {i:02d}",
                        "canceled": False,
                        "n": people - i,
                        "premium": Decimal((people - i) * 1000),
                    }
                    for i in range(people)
                ]
            return [{"copied_ms": 1792888929883}]

    monkeypatch.setattr(ds, "funnel_client", lambda settings: FortyFunnel())
    with UnitOfWork(engine) as uow:
        for idx in range(people):
            uow.session.add(
                Policy(
                    policy_number=f"FORTY-{idx:04d}",
                    insured_name=f"Fleet Logistics Corp #{idx:02d}",
                    business_name=f"Fleet Logistics Corp #{idx:02d}",
                    carrier_name=f"Progressive Commercial #{idx:02d}",
                    policy_type="commercial_auto",
                    status="active",
                    effective_date=date(2025, 10, 29),
                    expiration_date=date(2026, 10, 29),
                    bitrix_deal_id=str(450_000 + idx),
                    bitrix_responsible_agent_name=f"Renewal Agent {idx:02d}",
                )
            )
        uow.commit()

    outcome = execute(
        world, "daily_summary", {"day_from": "2026-10-17", "day_to": DAY, "with_trend": True}
    )
    assert outcome.status == "ok", outcome.envelope
    raw_size = len(json.dumps(outcome.envelope, ensure_ascii=False).encode("utf-8"))
    assert raw_size <= 32_768

    data = outcome.envelope["data"]
    assert "card" not in data
    # Remaining 15 CCMs have counts 15, 14, ..., 1 -> sum = 120, premium = 120,000.
    assert len(data["intakes"]["by_ccm"]) == ds.MODEL_BREAKDOWN_LIMIT + 1
    assert data["intakes"]["by_ccm"][0]["name"] == "CCM Person 00"
    assert data["intakes"]["by_ccm"][-1] == {"name": "15 others", "others": 15, "count": 120}

    assert len(data["sales"]["by_ccm"]) == ds.MODEL_BREAKDOWN_LIMIT + 1
    assert data["sales"]["by_ccm"][-1] == {
        "name": "15 others",
        "others": 15,
        "count": 120,
        "premium": "120000",
    }

    assert len(data["quoted"]["by_person"]) == ds.MODEL_BREAKDOWN_LIMIT + 1
    assert data["quoted"]["by_person"][-1] == {"name": "15 others", "others": 15, "count": 15}

    assert len(data["service_requests"]["closed_by_responsible"]) == ds.MODEL_BREAKDOWN_LIMIT + 1
    assert data["service_requests"]["closed_by_responsible"][-1] == {
        "name": "15 others",
        "others": 15,
        "count": 15,
        "succeeded": 0,
        "failed": 15,
        "median_hours": None,
    }

    assert len(data["trend"]["by_ccm"]) == ds.MODEL_BREAKDOWN_LIMIT + 1
    assert data["trend"]["by_ccm"][-1] == {
        "name": "15 others",
        "others": 15,
        "intakes": 120,
        "sales": 120,
        "premium": "120000",
    }
    assert len(data["trend"]["quotes_by_agent"]) == ds.MODEL_BREAKDOWN_LIMIT + 1
    assert data["trend"]["quotes_by_agent"][-1] == {"name": "15 others", "others": 15, "count": 15}

    # Limitation tells the model it can request a single part to see everyone.
    assert any("single part" in note for note in outcome.envelope["limitations"])

    # Calling with a single part returns all 40 people without folding into "others".
    intakes_only = execute(
        world,
        "daily_summary",
        {"day_from": "2026-10-17", "day_to": DAY, "part": "intakes"},
    )
    assert intakes_only.status == "ok", intakes_only.envelope
    assert len(intakes_only.envelope["data"]["intakes"]["by_ccm"]) == people


def test_daily_summary_shares_one_bitrix_client_sequentially(day):
    """All Bitrix calls in one summary share a single client and never race across threads."""

    import threading

    world, fake, _ = day
    runtime = world[3]
    real_factory = runtime.agent.crm_client
    created = []
    in_flight = threading.Lock()
    overlaps = 0
    real_post = fake.post

    def serialized_post(url, json=None, timeout=None, **kwargs):
        nonlocal overlaps
        if not in_flight.acquire(blocking=False):
            overlaps += 1
            in_flight.acquire()
        try:
            return real_post(url, json=json, timeout=timeout, **kwargs)
        finally:
            in_flight.release()

    fake.post = serialized_post

    def counting_factory():
        client = real_factory()
        created.append(client)
        return client

    runtime.agent.crm_client = counting_factory

    outcome = execute(world, "daily_summary", {"day_from": DAY, "part": "all"})
    assert outcome.status == "ok", outcome.envelope
    assert len(created) == 1
    assert overlaps == 0
    assert outcome.envelope["data"]["service_requests"]["opened"] >= 0

    created.clear()
    ccm_outcome = execute(world, "daily_summary", {"day_from": DAY, "part": "ccm"})
    assert ccm_outcome.status == "ok", ccm_outcome.envelope
    assert len(created) == 1
    assert overlaps == 0

    # Independent failure isolation still holds when stage history is refused: opened stays ok.
    created.clear()
    fake.refused.add("crm.stagehistory.list")
    partial = execute(world, "daily_summary", {"day_from": DAY, "part": "requests"})
    assert partial.status == "ok", partial.envelope
    assert len(created) == 1
    assert "opened" in partial.envelope["data"]["service_requests"]
    assert "closed_unavailable" in partial.envelope["data"]["service_requests"]


def test_daily_summary_surfaces_incomplete_flags_in_limitations(day, monkeypatch):
    """History, open-request and CCM pipeline truncation all surface in limitations."""

    from core.application.agent.daily_summary import ccm

    world, fake, _ = day
    engine, ids, _, runtime, _ = world

    # 1. crm_part["incomplete"] with with_trend=False must appear in limitations.
    monkeypatch.setattr(ds, "HISTORY_LIMIT", 1)
    outcome = execute(world, "daily_summary", {"day_from": DAY, "with_trend": False})
    assert outcome.status == "ok", outcome.envelope
    assert "trend" not in outcome.envelope["data"]
    assert any(
        "stage-history or quote-date reads hit the 1-record limit" in note
        for note in outcome.envelope["limitations"]
    )
    monkeypatch.setattr(ds, "HISTORY_LIMIT", 1000)

    # 2. open_now["incomplete"] appears in limitations (and hides per-person phrasing from
    # agent_manager profiles).
    monkeypatch.setattr(ds, "OPEN_LIMIT", 1)
    req_outcome = execute(world, "daily_summary", {"day_from": DAY, "part": "requests"})
    assert req_outcome.envelope["data"]["service_requests"]["open_now"]["incomplete"] is True
    assert any(
        "Open service requests exceeded the 1-record limit" in note
        and "per-person breakdowns" in note
        for note in req_outcome.envelope["limitations"]
    )
    manager = _chat_member(engine, "agent_manager", bitrix_user_id="91")
    mgr_outcome = execute(
        (engine, ids, manager, runtime, fake),
        "daily_summary",
        {"day_from": DAY, "part": "requests"},
    )
    open_notes = [
        note
        for note in mgr_outcome.envelope["limitations"]
        if "Open service requests exceeded the 1-record limit" in note
    ]
    assert open_notes and all("per-person" not in note for note in open_notes)
    monkeypatch.setattr(ds, "OPEN_LIMIT", 1000)

    # 3. CCM pipeline["incomplete"] appears in limitations.
    _ccm_portal(fake, monkeypatch)
    monkeypatch.setattr(ccm, "PIPELINE_LIMIT", 1)
    monkeypatch.setattr(ds, "PIPELINE_LIMIT", 1)
    ccm_outcome = execute(world, "daily_summary", {"day_from": DAY, "part": "ccm"})
    assert ccm_outcome.envelope["data"]["ccm"]["pipeline"]["incomplete"] is True
    assert any(
        "Open General pipeline deals exceeded the 1-record limit" in note
        for note in ccm_outcome.envelope["limitations"]
    )


def test_ccm_report_with_50_managers_folds_past_25_and_fits_under_32kib(day, monkeypatch):
    """part='ccm' with 50 managers folds breakdowns past 25 into 'others' so it fits 32 KiB."""

    world, fake, _ = day
    _, _, admin, runtime, _ = world
    _ccm_portal(fake, monkeypatch)
    managers = 50
    stage_ids = ("NEW", "PREPARATION", "18")
    deals = []
    staff = []
    activities = []
    deal_id = 500_000
    act_id = 600_000
    for idx in range(managers):
        uid = str(3000 + idx)
        staff.append(
            {
                "ID": uid,
                "NAME": f"Manager{idx:02d}",
                "LAST_NAME": f"LongSurname{idx:02d}",
                "WORK_POSITION": "CCM",
            }
        )
        # Top 25 managers hold 6 open deals (2 per stage, 1 idle); remaining 25 hold 3 (1 per
        # stage, 1 idle).
        per_stage = 2 if idx < 25 else 1
        for s_idx, stage_id in enumerate(stage_ids):
            for copy in range(per_stage):
                deal_id += 1
                deals.append(
                    {
                        "id": deal_id,
                        "categoryId": 0,
                        "title": f"CCM Deal {idx:02d}-{s_idx}-{copy}",
                        "stageId": stage_id,
                        "assignedById": int(uid),
                        "updatedTime": (
                            "2026-10-01T10:00:00+03:00"
                            if s_idx == 0 and copy == 0
                            else "2026-10-25T10:00:00+03:00"
                        ),
                        "createdTime": "2026-10-20T10:00:00+03:00",
                        QUOTED_AT_FIELD: "2026-10-22T00:00:00+03:00"
                        if stage_id == "NEW" and copy == 0
                        else "",
                    }
                )
        act_id += 1
        activities.append(
            {
                "ID": act_id,
                "OWNER_TYPE_ID": 2,
                "OWNER_ID": deal_id,
                "SUBJECT": f"Follow up {idx:02d}",
                "COMPLETED": "N",
                "DEADLINE": "2026-10-20T10:00:00-04:00",
                "RESPONSIBLE_ID": int(uid),
                "PROVIDER_ID": "CRM_TODO",
            }
        )
    fake.extra_deals = deals
    fake.activities = activities
    monkeypatch.setattr(test_agent_bitrix, "STAFF", staff)

    class FiftyCcmFunnel:
        def query(self, sql, params=None):
            if "in_month" in sql and "v_intakes_clean" in sql:
                return [
                    {
                        "ccm": f"CCM Manager {i:02d}",
                        "source_group": f"Channel Source {s}",
                        "on_days": s == 0,
                        "in_month": True,
                        "n": (managers - i) + s,
                    }
                    for i in range(managers)
                    for s in range(3)
                ]
            if "in_month" in sql and "v_sales_clean" in sql:
                return [
                    {
                        "ccm": f"CCM Manager {i:02d}",
                        "on_days": True,
                        "in_month": True,
                        "n": 2 if i < 25 else 1,
                        "premium": Decimal(10_000 if i < 25 else 5_000),
                    }
                    for i in range(managers)
                ]
            return [{"copied_ms": 1792888929883}]

    monkeypatch.setattr(ds, "funnel_client", lambda settings: FiftyCcmFunnel())

    outcome = execute(world, "daily_summary", {"day_from": DAY, "part": "ccm"})
    assert outcome.status == "ok", outcome.envelope
    raw_size = len(json.dumps(outcome.envelope, ensure_ascii=False).encode("utf-8"))
    assert raw_size <= 32_768

    ccm_data = outcome.envelope["data"]["ccm"]
    # Sheets: top 25 + 25 others row.
    sheets_rows = ccm_data["sheets"]["by_ccm"]
    assert len(sheets_rows) == ds.MODEL_BREAKDOWN_LIMIT + 1
    others_sheet = sheets_rows[-1]
    assert others_sheet["name"] == "25 others" and others_sheet["others"] == 25
    assert others_sheet["sales"] == 25 and others_sheet["sales_month"] == 25
    assert others_sheet["premium"] == "125000" and others_sheet["premium_month"] == "125000"
    assert others_sheet["sources"] is None
    assert others_sheet["conversion"] == round(100 * 25 / others_sheet["intakes_month"])

    # Pipeline: top 25 + 25 others row (remaining 25 managers x 3 deals = 75 deals, 25 idle).
    pipe_rows = ccm_data["pipeline"]["by_person"]
    assert len(pipe_rows) == ds.MODEL_BREAKDOWN_LIMIT + 1
    others_pipe = pipe_rows[-1]
    assert others_pipe["name"] == "25 others" and others_pipe["others"] == 25
    assert others_pipe["count"] == 75 and others_pipe["idle"] == 25
    assert others_pipe["stages"] == [
        {"name": "New lead", "count": 25},
        {"name": "Quoting", "count": 25},
        {"name": "Quoted", "count": 25},
    ]

    # Follow-ups and quoted_not_moved also fold past 25.
    assert len(ccm_data["follow_ups"]["by_person"]) == ds.MODEL_BREAKDOWN_LIMIT + 1
    assert ccm_data["follow_ups"]["by_person"][-1]["others"] == 25
    assert len(ccm_data["quoted_not_moved"]["by_person"]) == ds.MODEL_BREAKDOWN_LIMIT + 1
    assert ccm_data["quoted_not_moved"]["by_person"][-1]["others"] == 25

    # Limitations explain the folding without telling the model to re-call part='ccm'.
    folded_notes = [n for n in outcome.envelope["limitations"] if "'others'" in n]
    assert folded_notes
    assert "/summary ccm" in folded_notes[0]
    assert "call daily_summary with a single part" not in folded_notes[0]

    # Direct /summary path keeps all 50 managers unfolded.
    service = runtime.agent.service(admin, web_session_id=None)
    direct = ds.direct_summary(service, {"day_from": DAY, "part": "ccm"})
    assert direct.status == "ok", direct.envelope
    assert len(direct.envelope["data"]["ccm"]["sheets"]["by_ccm"]) == managers
    assert len(direct.envelope["data"]["ccm"]["pipeline"]["by_person"]) == managers


def test_single_part_shows_everyone_when_it_fits_and_folds_when_over_budget(day, monkeypatch):
    """Non-CCM single parts keep everyone when under budget, and fold to fit when oversized."""

    world, _, _ = day
    people = 40

    class ManyIntakesFunnel:
        def query(self, sql, params=None):
            if "v_intakes_clean" in sql:
                return [
                    {
                        "team": f"Team {i % 4}",
                        "ccm": f"Intake Manager {i:02d}",
                        "source_group": f"Source {i:02d}",
                        "returning_customer": False,
                        "n": people - i,
                    }
                    for i in range(people)
                ]
            if "v_sales_clean" in sql:
                return []
            return [{"copied_ms": 1792888929883}]

    monkeypatch.setattr(ds, "funnel_client", lambda settings: ManyIntakesFunnel())

    # Under budget: all 40 people returned unfolded.
    fits = execute(world, "daily_summary", {"day_from": DAY, "part": "intakes"})
    assert fits.status == "ok", fits.envelope
    assert len(fits.envelope["data"]["intakes"]["by_ccm"]) == people

    # Over budget: folds to top 25 + 'others' and explains why in limitations.
    monkeypatch.setattr(ds, "MODEL_SINGLE_PART_BUDGET", 500)
    tight = execute(world, "daily_summary", {"day_from": DAY, "part": "intakes"})
    assert tight.status == "ok", tight.envelope
    rows = tight.envelope["data"]["intakes"]["by_ccm"]
    assert len(rows) == ds.MODEL_BREAKDOWN_LIMIT + 1
    assert rows[-1] == {"name": "15 others", "others": 15, "count": 120}
    assert any("to fit the response size limit" in n for n in tight.envelope["limitations"])

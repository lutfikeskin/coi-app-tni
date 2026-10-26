"""The daily summary tool: sheets from a fake BigQuery, Bitrix from the fake portal."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pymupdf
import pytest

from core.application.agent.daily_summary import feature as ds
from core.application.agent.daily_summary.report import render_pdf, render_png
from core.application.agent.skills import skill_catalog_text
from core.application.bitrix_bot.formatting import linked_card
from core.application.errors import ResourceNotFoundError
from core.database import DocumentIssuance
from core.platform.unit_of_work import UnitOfWork
from integrations.bigquery import BigQueryClient, BigQueryError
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
        SUBJECT: 2,
        "createdTime": "2026-10-20T09:00:00",
    },
    {
        "id": 70012,
        "categoryId": 6,
        "title": "Failed Request",
        "stageId": "C6:LOSE",
        SUBJECT: 1,
        "createdTime": "2026-10-20T09:00:00",
    },
]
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
    engine, _, _, runtime, fake = bitrix_world
    funnel = stock_portal(runtime, fake, monkeypatch)
    with UnitOfWork(engine) as uow:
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
        {"name": "completed", "count": 1},
        {"name": "failed", "count": 1},
    ]
    assert requests["failed"] == [
        {"request_id": 70012, "title": "Failed Request", "subject": "Request documents"}
    ]
    assert data["certificates_issued"] == 2

    card = data["card"]
    assert card.startswith("**Daily summary: Fri, Oct 23, 2026**")
    assert "**Intakes: 3** (Ayaz 2, Anwar 1)" in card
    assert "- New 2, returning 1" in card
    assert "**Sales: 1** · $6,841 premium" in card
    assert "- By CCM: Jennie 1 ($6,841)" in card
    assert "- Quoted On The Day #200001 (Robin Hale)" in card
    assert "- Canceled Customer #200004 (Roberta Nash)" in card
    assert "**COIs issued: 2**" in card
    assert "Sheets as of Oct 24, 8:42 PM ET." in card
    assert "- Failed: Failed Request #70012, Request documents" in card
    linked = {e["id"] for e in outcome.envelope["evidence"] if e["kind"] == "crm_deal"}
    assert linked == {200001, 200003, 200004, 200005}
    assert {"kind": "crm_service_request", "id": 70012} in outcome.envelope["evidence"]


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
    ],
)
def test_a_bitrix_time_counts_on_its_eastern_day(moved, eastern_day):
    assert ds._eastern_day(moved) == eastern_day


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
    assert (
        "**Intakes and sales:** not available. The sales sheets are not connected."
        in (data["card"])
    )
    assert data["quoted"]["total"] == 2


def test_the_sheets_stay_when_bitrix_does_not_answer(day):
    world, fake, _ = day
    fake.fail = True
    data = execute(world, "daily_summary", {"day_from": DAY}).envelope["data"]
    assert data["intakes"]["total"] == 3
    assert "**Quoted:** not available." in data["card"]
    assert "**Service requests:** not available." in data["card"]


@pytest.mark.parametrize("role", ["chat", "operator"])
def test_only_admins_get_the_summary(day, role):
    """Bitrix-only chat members read Bitrix, but not agency-wide sales and premium."""

    from core.application.agent.registry import build_default_registry
    from core.application.authorization import UserRole
    from tests.agent_support import context_for

    world, fake, funnel = day
    engine, ids, _, runtime, _ = world
    context = context_for(1, role=UserRole(role))
    visible = {tool.name for tool in build_default_registry().visible_tools(context)}
    assert "daily_summary" not in visible
    calls = len(fake.calls)
    outcome = execute((engine, ids, context, runtime, fake), "daily_summary", {"day_from": DAY})
    assert outcome.status == "unavailable"
    assert len(fake.calls) == calls and funnel.params == []
    with UnitOfWork(engine) as uow:
        assert "daily-summary" not in skill_catalog_text(uow.session, context)
        assert "daily-summary" in skill_catalog_text(uow.session, world[2])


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


def test_the_chart_page_is_one_page_with_the_numbers_and_an_image(day):
    world, _, _ = day
    data = execute(world, "daily_summary", {"day_from": DAY, "with_trend": True}).envelope["data"]
    # A name Helvetica cannot draw is replaced, not a crash.
    data["trend"]["quotes_by_agent"][0]["name"] = "Şükrü Ağa"
    pdf = render_pdf(data)
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        assert document.page_count == 1
        text = document[0].get_text()
    for expected in (
        "Daily summary: Fri, Oct 23, 2026",
        "Other weekdays avg",
        "$6,841",
        "By CCM",
        "Jennie",
        "Quotes by agent",
        "?ükrü A?a",
        "Requests opened by subject",
        "Oct 24, 8:42 PM ET",
    ):
        assert expected in text, expected
    assert render_png(pdf).startswith(b"\x89PNG")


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


def test_only_listed_records_become_links_and_card_text_stays_inert():
    links = {"200001": "https://tni.bitrix24.com/crm/deal/details/200001/"}
    (message,) = linked_card(
        "**Quoted: 2**\n- [url=https://evil.example]Click[/url] #200001\n- Other #999", links
    )
    assert "[url=https://tni.bitrix24.com/crm/deal/details/200001/]#200001[/url]" in message
    assert "#999" in message and "details/999" not in message
    assert "[url=hxxps" not in message and "(url=hxxps://evil.example)Click(/url)" in message

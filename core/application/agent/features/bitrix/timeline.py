"""One deal's timeline and contacts: crm_deal_timeline and crm_deal_contacts."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from core import business_time
from core.application.agent.contracts import (
    Evidence,
    RemoteStep,
    ToolCall,
    ToolResult,
)
from core.application.agent.features.bitrix.common import (
    _UNTRUSTED,
    ACTIVITY_SELECT,
    COMMENT_SELECT,
    COMPANY_ENTITY_TYPE_ID,
    DEAL_CONTACT_LIMIT,
    OPEN_FIRST,
    DealRef,
    _activity_view,
    _comment_view,
    _contact_view,
    _free_text,
    _id,
    _people,
    _people_notes,
    _remote,
    _resolve_deal,
    _stages,
)
from integrations.bitrix.client import (
    DEAL_ENTITY_TYPE_ID,
    BitrixClient,
)

TIMELINE_ACTIVITIES = 10
TIMELINE_COMMENTS = 5
TIMELINE_STAGES = 10


class TimelineInput(DealRef):
    activities_before: int | None = Field(
        default=None,
        gt=0,
        description="For older activities: more.activities_before from the previous answer.",
    )
    comments_before: int | None = Field(
        default=None,
        gt=0,
        description="For older comments: more.comments_before from the previous answer.",
    )
    stage_history_before: int | None = Field(
        default=None,
        gt=0,
        description="For older stage changes: more.stage_history_before from the previous answer.",
    )


def _older(filter_: dict[str, Any], before: int | None) -> dict[str, Any]:
    return {**filter_, "<ID": before} if before else filter_


def _cursor(rows: list[dict], shown: int) -> int | None:
    """The last shown row's id when there are older rows, else None."""

    return _id(rows[shown - 1].get("ID")) if len(rows) > shown else None


def crm_deal_timeline(call: ToolCall, args: TimelineInput) -> RemoteStep:
    deal_id, linked = _resolve_deal(call, args)

    def work(client: BitrixClient) -> ToolResult:
        owner = {"OWNER_TYPE_ID": DEAL_ENTITY_TYPE_ID, "OWNER_ID": deal_id}
        activity_rows = (
            client.call(
                "crm.activity.list",
                {
                    "filter": _older(owner, args.activities_before),
                    "order": {"ID": "DESC"},
                    "select": ACTIVITY_SELECT,
                },
            ).get("result")
            or []
        )
        activities = activity_rows[:TIMELINE_ACTIVITIES]
        # Follow-ups still open, however old: the newest activities can hide them.
        open_page = client.call(
            "crm.activity.list",
            {
                "filter": {**owner, "COMPLETED": "N"},
                "order": OPEN_FIRST,
                "select": ACTIVITY_SELECT,
            },
        )
        open_rows = (open_page.get("result") or [])[:TIMELINE_ACTIVITIES]
        open_total = open_page.get("total")
        # Bitrix filters comments only by their owner: "<ID" and "start" are ignored
        # and every comment comes back, newest first. Older ones are cut here.
        comment_rows = [
            row
            for row in client.call(
                "crm.timeline.comment.list",
                {
                    "filter": {"ENTITY_ID": deal_id, "ENTITY_TYPE": "deal"},
                    "order": {"ID": "DESC"},
                    "select": COMMENT_SELECT,
                },
            ).get("result")
            or []
            if args.comments_before is None or (_id(row.get("ID")) or 0) < args.comments_before
        ]
        comments = comment_rows[:TIMELINE_COMMENTS]
        history = (
            client.call(
                "crm.stagehistory.list",
                {
                    "entityTypeId": DEAL_ENTITY_TYPE_ID,
                    "filter": _older({"OWNER_ID": deal_id}, args.stage_history_before),
                    "order": {"ID": "DESC"},
                    "select": ["ID", "CREATED_TIME", "STAGE_ID"],
                },
            ).get("result")
            or {}
        )
        stage_rows = history.get("items", []) if isinstance(history, dict) else history
        stages = _stages(client)
        names = _people(
            client,
            [row.get("RESPONSIBLE_ID") for row in (*activities, *open_rows)]
            + [row.get("AUTHOR_ID") for row in comments],
        )
        now = business_time.now()
        more = {
            "activities_before": _cursor(activity_rows, TIMELINE_ACTIVITIES),
            "comments_before": _cursor(comment_rows, TIMELINE_COMMENTS),
            "stage_history_before": _cursor(stage_rows, TIMELINE_STAGES),
        }
        data = {
            "deal_id": deal_id,
            "activities": [_activity_view(row, names, now) for row in activities],
            "open_activities": [_activity_view(row, names, now) for row in open_rows],
            "open_activities_total": int(open_total)
            if str(open_total).isdigit()
            else len(open_rows),
            "comments": [_comment_view(row, names) for row in comments],
            "stage_history": [
                {
                    "at": row.get("CREATED_TIME"),
                    "stage": stages.get(str(row.get("STAGE_ID")), str(row.get("STAGE_ID") or "")),
                }
                for row in stage_rows[:TIMELINE_STAGES]
            ],
            "more": more,
        }
        return ToolResult(
            data=data,
            evidence=[Evidence("crm_deal", deal_id), *(Evidence("policy", pid) for pid in linked)],
            has_more=any(more.values()),
            limitations=[
                _UNTRUSTED,
                f"activities holds the latest {TIMELINE_ACTIVITIES}, comments the latest "
                f"{TIMELINE_COMMENTS} and stage_history the latest {TIMELINE_STAGES}, each "
                "older than its cursor when one was given. more holds each section's cursor "
                "when it has older entries; pass it back as the same-named argument.",
                f"open_activities holds up to {TIMELINE_ACTIVITIES} not completed, however "
                "old, earliest deadline first, of open_activities_total; crm_open_activities "
                "with deal_id pages through them all.",
                *_people_notes(data),
            ],
        )

    return _remote(call, work)


def crm_deal_contacts(call: ToolCall, args: DealRef) -> RemoteStep:
    deal_id, _ = _resolve_deal(call, args)

    def work(client: BitrixClient) -> ToolResult:
        links = client.call("crm.deal.contact.items.get", {"id": deal_id}).get("result") or []
        linked_ids = [str(row.get("CONTACT_ID")) for row in links if _id(row.get("CONTACT_ID"))]
        contact_ids = linked_ids[:DEAL_CONTACT_LIMIT]
        contacts = []
        if contact_ids:
            rows = (
                client.call(
                    "crm.contact.list",
                    {
                        "filter": {"@ID": contact_ids},
                        "select": ["ID", "NAME", "LAST_NAME", "POST", "EMAIL", "PHONE"],
                    },
                ).get("result")
                or []
            )
            primary = {str(row.get("CONTACT_ID")): row.get("IS_PRIMARY") == "Y" for row in links}
            for row in rows:
                contacts.append(
                    {
                        "bitrix_contact_id": _id(row.get("ID")),
                        **_contact_view(row),
                        "primary": primary.get(str(row.get("ID")), False),
                    }
                )
        deal = (
            client.call("crm.item.get", {"entityTypeId": DEAL_ENTITY_TYPE_ID, "id": deal_id})
            .get("result", {})
            .get("item")
            or {}
        )
        company, company_id = None, _id(deal.get("companyId"))
        if company_id is not None:
            record = (
                client.call(
                    "crm.item.get",
                    {"entityTypeId": COMPANY_ENTITY_TYPE_ID, "id": int(deal["companyId"])},
                )
                .get("result", {})
                .get("item")
                or {}
            )
            company = _free_text(record.get("title"), 160)
        limitations = ["Contact details come from the CRM and may be out of date."]
        if len(linked_ids) > len(contact_ids):
            limitations.append(
                f"Only {len(contact_ids)} of the deal's {len(linked_ids)} contacts are shown; "
                "open the deal in Bitrix for the rest."
            )
        return ToolResult(
            data={
                "deal_id": deal_id,
                "bitrix_company_id": company_id,
                "company": company,
                "contacts": contacts,
            },
            evidence=[Evidence("crm_deal", deal_id)],
            limitations=limitations,
        )

    return _remote(call, work)

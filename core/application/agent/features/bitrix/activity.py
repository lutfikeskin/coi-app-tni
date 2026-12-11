"""Customer activity and open follow-ups: crm_customer_activity and crm_open_activities."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import Field, field_validator, model_validator

from core import business_time
from core.application.agent import crm_people
from core.application.agent.contracts import (
    Evidence,
    RemoteStep,
    ToolCall,
    ToolInput,
    ToolResult,
)
from core.application.agent.features.bitrix.common import (
    _UNTRUSTED,
    ACTIVITY_SELECT,
    BRIEF_SELECT,
    COMMENT_SELECT,
    COMPANY_ENTITY_TYPE_ID,
    CONTACT_ENTITY_TYPE_ID,
    DEADLINE_FLOOR,
    DEAL_LIST_LIMIT,
    MAX_CUSTOMER_DEALS,
    OPEN_FIRST,
    PEOPLE_GROUP_LIMIT,
    _activity_view,
    _batch_all,
    _batch_command,
    _category,
    _comment_view,
    _count,
    _day_after,
    _deal_brief,
    _id,
    _moment,
    _numbers_of,
    _people,
    _people_grouped,
    _people_notes,
    _pipeline,
    _policy_scope,
    _ranked,
    _remote,
    _stage_statuses,
    _stages,
)
from core.application.errors import (
    ProviderUnavailableError,
)
from integrations.bitrix.client import (
    CURRENT_POLICY_NUMBER_FIELD,
    DEAL_ENTITY_TYPE_ID,
    GENERAL_CATEGORY_ID,
    NEW_POLICY_NUMBER_FIELD,
    SERVICE_CATEGORY_ID,
    BitrixClient,
)

ACTIVITY_REQUESTS = 10
ACTIVITY_CONTACTS = 5
ACTIVITY_DEAL_SELECT = [
    "id",
    "title",
    "categoryId",
    "stageId",
    "contactIds",
    "companyId",
    NEW_POLICY_NUMBER_FIELD,
    CURRENT_POLICY_NUMBER_FIELD,
]
OWNER_TYPES = {
    DEAL_ENTITY_TYPE_ID: "deal",
    CONTACT_ENTITY_TYPE_ID: "contact",
    COMPANY_ENTITY_TYPE_ID: "company",
}
# How each source names its record in an activity's ``sources``.
SOURCE_KEYS = {
    "policy": "deal_id",
    "existing": "deal_id",
    "lead": "deal_id",
    "service_request": "request_id",
    "contact": "bitrix_contact_id",
    "company": "bitrix_company_id",
}


class CustomerActivityInput(ToolInput):
    customer_id: int | None = Field(
        default=None, gt=0, description="Application customer id: all their policies."
    )
    policy_id: int | None = Field(default=None, gt=0, description="Application policy id.")
    bitrix_company_id: int | None = Field(
        default=None, gt=0, description="Bitrix company id from crm_customer_search."
    )
    bitrix_contact_id: int | None = Field(
        default=None, gt=0, description="Bitrix contact id from crm_customer_search."
    )
    limit: int = Field(default=10, ge=1, le=20)

    @model_validator(mode="after")
    def _one(self):
        refs = (self.customer_id, self.policy_id, self.bitrix_company_id, self.bitrix_contact_id)
        if len([v for v in refs if v is not None]) != 1:
            raise ValueError(
                "Give exactly one of customer_id, policy_id, bitrix_company_id or "
                "bitrix_contact_id."
            )
        return self


def crm_customer_activity(call: ToolCall, args: CustomerActivityInput) -> RemoteStep:
    scope = _policy_scope(call, args.policy_id, args.customer_id)
    deal_ids, numbers, linked = scope["deal_ids"], scope["numbers"], scope["policy_ids"]
    policies_cut = scope["cut"]

    def work(client: BitrixClient) -> ToolResult:
        if args.bitrix_company_id is not None:
            deal_filter = {"categoryId": GENERAL_CATEGORY_ID, "companyId": args.bitrix_company_id}
        elif args.bitrix_contact_id is not None:
            deal_filter = {
                "categoryId": GENERAL_CATEGORY_ID,
                "@contactIds": [args.bitrix_contact_id],
            }
        else:
            deal_filter = {"@id": deal_ids} if deal_ids else None
        deals = []
        if deal_filter is not None:
            deals = list(
                client.iter_deal_items(
                    select=ACTIVITY_DEAL_SELECT,
                    filter_=deal_filter,
                    max_records=MAX_CUSTOMER_DEALS + 1,
                )
            )
        deals_cut = len(deals) > MAX_CUSTOMER_DEALS
        deals = [d for d in deals[:MAX_CUSTOMER_DEALS] if _category(d) == GENERAL_CATEGORY_ID]
        if args.bitrix_contact_id is not None:
            contacts = [args.bitrix_contact_id]
        else:
            contacts = sorted({c for d in deals for c in d.get("contactIds") or [] if _id(c)})
            contacts = [int(c) for c in contacts[:ACTIVITY_CONTACTS]]
        companies = sorted({c for d in deals if (c := _id(d.get("companyId")))})[:2]
        if args.bitrix_company_id is not None:
            companies = [args.bitrix_company_id]

        # Service requests carry the policy's number and the customer's contact.
        wanted_numbers = sorted(set(numbers) | _numbers_of(deals))
        request_filter: dict[str, Any] = {"categoryId": SERVICE_CATEGORY_ID}
        if wanted_numbers and args.bitrix_contact_id is None:
            request_filter[f"@{NEW_POLICY_NUMBER_FIELD}"] = wanted_numbers
        elif contacts:
            request_filter["@contactIds"] = contacts
        requests = []
        if len(request_filter) > 1:
            requests = list(
                client.iter_deal_items(
                    select=ACTIVITY_DEAL_SELECT,
                    filter_=request_filter,
                    max_records=ACTIVITY_REQUESTS + 1,
                )
            )
        requests_cut = len(requests) > ACTIVITY_REQUESTS
        requests = requests[:ACTIVITY_REQUESTS]

        owners = [
            *((_pipeline(d), DEAL_ENTITY_TYPE_ID, int(d["id"])) for d in deals),
            *(("service_request", DEAL_ENTITY_TYPE_ID, int(r["id"])) for r in requests),
            *(("contact", CONTACT_ENTITY_TYPE_ID, cid) for cid in contacts),
            *(("company", COMPANY_ENTITY_TYPE_ID, cid) for cid in companies),
        ]
        commands: dict[str, str] = {}
        for n, (_, type_id, owner_id) in enumerate(owners):
            commands[f"a{n}"] = _batch_command(
                "crm.activity.list",
                {
                    "filter": {"OWNER_TYPE_ID": type_id, "OWNER_ID": owner_id},
                    "order": {"ID": "DESC"},
                    "select": ACTIVITY_SELECT,
                },
            )
            commands[f"c{n}"] = _batch_command(
                "crm.timeline.comment.list",
                {
                    "filter": {"ENTITY_ID": owner_id, "ENTITY_TYPE": OWNER_TYPES[type_id]},
                    "order": {"ID": "DESC"},
                    "select": COMMENT_SELECT,
                },
            )
        found = _batch_all(client, commands)
        if commands and found["failed"] >= set(commands):
            raise ProviderUnavailableError(
                "Bitrix refused the activity read.", error_code="crm.refused"
            )

        # An activity bound to the deal and its contact is listed under both: kept once.
        merged: dict[tuple[str, str], dict[str, Any]] = {}
        more = False
        for n, (source, _, owner_id) in enumerate(owners):
            label = {"source": source, SOURCE_KEYS[source]: owner_id}
            for kind, key in (("activity", f"a{n}"), ("comment", f"c{n}")):
                more = more or key in found["next"]
                rows = found["result"].get(key)
                for row in rows if isinstance(rows, list) else []:
                    if _id(row.get("ID")) is None:
                        continue
                    entry = merged.setdefault(
                        (kind, str(row["ID"])), {"kind": kind, "row": row, "sources": []}
                    )
                    entry["sources"].append(label)
        oldest = datetime.min.replace(tzinfo=UTC)
        ordered = sorted(
            merged.values(),
            key=lambda entry: _moment(entry["row"].get("CREATED")) or oldest,
            reverse=True,
        )
        shown = ordered[: args.limit]
        names = _people(
            client,
            [e["row"].get("RESPONSIBLE_ID") or e["row"].get("AUTHOR_ID") for e in shown],
        )
        now = business_time.now()
        entries = [
            {
                "kind": entry["kind"],
                **(
                    _activity_view(entry["row"], names, now)
                    if entry["kind"] == "activity"
                    else _comment_view(entry["row"], names)
                ),
                "sources": entry["sources"],
            }
            for entry in shown
        ]

        limitations = [
            _UNTRUSTED,
            "Newest first, merged from the customer's General pipeline deals, the service "
            "requests on their policies, and their contacts and company; the latest 50 "
            "activities and comments of each are read.",
            "A service request's request_id is a deal id: crm_deal_get, crm_deal_timeline and "
            "crm_comment_prepare take it as deal_id.",
        ]
        if policies_cut or deals_cut:
            limitations.append(
                f"Only the {MAX_CUSTOMER_DEALS} newest policies or deals were read; activity on "
                "older ones may be missing."
            )
        if requests_cut:
            limitations.append(f"Only the {ACTIVITY_REQUESTS} newest service requests were read.")
        if found["failed"]:
            limitations.append(
                "Bitrix refused part of the activity read, so some activity may be missing."
            )
        limitations += _people_notes(entries)
        return ToolResult(
            data={
                "sources_checked": {
                    "deals": [int(d["id"]) for d in deals],
                    "service_requests": [int(r["id"]) for r in requests],
                    "bitrix_contact_ids": contacts,
                    "bitrix_company_ids": companies,
                },
                "returned": len(entries),
                "entries": entries,
            },
            evidence=[
                *(Evidence("crm_deal", int(d["id"])) for d in deals[:5]),
                *(Evidence("crm_service_request", int(r["id"])) for r in requests[:5]),
                *(Evidence("policy", pid) for pid in linked[:5]),
            ],
            has_more=more or len(ordered) > args.limit,
            limitations=limitations,
        )

    return _remote(call, work)


class OpenActivitiesInput(ToolInput):
    responsible: str = Field(
        default="any",
        min_length=1,
        max_length=80,
        description='"me" (the person asking), part of a name, a Bitrix user id, or "any".',
    )
    overdue_only: bool = Field(default=False, description="Only activities past their deadline.")
    due_within_days: int | None = Field(
        default=None,
        ge=0,
        le=90,
        description="Only activities due within this many days, overdue ones included.",
    )
    due_from: str | None = Field(
        default=None,
        description="YYYY-MM-DD: only activities due on or after this day (US Eastern). With "
        "overdue_only, the ones missed since then, such as this week's.",
    )
    due_to: str | None = Field(
        default=None, description="YYYY-MM-DD: only activities due on or before this day."
    )
    deal_id: int | None = Field(
        default=None,
        gt=0,
        description="Only this deal's activities: a policy deal, lead or service request.",
    )
    by_responsible: bool = Field(
        default=False,
        description="Also count the matching activities per person, such as overdue tasks "
        "per CCM, among Bitrix's active staff and the people this application knows.",
    )
    page: int = Field(default=1, ge=1, le=50)
    limit: int = Field(default=10, ge=1, le=DEAL_LIST_LIMIT)

    @field_validator("due_from", "due_to")
    @classmethod
    def _date(cls, value: str | None) -> str | None:
        return None if value is None else date.fromisoformat(value).isoformat()

    @model_validator(mode="after")
    def _window(self):
        if self.overdue_only and self.due_within_days is not None:
            raise ValueError("Give overdue_only or due_within_days, not both.")
        if self.due_within_days is not None and (self.due_from or self.due_to):
            raise ValueError("Give due_within_days or due_from/due_to, not both.")
        if self.due_from and self.due_to and self.due_from > self.due_to:
            raise ValueError("A date range must start on or before its end.")
        return self


def _day_start(day: str) -> datetime:
    """Midnight US Eastern at the start of ``day`` (YYYY-MM-DD)."""

    return datetime.combine(date.fromisoformat(day), datetime.min.time(), business_time.EASTERN)


def _owner_view(
    row: dict, deals: dict[int, dict], stages: dict[str, str], statuses: dict[str, str]
) -> dict[str, Any]:
    """What an activity belongs to: a deal's brief, or a contact or company id."""

    type_id, owner_id = str(row.get("OWNER_TYPE_ID") or ""), _id(row.get("OWNER_ID"))
    if type_id == str(DEAL_ENTITY_TYPE_ID):
        deal = deals.get(owner_id)
        return _deal_brief(deal, stages, statuses) if deal else {"deal_id": owner_id}
    if type_id == str(CONTACT_ENTITY_TYPE_ID):
        return {"bitrix_contact_id": owner_id}
    if type_id == str(COMPANY_ENTITY_TYPE_ID):
        return {"bitrix_company_id": owner_id}
    return {"owner_type_id": _id(type_id), "owner_id": owner_id}


def crm_open_activities(call: ToolCall, args: OpenActivitiesInput) -> RemoteStep:
    wanted = None
    everyone = args.responsible.strip().casefold() == "any"
    known = crm_people.known_people(call) if not everyone or args.by_responsible else {}
    if not everyone:
        wanted = crm_people.person(call, args.responsible, known)
    now = business_time.now()

    def work(client: BitrixClient) -> ToolResult:
        person = None if wanted is None else crm_people.resolve(client, {"r": wanted})["r"]
        filter_: dict[str, Any] = {"COMPLETED": "N"}
        applied: dict[str, Any] = {"responsible": None}
        if person is not None:
            filter_["RESPONSIBLE_ID"] = person[0]
            applied["responsible"] = {"bitrix_user_id": int(person[0]), "name": person[1]}
        if args.deal_id is not None:
            filter_ |= {"OWNER_TYPE_ID": DEAL_ENTITY_TYPE_ID, "OWNER_ID": args.deal_id}
            applied["deal_id"] = args.deal_id
        if args.overdue_only or args.due_within_days is not None or args.due_from or args.due_to:
            # A lower bound keeps activities without a deadline out of a deadline window.
            filter_[">=DEADLINE"] = DEADLINE_FLOOR
        if args.due_from:
            filter_[">=DEADLINE"] = _day_start(args.due_from).isoformat(timespec="seconds")
            applied["due_from"] = args.due_from
        # The earliest end wins: overdue (before now) and the end of the due range.
        ends = []
        if args.overdue_only:
            ends.append(now)
            applied["due_before"] = now.isoformat(timespec="seconds")
        if args.due_to:
            ends.append(_day_start(_day_after(args.due_to)))
            applied["due_to"] = args.due_to
        if ends:
            filter_["<DEADLINE"] = min(ends).isoformat(timespec="seconds")
        elif args.due_within_days is not None:
            until = (now + timedelta(days=args.due_within_days)).isoformat(timespec="seconds")
            filter_["<=DEADLINE"] = applied["due_by"] = until
        start = (args.page - 1) * args.limit
        data = client.call(
            "crm.activity.list",
            {"filter": filter_, "order": OPEN_FIRST, "select": ACTIVITY_SELECT, "start": start},
        )
        rows = [row for row in data.get("result") or [] if _id(row.get("ID")) is not None]
        rows = rows[: args.limit]
        total = int(data["total"]) if str(data.get("total")).isdigit() else None
        deal_ids = sorted(
            {
                owner
                for row in rows
                if str(row.get("OWNER_TYPE_ID")) == str(DEAL_ENTITY_TYPE_ID)
                and (owner := _id(row.get("OWNER_ID")))
            }
        )
        deals = {}
        if deal_ids:
            deals = {
                int(item["id"]): item
                for item in client.iter_deal_items(
                    select=BRIEF_SELECT, filter_={"@id": deal_ids}, max_records=len(deal_ids)
                )
                if _id(item.get("id")) is not None
            }
        stages, statuses = (_stages(client), _stage_statuses(client)) if deals else ({}, {})
        names = _people(client, [row.get("RESPONSIBLE_ID") for row in rows])
        activities = [
            {
                "activity_id": int(row["ID"]),
                **_activity_view(row, names, now),
                "on": _owner_view(row, deals, stages, statuses),
            }
            for row in rows
        ]
        evidence = []
        for deal_id in deal_ids:
            if deal_id in deals:
                kind = _pipeline(deals[deal_id]) == "service_request"
                evidence.append(Evidence("crm_service_request" if kind else "crm_deal", deal_id))
        has_more = (
            start + len(activities) < total if total is not None else data.get("next") is not None
        )
        result: dict[str, Any] = {
            "filters": applied,
            "total": total,
            "page": args.page,
            "returned": len(activities),
            "activities": activities,
        }
        limitations = [
            _UNTRUSTED,
            "Open means not completed in Bitrix; overdue means its deadline has passed. "
            "Earliest deadline first; activities without a deadline can come first. "
            "Follow-up tasks created on deals are Bitrix to-do activities and are included.",
            *_people_notes(activities),
        ]
        if args.by_responsible:
            staff_read = True
            if person is not None:
                people = {person[0]: person[1] or ""}
            else:
                people, staff_read = crm_people.group_people(client, known)
            ordered = sorted(people.items(), key=lambda pair: (pair[1], pair[0]))
            ordered = ordered[:PEOPLE_GROUP_LIMIT]
            commands = {
                f"person{n}": _batch_command(
                    "crm.activity.list",
                    {"filter": {**filter_, "RESPONSIBLE_ID": uid}, "select": ["ID"]},
                )
                for n, (uid, _) in enumerate(ordered)
            }
            found = _batch_all(client, commands) if commands else None
            per_person = [
                {
                    "responsible": people[uid] or None,
                    "bitrix_user_id": int(uid),
                    "count": _count(found, key) if found else None,
                }
                for key, (uid, _) in zip(commands, ordered, strict=True)
            ]
            result["by_responsible"] = _ranked(per_person, total, True, "responsible")
            limitations.append(_people_grouped("responsible", "activities", staff_read))
            if len(people) > PEOPLE_GROUP_LIMIT:
                limitations.append(
                    f"Only {PEOPLE_GROUP_LIMIT} of the {len(people)} people, in name order, are "
                    "counted by name; pass responsible to count one of the others."
                )
        return ToolResult(
            data=result,
            evidence=evidence,
            has_more=has_more,
            page=args.page,
            limitations=limitations,
        )

    return _remote(call, work)

"""Customer Service pipeline: crm_service_requests and crm_service_request_summary."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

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
    COUNT_COMMAND_LIMIT,
    MAX_CUSTOMER_DEALS,
    PEOPLE_GROUP_LIMIT,
    PERSON_DESCRIPTION,
    REQUEST_REFS,
    REQUEST_STATUS,
    SERVICE_SELECT,
    DealRef,
    _batch_all,
    _category,
    _count,
    _day_after,
    _deal_listing,
    _deal_page,
    _enums,
    _free_text,
    _id,
    _named,
    _numbers_of,
    _option,
    _people,
    _people_grouped,
    _people_notes,
    _pipeline,
    _policy_scope,
    _ranked,
    _remote,
    _resolve_deal,
    _service_view,
    _stage_semantics,
    _stages,
    _text,
)
from core.application.errors import (
    ApplicationValidationError,
    ProviderUnavailableError,
    ResourceNotFoundError,
)
from integrations.bitrix.client import (
    GENERAL_CATEGORY_ID,
    NEW_POLICY_NUMBER_FIELD,
    SERVICE_CATEGORY_ID,
    SERVICE_RESPONSIBLE_FIELD,
    SERVICE_SUBJECT_FIELD,
    BitrixApiError,
    BitrixClient,
    stage_status,
)


class ServiceRequestsInput(ToolInput):
    policy_id: int | None = Field(default=None, gt=0, description="Application policy id.")
    deal_id: int | None = Field(default=None, gt=0, description="Bitrix policy deal id.")
    customer_id: int | None = Field(
        default=None, gt=0, description="Application customer id: requests on all their policies."
    )
    bitrix_company_id: int | None = Field(
        default=None,
        gt=0,
        description="Bitrix company id from crm_customer_search: requests on its policy deals.",
    )
    bitrix_contact_id: int | None = Field(
        default=None,
        gt=0,
        description="Bitrix contact id from crm_customer_search: requests with this contact.",
    )
    responsible: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        description="Only requests of this CSR (the request's Responsible): "
        + PERSON_DESCRIPTION
        + " On its own, all their requests.",
    )
    subject: str | None = Field(
        default=None,
        min_length=2,
        max_length=60,
        description="Part of the request subject: every subject containing it, so cancel "
        "matches Cancel Policy, Pending Cancel and Send cancelation forms for signature.",
    )
    stage: str | None = Field(
        default=None,
        min_length=2,
        max_length=60,
        description="Part of a Customer Service stage name, such as Need to call back.",
    )
    created_from: str | None = Field(default=None, description="YYYY-MM-DD: opened on or after.")
    created_to: str | None = Field(default=None, description="YYYY-MM-DD: opened on or before.")
    unassigned: bool = Field(
        default=False,
        description="Only requests whose CSR is not one of Bitrix's active staff: nobody, or "
        "someone who left.",
    )
    status: Literal["open", "closed", "all"] = "all"
    page: int = Field(default=1, ge=1, le=50)
    limit: int = Field(default=10, ge=1, le=20)

    @field_validator("created_from", "created_to")
    @classmethod
    def _date(cls, value: str | None) -> str | None:
        return None if value is None else date.fromisoformat(value).isoformat()

    @model_validator(mode="after")
    def _one(self):
        given = [name for name in REQUEST_REFS if getattr(self, name) is not None]
        filtered = (
            self.responsible
            or self.subject
            or self.stage
            or self.created_from
            or self.created_to
            or self.unassigned
            or self.status != "all"
        )
        if len(given) > 1 or not (given or filtered):
            raise ValueError(
                "Give one of policy_id, deal_id, customer_id, bitrix_company_id or "
                "bitrix_contact_id, or list requests across the agency by responsible, "
                "subject, stage, status, created dates or unassigned."
            )
        if self.unassigned and self.responsible:
            raise ValueError("Give responsible or unassigned, not both.")
        if self.created_from and self.created_to and self.created_from > self.created_to:
            raise ValueError("A date range must start on or before its end.")
        return self


def _service_stage_filter(client: BitrixClient, args: ServiceRequestsInput) -> list[str] | None:
    """The Customer Service stages ``status`` and ``stage`` select; None when neither does."""

    if args.status == "all" and not args.stage:
        return None
    prefix = f"C{SERVICE_CATEGORY_ID}:"
    semantics = _stage_semantics(client)
    service = [stage for stage in semantics if stage.startswith(prefix)]
    if not service:
        # An empty stage filter would list every request, closed ones included.
        raise ProviderUnavailableError(
            "Bitrix did not list the Customer Service stages.", error_code="crm.unavailable"
        )
    chosen = [
        stage
        for stage in service
        if args.status == "all" or (semantics[stage] == "process") == (args.status == "open")
    ]
    if args.stage:
        names = _stages(client)
        chosen = [s for s in chosen if args.stage.casefold() in names.get(s, "").casefold()]
        if not chosen:
            listed = ", ".join(names[s] for s in service if names.get(s))
            raise ApplicationValidationError(
                _text(
                    "No Customer Service stage with that status contains that text. "
                    f"Stages: {listed}.",
                    600,
                ),
                error_code="crm.unknown_stage",
            )
    return chosen


def _subject_options(client: BitrixClient, text: str) -> dict[str, str]:
    """The subject options whose label contains ``text``, by option id."""

    subjects = _enums(client)[SERVICE_SUBJECT_FIELD]
    options = {o: label for o, label in subjects.items() if text.casefold() in label.casefold()}
    if not options:
        listed = ", ".join(label for label in subjects.values() if label)
        raise ApplicationValidationError(
            _text(f"No service request subject contains that text. Subjects: {listed}.", 600),
            error_code="crm.unknown_subject",
        )
    return options


def _contact_names(client: BitrixClient, ids: list[int]) -> dict[int, str] | None:
    """Contact names by id in one request; None when Bitrix refused it."""

    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return {}
    try:
        rows = (
            client.call(
                "crm.contact.list",
                {"filter": {"@ID": wanted}, "select": ["ID", "NAME", "LAST_NAME"]},
            ).get("result")
            or []
        )
    except BitrixApiError:
        return None
    names = {}
    for row in rows:
        name = _free_text(" ".join(filter(None, [row.get("NAME"), row.get("LAST_NAME")])), 120)
        if (cid := _id(row.get("ID"))) is not None and name:
            names[cid] = name
    return names


def crm_service_requests(call: ToolCall, args: ServiceRequestsInput) -> RemoteStep:
    known = crm_people.known_people(call) if args.responsible or args.unassigned else {}
    wanted = crm_people.person(call, args.responsible, known) if args.responsible else None
    agency = all(getattr(args, name) is None for name in REQUEST_REFS)
    if args.deal_id is not None:
        deal_id, policy_ids = _resolve_deal(call, DealRef(deal_id=args.deal_id))
        scope = {"deal_ids": [deal_id], "numbers": [], "policy_ids": policy_ids, "cut": False}
    else:
        scope = _policy_scope(call, args.policy_id, args.customer_id)
    # Only an application policy or customer has policies to count.
    checked = args.policy_id is not None or args.customer_id is not None

    def work(client: BitrixClient) -> ToolResult:
        person = None if wanted is None else crm_people.resolve(client, {"r": wanted})["r"]
        by_person = {SERVICE_RESPONSIBLE_FIELD: person[0]} if person else {}
        select = ["id", "categoryId", "contactIds", NEW_POLICY_NUMBER_FIELD]
        company_cut = False
        deals: list[dict] = []
        if args.bitrix_company_id is not None:
            company = {"categoryId": GENERAL_CATEGORY_ID, "companyId": args.bitrix_company_id}

            def company_deals(filter_: dict[str, Any]) -> list[dict]:
                return list(
                    client.iter_deal_items(
                        select=select, filter_=filter_, max_records=MAX_CUSTOMER_DEALS + 1
                    )
                )

            deals = company_deals({**company, f"!{NEW_POLICY_NUMBER_FIELD}": ""})
            if not deals:
                # No deal has a policy number: match requests by the contacts on the
                # company's General deals instead.
                deals = company_deals(company)
            company_cut = len(deals) > MAX_CUSTOMER_DEALS
            deals = deals[:MAX_CUSTOMER_DEALS]
        elif scope["deal_ids"]:
            deals = list(
                client.iter_deal_items(
                    select=select,
                    filter_={"@id": scope["deal_ids"]},
                    max_records=len(scope["deal_ids"]),
                )
            )
            # A policy's number still matches when its linked deal is gone.
            if not deals and not scope["numbers"]:
                raise ResourceNotFoundError("That deal was not found in Bitrix.")
        wrong = [int(d["id"]) for d in deals if _category(d) != GENERAL_CATEGORY_ID]
        if wrong:
            raise ApplicationValidationError(
                f"Deal #{wrong[0]} is not a policy deal. Pass the policy, the customer, or the "
                "policy's deal from crm_deal_search.",
                error_code="crm.wrong_pipeline",
            )
        numbers = sorted(set(scope["numbers"]) | _numbers_of(deals))
        contacts = sorted({int(c) for d in deals for c in d.get("contactIds") or []})
        if args.bitrix_contact_id is not None:
            numbers, contacts = [], [args.bitrix_contact_id]
        semantics = _stage_semantics(client)
        # Filters on the requests themselves, applied however they are matched.
        narrow: dict[str, Any] = {}
        applied: dict[str, Any] = {}
        chosen = _service_stage_filter(client, args)
        if chosen is not None:
            narrow["@stageId"] = chosen
            if args.stage:
                stage_names = _stages(client)
                applied["stages"] = [stage_names.get(stage) or stage for stage in chosen]
        if args.subject:
            options = _subject_options(client, args.subject)
            narrow[f"@{SERVICE_SUBJECT_FIELD}"] = list(options)
            applied["subjects"] = list(options.values())
        if args.created_from:
            narrow[">=createdTime"] = applied["created_from"] = args.created_from
        if args.created_to:
            narrow["<createdTime"] = _day_after(args.created_to)
            applied["created_to"] = args.created_to
        staff_read = None
        if args.unassigned:
            people, staff_read = crm_people.group_people(client, known)
            if not people:
                # Without anyone to leave out, every request would pass for unassigned.
                raise ProviderUnavailableError(
                    "Bitrix's staff list did not answer, so requests without a CSR cannot be "
                    "told apart. Try again shortly.",
                    error_code="crm.unavailable",
                )
            narrow[f"!@{SERVICE_RESPONSIBLE_FIELD}"] = sorted(people)
            applied["unassigned"] = True

        def matching(match: dict[str, Any]) -> tuple[list[dict], int | None, bool]:
            filter_ = {"categoryId": SERVICE_CATEGORY_ID, **match, **narrow, **by_person}
            return _deal_page(
                client, filter_, SERVICE_SELECT, {"id": "DESC"}, args.page, args.limit
            )

        basis, items, total, has_more = None, [], 0, False
        by_number = {f"@{NEW_POLICY_NUMBER_FIELD}": numbers}
        if numbers:
            basis = "policy_number"
            items, total, has_more = matching(by_number)
        none_match = total == 0 if total is not None else not items
        if basis is not None and none_match and (narrow or by_person):
            # Requests carrying the number in another status, or another CSR's, or outside
            # the other filters, still rule out the contacts.
            carried, _, _ = _deal_page(
                client,
                {"categoryId": SERVICE_CATEGORY_ID, **by_number},
                ["id"],
                {"id": "DESC"},
                1,
                1,
            )
            none_match = not carried
        # No request carries the number: the contacts on the deals may still have some.
        if contacts and (basis is None or none_match):
            basis = "contact"
            items, total, has_more = matching({"@contactIds": contacts})
        if agency:
            basis = "responsible" if person else "agency"
            items, total, has_more = matching({})
        stages, enums = (_stages(client), _enums(client)) if items else ({}, {})
        names = _people(client, [item.get(SERVICE_RESPONSIBLE_FIELD) for item in items])
        firsts = [_id((item.get("contactIds") or [None])[0]) for item in items]
        customers = _contact_names(client, [cid for cid in firsts if cid is not None])
        requests = []
        for item, first in zip(items, firsts, strict=True):
            view = _service_view(item, stages, semantics, enums)
            view["contact"] = (customers or {}).get(first)
            view["responsible"] = _named(names, item.get(SERVICE_RESPONSIBLE_FIELD))
            if contacts:
                view["same_customer"] = bool(set(contacts) & set(item.get("contactIds") or []))
            requests.append(view)
        limitations = [
            _UNTRUSTED,
            "Newest first; total counts every matching request. title is the request's "
            "title, usually the customer's name; contact is the name of its first contact.",
            *_people_notes(requests),
        ]
        if customers is None:
            limitations.append("Bitrix did not return the contacts' names: contact is unknown.")
        if agency:
            limitations.append(
                "Across the agency: every request matching the filters, not one customer's."
            )
        if args.unassigned:
            limitations.append(
                "Unassigned means the CSR (Responsible) is not one of "
                + (
                    "Bitrix's active staff or the people this application knows: nobody, or "
                    "someone who left."
                    if staff_read
                    else "the people this application knows; Bitrix's staff list was "
                    "unavailable, so some of these may have a current CSR."
                )
            )
        if args.bitrix_contact_id is not None:
            limitations.append("Matched by the Bitrix contact, across all their policies.")
        elif basis is None and args.bitrix_company_id is not None:
            limitations.append(
                "The company has no General pipeline deals with a policy number or a contact, "
                "so no requests matched."
            )
        elif basis is None:
            limitations.append("There is no policy number or contact to match on.")
        elif basis == "contact" and numbers:
            limitations.append(
                "No request carries the policy number, so requests were matched by the "
                "contacts on the policy deals and may include the customer's other policies."
            )
        elif basis == "contact" and args.bitrix_company_id is not None:
            limitations.append(
                "None of the company's deals has a New policy #, so requests were matched by "
                "the contacts on its deals."
            )
        elif basis == "contact":
            limitations.append(
                "The policy deal has no New policy #, so requests were matched by its contact "
                "and may include the customer's other policies."
            )
        if company_cut:
            limitations.append(
                f"Only the company's {MAX_CUSTOMER_DEALS} newest deals were used; requests on "
                "older policies may be missing."
            )
        if scope["cut"]:
            limitations.append(
                f"Only the customer's {MAX_CUSTOMER_DEALS} newest policies were checked; "
                "requests on older policies may be missing."
            )
        data = {
            "matched_by": basis,
            "status_filter": args.status,
            "filters": applied,
            "total": total,
            "page": args.page,
            "returned": len(requests),
            "requests": requests,
        }
        if person is not None:
            data["responsible"] = {"bitrix_user_id": int(person[0]), "name": person[1]}
        if checked:
            data["policies_checked"] = len(scope["policy_ids"])
            data["policies_without_deal"] = scope["without_deal"]
            if scope["without_deal"]:
                limitations.append(
                    "policies_without_deal are not linked to a Bitrix deal: they are matched "
                    "by policy number only, not by contact."
                )
        return ToolResult(
            data=data,
            evidence=[
                *(Evidence("crm_deal", int(d["id"])) for d in deals[:5]),
                # Every listed request: the Bitrix chat links the ones the answer names.
                *(Evidence("crm_service_request", r["request_id"]) for r in requests),
                *(Evidence("policy", pid) for pid in scope["policy_ids"][:5]),
            ],
            has_more=has_more,
            page=args.page,
            limitations=limitations,
        )

    return _remote(call, work)


SUMMARY_NEWEST_LIMIT = 10
SUMMARY_SELECT = [
    "id",
    "title",
    "categoryId",
    "stageId",
    "createdTime",
    NEW_POLICY_NUMBER_FIELD,
    SERVICE_SUBJECT_FIELD,
]


class ServiceRequestSummaryInput(ToolInput):
    status: Literal["open", "closed", "all"] = Field(
        default="open",
        description="open: still in progress. closed: completed, failed or cancelled.",
    )
    created_since: str | None = Field(
        default=None, description="YYYY-MM-DD: only requests opened on or after this date."
    )
    created_to: str | None = Field(
        default=None,
        description="YYYY-MM-DD: only requests opened on or before this date, such as the "
        "last day of last month.",
    )
    closed_since: str | None = Field(
        default=None,
        description="YYYY-MM-DD: only requests closed (completed or failed) on or after this "
        "date. Sets status to closed.",
    )
    closed_to: str | None = Field(
        default=None,
        description="YYYY-MM-DD: only requests closed on or before this date. Sets status to "
        "closed.",
    )
    oldest_first: bool = Field(
        default=False,
        description="List the oldest matching requests instead of the newest, such as the "
        "requests open longest.",
    )
    limit: int = Field(
        default=5,
        ge=0,
        le=SUMMARY_NEWEST_LIMIT,
        description="How many of the newest matching requests to list.",
    )
    responsible: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        description="Only requests of this CSR (the request's Responsible): " + PERSON_DESCRIPTION,
    )
    by_responsible: bool = Field(
        default=False,
        description="Also count per CSR, among the Bitrix users this application knows.",
    )

    @field_validator("created_since", "created_to", "closed_since", "closed_to")
    @classmethod
    def _date(cls, value: str | None) -> str | None:
        return None if value is None else date.fromisoformat(value).isoformat()

    @model_validator(mode="after")
    def _closed(self):
        for start, end in (
            (self.created_since, self.created_to),
            (self.closed_since, self.closed_to),
        ):
            if start and end and start > end:
                raise ValueError("A date range must start on or before its end.")
        if self.closed_since or self.closed_to:
            if "status" in self.model_fields_set and self.status != "closed":
                raise ValueError("closed dates count closed requests; status must be closed.")
            self.status = "closed"
        return self


def _request_brief(
    item: dict, stages: dict[str, str], semantics: dict[str, str], subjects: dict[str, str]
) -> dict:
    """A service request without its description or result text."""

    stage_id = str(item.get("stageId") or "")
    return {
        "request_id": int(item["id"]),
        "title": _free_text(item.get("title"), 160),
        "subject": _option(subjects, item.get(SERVICE_SUBJECT_FIELD)),
        "stage": stages.get(stage_id, stage_id),
        "stage_status": stage_status(stages.get(stage_id, ""), semantics.get(stage_id, "process")),
        "policy_number": _text(item.get(NEW_POLICY_NUMBER_FIELD), 60),
        "opened": item.get("createdTime"),
    }


def crm_service_request_summary(call: ToolCall, args: ServiceRequestSummaryInput) -> RemoteStep:
    listing = _deal_listing
    known = crm_people.known_people(call) if args.responsible or args.by_responsible else {}
    wanted = crm_people.person(call, args.responsible, known) if args.responsible else None

    def work(client: BitrixClient) -> ToolResult:
        person = None if wanted is None else crm_people.resolve(client, {"r": wanted})["r"]
        staff_read = False
        if person is not None:
            people = {person[0]: person[1] or ""}
        elif args.by_responsible:
            people, staff_read = crm_people.group_people(client, known)
        else:
            people = {}
        semantics = _stage_semantics(client)
        prefix = f"C{SERVICE_CATEGORY_ID}:"
        stage_ids = [
            stage
            for stage, meaning in semantics.items()
            if stage.startswith(prefix)
            and (args.status == "all" or (meaning == "process") == (args.status == "open"))
        ]
        if not stage_ids:
            # An empty stage filter would count every request.
            raise ProviderUnavailableError(
                "Bitrix did not list the Customer Service stages.", error_code="crm.unavailable"
            )
        stages, subjects = _stages(client), _enums(client)[SERVICE_SUBJECT_FIELD]
        scope: dict[str, Any] = {"categoryId": SERVICE_CATEGORY_ID}
        if args.created_since:
            scope[">=createdTime"] = args.created_since
        if args.created_to:
            scope["<createdTime"] = _day_after(args.created_to)
        if args.closed_since or args.closed_to:
            # Bitrix's close date is a planned date on open deals; closed is the real flag.
            scope["closed"] = "Y"
        if args.closed_since:
            scope[">=closedate"] = args.closed_since
        if args.closed_to:
            scope["<closedate"] = _day_after(args.closed_to)
        if person is not None:
            scope[SERVICE_RESPONSIBLE_FIELD] = person[0]
        matching = scope if args.status == "all" else {**scope, "@stageId": stage_ids}

        # Each command's ``total`` is a count; only the first also lists requests.
        stage_keys = {f"stage{n}": stage for n, stage in enumerate(stage_ids)}
        subject_keys = {f"subject{n}": option for n, option in enumerate(subjects)}
        ordered = sorted(people.items(), key=lambda pair: (pair[1], pair[0]))
        ordered = ordered[:PEOPLE_GROUP_LIMIT] if args.by_responsible else []
        person_keys = {f"person{n}": uid for n, (uid, _) in enumerate(ordered)}
        order = {"id": "ASC"} if args.oldest_first else None
        commands = {"total": listing(matching, SUMMARY_SELECT if args.limit else ["id"], order)}
        commands |= {key: listing({**scope, "stageId": s}, ["id"]) for key, s in stage_keys.items()}
        commands |= {
            key: listing({**matching, SERVICE_SUBJECT_FIELD: option}, ["id"])
            for key, option in subject_keys.items()
        }
        commands |= {
            key: listing({**matching, SERVICE_RESPONSIBLE_FIELD: uid}, ["id"])
            for key, uid in person_keys.items()
        }
        left_out = len(commands) > COUNT_COMMAND_LIMIT
        commands = dict(list(commands.items())[:COUNT_COMMAND_LIMIT])
        found = _batch_all(client, commands)
        if found["failed"] >= set(commands):
            raise ProviderUnavailableError(
                "Bitrix refused the service request counts.", error_code="crm.refused"
            )

        total = _count(found, "total")
        by_stage = [
            {
                "stage": stages.get(stage, stage),
                "status": REQUEST_STATUS.get(semantics[stage], "open"),
                "count": _count(found, key),
            }
            for key, stage in stage_keys.items()
            if key in commands
        ]
        # The null row counts requests whose subject is empty or no longer an option.
        by_subject = _ranked(
            [
                {"subject": _option(subjects, option), "count": _count(found, key)}
                for key, option in subject_keys.items()
                if key in commands
            ],
            total,
            all(key in commands for key in subject_keys),
            "subject",
        )
        by_responsible = _ranked(
            [
                {
                    "responsible": people[uid] or None,
                    "bitrix_user_id": int(uid),
                    "count": _count(found, key),
                }
                for key, uid in person_keys.items()
                if key in commands
            ],
            total,
            all(key in commands for key in person_keys),
            "responsible",
        )
        page = found["result"].get("total")
        items = page.get("items") if isinstance(page, dict) else None
        newest = [
            _request_brief(item, stages, semantics, subjects)
            for item in items or []
            if _id(item.get("id")) is not None and _pipeline(item) == "service_request"
        ][: args.limit]

        limitations = [
            _UNTRUSTED,
            "Live counts from the Customer Service pipeline, by stage and by subject; subjects "
            "with no requests are left out, and subject null counts requests without a listed "
            "subject. The newest requests have no description or result: read one customer's "
            "requests with crm_service_requests.",
        ]
        counted = (*by_stage, *by_subject, *by_responsible)
        if total is None or any(row["count"] is None for row in counted):
            limitations.append("A null count is one Bitrix refused: unknown, not zero.")
        if left_out:
            limitations.append(
                "There are more stages, subjects or people than one summary counts; some are "
                "left out."
            )
        data: dict[str, Any] = {
            "status_filter": args.status,
            "created_since": args.created_since,
            "created_to": args.created_to,
            "total": total,
            "by_stage": by_stage,
            "by_subject": by_subject,
            "newest": newest,
        }
        if person is not None:
            data["responsible"] = {"bitrix_user_id": int(person[0]), "name": person[1]}
        if args.by_responsible:
            data["by_responsible"] = by_responsible
        if args.by_responsible and person is None:
            limitations.append(_people_grouped("responsible", "requests", staff_read))
            if len(people) > PEOPLE_GROUP_LIMIT:
                limitations.append(
                    f"Only {PEOPLE_GROUP_LIMIT} of the {len(people)} people, in name order, "
                    "are counted by name; pass responsible to count one of the others."
                )
        return ToolResult(
            data=data,
            evidence=[Evidence("crm_service_request", r["request_id"]) for r in newest],
            limitations=limitations,
        )

    return _remote(call, work)

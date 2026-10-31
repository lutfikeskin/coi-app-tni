"""General pipeline counts and lists: crm_deal_counts and crm_deal_list."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Literal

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
    COUNT_COMMAND_LIMIT,
    DEAL_LIST_LIMIT,
    DEAL_SELECT,
    KIND_DESCRIPTION,
    KIND_FILTERS,
    KIND_SCOPE,
    PEOPLE_GROUP_LIMIT,
    PERSON_DESCRIPTION,
    PERSON_FIELDS,
    Kind,
    _batch_all,
    _carriers,
    _count,
    _day_after,
    _deal_listing,
    _deal_page,
    _deal_view,
    _general_stages,
    _id,
    _moment,
    _people,
    _people_grouped,
    _people_notes,
    _remote,
    _stage_statuses,
    _stages,
    _text,
)
from core.application.errors import (
    ApplicationValidationError,
    ProviderUnavailableError,
)
from integrations.bitrix.client import (
    CURRENT_EXPIRATION_DATE_FIELD,
    GENERAL_CATEGORY_ID,
    NEW_INSURANCE_COMPANY_FIELD,
    QUOTED_AT_FIELD,
    STAGE_ENTERED_FIELDS,
    BitrixClient,
    stage_status,
)

MONTH_GROUP_LIMIT = 24
DEFAULT_MONTHS = 12
DATE_FIELDS = {
    "created": "createdTime",
    "closed": "closedate",
    "expires": CURRENT_EXPIRATION_DATE_FIELD,
}


class DealFilterInput(ToolInput):
    kind: Kind = Field(default="any", description=KIND_DESCRIPTION)
    stage: str | None = Field(
        default=None,
        min_length=2,
        max_length=60,
        description="Part of a General pipeline stage name, such as Quoting.",
    )
    status: Literal["open", "won", "lost", "canceled", "any"] = Field(
        default="any",
        description="The stage's status: open (in progress), won (sold), lost or canceled.",
    )
    sales_manager: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        description="Sales manager: " + PERSON_DESCRIPTION,
    )
    responsible_agent: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        description="Responsible agent: " + PERSON_DESCRIPTION,
    )
    back_office: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        description="Responsible back office: " + PERSON_DESCRIPTION,
    )
    carrier: str | None = Field(
        default=None, min_length=2, max_length=80, description="Part of the carrier name."
    )
    created_from: str | None = Field(default=None, description="YYYY-MM-DD: created on or after.")
    created_to: str | None = Field(default=None, description="YYYY-MM-DD: created on or before.")
    closed_from: str | None = Field(
        default=None, description="YYYY-MM-DD: closed on or after (Bitrix's close date)."
    )
    closed_to: str | None = Field(
        default=None, description="YYYY-MM-DD: closed on or before (Bitrix's close date)."
    )
    expires_from: str | None = Field(
        default=None,
        description="YYYY-MM-DD: the current policy (Expiration date) expires on or after.",
    )
    expires_to: str | None = Field(
        default=None,
        description="YYYY-MM-DD: the current policy (Expiration date) expires on or before.",
    )
    inactive_days: int | None = Field(
        default=None,
        ge=1,
        le=3650,
        description="Only deals not changed in Bitrix for at least this many days.",
    )
    quoted_not_moved: bool = Field(
        default=False,
        description="Only deals with a quote date (Quoted [data/time]) that are still in an "
        "open stage before Quoted: quoted, but not moved to Quoted.",
    )

    @field_validator(
        "created_from", "created_to", "closed_from", "closed_to", "expires_from", "expires_to"
    )
    @classmethod
    def _date(cls, value: str | None) -> str | None:
        return None if value is None else date.fromisoformat(value).isoformat()

    @model_validator(mode="after")
    def _ranges(self):
        for start, end in (
            (self.created_from, self.created_to),
            (self.closed_from, self.closed_to),
            (self.expires_from, self.expires_to),
        ):
            if start and end and start > end:
                raise ValueError("A date range must start on or before its end.")
        return self


GroupBy = Literal[
    "stage",
    "sales_manager",
    "responsible_agent",
    "back_office",
    "carrier",
    "created_month",
    "closed_month",
]


class DealCountsInput(DealFilterInput):
    group_by: GroupBy | None = Field(
        default=None,
        description="Count per stage, person, carrier, or month created or closed. Months "
        f"cover at most {MONTH_GROUP_LIMIT}; without dates, the last {DEFAULT_MONTHS}.",
    )


DealSort = Literal["newest", "recently_updated", "least_recently_updated", "expiring_soonest"]
DEAL_ORDER = {
    "newest": {"id": "DESC"},
    "recently_updated": {"updatedTime": "DESC"},
    "least_recently_updated": {"updatedTime": "ASC"},
    # The current policy's Expiration date; pair it with expires_from/expires_to.
    "expiring_soonest": {CURRENT_EXPIRATION_DATE_FIELD: "ASC", "id": "ASC"},
}


class DealListInput(DealFilterInput):
    sort: DealSort = Field(
        default="newest",
        description="least_recently_updated lists the longest idle first; expiring_soonest "
        "orders by the current policy's Expiration date.",
    )
    page: int = Field(default=1, ge=1, le=50)
    limit: int = Field(default=10, ge=1, le=DEAL_LIST_LIMIT)


def _resolve_people(
    call: ToolCall, args: DealFilterInput
) -> dict[str, crm_people.Person | crm_people.NameQuery]:
    wanted = {role: getattr(args, role) for role in PERSON_FIELDS if getattr(args, role)}
    if not wanted:
        return {}
    known = crm_people.known_people(call)
    return {role: crm_people.person(call, value, known) for role, value in wanted.items()}


def _month_start(day: date, back: int = 0) -> date:
    first = day.replace(day=1)
    for _ in range(back):
        first = (first - timedelta(days=1)).replace(day=1)
    return first


def _date_ranges(
    args: DealFilterInput, months_of: str | None = None
) -> dict[str, tuple[str | None, str | None]]:
    """Inclusive created and closed ranges; the month grouping's range gets defaults."""

    ranges = {
        "created": (args.created_from, args.created_to),
        "closed": (args.closed_from, args.closed_to),
        "expires": (args.expires_from, args.expires_to),
    }
    if months_of is not None:
        start, end = ranges[months_of]
        today = business_time.today()
        last = date.fromisoformat(end) if end else today
        if start and not end:
            last = max(today, date.fromisoformat(start))
        first = date.fromisoformat(start) if start else _month_start(last, DEFAULT_MONTHS - 1)
        ranges[months_of] = (first.isoformat(), last.isoformat())
    return ranges


def _months(start: str, end: str) -> list[tuple[str, str, str]]:
    """Each month from ``start`` to ``end``: label, first day and the day after, clipped."""

    first, last = date.fromisoformat(start), date.fromisoformat(end)
    after = last + timedelta(days=1)
    months, cursor = [], first.replace(day=1)
    while cursor <= last:
        following = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
        months.append(
            (
                cursor.strftime("%Y-%m"),
                max(cursor, first).isoformat(),
                min(following, after).isoformat(),
            )
        )
        cursor = following
    return months


def _status_of(stage: dict[str, Any]) -> str:
    return stage_status(stage["name"], stage["semantics"])


def _chosen_stages(client: BitrixClient, args: DealFilterInput) -> list[dict[str, Any]]:
    """The General pipeline stages ``stage`` and ``status`` select (all when neither is set)."""

    general = _general_stages(client)
    if not general:
        # An empty stage filter would match every deal.
        raise ProviderUnavailableError(
            "Bitrix did not list the General pipeline stages.", error_code="crm.unavailable"
        )
    chosen = general
    if args.stage:
        chosen = [s for s in chosen if args.stage.casefold() in s["name"].casefold()]
        if not chosen:
            names = ", ".join(s["name"] for s in general if s["name"])
            raise ApplicationValidationError(
                _text(f"No General pipeline stage name contains that text. Stages: {names}.", 600),
                error_code="crm.unknown_stage",
            )
    if args.status != "any":
        chosen = [s for s in chosen if _status_of(s) == args.status]
        if not chosen:
            raise ApplicationValidationError(
                "No General pipeline stage has that name and status together.",
                error_code="crm.unknown_stage",
            )
    return chosen


def _deal_filter(
    client: BitrixClient,
    args: DealFilterInput,
    people: dict[str, tuple[str, str | None]],
    ranges: dict[str, tuple[str | None, str | None]],
    *,
    with_carriers: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """The Bitrix filter for ``args``, the filters as applied, and the stages and carriers.

    The carrier list costs a request; it is read for a carrier filter or ``with_carriers``.
    """

    filter_: dict[str, Any] = {"categoryId": GENERAL_CATEGORY_ID, **KIND_FILTERS[args.kind]}
    applied: dict[str, Any] = {"kind": args.kind}
    stages = _chosen_stages(client, args)
    if args.quoted_not_moved:
        stages = _before_quoted(client, stages)
        filter_[f"!{QUOTED_AT_FIELD}"] = ""
        applied["quoted_not_moved"] = True
    if args.stage or args.status != "any" or args.quoted_not_moved:
        filter_["@stageId"] = [stage["id"] for stage in stages]
        applied["stages"] = [stage["name"] or stage["id"] for stage in stages]
    for role, (uid, name) in people.items():
        filter_[PERSON_FIELDS[role]] = uid
        applied[role] = {"bitrix_user_id": int(uid), "name": name}
    carriers = _carriers(client) if args.carrier or with_carriers else {}
    if args.carrier:
        carriers = {
            option: label
            for option, label in carriers.items()
            if args.carrier.casefold() in label.casefold()
        }
        if not carriers:
            raise ApplicationValidationError(
                "No Bitrix carrier option contains that text.", error_code="crm.unknown_carrier"
            )
        filter_[f"@{NEW_INSURANCE_COMPANY_FIELD}"] = list(carriers)
        applied["carriers"] = list(carriers.values())
    for name, (start, end) in ranges.items():
        field = DATE_FIELDS[name]
        if name == "closed" and (start or end):
            filter_["closed"] = "Y"
        if start:
            filter_[f">={field}"] = start
            applied[f"{name}_from"] = start
        if end:
            filter_[f"<{field}"] = _day_after(end)
            applied[f"{name}_to"] = end
    if args.inactive_days:
        since = (business_time.today() - timedelta(days=args.inactive_days)).isoformat()
        filter_["<updatedTime"] = since
        applied["not_changed_since"] = since
    scope: dict[str, Any] = {"stages": stages, "carriers": carriers}
    if args.quoted_not_moved:
        kept, scope["quoted_cut"] = _quoted_after_entering(client, filter_)
        # Only deals quoted since they entered their stage; [0] matches no deal.
        filter_["@id"] = kept or [0]
    return filter_, applied, scope


# How many quoted-not-moved candidates are read to compare their dates.
QUOTED_SCAN_LIMIT = 300


def _quoted_after_entering(client: BitrixClient, filter_: dict[str, Any]) -> tuple[list[int], bool]:
    """Ids of matching deals quoted after they entered their stage, and whether the read was cut.

    A deal moved back after its quote (to Need to call back while the customer decides, say)
    keeps its quote date, so the date alone is not enough.
    """

    names = {s["id"]: s["name"].casefold() for s in _general_stages(client)}
    fields = [f for pair in STAGE_ENTERED_FIELDS.values() for f in pair]
    select = ["id", "stageId", "createdTime", QUOTED_AT_FIELD, *fields]
    items = list(
        client.iter_deal_items(select=select, filter_=filter_, max_records=QUOTED_SCAN_LIMIT + 1)
    )
    kept = []
    for item in items[:QUOTED_SCAN_LIMIT]:
        own = STAGE_ENTERED_FIELDS.get(names.get(str(item.get("stageId")), ""), ())
        entered = next((m for f in own if (m := _moment(item.get(f)))), None)
        entered = entered or _moment(item.get("createdTime"))
        quoted = _moment(item.get(QUOTED_AT_FIELD))
        if quoted is not None and (entered is None or quoted > entered) and _id(item.get("id")):
            kept.append(int(item["id"]))
    return kept, len(items) > QUOTED_SCAN_LIMIT


# "AOR sent", "Signed AOR", "Sold AOR".
AOR_STAGE = re.compile(r"\bAOR\b")


def _before_quoted(client: BitrixClient, chosen: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The chosen open stages before Quoted in the General pipeline, AOR stages left out.

    The AOR stages (AOR sent, Signed AOR, Sold AOR) are a separate agent-of-record flow,
    not a quote waiting to be moved.
    """

    quoted = next((s for s in _general_stages(client) if s["name"].casefold() == "quoted"), None)
    if quoted is None:
        raise ApplicationValidationError(
            "The General pipeline has no stage named Quoted.", error_code="crm.unknown_stage"
        )
    before = [
        s
        for s in chosen
        if _status_of(s) == "open"
        and s.get("sort", 0) < quoted.get("sort", 0)
        and not AOR_STAGE.search(s["name"])
    ]
    if not before:
        raise ApplicationValidationError(
            "No chosen stage comes before Quoted.", error_code="crm.unknown_stage"
        )
    return before


def _deal_limitations(args: DealFilterInput) -> list[str]:
    limitations = []
    if args.closed_from or args.closed_to:
        limitations.append("Closed dates are Bitrix's close date on closed deals.")
    if args.inactive_days:
        limitations.append(
            "Inactive means the deal itself was not changed in Bitrix since then; an "
            "activity or comment does not always change it."
        )
    if args.quoted_not_moved:
        limitations.append(
            "Quoted but not moved: the deal was quoted (Quoted [data/time]) after it entered "
            "its stage and is still in an open stage before Quoted; the AOR stages and deals "
            "moved back after their quote are left out."
        )
    if args.expires_from or args.expires_to:
        limitations.append(
            "Expiration is the deal's current policy (Expiration date), as existing-customer "
            "deals such as renewal copies carry."
        )
    return limitations


def _buckets(
    group: str | None,
    scope: dict[str, Any],
    people: dict[str, tuple[str, str | None]],
    known: dict[str, str],
    months: list[tuple[str, str, str]],
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Each group's labels and the filter it adds to the deal filter."""

    if group == "stage":
        return [
            (
                {"stage": stage["name"] or stage["id"], "stage_status": _status_of(stage)},
                {"stageId": stage["id"]},
            )
            for stage in scope["stages"]
        ]
    if group == "carrier":
        return [
            ({"carrier": label}, {NEW_INSURANCE_COMPANY_FIELD: option})
            for option, label in scope["carriers"].items()
        ]
    if group in PERSON_FIELDS:
        chosen = people.get(group)
        candidates = {chosen[0]: chosen[1] or ""} if chosen else known
        ordered = sorted(candidates.items(), key=lambda pair: (pair[1], pair[0]))
        return [
            ({group: name or None, "bitrix_user_id": int(uid)}, {PERSON_FIELDS[group]: uid})
            for uid, name in ordered[:PEOPLE_GROUP_LIMIT]
        ]
    if group in ("created_month", "closed_month"):
        field = DATE_FIELDS[group.removesuffix("_month")]
        return [
            ({"month": label}, {f">={field}": first, f"<{field}": after})
            for label, first, after in months
        ]
    return []


def crm_deal_counts(call: ToolCall, args: DealCountsInput) -> RemoteStep:
    wanted = _resolve_people(call, args)
    group = args.group_by
    months_of = group.removesuffix("_month") if group and group.endswith("_month") else None
    ranges = _date_ranges(args, months_of)
    months = _months(*ranges[months_of]) if months_of else []
    if len(months) > MONTH_GROUP_LIMIT:
        raise ApplicationValidationError(
            f"Counts by month cover at most {MONTH_GROUP_LIMIT} months; narrow the dates.",
            error_code="crm.range_too_long",
        )
    known = crm_people.known_people(call) if group in PERSON_FIELDS else {}

    def work(client: BitrixClient) -> ToolResult:
        people = crm_people.resolve(client, wanted)
        staff_read = False
        if group in PERSON_FIELDS and group not in people:
            candidates, staff_read = crm_people.group_people(client, known)
        else:
            candidates = known
        filter_, applied, scope = _deal_filter(
            client, args, people, ranges, with_carriers=group == "carrier"
        )
        buckets = {
            f"g{n}": bucket
            for n, bucket in enumerate(_buckets(group, scope, people, candidates, months))
        }
        counted = {"total": filter_} | {
            key: {**filter_, **extra} for key, (_, extra) in buckets.items()
        }
        left_out = len(counted) > COUNT_COMMAND_LIMIT
        counted = dict(list(counted.items())[:COUNT_COMMAND_LIMIT])
        commands = {key: _deal_listing(filter_of, ["id"]) for key, filter_of in counted.items()}
        found = _batch_all(client, commands)

        def count(key: str) -> int | None:
            return _count(found, key)

        if found["failed"] >= set(commands):
            raise ProviderUnavailableError(
                "Bitrix refused the deal counts.", error_code="crm.refused"
            )

        limitations = [
            "Live counts of General pipeline deals (policy deals, existing-customer deals and "
            "leads) in "
            "Bitrix; customer service requests are counted with crm_service_request_summary.",
            *_deal_limitations(args),
        ]
        if scope.get("quoted_cut"):
            limitations.append(
                f"Only the newest {QUOTED_SCAN_LIMIT} quoted deals before Quoted were checked "
                "against when they entered their stage; older ones are left out."
            )
        total = count("total")
        data: dict[str, Any] = {"filters": applied, "total": total}
        counts = [total]
        if group:
            keep_zero = group in ("stage", "created_month", "closed_month")
            sent = [(labels, count(key)) for key, (labels, _) in buckets.items() if key in counted]
            rows = [{**labels, "count": count} for labels, count in sent if keep_zero or count != 0]
            if not keep_zero:
                rows.sort(key=lambda row: (row["count"] is None, -(row["count"] or 0)))
            counts += [count for _, count in sent]
            if total is not None and not left_out and None not in counts:
                # Deals no group covers: other people, carriers not listed, other stages.
                rest = total - sum(counts[1:])
                if rest > 0:
                    rows.append({"month" if months_of else group: None, "count": rest})
            data |= {"group_by": group, "groups": rows}
            if group in PERSON_FIELDS and group not in people:
                limitations.append(_people_grouped(group, "deals", staff_read))
                if len(candidates) > PEOPLE_GROUP_LIMIT:
                    limitations.append(
                        f"Only {PEOPLE_GROUP_LIMIT} of the {len(candidates)} people, in name "
                        f"order, are counted by name; the others' deals are in {group} null. "
                        f"Pass {group} to count one of them."
                    )
            elif group == "carrier":
                limitations.append(
                    "Carriers without deals are left out; carrier null counts deals with no "
                    "carrier or one no longer listed."
                )
            if left_out:
                limitations.append(
                    "There are more groups than one count covers; some are left out."
                )
        if None in counts:
            limitations.append("A null count is one Bitrix refused: unknown, not zero.")
        return ToolResult(data=data, limitations=limitations)

    return _remote(call, work)


def crm_deal_list(call: ToolCall, args: DealListInput) -> RemoteStep:
    wanted = _resolve_people(call, args)
    ranges = _date_ranges(args)

    def work(client: BitrixClient) -> ToolResult:
        people = crm_people.resolve(client, wanted)
        filter_, applied, scope = _deal_filter(client, args, people, ranges)
        items, total, has_more = _deal_page(
            client, filter_, DEAL_SELECT, DEAL_ORDER[args.sort], args.page, args.limit
        )
        names = _people(
            client, [item.get(field) for item in items for field in PERSON_FIELDS.values()]
        )
        stages, statuses, carriers = _stages(client), _stage_statuses(client), _carriers(client)
        deals = [_deal_view(item, stages, statuses, carriers, names) for item in items]
        limitations = [
            _UNTRUSTED,
            f"Live CRM list. {KIND_SCOPE[args.kind]} total counts every matching deal; "
            "for counts by stage, person, carrier or month use crm_deal_counts.",
            *_deal_limitations(args),
            *_people_notes(deals),
        ]
        if scope.get("quoted_cut"):
            limitations.append(
                f"Only the newest {QUOTED_SCAN_LIMIT} quoted deals before Quoted were checked "
                "against when they entered their stage; older ones are left out."
            )
        return ToolResult(
            data={
                "filters": applied,
                "total": total,
                "page": args.page,
                "returned": len(deals),
                "deals": deals,
            },
            evidence=[Evidence("crm_deal", deal["deal_id"]) for deal in deals],
            has_more=has_more,
            page=args.page,
            limitations=limitations,
        )

    return _remote(call, work)

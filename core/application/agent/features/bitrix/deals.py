"""Single deals: crm_deal_get and crm_deal_search."""

from __future__ import annotations

from typing import Any

from core.application.agent.contracts import (
    Evidence,
    RemoteStep,
    ToolCall,
    ToolResult,
)
from core.application.agent.features.bitrix.common import (
    _UNTRUSTED,
    DEAL_SELECT,
    KIND_FILTERS,
    KIND_SCOPE,
    PERSON_FIELDS,
    SEARCH_LIMIT,
    SYNC_COPIES,
    DealRef,
    DealSearchInput,
    _app_copies,
    _carriers,
    _deal_brief,
    _deal_view,
    _differences,
    _enums,
    _id,
    _is_kind,
    _people,
    _people_notes,
    _pipeline,
    _remote,
    _resolve_deal,
    _service_view,
    _stage_semantics,
    _stage_statuses,
    _stages,
)
from core.application.errors import (
    ResourceNotFoundError,
)
from core.application.policy_query import PolicyQueryService
from core.database import BitrixDealIndex, Policy
from integrations.bitrix.client import (
    CURRENT_POLICY_NUMBER_FIELD,
    DEAL_ENTITY_TYPE_ID,
    GENERAL_CATEGORY_ID,
    NEW_POLICY_NUMBER_FIELD,
    BitrixClient,
)
from integrations.bitrix.policy_numbers import read_policy_number
from utils.policy_number_utils import normalize_policy_number_for_matching


def crm_deal_get(call: ToolCall, args: DealRef) -> RemoteStep:
    deal_id, linked = _resolve_deal(call, args)
    copies, with_number = _app_copies(call, deal_id, linked)

    def work(client: BitrixClient) -> ToolResult:
        data = (
            client.call("crm.item.get", {"entityTypeId": DEAL_ENTITY_TYPE_ID, "id": deal_id}).get(
                "result"
            )
            or {}
        )
        item = data.get("item")
        if not item:
            raise ResourceNotFoundError("That deal was not found in Bitrix.")
        names = _people(client, [item.get(field) for field in PERSON_FIELDS.values()])
        view = _deal_view(item, _stages(client), _stage_statuses(client), _carriers(client), names)
        view["linked_policy_ids"] = linked
        if view["pipeline"] == "service_request":
            service = _service_view(item, _stages(client), _stage_semantics(client), _enums(client))
            view.update({key: service[key] for key in ("subject", "description", "source")})
            view.update({key: service[key] for key in ("result", "status", "reference")})
            # On a service request the standard Responsible field is the CSR; the
            # responsible agent and back office are General pipeline fields.
            view["responsible"] = view.pop("sales_manager")
            for key in ("responsible_agent", "back_office"):
                view.pop(key, None)
            limitations = [
                _UNTRUSTED,
                "This deal is a customer service request, not the policy's deal.",
                *_people_notes(view),
            ]
        else:
            # A lead has no number, so no policy can carry it.
            view["app_policies_with_number"] = [] if view["pipeline"] == "lead" else with_number
            view["differs_from_app"] = _differences(item, view, copies, names)
            limitations = [SYNC_COPIES, *_people_notes(view)]
            if view["pipeline"] == "existing" and view["app_policies_with_number"] is None:
                limitations.append(
                    "app_policies_with_number is null: this is an existing-customer deal (such "
                    "as a renewal copy), which the sync's deal index does not hold (it has no "
                    "New policy # yet). Search the "
                    "application by its current_policy_number with policy_search."
                )
            elif view["app_policies_with_number"] is None:
                limitations.append(
                    "app_policies_with_number is null: the sync's deal index does not hold this "
                    "deal (it holds sold deals with a policy number). Search the application "
                    "by the deal's policy number with policy_search."
                )
        return ToolResult(
            data=view,
            evidence=[Evidence("crm_deal", deal_id), *(Evidence("policy", pid) for pid in linked)],
            limitations=limitations,
        )

    return _remote(call, work)


def _reads_as(item: dict, compact: str, queries: PolicyQueryService) -> bool:
    """The deal's number reads as ``compact``: its New policy #, or an existing deal's Policy #."""

    field = (
        CURRENT_POLICY_NUMBER_FIELD if _pipeline(item) == "existing" else NEW_POLICY_NUMBER_FIELD
    )
    number = read_policy_number(item.get(field)).number or ""
    return bool(compact) and queries._compact_policy_number(number) == compact


def _deal_links(call: ToolCall, compact: str, deal_ids: list[int]) -> dict[int, list[int]]:
    """Database phase: every local policy linked to the deals a number search can return.

    Those are ``deal_ids`` (from the deal index) and the deals that policies with the number
    are linked to. A deal outside the map has unknown links.
    """

    wanted = {str(deal_id) for deal_id in deal_ids}
    if len(compact) >= 3:
        column = PolicyQueryService._compact_policy_number_column()
        rows = (
            call.session.query(Policy.bitrix_deal_id)
            .filter(column == compact, Policy.bitrix_deal_id.isnot(None))
            .limit(50)
        )
        wanted |= {deal for (deal,) in rows}
    links: dict[int, list[int]] = {
        deal_id: [] for deal in wanted if (deal_id := _id(deal)) is not None
    }
    if not links:
        return {}
    rows = (
        call.session.query(Policy.id, Policy.bitrix_deal_id)
        .filter(Policy.bitrix_deal_id.in_([str(deal_id) for deal_id in links]))
        .order_by(Policy.id)
        .limit(200)
    )
    for policy_id, deal in rows:
        if (deal_id := _id(deal)) in links:
            links[deal_id].append(policy_id)
    return links


def crm_deal_search(call: ToolCall, args: DealSearchInput) -> RemoteStep:
    query = args.query
    queries = PolicyQueryService(call.session)
    compact = queries._compact_policy_number(query)
    # The sync's deal index holds each deal's number read past notes and normalized, so a
    # number typed with other spacing or dashes still finds its deal.
    read_number = read_policy_number(query).number
    number = normalize_policy_number_for_matching(read_number)
    # An indexed deal is checked against the number read from the query, as the index was.
    indexed_as = queries._compact_policy_number(read_number or "")
    indexed: list[int] = []
    if number and args.kind in ("policy", "any"):
        rows = (
            call.session.query(BitrixDealIndex.deal_id)
            .filter(BitrixDealIndex.policy_number_normalized == number)
            .order_by(BitrixDealIndex.id.desc())
            .limit(SEARCH_LIMIT + 1)
        )
        indexed = [deal_id for (value,) in rows if (deal_id := _id(value)) is not None]
    links = _deal_links(call, compact, indexed)

    def work(client: BitrixClient) -> ToolResult:
        found: dict[int, dict] = {}
        # Service requests carry the same policy number; they are read with
        # crm_service_requests, so search covers the General pipeline only.
        # By default a title match only counts on policy deals (a New policy #): that
        # drops existing-customer deals and leads (most General deals) but keeps sold and canceled
        # policies.
        by_title = {"%title": query, **KIND_FILTERS[args.kind]}
        # The indexed deals, the exact number, then a number with a note typed after
        # it, then the title. Leads have no number, so a lead search is a title search.
        by_index = {"@id": indexed}
        by_number_with_note = {f"%{NEW_POLICY_NUMBER_FIELD}": query}
        phases = [("policy_number", by_index)] if indexed else []
        if args.kind in ("policy", "any"):
            phases += [
                ("policy_number", {f"={NEW_POLICY_NUMBER_FIELD}": query}),
                ("policy_number", by_number_with_note),
            ]
        # An existing-customer deal (such as a renewal copy) carries the number in its current
        # Policy #: the same number as the sold deal it was copied from.
        existing = {f"={CURRENT_POLICY_NUMBER_FIELD}": query, **KIND_FILTERS["existing"]}
        if args.kind in ("existing", "any"):
            phases.append(("policy_number", existing))
        phases.append(("title", by_title))
        scan = SEARCH_LIMIT + 1
        matched_by, capped = None, False

        def read(match: dict[str, Any]) -> list[dict]:
            filter_ = {"categoryId": GENERAL_CATEGORY_ID, **match}
            return list(
                client.iter_deal_items(select=DEAL_SELECT, filter_=filter_, max_records=scan)
            )

        for name, match in phases:
            items = read(match)
            for item in items:
                # The contains search also hits notes ("123456 renewed as 789012"), and the
                # index can be a sync behind: a deal counts only when the number read from
                # its field is the query.
                if match is by_index and not _reads_as(item, indexed_as, queries):
                    continue
                if match is by_number_with_note and not _reads_as(item, compact, queries):
                    continue
                if match is by_title and not _is_kind(item, args.kind):
                    continue
                found.setdefault(int(item["id"]), item)
            if found:
                matched_by = name
                capped = len(found) > SEARCH_LIMIT or len(items) >= scan
                break
        if args.kind == "any" and matched_by == "policy_number" and match is not existing:
            # The sold deal matched first; its renewal copy has the same number, so add it.
            for item in read(existing):
                found.setdefault(int(item["id"]), item)
            capped = capped or len(found) > SEARCH_LIMIT
        stages, statuses = (_stages(client), _stage_statuses(client)) if found else ({}, {})
        items = [
            {
                **_deal_brief(item, stages, statuses),
                "exact_policy_number_match": _reads_as(item, compact, queries),
                "linked_policy_ids": links.get(int(item["id"])),
            }
            for item in list(found.values())[:SEARCH_LIMIT]
        ]
        limitations = [
            KIND_SCOPE[args.kind] + " Customer requests are in crm_service_requests.",
            f"Not a count: at most {SEARCH_LIMIT} deals are returned. Count or list deals with "
            "crm_deal_counts or crm_deal_list; refine the query when many match.",
        ]
        if any(item["linked_policy_ids"] is None for item in items):
            limitations.append(
                "linked_policy_ids is null where it is unknown; crm_deal_get lists a deal's "
                "linked policies."
            )
        return ToolResult(
            data={
                "kind": args.kind,
                "matched_by": matched_by,
                "returned": len(items),
                "deals": items,
            },
            evidence=[Evidence("crm_deal", item["deal_id"]) for item in items],
            has_more=capped,
            limitations=limitations,
        )

    return _remote(call, work)

"""Customer lookup and a customer's policies."""

from __future__ import annotations

from collections import Counter
from typing import Any, Literal

from pydantic import Field
from sqlalchemy import or_
from sqlalchemy.orm import selectinload

from core.application import errors as err
from core.application.agent import contracts as c
from core.application.agent import masking, sizing
from core.application.policy_query import PolicyQueryService
from core.database import Customer, Party

PolicyStatus = Literal[
    "active",
    "expired",
    "future",
    "canceled",
    "lapsed",
    "non_renewed",
    "replaced",
    "rescinded",
    "inactive",
]
_NAME_LIST_LIMIT, _CUSTOMER_GET_RESULT_LIMIT = 20, 16_384
_POLICY_ATTRS = (
    "policy_number,insured_name,policy_type,carrier_name,status,effective_date,expiration_date"
)
_CUST_EAGER = (
    selectinload(Customer.policies),
    selectinload(Customer.entities),
    selectinload(Customer.account),
    selectinload(Customer.party).selectinload(Party.aliases),
)


def _customer_row(row: Customer) -> dict[str, Any]:
    acct = row.account.display_name if row.account is not None else None
    return {
        "customer_id": row.id,
        "full_name": row.full_name,
        "account_name": acct,
        "policy_count": len(row.policies),
    }


class CustomerSearchInput(sizing.BatchSearchInput):
    query: str | None = Field(
        None,
        min_length=1,
        max_length=200,
        description="Customer, business, account, alias or entity name. Partial text is allowed.",
    )
    queries: list[str] | None = Field(
        None,
        min_length=1,
        max_length=sizing.BATCH_SEARCH_LIST_LIMIT,
        description="Up to 30 customer or company names to look up together in one call.",
    )
    include_without_policies: bool = Field(
        False, description="Also return customers that have no policies."
    )
    page: int = Field(1, ge=1, le=50)
    limit: int = Field(10, ge=1, le=25)


class CustomerGetInput(c.ToolInput):
    customer_id: int = Field(gt=0)
    include_contacts: bool = Field(
        False,
        description="Also return the email and phone, masked (j…@example.com, …0100). "
        "Only when the person asks.",
    )
    status: PolicyStatus | None = Field(
        None,
        description="Only list the customer's policies with this status ('inactive': "
        "anything not active or future). Counts always cover all of them.",
    )
    page: int = Field(1, ge=1, le=50, description="Page of the customer's policies.")
    limit: int = Field(15, ge=1, le=40)


def customer_search(call: c.ToolCall, args: CustomerSearchInput) -> c.ToolResult:
    id_note = "A matching name is not proof of identity. Confirm which customer."
    if args.queries is not None:
        uniq = list(dict.fromkeys(args.queries))
        clauses = (PolicyQueryService.customer_search_clause(t) for t in uniq)
        q = call.session.query(Customer).filter(or_(*clauses))
        if not args.include_without_policies:
            q = q.filter(Customer.policies.any())
        scan_limit = max(300, len(uniq) * args.limit)
        ordered = q.options(*_CUST_EAGER).order_by(Customer.full_name, Customer.id)
        rows = ordered.limit(scan_limit + 1).all()
        pool = rows[:scan_limit]

        def _match(term: str):
            m = [r for r in pool if PolicyQueryService.customer_matches_term(r, term)]
            return [_customer_row(r) for r in m[: args.limit]], len(m), len(m) > args.limit, {}

        nf_msg = (
            "No customer record matched a not_found name; a policy may still name it (policy_search) or it may exist only in Bitrix (crm_customer_search)."
            if args.include_without_policies
            else "Not-found names had no matching customer record with policies; they may exist without policies (include_without_policies=true), on unlinked policies (policy_search) or only in Bitrix (crm_customer_search)."
        )

        def notes(kept):
            return ([id_note] if any(r["total_matches"] > 1 for r in kept) else []) + (
                [nf_msg] if any(r["status"] == "not_found" for r in kept) else []
            )

        scan = (scan_limit, len(rows) > scan_limit)
        return sizing.run_batch_search(
            args.queries,
            _match,
            "customers",
            _CUSTOMER_GET_RESULT_LIMIT,
            args.limit,
            scan=scan,
            ev_spec=("customer", "customer_id"),
            extra_lims=notes,
        )
    assert args.query is not None
    qs, orphan = (
        PolicyQueryService(call.session),
        "all" if args.include_without_policies else "active",
    )
    total, off = qs.count_customers(args.query, orphan_filter=orphan), (args.page - 1) * args.limit
    rows = qs.search_customers(
        args.query, orphan_filter=orphan, limit=args.limit, offset=off, eager=True
    )
    items = [_customer_row(r) for r in rows]
    data: dict = {"total_matches": total, "returned": len(items), "customers": items}
    lims = [id_note] if total > 1 else []
    if total == 0:
        if not args.include_without_policies:
            without = qs.count_customers(args.query, orphan_filter="orphans")
            data["customers_without_policies_matching"] = without
            if without:
                lims.append(
                    f"{without} customer record(s) without policies match: search again with include_without_policies=true."
                )
        unlinked = qs.count_unlinked_policies_by_insured(args.query)
        data["unlinked_policies_matching"] = unlinked
        if unlinked:
            lims.append(
                f"{unlinked} policies name this insured but are not linked to a customer: use policy_search."
            )
        lims.append(
            "No customer record matches by name, account, alias or entity. That is not proof the agency has no such client: a policy may name it (policy_search)."
        )
    ev, more = [c.Evidence("customer", r.id) for r in rows], args.page * args.limit < total
    return c.ToolResult(data, ev, has_more=more, page=args.page, limitations=lims)


def customer_get(call: c.ToolCall, args: CustomerGetInput) -> c.ToolResult:
    tid = call.context.tenant_id
    if tid is None or int(tid) < 1:
        raise err.ResourceNotFoundError("Customer not found.")
    qs = PolicyQueryService(call.session)
    if (d := qs.get_customer_detail_dto(args.customer_id, tenant_id=int(tid))) is None:
        raise err.ResourceNotFoundError("Customer not found.")
    by_st = Counter(i.status for i in d.policies)

    def ok_st(s):
        return args.status is None or (
            s not in ("active", "future") if args.status == "inactive" else s == args.status
        )

    listed, start = [i for i in d.policies if ok_st(i.status)], (args.page - 1) * args.limit
    p_items = [
        {"policy_id": i.id, **sizing.pick(i, _POLICY_ATTRS), "premium_as_recorded": i.premium}
        for i in listed[start : start + args.limit]
    ]
    ents = [{"name": i.name, "type": i.entity_type} for i in d.entities[:_NAME_LIST_LIMIT]]
    aliases = [i.text for i in d.aliases[:_NAME_LIST_LIMIT]]
    page_more = start + args.limit < len(listed)
    acct = {k: getattr(d, f"account_{k}") for k in ("name", "type", "status")}
    party = {k: getattr(d, f"party_{k}") for k in ("name", "type", "status")}
    certs = {"issued_total": d.certificate_count, "issued_last_365_days": d.certificates_last_year}
    contacts = (
        {"email": masking.mask_email(d.primary_email), "phone": masking.mask_phone(d.primary_phone)}
        if args.include_contacts
        else None
    )

    def _build(kept: list[dict], om: int, *, se=ents, sa=aliases) -> c.ToolResult:
        pblock: dict = {
            "total": len(d.policies),
            "active": by_st.get("active", 0),
            "by_status": dict(sorted(by_st.items())),
            "status_filter": args.status,
            "listed_total": len(listed),
            "items": kept,
            **({"returned": len(kept), "omitted": om} if om else {}),
        }
        lims = ["Certificates count those issued on this customer's current policies."]
        if om:
            h = "filter by status or use a lower limit{cap} to read the rest without skipping."
            lims.append(
                sizing.omitted_note(om, len(p_items), "policies on this page", len(kept), h)
            )
        data: dict = {
            "customer_id": d.id,
            "full_name": d.full_name,
            "needs_real_name_entry": d.needs_real_name_entry,
            "account": acct,
            "party": party,
            "entities_total": len(d.entities),
            "entities": se,
            "aliases_total": len(d.aliases),
            "aliases": sa,
            "certificates": certs,
            "policies": pblock,
        }
        if contacts is not None:
            data["contacts"] = contacts
        ev = [c.Evidence("customer", d.id), *(c.Evidence("policy", i["policy_id"]) for i in kept)]
        return c.ToolResult(
            data, ev, has_more=page_more or bool(om), page=args.page, limitations=lims
        )

    res = sizing.fit_list_result(p_items, _build, _CUSTOMER_GET_RESULT_LIMIT, has_page=True)[0]
    if sizing.envelope_bytes(res, has_page=True) > _CUSTOMER_GET_RESULT_LIMIT:
        # Defensive fallback when entities/aliases alone exceed the budget.
        se, sa = list(ents), list(aliases)
        while sizing.envelope_bytes(res, has_page=True) > _CUSTOMER_GET_RESULT_LIMIT and (se or sa):
            if len(sa) >= len(se) and sa:
                sa.pop()
            elif se:
                se.pop()
            res = sizing.fit_list_result(
                p_items,
                lambda kept, omitted: _build(kept, omitted, se=se, sa=sa),
                _CUSTOMER_GET_RESULT_LIMIT,
                has_page=True,
            )[0]
    return res


INSTRUCTIONS = "Customers: a customer can hold several policies; do not assume one."
_DS = (
    "Find customer records by name, account, alias or entity. Returns candidates; with no "
    "match it says whether customers without policies or unlinked policies carry the name. "
    "Pass several at once with queries (up to 30)."
)
_DG = (
    "Read one customer's account, policy counts by status, certificate counts, a page of "
    "their policies (optionally one status) and, on request, their masked email and phone."
)
_T = (
    ("customer_search", "Searched customers", _DS, CustomerSearchInput, customer_search),
    ("customer_get", "Read customer", _DG, CustomerGetInput, customer_get),
)
FEATURE = c.FeatureSpec("customer_read", tuple(sizing.tool(*r) for r in _T), INSTRUCTIONS)

"""Customer lookup and a customer's policies."""

from __future__ import annotations

from collections import Counter
from typing import Literal

from pydantic import Field, field_validator

from core.application.agent.contracts import (
    Evidence,
    FeatureSpec,
    ToolCall,
    ToolInput,
    ToolResult,
    ToolSpec,
)
from core.application.agent.masking import mask_email, mask_phone
from core.application.errors import ResourceNotFoundError
from core.application.policy_query import PolicyQueryService
from core.database import Customer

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
# Entities and aliases listed per customer; the totals say when there are more.
_NAME_LIST_LIMIT = 20


def _status_matches(status: str, wanted: str | None) -> bool:
    if wanted is None:
        return True
    if wanted == "inactive":
        return status not in ("active", "future")
    return status == wanted


class CustomerSearchInput(ToolInput):
    query: str = Field(
        min_length=1,
        max_length=200,
        description="Customer, business, account, alias or entity name. Partial text is allowed.",
    )
    include_without_policies: bool = Field(
        default=False, description="Also return customers that have no policies."
    )
    page: int = Field(default=1, ge=1, le=50)
    limit: int = Field(default=10, ge=1, le=25)

    @field_validator("query")
    @classmethod
    def _strip(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("query must not be blank")
        return cleaned


class CustomerGetInput(ToolInput):
    customer_id: int = Field(gt=0)
    include_contacts: bool = Field(
        default=False,
        description="Also return the email and phone, masked (j…@example.com, …0100). "
        "Only when the person asks.",
    )
    status: PolicyStatus | None = Field(
        default=None,
        description="Only list the customer's policies with this status ('inactive': "
        "anything not active or future). Counts always cover all of them.",
    )
    page: int = Field(default=1, ge=1, le=50, description="Page of the customer's policies.")
    limit: int = Field(default=15, ge=1, le=40)


def customer_search(call: ToolCall, args: CustomerSearchInput) -> ToolResult:
    queries = PolicyQueryService(call.session)
    orphan_filter = "all" if args.include_without_policies else "active"
    total = queries.count_customers(args.query, orphan_filter=orphan_filter)
    rows: list[Customer] = queries.search_customers(
        args.query,
        orphan_filter=orphan_filter,
        limit=args.limit,
        offset=(args.page - 1) * args.limit,
        eager=True,
    )
    items = [
        {
            "customer_id": row.id,
            "full_name": row.full_name,
            "account_name": row.account.display_name if row.account is not None else None,
            "policy_count": len(row.policies),
        }
        for row in rows
    ]
    data: dict = {"total_matches": total, "returned": len(items), "customers": items}
    limitations = []
    if total > 1:
        limitations.append("A matching name is not proof of identity. Confirm which customer.")
    if total == 0:
        # Not finding a customer record does not mean the agency has no such client.
        if not args.include_without_policies:
            without = queries.count_customers(args.query, orphan_filter="orphans")
            data["customers_without_policies_matching"] = without
            if without:
                limitations.append(
                    f"{without} customer record(s) without policies match: search again "
                    "with include_without_policies=true."
                )
        unlinked = queries.count_unlinked_policies_by_insured(args.query)
        data["unlinked_policies_matching"] = unlinked
        if unlinked:
            limitations.append(
                f"{unlinked} policies name this insured but are not linked to a customer: "
                "use policy_search."
            )
        limitations.append(
            "No customer record matches by name, account, alias or entity. That is not "
            "proof the agency has no such client: a policy may name it (policy_search)."
        )
    return ToolResult(
        data=data,
        evidence=[Evidence("customer", row.id) for row in rows],
        has_more=args.page * args.limit < total,
        page=args.page,
        limitations=limitations,
    )


def customer_get(call: ToolCall, args: CustomerGetInput) -> ToolResult:
    tenant_id = call.context.tenant_id
    if tenant_id is None or int(tenant_id) < 1:
        raise ResourceNotFoundError("Customer not found.")
    detail = PolicyQueryService(call.session).get_customer_detail_dto(
        args.customer_id, tenant_id=int(tenant_id)
    )
    if detail is None:
        raise ResourceNotFoundError("Customer not found.")
    by_status = Counter(item.status for item in detail.policies)
    listed = [item for item in detail.policies if _status_matches(item.status, args.status)]
    start = (args.page - 1) * args.limit
    policies = listed[start : start + args.limit]
    data = {
        "customer_id": detail.id,
        "full_name": detail.full_name,
        "needs_real_name_entry": detail.needs_real_name_entry,
        "account": {
            "name": detail.account_name,
            "type": detail.account_type,
            "status": detail.account_status,
        },
        "party": {
            "name": detail.party_name,
            "type": detail.party_type,
            "status": detail.party_status,
        },
        "entities_total": len(detail.entities),
        "entities": [
            {"name": item.name, "type": item.entity_type}
            for item in detail.entities[:_NAME_LIST_LIMIT]
        ],
        "aliases_total": len(detail.aliases),
        "aliases": [item.text for item in detail.aliases][:_NAME_LIST_LIMIT],
        "certificates": {
            "issued_total": detail.certificate_count,
            "issued_last_365_days": detail.certificates_last_year,
        },
        "policies": {
            "total": len(detail.policies),
            "active": by_status.get("active", 0),
            "by_status": dict(sorted(by_status.items())),
            "status_filter": args.status,
            "listed_total": len(listed),
            "items": [
                {
                    "policy_id": item.id,
                    "policy_number": item.policy_number,
                    "insured_name": item.insured_name,
                    "policy_type": item.policy_type,
                    "carrier_name": item.carrier_name,
                    "status": item.status,
                    "effective_date": item.effective_date,
                    "expiration_date": item.expiration_date,
                    "premium_as_recorded": item.premium,
                }
                for item in policies
            ],
        },
    }
    if args.include_contacts:
        # Masked; the full values are on the customer page linked under the answer.
        data["contacts"] = {
            "email": mask_email(detail.primary_email),
            "phone": mask_phone(detail.primary_phone),
        }
    has_more = start + args.limit < len(listed)

    return ToolResult(
        data=data,
        evidence=[Evidence("customer", detail.id)]
        + [Evidence("policy", item.id) for item in policies],
        has_more=has_more,
        page=args.page,
        limitations=[
            "Certificates count those issued on this customer's current policies.",
        ],
    )


INSTRUCTIONS = """\
Customers: a customer can hold several policies; do not assume one."""

FEATURE = FeatureSpec(
    name="customer_read",
    instructions=INSTRUCTIONS,
    tools=(
        ToolSpec(
            name="customer_search",
            label="Searched customers",
            description="Find customer records by name, account, alias or entity. Returns "
            "candidates; with no match it says whether customers without policies or "
            "unlinked policies carry the name.",
            input_model=CustomerSearchInput,
            handler=customer_search,
        ),
        ToolSpec(
            name="customer_get",
            label="Read customer",
            description="Read one customer's account, policy counts by status, certificate "
            "counts, a page of their policies (optionally one status) and, on request, "
            "their masked email and phone.",
            input_model=CustomerGetInput,
            handler=customer_get,
        ),
    ),
)

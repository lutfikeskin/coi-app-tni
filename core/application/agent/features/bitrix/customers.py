"""Customers found only in Bitrix: crm_customer_search."""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import Field, field_validator, model_validator

from core.application.agent.contracts import (
    Evidence,
    RemoteStep,
    ToolCall,
    ToolInput,
    ToolResult,
)
from core.application.agent.features.bitrix.common import (
    _UNTRUSTED,
    BRIEF_SELECT,
    CUSTOMER_SEARCH_BUDGET,
    CUSTOMER_SEARCH_LIMIT,
    DEALS_PER_CUSTOMER,
    KIND_DESCRIPTION,
    KIND_FILTERS,
    KIND_SCOPE,
    Kind,
    _batch,
    _batch_command,
    _contact_view,
    _deal_brief,
    _deal_listing,
    _free_text,
    _id,
    _is_kind,
    _remote,
    _search_text,
    _stage_statuses,
    _stages,
)
from core.application.errors import (
    ProviderUnavailableError,
)
from integrations.bitrix.client import (
    GENERAL_CATEGORY_ID,
    BitrixClient,
)


class CustomerSearchInput(ToolInput):
    query: str | None = Field(
        default=None,
        min_length=3,
        max_length=120,
        description="Company name, or a contact's first, last or full name (or part of it).",
    )
    phone: str | None = Field(
        default=None,
        max_length=40,
        description="A phone number in any format, matched against companies' and contacts' "
        "phones.",
    )
    email: str | None = Field(
        default=None,
        max_length=254,
        description="An email address, matched whole against companies' and contacts' emails.",
    )
    kind: Kind = Field(default="policy", description="Which deals to list. " + KIND_DESCRIPTION)

    @field_validator("query")
    @classmethod
    def _query(cls, value: str | None) -> str | None:
        return None if value is None else _search_text(value)

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        digits = re.sub(r"\D", "", value)
        if not 7 <= len(digits) <= 15:
            raise ValueError("Give a phone number with 7 to 15 digits.")
        return digits

    @field_validator("email")
    @classmethod
    def _email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", text):
            raise ValueError("Give one email address.")
        return text

    @model_validator(mode="after")
    def _one_way(self) -> CustomerSearchInput:
        if not (self.query or self.phone or self.email):
            raise ValueError("Search by query, phone or email.")
        return self


CONTACT_SELECT = ["ID", "NAME", "LAST_NAME", "POST", "EMAIL", "PHONE", "COMPANY_ID"]
# The current Policy # tells an existing-customer deal from a lead (_pipeline).


def _json_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _fit(views: list[dict[str, Any]], budget: int) -> bool:
    """Drop the oldest deals of the customers listing the most until ``views`` fit ``budget``.

    Customers who lost deals get ``more_deals``. True when anything was dropped.
    """

    total = _json_size(views)
    dropped = False
    while total > budget:
        fullest = max(views, key=lambda view: len(view["deals"] or []), default=None)
        if fullest is None or not fullest["deals"]:
            break
        total -= _json_size(fullest["deals"].pop()) + 1  # the brief and its comma
        fullest["more_deals"] = dropped = True
    return dropped


def _phone_values(digits: str) -> list[str]:
    """The phone as typed, and with the US country code when it is a US number."""

    if len(digits) == 10:
        return [digits, f"+1{digits}"]
    if len(digits) == 11 and digits.startswith("1"):
        return [digits, f"+{digits}"]
    return [digits]


def _comm_ids(result: Any, entity: str) -> list[int]:
    """Ids from ``crm.duplicate.findbycomm``, which answers an empty list when none match."""

    if not isinstance(result, dict):
        return []
    return [cid for value in result.get(entity) or [] if (cid := _id(value)) is not None]


MATCHES = ("name", "phone", "email")


def crm_customer_search(call: ToolCall, args: CustomerSearchInput) -> RemoteStep:
    query = args.query
    words = query.split() if query else []

    def listing(method: str, filter_: dict[str, Any], select: list[str]) -> str:
        return _batch_command(
            method, {"filter": filter_, "select": select, "order": {"ID": "DESC"}}
        )

    def deal_listing(owner: dict[str, Any]) -> str:
        # General pipeline deals of the kind asked for, as in crm_deal_search.
        deals = {"categoryId": GENERAL_CATEGORY_ID, **KIND_FILTERS[args.kind]}
        return _deal_listing({**deals, **owner}, BRIEF_SELECT)

    def work(client: BitrixClient) -> ToolResult:
        commands = {}
        if query:
            commands = {
                "companies": listing("crm.company.list", {"%TITLE": query}, ["ID", "TITLE"]),
                "first_name": listing("crm.contact.list", {"%NAME": query}, CONTACT_SELECT),
                "last_name": listing("crm.contact.list", {"%LAST_NAME": query}, CONTACT_SELECT),
            }
        # Bitrix compares phones and emails in its own normalized form.
        if args.phone:
            commands["phone"] = _batch_command(
                "crm.duplicate.findbycomm",
                {"type": "PHONE", "values": _phone_values(args.phone)},
            )
        if args.email:
            commands["email"] = _batch_command(
                "crm.duplicate.findbycomm", {"type": "EMAIL", "values": [args.email]}
            )
        if len(words) > 1:
            # The outer words as first and last name, either way round, so a middle
            # name ("Mary Ann Smith") or last-name-first order ("Smith Mary") matches.
            first, last = words[0], words[-1]
            for key, name, last_name in (("full_name", first, last), ("reversed", last, first)):
                commands[key] = listing(
                    "crm.contact.list", {"%NAME": name, "%LAST_NAME": last_name}, CONTACT_SELECT
                )
        names = _batch(client, commands)
        if names["failed"] >= set(commands):
            raise ProviderUnavailableError(
                "Bitrix refused the customer search.", error_code="crm.refused"
            )
        found = names["result"]
        # A phone or email match comes first: it names one customer, a name part many.
        companies: dict[int, dict | None] = {}
        contacts: dict[int, dict | None] = {}
        matched: dict[tuple[str, int], set[str]] = {}
        for how in ("phone", "email"):
            for entity, rows in (("COMPANY", companies), ("CONTACT", contacts)):
                for cid in _comm_ids(found.get(how), entity):
                    rows.setdefault(cid, None)
                    matched.setdefault((entity, cid), set()).add(how)
        for entity, rows, keys in (
            ("COMPANY", companies, ("companies",)),
            ("CONTACT", contacts, ("full_name", "reversed", "first_name", "last_name")),
        ):
            for key in keys:
                for row in found.get(key) or []:
                    if (cid := _id(row.get("ID"))) is not None:
                        rows[cid] = rows.get(cid) or row
                        matched.setdefault((entity, cid), set()).add("name")
        more_customers = max(len(companies), len(contacts)) > CUSTOMER_SEARCH_LIMIT
        company_ids = list(companies)[:CUSTOMER_SEARCH_LIMIT]
        contact_ids = list(contacts)[:CUSTOMER_SEARCH_LIMIT]

        # One command per customer, so a customer with many deals never crowds out another.
        commands = {f"company{cid}": deal_listing({"companyId": cid}) for cid in company_ids}
        commands |= {f"contact{cid}": deal_listing({"@contactIds": [cid]}) for cid in contact_ids}
        # Customers found by phone or email still need their names.
        unnamed = {
            "company_rows": [cid for cid in company_ids if companies[cid] is None],
            "contact_rows": [cid for cid in contact_ids if contacts[cid] is None],
        }
        for key, method, select in (
            ("company_rows", "crm.company.list", ["ID", "TITLE"]),
            ("contact_rows", "crm.contact.list", CONTACT_SELECT),
        ):
            if unnamed[key]:
                commands[key] = listing(method, {"@ID": unnamed[key]}, select)
        listed = _batch(client, commands) if commands else {"result": {}, "next": {}, "failed": ()}
        for key, rows in (("company_rows", companies), ("contact_rows", contacts)):
            for row in listed["result"].get(key) or []:
                if (cid := _id(row.get("ID"))) in rows:
                    rows[cid] = row
        pages: dict[str, list[dict]] = {}
        for key in commands:
            if key in listed["failed"] or key in unnamed:
                continue
            page = listed["result"].get(key)
            items = page.get("items") if isinstance(page, dict) else None
            pages[key] = [
                item
                for item in items or []
                if _id(item.get("id")) is not None and _is_kind(item, args.kind)
            ]
        listed_any = any(pages.values())
        stages, statuses = (_stages(client), _stage_statuses(client)) if listed_any else ({}, {})

        def deals_of(key: str) -> dict[str, Any]:
            if key not in pages:
                return {"deals": None, "more_deals": False}
            items = pages[key][:DEALS_PER_CUSTOMER]
            return {
                "deals": [_deal_brief(item, stages, statuses) for item in items],
                "more_deals": len(pages[key]) > DEALS_PER_CUSTOMER or key in listed["next"],
            }

        def matched_on(entity: str, cid: int) -> list[str]:
            return [how for how in MATCHES if how in matched[(entity, cid)]]

        company_views = [
            {
                "bitrix_company_id": cid,
                "name": _free_text((companies[cid] or {}).get("TITLE"), 160),
                "matched_on": matched_on("COMPANY", cid),
                **deals_of(f"company{cid}"),
            }
            for cid in company_ids
        ]
        contact_views = [
            {
                "bitrix_contact_id": cid,
                **_contact_view(contacts[cid] or {}),
                "bitrix_company_id": _id((contacts[cid] or {}).get("COMPANY_ID")),
                "matched_on": matched_on("CONTACT", cid),
                **deals_of(f"contact{cid}"),
            }
            for cid in contact_ids
        ]
        trimmed = _fit([*company_views, *contact_views], CUSTOMER_SEARCH_BUDGET)
        shown = [
            brief["deal_id"]
            for view in (*company_views, *contact_views)
            for brief in view["deals"] or []
        ]
        given = {"name": query, "phone": args.phone, "email": args.email}
        searched = " and ".join(how for how in MATCHES if given[how])
        limitations = [
            _UNTRUSTED,
            f"Live CRM search by {searched}. Deals listed: {KIND_SCOPE[args.kind]} Service "
            "requests are left out.",
            f"At most {CUSTOMER_SEARCH_LIMIT} companies and {CUSTOMER_SEARCH_LIMIT} contacts, "
            f"with up to {DEALS_PER_CUSTOMER} deals each, newest first; more_deals means the "
            "customer has more. Refine the name when many match.",
        ]
        if names["failed"]:
            limitations.append(
                "Bitrix refused part of the search, so some matching customers may be missing."
            )
        if any(companies[cid] is None for cid in company_ids) or any(
            contacts[cid] is None for cid in contact_ids
        ):
            limitations.append(
                "Bitrix did not return the details of some customers found by phone or email; "
                "their name is null: unknown."
            )
        if any(view["deals"] is None for view in (*company_views, *contact_views)):
            limitations.append(
                "deals is null where Bitrix did not return that customer's deals: "
                "unknown, not none."
            )
        if trimmed:
            limitations.append("Older deals were left out to keep the answer short.")
        return ToolResult(
            data={"kind": args.kind, "companies": company_views, "contacts": contact_views},
            evidence=[Evidence("crm_deal", deal_id) for deal_id in dict.fromkeys(shown)],
            has_more=more_customers,
            limitations=limitations,
        )

    return _remote(call, work)

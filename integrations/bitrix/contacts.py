"""Bitrix deal contact links and contact details, parsed without HTTP."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

NAME_MAX_CHARS = 120
POST_MAX_CHARS = 80
VALUE_MAX_CHARS = 320


def _clean_id(value: Any) -> str | None:
    text = str(value or "").strip()
    return text if text.isdigit() and text != "0" else None


def _clean_text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


@dataclass(frozen=True)
class BitrixDealContacts:
    deal_id: str
    primary_contact_id: str | None
    contact_ids: tuple[str, ...]
    company_id: str | None


@dataclass(frozen=True)
class BitrixContact:
    contact_id: str
    first_name: str
    last_name: str
    post: str
    phones: tuple[tuple[str, str | None], ...]  # (value, VALUE_TYPE)
    emails: tuple[tuple[str, str | None], ...]


def parse_deal_contacts(item: dict) -> BitrixDealContacts | None:
    """Read one ``crm.item.list`` deal row selected with contact and company fields."""
    deal_id = _clean_id(item.get("id"))
    if deal_id is None:
        return None
    raw_ids = item.get("contactIds") or []
    if not isinstance(raw_ids, list):
        raw_ids = [raw_ids]
    contact_ids: dict[str, None] = {}
    for raw in raw_ids:
        cleaned = _clean_id(raw)
        if cleaned is not None:
            contact_ids.setdefault(cleaned, None)
    primary = _clean_id(item.get("contactId"))
    if primary is None and contact_ids:
        primary = next(iter(contact_ids))
    if primary is not None:
        contact_ids.setdefault(primary, None)
    return BitrixDealContacts(
        deal_id=deal_id,
        primary_contact_id=primary,
        contact_ids=tuple(contact_ids),
        company_id=_clean_id(item.get("companyId")),
    )


def _multi_values(entries: Any) -> tuple[tuple[str, str | None], ...]:
    if not isinstance(entries, list):
        return ()
    values: list[tuple[str, str | None]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        value = _clean_text(entry.get("VALUE"), VALUE_MAX_CHARS)
        if not value:
            continue
        label = _clean_text(entry.get("VALUE_TYPE"), 32).lower() or None
        values.append((value, label))
    return tuple(values)


def parse_contact_row(row: dict) -> BitrixContact | None:
    """Read one ``crm.contact.list`` row selected with name, post, phones, and emails."""
    contact_id = _clean_id(row.get("ID"))
    if contact_id is None:
        return None
    return BitrixContact(
        contact_id=contact_id,
        first_name=_clean_text(row.get("NAME"), NAME_MAX_CHARS),
        last_name=_clean_text(row.get("LAST_NAME"), NAME_MAX_CHARS),
        post=_clean_text(row.get("POST"), POST_MAX_CHARS),
        phones=_multi_values(row.get("PHONE")),
        emails=_multi_values(row.get("EMAIL")),
    )

"""Bitrix people resolution for CRM tools ("me", id, name, or staff group).

The database phase (``person``) settles "me", a Bitrix user id, or a full name exactly
one person the application knows has. Any other name is searched among Bitrix's active
staff in the remote phase (``resolve``), together with the application's own matches,
so part of a name never settles on the one person the application happens to store.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.application.agent.contracts import ToolCall
from core.application.errors import ApplicationValidationError
from core.database import AppUser, Policy
from integrations.bitrix.client import BitrixApiError, BitrixClient

Person = tuple[str, str | None]


@dataclass(frozen=True)
class NameQuery:
    text: str
    local: dict[str, str]


def _bad(msg: str, code: str):
    raise ApplicationValidationError(msg, error_code=code)


def _uid(value: Any) -> str | None:
    s = str(value or "").strip()
    return s if s.isdigit() and s != "0" else None


def known_people(call: ToolCall) -> dict[str, str]:
    q = call.session.query
    rows = (
        *q(AppUser.bitrix_user_id, AppUser.name).filter(AppUser.bitrix_user_id.is_not(None)),
        *q(Policy.bitrix_sales_manager_id, Policy.bitrix_sales_manager_name)
        .filter(Policy.bitrix_sales_manager_id.is_not(None))
        .distinct(),
    )
    names: dict[str, str] = {}
    for uid, name in rows:
        if _uid(uid):
            names[str(uid)] = names.get(str(uid)) or " ".join(str(name or "").split())
    return names


def _match_set(text: str, people: dict[str, str]) -> tuple[dict[str, str], Person | None]:
    words, folded = text.casefold().split(), text.casefold()
    matches = {u: n for u, n in people.items() if n and all(w in n.casefold() for w in words)}
    exact = [u for u, n in matches.items() if n.casefold() == folded]
    return matches, ((exact[0], matches[exact[0]]) if len(exact) == 1 else None)


def match_name(text: str, people: dict[str, str]) -> Person | None:
    matches, exact = _match_set(text, people)
    if exact or len(matches) <= 1:
        return exact or next(iter(matches.items()), None)
    ordered = sorted(matches.items(), key=lambda p: (p[1], p[0]))
    shown = ", ".join(f"{n} (user id {u})" for u, n in ordered[:8])
    more = f" ({len(ordered)} total)" if len(ordered) > 8 else ""
    _bad(
        f"Several Bitrix users match: {shown}{more}. Use the full name, or the Bitrix user id when the names are the same.",
        "crm.ambiguous_person",
    )


def person(call: ToolCall, value: str, known: dict[str, str]) -> Person | NameQuery:
    """Database phase: settle 'me', a Bitrix user id, or an exact known full name."""
    text = " ".join(value.split())
    if text.casefold() == "me":
        user = call.session.get(AppUser, call.context.user_id)
        uid = str(user.bitrix_user_id or "") if user is not None else ""
        if not _uid(uid):
            _bad(
                "Your account is not linked to a Bitrix user yet, so 'me' cannot be resolved (the Bitrix sync matches staff by email). Pass the person's name or Bitrix user id instead, or omit the person filter (or use 'any' in crm_open_activities) for everyone.",
                "crm.no_bitrix_user",
            )
        return uid, known.get(uid) or (user.name or None)
    if text.isdigit():
        return text, known.get(text) or None
    local, exact = _match_set(text, known)
    return exact or NameQuery(text, local)


def resolve(client: BitrixClient, wanted: dict[str, Person | NameQuery]) -> dict[str, Person]:
    """Remote phase: search Bitrix active staff for any names unsettled in the database phase."""
    searched: dict[str, dict[str, str] | None] = {}
    people: dict[str, Person] = {}
    for role, val in wanted.items():
        if not isinstance(val, NameQuery):
            people[role] = val
            continue
        if val.text not in searched:
            try:
                searched[val.text] = client.find_users(val.text)
            except BitrixApiError:
                searched[val.text] = None
        if (staff := searched[val.text]) is None:
            _bad(
                "Bitrix's user search did not answer, so that name could not be checked. Give the person's full name as stored here, or their Bitrix user id.",
                "crm.unknown_person",
            )
        if (found := match_name(val.text, {**staff, **val.local})) is None:
            _bad(
                "No staff member by that name is known here or among Bitrix's active staff. If this is a customer, search customers next (customer_search, then crm_customer_search). Otherwise check the spelling or give part of the name; someone no longer active needs their Bitrix user id.",
                "crm.unknown_person",
            )
        people[role] = found
    return people


def group_people(client: BitrixClient, known: dict[str, str]) -> tuple[dict[str, str], bool]:
    try:
        return {**known, **client.active_staff()}, True
    except BitrixApiError:
        return dict(known), False


def prep(call: ToolCall, value: str | None, *, need_known: bool = False):
    known = known_people(call) if value or need_known else {}
    return known, (person(call, value, known) if value else None)


def resolve_one(client: BitrixClient, wanted: Person | NameQuery | None) -> Person | None:
    return None if wanted is None else resolve(client, {"r": wanted})["r"]


def group_candidates(
    client: BitrixClient, single: Person | None, known: dict[str, str], *, grouped: bool
):
    if single is not None:
        return {single[0]: single[1] or ""}, True
    return group_people(client, known) if grouped else ({}, False)


def ref(p: Person) -> dict[str, Any]:
    return {"bitrix_user_id": int(p[0]), "name": p[1]}

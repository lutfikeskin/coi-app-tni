"""Bitrix people for the CRM tools: who "me", an id or a name is, and who to count by.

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
SHOWN_CANDIDATES = 8


@dataclass(frozen=True)
class NameQuery:
    """A name the database phase did not settle, with the application's matches for it."""

    text: str
    local: dict[str, str]


def _user_id(value: Any) -> str | None:
    text = str(value or "").strip()
    return text if text.isdigit() and text != "0" else None


def known_people(call: ToolCall) -> dict[str, str]:
    """Database phase: Bitrix users the application knows, by Bitrix user id.

    Staff matched to Bitrix by email, and the sales managers the Bitrix sync copied.
    """

    staff = call.session.query(AppUser.bitrix_user_id, AppUser.name).filter(
        AppUser.bitrix_user_id.is_not(None)
    )
    managers = (
        call.session.query(Policy.bitrix_sales_manager_id, Policy.bitrix_sales_manager_name)
        .filter(Policy.bitrix_sales_manager_id.is_not(None))
        .distinct()
    )
    names: dict[str, str] = {}
    for uid, name in [*staff, *managers]:
        if _user_id(uid) is None:
            continue
        clean = " ".join(str(name or "").split())
        if clean and not names.get(str(uid)):
            names[str(uid)] = clean
        names.setdefault(str(uid), clean)
    return names


def _matches(text: str, people: dict[str, str]) -> dict[str, str]:
    words = text.casefold().split()
    return {
        uid: name
        for uid, name in people.items()
        if name and all(word in name.casefold() for word in words)
    }


def match_name(text: str, people: dict[str, str]) -> Person | None:
    """The person whose name has every word of ``text``; an exact full name wins."""

    matches = _matches(text, people)
    exact = [uid for uid, name in matches.items() if name.casefold() == text.casefold()]
    if len(exact) == 1:
        return exact[0], matches[exact[0]]
    if len(matches) == 1:
        return next(iter(matches.items()))
    if not matches:
        return None
    # Ids too: two people can share a full name, and the id is how to pick one.
    ordered = sorted(matches.items(), key=lambda pair: (pair[1], pair[0]))
    shown = ", ".join(f"{name} (user id {uid})" for uid, name in ordered[:SHOWN_CANDIDATES])
    raise ApplicationValidationError(
        f"Several Bitrix users match: {shown}. Use the full name, or the Bitrix user id "
        "when the names are the same.",
        error_code="crm.ambiguous_person",
    )


def person(call: ToolCall, value: str, known: dict[str, str]) -> Person | NameQuery:
    """Database phase: the Bitrix user id and name for "me", an id, or a name.

    A name is settled here only when exactly one known person has it in full; anything
    else is searched in Bitrix by ``resolve``.
    """

    text = " ".join(value.split())
    if text.casefold() == "me":
        user = call.session.get(AppUser, call.context.user_id)
        uid = str(user.bitrix_user_id or "") if user is not None else ""
        if _user_id(uid) is None:
            raise ApplicationValidationError(
                "Your account is not matched to a Bitrix user yet (the Bitrix sync matches "
                "staff by email). Name the person instead.",
                error_code="crm.no_bitrix_user",
            )
        return uid, known.get(uid) or (user.name or None)
    if text.isdigit():
        return text, known.get(text) or None
    local = _matches(text, known)
    exact = [uid for uid, name in local.items() if name.casefold() == text.casefold()]
    if len(exact) == 1:
        return exact[0], local[exact[0]]
    return NameQuery(text, local)


def resolve(client: BitrixClient, wanted: dict[str, Person | NameQuery]) -> dict[str, Person]:
    """Remote phase: settle every role's person, searching Bitrix once per distinct name."""

    searched: dict[str, dict[str, str] | None] = {}
    people: dict[str, Person] = {}
    for role, value in wanted.items():
        if not isinstance(value, NameQuery):
            people[role] = value
            continue
        if value.text not in searched:
            try:
                searched[value.text] = client.find_users(value.text)
            except BitrixApiError:
                searched[value.text] = None
        staff = searched[value.text]
        if staff is None:
            raise ApplicationValidationError(
                "Bitrix's user search did not answer, so that name could not be checked. "
                "Give the person's full name as stored here, or their Bitrix user id.",
                error_code="crm.unknown_person",
            )
        found = match_name(value.text, {**staff, **value.local})
        if found is None:
            raise ApplicationValidationError(
                "Nobody by that name is known here or among Bitrix's active staff. Check the "
                "spelling or give part of the name; someone no longer active needs their "
                "Bitrix user id.",
                error_code="crm.unknown_person",
            )
        people[role] = found
    return people


def group_people(client: BitrixClient, known: dict[str, str]) -> tuple[dict[str, str], bool]:
    """Remote phase: the people to count by, and whether Bitrix's staff list was read.

    Bitrix's active staff, whatever their role, and everyone the application knows (who
    may have left). Without the staff list, the known people alone.
    """

    try:
        staff = client.active_staff()
    except BitrixApiError:
        return dict(known), False
    return {**known, **staff}, True

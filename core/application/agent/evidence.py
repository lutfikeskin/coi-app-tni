"""Server-owned evidence: reauthorization and internal links.

The model never writes URLs. The browser receives links built here, only for
kinds this module knows and only after the record is checked for the caller.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from sqlalchemy.orm import Session

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.database import Customer, Job, Policy


@dataclass(frozen=True)
class EvidenceKind:
    capability: Capability
    exists: Callable[[Session, RequestContext, Any], bool]
    link: Callable[[Any, dict[str, str]], str | None]
    label: str
    describe: Callable[[Session, Any], str | None] = lambda session, identifier: None
    # Leaves the app or opens a file: the panel opens it in a new tab.
    new_tab: bool = False


def _policy_name(session: Session, identifier: Any) -> str | None:
    policy = session.get(Policy, identifier) if isinstance(identifier, int) else None
    return policy.policy_number if policy is not None and policy.policy_number else None


def _customer_name(session: Session, identifier: Any) -> str | None:
    customer = session.get(Customer, identifier) if isinstance(identifier, int) else None
    return customer.full_name if customer is not None and customer.full_name else None


def _row_exists(model):
    def check(session: Session, context: RequestContext, identifier: Any) -> bool:
        return isinstance(identifier, int) and session.get(model, identifier) is not None

    return check


def _job_visible(session: Session, context: RequestContext, identifier: Any) -> bool:
    if not isinstance(identifier, str) or not identifier:
        return False
    job = session.query(Job).filter(Job.job_uuid == identifier).one_or_none()
    return job is not None and job.actor_user_id == context.user_id


def _skill_parts(identifier: Any) -> tuple[str, str] | None:
    if not isinstance(identifier, str) or "@" not in identifier:
        return None
    key, digest = identifier.split("@", 1)
    return key, digest


def _skill_exists(session: Session, context: RequestContext, identifier: Any) -> bool:
    from core.application.agent.skills import SkillService

    parts = _skill_parts(identifier)
    if parts is None:
        return False
    try:
        SkillService(session, context).get(parts[0])
    except Exception:
        return False
    return True


def _letter_visible(kind: str):
    def check(session: Session, context: RequestContext, identifier: Any) -> bool:
        from core.application.letter_documents import letter_preview_visible

        return letter_preview_visible(
            session, kind=kind, preview_uuid=identifier, user_id=context.user_id
        )

    return check


def _letter_link(prefix: str):
    def link(identifier: Any, params: dict[str, str]) -> str:
        return f"{prefix}/artifact/{identifier}/download"

    return link


KINDS: dict[str, EvidenceKind] = {
    "policy": EvidenceKind(
        Capability.POLICY_READ,
        _row_exists(Policy),
        lambda identifier, params: f"/database/policies/{identifier}",
        "Policy {name}",
        _policy_name,
    ),
    "policy_history": EvidenceKind(
        Capability.POLICY_READ,
        _row_exists(Policy),
        lambda identifier, params: f"/database/policies/{identifier}/history",
        "History {name}",
        _policy_name,
    ),
    "customer": EvidenceKind(
        Capability.POLICY_READ,
        _row_exists(Customer),
        lambda identifier, params: f"/database/customers/{identifier}",
        "{name}",
        _customer_name,
    ),
    "coi_job": EvidenceKind(
        Capability.COI_COMPOSE,
        _job_visible,
        lambda identifier, params: f"/coi/create/jobs/{identifier}/preview",
        "View COI PDF",
        new_tab=True,
    ),
    "coi_download": EvidenceKind(
        Capability.COI_COMPOSE,
        _job_visible,
        lambda identifier, params: f"/coi/create/jobs/{identifier}/artifact",
        "Download COI",
    ),
    "cancellation_letter": EvidenceKind(
        Capability.CANCELLATION_COMPOSE,
        _letter_visible("cancellation"),
        _letter_link("/cancellation/create"),
        "Download cancellation request",
    ),
    "no_loss_letter": EvidenceKind(
        Capability.NO_LOSS_COMPOSE,
        _letter_visible("no_loss"),
        _letter_link("/no-loss/create"),
        "Download Statement of No Loss",
    ),
    "skill": EvidenceKind(
        Capability.AGENT_USE,
        _skill_exists,
        lambda identifier, params: (
            "/admin/assistant?"
            + urlencode({"tab": "skills", "skill": (_skill_parts(identifier) or ("",))[0]})
        ),
        "Skill {name}",
        lambda session, identifier: (_skill_parts(identifier) or ("",))[0] or None,
    ),
    # Live CRM records: existence is checked in Bitrix, not here; the internal
    # route redirects to the configured portal.
    "crm_deal": EvidenceKind(
        Capability.BITRIX_READ,
        lambda session, context, identifier: isinstance(identifier, int) and identifier > 0,
        lambda identifier, params: f"/agent/crm/deals/{identifier}",
        "Bitrix deal {name}",
        new_tab=True,
    ),
    "crm_service_request": EvidenceKind(
        Capability.BITRIX_READ,
        lambda session, context, identifier: isinstance(identifier, int) and identifier > 0,
        lambda identifier, params: f"/agent/crm/deals/{identifier}",
        "Service request #{name}",
        lambda session, identifier: str(identifier),
        new_tab=True,
    ),
    "report_job": EvidenceKind(
        Capability.DATABASE_EXPORT,
        _job_visible,
        lambda identifier, params: "/database/reports",
        "Report",
    ),
}


def normalize(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate known evidence, keeping first-seen order."""

    seen: set[tuple[str, Any]] = set()
    result = []
    for item in items:
        kind, identifier = item.get("kind"), item.get("id")
        if kind not in KINDS or (kind, identifier) in seen:
            continue
        seen.add((kind, identifier))
        entry: dict[str, Any] = {"kind": kind, "id": identifier}
        params = item.get("params")
        if isinstance(params, dict):
            entry["params"] = {str(key): str(value) for key, value in params.items()}
        result.append(entry)
    return result


def authorized(session: Session, context: RequestContext, item: dict[str, Any]) -> bool:
    kind = KINDS.get(item.get("kind", ""))
    if kind is None or not context.has_capability(kind.capability):
        return False
    return kind.exists(session, context, item.get("id"))


def links(session: Session, items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Display links for evidence that was already authorized."""

    result = []
    for item in items:
        kind = KINDS[item["kind"]]
        name = kind.describe(session, item["id"])
        if not name and isinstance(item["id"], int):
            name = f"#{item['id']}"
        label = kind.label.format(name=name) if name else kind.label.format(name="").strip()
        result.append(
            {
                "kind": item["kind"],
                "id": item["id"],
                "label": label,
                "href": kind.link(item["id"], item.get("params") or {}),
                "new_tab": kind.new_tab,
            }
        )
    return result

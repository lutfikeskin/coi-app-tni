"""Server-owned evidence: reauthorization and internal links.

The model never writes URLs. The browser receives links built here, only for
kinds this module knows and only after the record is checked for the caller.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.database import Customer, Job, Policy


@dataclass(frozen=True)
class EvidenceKind:
    capability: Capability
    exists: Callable[[Session, RequestContext, Any], bool]
    link: Callable[[Any], str | None]
    label: str


def _row_exists(model):
    def check(session: Session, context: RequestContext, identifier: Any) -> bool:
        return isinstance(identifier, int) and session.get(model, identifier) is not None

    return check


def _job_visible(session: Session, context: RequestContext, identifier: Any) -> bool:
    if not isinstance(identifier, str) or not identifier:
        return False
    job = session.query(Job).filter(Job.job_uuid == identifier).one_or_none()
    return job is not None and job.actor_user_id == context.user_id


KINDS: dict[str, EvidenceKind] = {
    "policy": EvidenceKind(
        Capability.POLICY_READ,
        _row_exists(Policy),
        lambda identifier: f"/database/policies/{identifier}",
        "Policy",
    ),
    "policy_history": EvidenceKind(
        Capability.POLICY_READ,
        _row_exists(Policy),
        lambda identifier: f"/database/policies/{identifier}/history",
        "Policy history",
    ),
    "customer": EvidenceKind(
        Capability.POLICY_READ,
        _row_exists(Customer),
        lambda identifier: f"/database/customers/{identifier}",
        "Customer",
    ),
    "coi_job": EvidenceKind(
        Capability.COI_COMPOSE,
        _job_visible,
        lambda identifier: f"/coi/create/jobs/{identifier}",
        "Generated COI",
    ),
    "report_job": EvidenceKind(
        Capability.DATABASE_EXPORT,
        _job_visible,
        lambda identifier: "/database/reports",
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
        result.append({"kind": kind, "id": identifier})
    return result


def authorized(session: Session, context: RequestContext, item: dict[str, Any]) -> bool:
    kind = KINDS.get(item.get("kind", ""))
    if kind is None or not context.has_capability(kind.capability):
        return False
    return kind.exists(session, context, item.get("id"))


def links(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Display links for evidence that was already authorized."""

    result = []
    for item in items:
        kind = KINDS[item["kind"]]
        result.append(
            {
                "kind": item["kind"],
                "id": item["id"],
                "label": f"{kind.label} {item['id']}"
                if isinstance(item["id"], int)
                else kind.label,
                "href": kind.link(item["id"]),
            }
        )
    return result

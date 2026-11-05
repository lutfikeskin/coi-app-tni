"""Who gets which daily summary: set per person on the Bitrix chat page.

- full: everything.
- agent_manager: the agency's intake total, quotes, cancellations, rejections, service
  requests, renewals and certificates; no sales or premium, no intake figures per team, CCM
  or source, and no requests per responsible (closed, time to close or open).
- none: no summary.

A person with no profile set gets the default: full for admins (whose role holds
``daily_summary.read``), none for everyone else. The data is cut here, before the
card, the chart page or the model sees it.

The profile is also the person's ``daily_summary.read``: ``person_capabilities``
grants it with a profile and takes it away with none, so the assistant offers the
tool, its skill and ``/summary`` only to people who get a summary, and says nothing
about it to anyone else.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from sqlalchemy.orm import Session

from core.application.authorization import Capability, capabilities_for_role
from core.application.context import RequestContext
from core.bitrix_bot_models import BitrixBotLink

PROFILES = ("none", "agent_manager", "full")
LABELS = {"none": "No summary", "agent_manager": "Agent manager", "full": "Full"}


def default_profile(context: RequestContext) -> str:
    granted = capabilities_for_role(context.role) if context.role is not None else frozenset()
    return "full" if Capability.DAILY_SUMMARY_READ in granted else "none"


def _explicit(session: Session, context: RequestContext) -> str | None:
    row = (
        session.query(BitrixBotLink.summary_profile)
        .filter_by(tenant_id=int(context.tenant_id), user_id=context.user_id)
        .one_or_none()
    )
    return row[0] if row is not None and row[0] in PROFILES else None


def profile_for(session: Session, context: RequestContext) -> str:
    """The person's own profile, or the default when an admin set none."""

    return _explicit(session, context) or default_profile(context)


def person_capabilities(
    session: Session, context: RequestContext, granted: frozenset[Capability]
) -> frozenset[Capability]:
    """``granted`` (what the role holds) with ``daily_summary.read`` exactly when the
    person gets a summary: their own profile, or the role's default."""

    profile = _explicit(session, context)
    if profile is None:
        profile = "full" if Capability.DAILY_SUMMARY_READ in granted else "none"
    if profile == "none":
        return granted - {Capability.DAILY_SUMMARY_READ}
    return granted | {Capability.DAILY_SUMMARY_READ}


def person_context(session: Session, context: RequestContext) -> RequestContext:
    """``context`` with the person's own ``daily_summary.read`` (``person_capabilities``)."""

    return replace(
        context, capabilities=person_capabilities(session, context, context.capabilities)
    )


def shape(data: dict[str, Any], profile: str) -> dict[str, Any]:
    """The summary's data as ``profile`` may see it."""

    data["profile"] = profile
    if profile == "full":
        return data
    intakes = data.get("intakes") or {}
    if "total" in intakes:
        data["intakes"] = {"total": intakes["total"]}
    data.pop("sales", None)
    data.pop("ccm", None)
    requests = data.get("service_requests") or {}
    requests.pop("closed_by_responsible", None)
    (requests.get("open_now") or {}).pop("by_responsible", None)
    for request in requests.get("failed") or []:
        request.pop("responsible", None)
    trend = data.get("trend")
    if trend:
        trend.pop("by_ccm", None)
        for row in trend.get("days") or []:
            row.pop("sales", None)
            row.pop("premium", None)
    return data

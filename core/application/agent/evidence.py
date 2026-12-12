"""Server-owned evidence: reauthorization and internal links."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from sqlalchemy.orm import Session

from core.application.authorization import Capability as Cap
from core.application.context import RequestContext
from core.database import Customer, Job, Policy


@dataclass(frozen=True)
class EvidenceKind:
    capability: Cap
    exists: Callable[[Session, RequestContext, Any], bool]
    link: Callable[[Any, dict[str, str]], str | None]
    label: str
    describe: Callable[[Session, Any], str | None] = lambda _s, _i: None
    new_tab: bool = False
    available: Callable[[Session, RequestContext, Any], bool] | None = None


def _attr(model, attr: str):
    return lambda s, i: (
        (getattr(s.get(model, i), attr, None) or None) if isinstance(i, int) else None
    )


def _exists(model):
    return lambda s, _c, i: isinstance(i, int) and s.get(model, i) is not None


def _pos(_s: Session, _c: RequestContext, i: Any) -> bool:
    return isinstance(i, int) and i > 0


def _job(s: Session, ctx: RequestContext, i: Any) -> bool:
    if not isinstance(i, str) or not i:
        return False
    job = s.query(Job).filter(Job.job_uuid == i).one_or_none()
    return job is not None and job.actor_user_id == ctx.user_id


def _skill_key(i: Any) -> str | None:
    if isinstance(i, str) and "@" in i:
        k, d = i.split("@", 1)
        return k if k and d else None
    return None


def _skill_ok(s: Session, ctx: RequestContext, i: Any) -> bool:
    from core.application.agent.skills import SkillService

    if not (key := _skill_key(i)):
        return False
    try:
        SkillService(s, ctx).get(key)
        return True
    except Exception:
        return False


def _letter(cap: Cap, kind: str, pfx: str, lbl: str) -> EvidenceKind:
    def check(s: Session, ctx: RequestContext, i: Any) -> bool:
        from core.application.letter_documents import LETTER_KINDS
        from core.database import LetterPreview as LP

        if not isinstance(i, str) or len(i) != 36 or kind not in LETTER_KINDS:
            return False
        row = s.query(LP).filter(LP.preview_uuid == i, LP.kind == kind).one_or_none()
        # Keep expired/purged preview turns readable; liveness is checked separately.
        return row is None or (ctx.user_id is not None and row.created_by_user_id == ctx.user_id)

    def live(s: Session, ctx: RequestContext, i: Any) -> bool:
        from core.application.letter_documents import letter_preview_visible

        return letter_preview_visible(s, kind=kind, preview_uuid=i, user_id=ctx.user_id)

    return EvidenceKind(
        cap, check, lambda i, _p: f"{pfx}/artifact/{i}/download", lbl, available=live
    )


def _k(cap: Cap, ex, url: str, lbl: str, desc=None, tab: bool = False) -> EvidenceKind:
    d = desc or (lambda _s, _i: None)
    return EvidenceKind(cap, ex, lambda i, _p: url.format(id=i), lbl, d, new_tab=tab)


def _skill_url(i: Any, _p: Any) -> str:
    return "/admin/assistant?" + urlencode({"tab": "skills", "skill": _skill_key(i) or ""})


def _skill_authorized(_s: Session, _ctx: RequestContext, i: Any) -> bool:
    # Skill evidence is recorded only after a filtered skill_load. Authorize by
    # capability (checked by authorized()) and a well-formed id so editing,
    # disabling or deleting a skill never hides past turns or blocks replay.
    return _skill_key(i) is not None


_pn, _po = _attr(Policy, "policy_number"), _exists(Policy)
_cn, _co = _attr(Customer, "full_name"), _exists(Customer)
KINDS: dict[str, EvidenceKind] = {
    "policy": _k(Cap.POLICY_READ, _po, "/database/policies/{id}", "Policy {name}", _pn),
    "policy_history": _k(
        Cap.POLICY_READ, _po, "/database/policies/{id}/history", "History {name}", _pn
    ),
    "customer": _k(Cap.POLICY_READ, _co, "/database/customers/{id}", "{name}", _cn),
    "coi_job": _k(Cap.COI_COMPOSE, _job, "/coi/create/jobs/{id}/preview", "View COI PDF", tab=True),
    "coi_download": _k(Cap.COI_COMPOSE, _job, "/coi/create/jobs/{id}/artifact", "Download COI"),
    "cancellation_letter": _letter(
        Cap.CANCELLATION_COMPOSE,
        "cancellation",
        "/cancellation/create",
        "Download cancellation request",
    ),
    "no_loss_letter": _letter(
        Cap.NO_LOSS_COMPOSE, "no_loss", "/no-loss/create", "Download Statement of No Loss"
    ),
    "skill": EvidenceKind(
        Cap.AGENT_USE,
        _skill_authorized,
        _skill_url,
        "Skill {name}",
        lambda _s, i: _skill_key(i),
        available=_skill_ok,
    ),
    # Live CRM records: existence is checked in Bitrix, not here; the internal
    # route redirects to the configured portal.
    "crm_deal": _k(Cap.BITRIX_READ, _pos, "/agent/crm/deals/{id}", "Bitrix deal {name}", tab=True),
    "crm_service_request": _k(
        Cap.BITRIX_READ,
        _pos,
        "/agent/crm/deals/{id}",
        "Service request #{name}",
        lambda _s, i: str(i),
        True,
    ),
    "report_job": _k(Cap.DATABASE_EXPORT, _job, "/database/reports", "Report"),
}


def normalize(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    seen, out = set(), []
    for item in items:
        kind, ident = item.get("kind"), item.get("id")
        if kind not in KINDS or (kind, ident) in seen:
            continue
        seen.add((kind, ident))
        entry: dict[str, Any] = {"kind": kind, "id": ident}
        if isinstance(params := item.get("params"), dict):
            entry["params"] = {str(k): str(v) for k, v in params.items()}
        out.append(entry)
    return out


def authorized(session: Session, context: RequestContext, item: dict[str, Any]) -> bool:
    k = KINDS.get(item.get("kind", ""))
    return (
        k is not None
        and context.has_capability(k.capability)
        and k.exists(session, context, item.get("id"))
    )


def links(
    session: Session, items: Iterable[dict[str, Any]], context: RequestContext
) -> list[dict[str, Any]]:
    out = []
    for item in items:
        k, ident = KINDS[item["kind"]], item["id"]
        name = k.describe(session, ident) or (f"#{ident}" if isinstance(ident, int) else "")
        lbl = k.label.format(name=name) if name else k.label.format(name="").strip()
        live = True if k.available is None else k.available(session, context, ident)
        href = k.link(ident, item.get("params") or {}) if live else None
        out.append(
            {
                "kind": item["kind"],
                "id": ident,
                "label": lbl,
                "href": href,
                "new_tab": k.new_tab if live else False,
                "available": live,
            }
        )
    return out

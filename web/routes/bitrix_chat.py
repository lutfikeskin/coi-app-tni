"""Link your Bitrix account to TNI Ops so the TNI Assistant bot answers you in Bitrix.

Admins also manage Bitrix-only people here: Bitrix users who use the bot without a
TNI Ops sign-in.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from core import business_time
from core.application.authorization import Capability
from core.application.bitrix_bot.links import (
    add_chat_member,
    chat_members,
    create_link_code,
    link_status,
    remove_chat_member,
    unlink,
    valid_bitrix_user_id,
)
from core.application.context import RequestContext
from core.application.errors import ApplicationError, ResourceNotFoundError
from integrations.bitrix.client import BitrixApiError
from web.htmx import HTMX_VARY_HEADERS
from web.routes.database import templates
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability, require_recent_http_capability

router = APIRouter(tags=["bitrix-chat"])

# Fixed messages chosen by a code in the redirect, so nothing typed is reflected.
MEMBER_NOTICES = {
    "added": "Added. They can message TNI Assistant in Bitrix now.",
    "exists": "That Bitrix user is already on the list.",
    "taken": "That Bitrix user is linked to a TNI Ops account. They unlink it first.",
    "invalid": "Enter a Bitrix user ID: digits only.",
    "unknown": "Bitrix has no active user with that ID.",
    "unavailable": "Bitrix did not answer. Try again in a minute.",
    "removed": "Removed. The bot no longer answers them.",
}


def _require_bot(request: Request) -> None:
    if not request.app.state.runtime.agent.bot_settings.linking_available:
        raise ResourceNotFoundError("Bitrix chat is not set up.")


def _eastern(value: datetime | None) -> str | None:
    if value is None:
        return None
    return business_time.to_eastern(value).strftime("%b %d, %Y %I:%M %p ET")


def _render(
    request: Request,
    context: RequestContext,
    *,
    code: str | None = None,
    code_expires_at: datetime | None = None,
):
    runtime = request.app.state.runtime
    manages = Capability.ADMIN_USERS in context.capabilities
    with runtime.unit_of_work() as uow:
        status = link_status(uow.session, context)
        members = chat_members(uow.session, context) if manages else []
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Bitrix chat",
            "linked": status.linked,
            "linked_at": _eastern(status.linked_at),
            "code": code,
            "code_expires_at": _eastern(code_expires_at),
            "csrf_token": request.state.web_session.csrf_token,
            "manages_members": manages,
            "members": [
                {
                    "user_id": member.user_id,
                    "bitrix_user_id": member.bitrix_user_id,
                    "name": member.name,
                    "added_at": _eastern(member.added_at),
                }
                for member in members
            ],
            "member_notice": MEMBER_NOTICES.get(request.query_params.get("notice") or ""),
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/bitrix_chat.html",
        context=shell,
        headers={"Vary": HTMX_VARY_HEADERS, "Cache-Control": "no-store"},
    )


@router.get("/bitrix-chat", response_class=HTMLResponse)
def bitrix_chat_page(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.AGENT_USE)),
):
    _require_bot(request)
    return _render(request, context)


@router.post("/bitrix-chat/link-code", response_class=HTMLResponse)
def bitrix_chat_link_code(
    request: Request,
    context: RequestContext = Depends(require_recent_http_capability(Capability.AGENT_USE)),
):
    """Show a new one-time code. It is never stored or shown again."""

    _require_bot(request)
    with request.app.state.runtime.unit_of_work() as uow:
        code, expires_at = create_link_code(uow.session, context)
        uow.commit()
    return _render(request, context, code=code, code_expires_at=expires_at)


@router.post("/bitrix-chat/unlink")
def bitrix_chat_unlink(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.AGENT_USE)),
):
    _require_bot(request)
    with request.app.state.runtime.unit_of_work() as uow:
        unlink(uow.session, context)
        uow.commit()
    return RedirectResponse("/bitrix-chat", status_code=303)


def _bitrix_name(request: Request, bitrix_user_id: str) -> str | None:
    """The active Bitrix user's name, "" if Bitrix has no such active user.

    Raises ``BitrixApiError`` or ``ApplicationError`` when Bitrix can't be asked.
    """

    data = request.app.state.runtime.agent.crm_client().call("user.get", {"ID": bitrix_user_id})
    for row in data.get("result") or []:
        if str(row.get("ID")) != bitrix_user_id or row.get("ACTIVE") is False:
            continue
        parts = (str(row.get("NAME") or "").strip(), str(row.get("LAST_NAME") or "").strip())
        return " ".join(part for part in parts if part) or f"Bitrix user {bitrix_user_id}"
    return ""


def _members_redirect(notice: str) -> RedirectResponse:
    return RedirectResponse(f"/bitrix-chat?notice={notice}#bitrix-chat-members", status_code=303)


@router.post("/bitrix-chat/members")
def bitrix_chat_add_member(
    request: Request,
    bitrix_user_id: str = Form(""),
    context: RequestContext = Depends(require_recent_http_capability(Capability.ADMIN_USERS)),
):
    _require_bot(request)
    bitrix_id = valid_bitrix_user_id(bitrix_user_id)
    if bitrix_id is None:
        return _members_redirect("invalid")
    try:
        name = _bitrix_name(request, bitrix_id)
    except (BitrixApiError, ApplicationError):
        return _members_redirect("unavailable")
    if not name:
        return _members_redirect("unknown")
    with request.app.state.runtime.unit_of_work() as uow:
        outcome = add_chat_member(uow.session, context, bitrix_user_id=bitrix_id, name=name)
        uow.commit()
    return _members_redirect(outcome)


@router.post("/bitrix-chat/members/{user_id}/remove")
def bitrix_chat_remove_member(
    request: Request,
    user_id: int,
    context: RequestContext = Depends(require_http_capability(Capability.ADMIN_USERS)),
):
    _require_bot(request)
    with request.app.state.runtime.unit_of_work() as uow:
        removed = remove_chat_member(uow.session, context, user_id)
        uow.commit()
    if not removed:
        raise ResourceNotFoundError("That person is not on the list.")
    return _members_redirect("removed")

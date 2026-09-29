"""In-app notifications: bell badge, inbox page, open, and mark all read."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from core import business_time
from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.errors import ResourceNotFoundError
from web.htmx import HTMX_VARY_HEADERS
from web.routes.database import templates
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["notifications"])
PAGE_SIZE = 25


@dataclass(frozen=True)
class NotificationRowView:
    title: str
    body: str
    when_label: str
    read: bool
    open_action: str


@dataclass(frozen=True)
class InboxView:
    rows: tuple[NotificationRowView, ...]
    unread_count: int
    unread_only: bool
    page: int
    total_pages: int
    previous_href: str | None
    next_href: str | None


def _user_id(context: RequestContext) -> int:
    actor = context.actor
    if actor is None or actor.user_id is None:
        raise ResourceNotFoundError("No notifications for this session.")
    return int(actor.user_id)


def _safe_local_path(path: str | None) -> str:
    """Only same-site paths; anything else goes back to the inbox."""
    value = (path or "").strip()
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/notifications"
    return value


@router.get("/notifications/badge", response_class=HTMLResponse)
def notification_badge(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    # Polled in the background; the security middleware does not extend the
    # session's idle timeout for this path.
    with request.app.state.runtime.unit_of_work() as uow:
        count = request.app.state.runtime.notifications(uow.session).unread_count(_user_id(context))
    request.app.state.shell_status_cache.put_unread(_user_id(context), count)
    return templates.TemplateResponse(
        request=request,
        name="fragments/notification_bell_link.html",
        context={"unread_count": count},
        headers={"Vary": HTMX_VARY_HEADERS, "Cache-Control": "no-store"},
    )


@router.get("/notifications", response_class=HTMLResponse)
def notification_inbox(
    request: Request,
    page: int = 1,
    unread: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    user_id = _user_id(context)
    unread_only = unread.strip() in {"1", "true", "yes"}
    page = max(1, page)
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.notifications(uow.session)
        result = service.inbox(user_id, page=page, page_size=PAGE_SIZE, unread_only=unread_only)
        unread_count = service.unread_count(user_id)
    total_pages = max(1, -(-result.total_items // PAGE_SIZE))
    suffix = "&unread=1" if unread_only else ""
    inbox = InboxView(
        rows=tuple(
            NotificationRowView(
                title=item.title,
                body=item.body,
                when_label=business_time.format_datetime(item.created_at),
                read=item.read,
                open_action=f"/notifications/{item.id}/open",
            )
            for item in result.items
        ),
        unread_count=unread_count,
        unread_only=unread_only,
        page=page,
        total_pages=total_pages,
        previous_href=f"/notifications?page={page - 1}{suffix}" if page > 1 else None,
        next_href=f"/notifications?page={page + 1}{suffix}" if page < total_pages else None,
    )
    shell = build_shell_context(request, context)
    shell.update(
        {
            "page_title": "Notifications",
            "inbox": inbox,
            "unread_count": unread_count,
            "csrf_token": request.state.web_session.csrf_token,
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="pages/notifications.html",
        context=shell,
        headers={"Vary": HTMX_VARY_HEADERS},
    )


@router.post("/notifications/{notification_id}/open")
def open_notification(
    notification_id: int,
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        row = request.app.state.runtime.notifications(uow.session).mark_read(
            _user_id(context), notification_id
        )
        if row is None:
            raise ResourceNotFoundError(
                "This notification no longer exists.", error_code="notification.not_found"
            )
        target = _safe_local_path(row.link_path)
        uow.commit()
    request.app.state.shell_status_cache.invalidate_unread(_user_id(context))
    # The target page runs its own authorization check.
    return RedirectResponse(target, status_code=303)


@router.post("/notifications/read-all")
def read_all_notifications(
    request: Request,
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        request.app.state.runtime.notifications(uow.session).mark_all_read(_user_id(context))
        uow.commit()
    request.app.state.shell_status_cache.invalidate_unread(_user_id(context))
    return RedirectResponse("/notifications", status_code=303)

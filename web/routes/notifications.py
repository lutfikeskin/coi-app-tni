"""In-app notifications: bell badge, popover panel, inbox page, open, and mark all read."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.errors import ResourceNotFoundError
from web.htmx import HTMX_VARY_HEADERS, is_htmx_request
from web.presenters.notifications import NotificationGroupView, present_notification_groups
from web.routes.database import templates
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability

router = APIRouter(tags=["notifications"])
PAGE_SIZE = 25
# The popover shows the newest few; the inbox page has the rest.
PANEL_SIZE = 10


@dataclass(frozen=True)
class InboxView:
    groups: tuple[NotificationGroupView, ...]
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
        groups=present_notification_groups(result.items, now=datetime.utcnow()),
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


@dataclass(frozen=True)
class PanelView:
    groups: tuple[NotificationGroupView, ...]
    unread_count: int
    unread_only: bool
    more: int


def _truthy(value: str | None) -> bool:
    return (value or "").strip() in {"1", "true", "yes"}


def _render_panel(
    request: Request, context: RequestContext, *, unread_only: bool, bell_oob: bool = False
) -> HTMLResponse:
    user_id = _user_id(context)
    with request.app.state.runtime.unit_of_work() as uow:
        service = request.app.state.runtime.notifications(uow.session)
        result = service.inbox(user_id, page=1, page_size=PANEL_SIZE, unread_only=unread_only)
        unread_count = service.unread_count(user_id)
    request.app.state.shell_status_cache.put_unread(user_id, unread_count)
    panel = PanelView(
        groups=present_notification_groups(result.items, now=datetime.utcnow()),
        unread_count=unread_count,
        unread_only=unread_only,
        more=max(0, result.total_items - len(result.items)),
    )
    return templates.TemplateResponse(
        request=request,
        name="fragments/notification_panel.html",
        context={
            "panel": panel,
            "csrf_token": request.state.web_session.csrf_token,
            "unread_count": unread_count,
            "notification_poll_seconds": request.app.state.web_settings.notification_poll_seconds,
            "bell_oob": bell_oob,
        },
        headers={"Vary": HTMX_VARY_HEADERS, "Cache-Control": "no-store"},
    )


@router.get("/notifications/panel", response_class=HTMLResponse)
def notification_panel(
    request: Request,
    unread: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    """The bell's popover: the newest notifications, loaded each time it opens."""
    return _render_panel(request, context, unread_only=_truthy(unread))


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
    unread: str = Form(""),
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    with request.app.state.runtime.unit_of_work() as uow:
        request.app.state.runtime.notifications(uow.session).mark_all_read(_user_id(context))
        uow.commit()
    request.app.state.shell_status_cache.invalidate_unread(_user_id(context))
    if is_htmx_request(request):
        # From the popover: redraw it, and the bell count with it.
        return _render_panel(request, context, unread_only=_truthy(unread), bell_oob=True)
    return RedirectResponse("/notifications", status_code=303)

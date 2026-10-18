"""What's new: release notes for every signed-in user."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from core.application.authorization import Capability
from core.application.context import RequestContext
from web.htmx import HTMX_VARY_HEADERS
from web.presenters.whats_new import present_whats_new
from web.routes.shell import build_shell_context, templates
from web.security.authorization import require_http_capability

router = APIRouter(tags=["whats-new"])


@router.get("/whats-new", response_class=HTMLResponse)
def whats_new(
    request: Request,
    topic: str = "",
    context: RequestContext = Depends(require_http_capability(Capability.POLICY_READ)),
):
    shell = build_shell_context(request, context)
    shell.update({"page_title": "What's new", "whats_new": present_whats_new(topic)})
    return templates.TemplateResponse(
        request=request,
        name="pages/whats_new.html",
        context=shell,
        headers={"Vary": HTMX_VARY_HEADERS},
    )

"""Assistant administration: status, today's usage and agency skills."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func

from core import business_time
from core.agent_models import AgentBudget, AgentRun
from core.application.agent.insights import assistant_insights
from core.application.agent.skills import SkillService, slugify
from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.errors import ApplicationError
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability, require_recent_http_capability

router = APIRouter(tags=["assistant-admin"])
templates = Jinja2Templates(directory="web/templates")
MANAGE = require_http_capability(Capability.AGENT_SKILLS_MANAGE)
# Skill text steers every user's assistant, so changing it needs a recent sign-in.
MANAGE_RECENT = require_recent_http_capability(Capability.AGENT_SKILLS_MANAGE)


def _overview(request: Request, context: RequestContext) -> dict:
    runtime = request.app.state.runtime
    settings = runtime.agent_settings
    # Runs are stored in UTC; the assistant's day (and its budget) is Eastern.
    today = business_time.today()
    start = business_time.start_of_day_utc(today)
    with runtime.unit_of_work() as uow:
        session = uow.session
        by_status = dict(
            session.query(AgentRun.status, func.count(AgentRun.id))
            .filter(AgentRun.tenant_id == context.tenant_id, AgentRun.created_at >= start)
            .group_by(AgentRun.status)
            .all()
        )
        budget = session.query(AgentBudget).filter_by(tenant_id=context.tenant_id).one_or_none()
        charged = budget.charged_tokens if budget is not None and budget.day == today else 0
        skills = SkillService(session, context).list(active_only=False)
        insights = assistant_insights(session, int(context.tenant_id))
    insights["negative_feedback"] = [
        {**item, "at": business_time.to_eastern(item["at"])}
        for item in insights["negative_feedback"]
    ]
    return {
        "insights": insights,
        "assistant": {
            "enabled": runtime.current_agent_settings().enabled,
            "model": settings.model or "Not set",
            "provider_configured": bool(runtime.settings.gemini_api_key),
            "limits": settings,
            "tools": sorted(runtime.agent_registry().manifest()["tools"]),
        },
        "usage": {
            "runs": sum(by_status.values()),
            "by_status": by_status,
            "tokens": charged,
            "daily_tokens": settings.daily_tokens,
        },
        "skills": skills,
    }


def _render(request: Request, context: RequestContext, *, notice=None, form=None, status=200):
    shell = build_shell_context(request, context)
    shell.update(_overview(request, context))
    shell.update(notice=notice, form=form or {}, page_title="Assistant")
    return templates.TemplateResponse(
        request=request, name="pages/assistant_admin.html", context=shell, status_code=status
    )


@router.get("/admin/assistant", response_class=HTMLResponse)
def assistant_admin(request: Request, context: RequestContext = Depends(MANAGE)):
    return _render(request, context)


@router.post("/admin/assistant/skills", response_class=HTMLResponse)
def create_skill(
    request: Request,
    title: str = Form(""),
    description: str = Form(""),
    kind: str = Form("workflow"),
    body: str = Form(""),
    key: str = Form(""),
    context: RequestContext = Depends(MANAGE_RECENT),
):
    form = {"title": title, "description": description, "kind": kind, "body": body, "key": key}
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            SkillService(uow.session, context).create(
                key=key.strip() or slugify(title),
                kind=kind,
                title=title,
                description=description,
                body=body,
            )
            uow.commit()
    except ApplicationError as exc:
        messages = [exc.detail, *(f"{item.field}: {item.message}" for item in exc.field_errors)]
        return _render(
            request,
            context,
            notice={"kind": "error", "messages": messages},
            form=form,
            status=422,
        )
    return RedirectResponse("/admin/assistant#skills", status_code=303)


@router.post("/admin/assistant/skills/{skill_id}/edit", response_class=HTMLResponse)
def edit_skill(
    skill_id: str,
    request: Request,
    title: str = Form(""),
    description: str = Form(""),
    kind: str = Form("workflow"),
    body: str = Form(""),
    context: RequestContext = Depends(MANAGE_RECENT),
):
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            SkillService(uow.session, context).update(
                skill_id, title=title, description=description, body=body, kind=kind
            )
            uow.commit()
    except ApplicationError as exc:
        messages = [exc.detail, *(f"{item.field}: {item.message}" for item in exc.field_errors)]
        return _render(request, context, notice={"kind": "error", "messages": messages}, status=422)
    return RedirectResponse("/admin/assistant#skills", status_code=303)


@router.post("/admin/assistant/skills/{skill_id}/status")
def set_skill_status(
    skill_id: str,
    request: Request,
    status: str = Form(...),
    context: RequestContext = Depends(MANAGE_RECENT),
):
    with request.app.state.runtime.unit_of_work() as uow:
        SkillService(uow.session, context).set_status(skill_id, status)
        uow.commit()
    return RedirectResponse("/admin/assistant#skills", status_code=303)


@router.post("/admin/assistant/skills/{skill_id}/delete")
def delete_skill(skill_id: str, request: Request, context: RequestContext = Depends(MANAGE_RECENT)):
    with request.app.state.runtime.unit_of_work() as uow:
        SkillService(uow.session, context).delete(skill_id)
        uow.commit()
    return RedirectResponse("/admin/assistant#skills", status_code=303)

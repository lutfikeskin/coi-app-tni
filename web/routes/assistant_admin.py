"""Assistant administration: status, today's usage and agency skills."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func

from core import business_time
from core.agent_models import AgentBudget, AgentRun
from core.application.agent.insights import assistant_insights
from core.application.agent.skills import SkillService, slugify
from core.application.authorization import Capability
from core.application.bitrix_bot.inbox import bot_status
from core.application.context import RequestContext
from core.application.errors import ApplicationError
from web.routes.shell import build_shell_context
from web.security.authorization import require_http_capability, require_recent_http_capability

router = APIRouter(tags=["assistant-admin"])
templates = Jinja2Templates(directory="web/templates")
MANAGE = require_http_capability(Capability.AGENT_SKILLS_MANAGE)
# Skill text steers every user's assistant, so changing it needs a recent sign-in.
MANAGE_RECENT = require_recent_http_capability(Capability.AGENT_SKILLS_MANAGE)


TABS = ("overview", "quality", "skills")
SKILL_FILTERS = ("all", "active", "disabled")


def _skills_url(*, skill: str = "", skill_filter: str = "all", edit: bool = False) -> str:
    params = {"tab": "skills"}
    if skill_filter != "all":
        params["filter"] = skill_filter
    if skill:
        params["skill"] = skill
    if edit:
        params["edit"] = "1"
    return "/admin/assistant?" + urlencode(params)


def _skills_view(skills, *, selected: str, skill_filter: str, editing: bool) -> dict:
    """The Skills tab: a filtered list and the one skill shown beside it."""
    counts = {
        "all": len(skills),
        "active": sum(skill.status == "active" for skill in skills),
        "disabled": sum(skill.status != "active" for skill in skills),
    }
    shown = [
        skill
        for skill in skills
        if skill_filter == "all" or (skill.status == "active") == (skill_filter == "active")
    ]
    current = None
    if selected != "new":
        by_key = {skill.key: skill for skill in skills}
        current = by_key.get(selected) or (shown[0] if shown else None)
    return {
        "filter": skill_filter,
        "filters": [
            {
                "key": key,
                "label": f"{key.capitalize()} · {counts[key]}",
                "href": _skills_url(skill_filter=key),
                "current": key == skill_filter,
            }
            for key in SKILL_FILTERS
        ],
        "entries": [
            {
                "skill": skill,
                "href": _skills_url(skill=skill.key, skill_filter=skill_filter),
                "current": current is not None and skill.key == current.key,
            }
            for skill in shown
        ],
        "adding": selected == "new",
        "add_href": _skills_url(skill="new", skill_filter=skill_filter),
        "current": current,
        "editing": editing and current is not None and current.source == "agency",
        "edit_href": _skills_url(skill=current.key, skill_filter=skill_filter, edit=True)
        if current
        else "",
        "cancel_href": _skills_url(skill=current.key if current else "", skill_filter=skill_filter),
    }


def _overview(request: Request, context: RequestContext, *, tab: str = "overview") -> dict:
    runtime = request.app.state.runtime
    settings = runtime.agent.settings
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
        # The last-7-days figures feed Overview and Quality, not Skills.
        insights = assistant_insights(session, int(context.tenant_id)) if tab != "skills" else {}
        bot = bot_status(session, tenant_id=int(context.tenant_id)) if tab == "overview" else None
    if insights:
        insights["negative_feedback"] = [
            {**item, "at": business_time.to_eastern(item["at"])}
            for item in insights["negative_feedback"]
        ]
    return {
        "insights": insights,
        "bitrix_bot": {
            "last_poll_at": business_time.to_eastern(bot.last_poll_at)
            if bot is not None and bot.last_poll_at is not None
            else None,
            "pending_count": bot.pending_count if bot is not None else 0,
        },
        "assistant": {
            "enabled": runtime.agent.current_settings().enabled,
            "model": settings.model or "Not set",
            "provider": settings.provider,
            "provider_key": settings.api_key_env,
            "provider_configured": bool(runtime.agent.api_key(settings)),
            "limits": settings,
            "tools": sorted(runtime.agent.registry().manifest()["tools"]),
        },
        "usage": {
            "runs": sum(by_status.values()),
            "by_status": by_status,
            "tokens": charged,
            "daily_tokens": settings.daily_tokens,
        },
        "skills": skills,
    }


def _render(
    request: Request,
    context: RequestContext,
    *,
    tab: str = "overview",
    skill: str = "",
    skill_filter: str = "all",
    editing: bool = False,
    notice=None,
    form=None,
    status=200,
):
    tab = tab if tab in TABS else "overview"
    skill_filter = skill_filter if skill_filter in SKILL_FILTERS else "all"
    shell = build_shell_context(request, context)
    overview = _overview(request, context, tab=tab)
    shell.update(overview)
    shell.update(
        tab=tab,
        skills_view=_skills_view(
            overview["skills"], selected=skill, skill_filter=skill_filter, editing=editing
        ),
        notice=notice,
        form=form or {},
        page_title="Assistant",
    )
    return templates.TemplateResponse(
        request=request, name="pages/assistant_admin.html", context=shell, status_code=status
    )


def _errors(exc: ApplicationError) -> dict:
    return {
        "kind": "error",
        "messages": [exc.detail, *(f"{item.field}: {item.message}" for item in exc.field_errors)],
    }


@router.get("/admin/assistant", response_class=HTMLResponse)
def assistant_admin(
    request: Request,
    tab: str = "overview",
    skill: str = "",
    skill_filter: str = Query("all", alias="filter"),
    edit: str = "",
    context: RequestContext = Depends(MANAGE),
):
    return _render(
        request, context, tab=tab, skill=skill, skill_filter=skill_filter, editing=edit == "1"
    )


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
            created = SkillService(uow.session, context).create(
                key=key.strip() or slugify(title),
                kind=kind,
                title=title,
                description=description,
                body=body,
            )
            uow.commit()
    except ApplicationError as exc:
        return _render(
            request,
            context,
            tab="skills",
            skill="new",
            notice=_errors(exc),
            form=form,
            status=422,
        )
    return RedirectResponse(_skills_url(skill=created.key), status_code=303)


@router.post("/admin/assistant/skills/{skill_id}/edit", response_class=HTMLResponse)
def edit_skill(
    skill_id: str,
    request: Request,
    title: str = Form(""),
    description: str = Form(""),
    kind: str = Form("workflow"),
    body: str = Form(""),
    key: str = Form(""),
    context: RequestContext = Depends(MANAGE_RECENT),
):
    form = {"title": title, "description": description, "kind": kind, "body": body}
    try:
        with request.app.state.runtime.unit_of_work() as uow:
            updated = SkillService(uow.session, context).update(
                skill_id, title=title, description=description, body=body, kind=kind
            )
            uow.commit()
    except ApplicationError as exc:
        # Keep what was typed: the edit form opens again with it.
        return _render(
            request,
            context,
            tab="skills",
            skill=key,
            editing=True,
            notice=_errors(exc),
            form=form,
            status=422,
        )
    return RedirectResponse(_skills_url(skill=updated.key), status_code=303)


@router.post("/admin/assistant/skills/{skill_id}/status")
def set_skill_status(
    skill_id: str,
    request: Request,
    status: str = Form(...),
    context: RequestContext = Depends(MANAGE_RECENT),
):
    with request.app.state.runtime.unit_of_work() as uow:
        changed = SkillService(uow.session, context).set_status(skill_id, status)
        uow.commit()
    return RedirectResponse(_skills_url(skill=changed.key), status_code=303)


@router.post("/admin/assistant/skills/{skill_id}/delete")
def delete_skill(skill_id: str, request: Request, context: RequestContext = Depends(MANAGE_RECENT)):
    with request.app.state.runtime.unit_of_work() as uow:
        SkillService(uow.session, context).delete(skill_id)
        uow.commit()
    return RedirectResponse(_skills_url(), status_code=303)

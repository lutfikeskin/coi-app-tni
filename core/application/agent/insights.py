"""Operational insight for assistant admins: outcomes, latency, tools, usage, feedback.

Metadata only. Feedback comments are shown because users write them for admins.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from core.agent_models import AgentRun, AgentToolCall
from core.database import AppUser


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]


def assistant_insights(session: Session, tenant_id: int, *, days: int = 7) -> dict[str, Any]:
    since = datetime.utcnow() - timedelta(days=days)
    runs = (
        session.query(
            AgentRun.status,
            AgentRun.error_code,
            AgentRun.kind,
            AgentRun.created_at,
            AgentRun.completed_at,
        )
        .filter(AgentRun.tenant_id == tenant_id, AgentRun.created_at >= since)
        .all()
    )
    messages = [run for run in runs if run.kind == "message"]
    durations = [
        (run.completed_at - run.created_at).total_seconds()
        for run in messages
        if run.status == "completed" and run.completed_at is not None
    ]
    finished = [run for run in messages if run.status != "running"]
    failed = [run for run in finished if run.status in {"failed", "interrupted"}]
    tools = (
        session.query(AgentToolCall.tool_name, AgentToolCall.status, func.count(AgentToolCall.id))
        .filter(AgentToolCall.tenant_id == tenant_id, AgentToolCall.created_at >= since)
        .group_by(AgentToolCall.tool_name, AgentToolCall.status)
        .all()
    )
    tool_rows: dict[str, dict[str, int]] = {}
    for name, status, count in tools:
        row = tool_rows.setdefault(name, {"calls": 0, "failed": 0})
        row["calls"] += int(count)
        if status != "completed":
            row["failed"] += int(count)
    users = (
        session.query(
            AppUser.email,
            func.count(AgentRun.id),
            func.coalesce(func.sum(AgentRun.charged_tokens), 0),
        )
        .join(AppUser, AppUser.id == AgentRun.user_id)
        .filter(AgentRun.tenant_id == tenant_id, AgentRun.created_at >= since)
        .group_by(AppUser.email)
        .order_by(func.sum(AgentRun.charged_tokens).desc())
        .limit(20)
        .all()
    )
    feedback = (
        session.query(AgentRun.feedback, func.count(AgentRun.id))
        .filter(AgentRun.tenant_id == tenant_id, AgentRun.feedback_at >= since)
        .group_by(AgentRun.feedback)
        .all()
    )
    negative = (
        session.query(AgentRun.feedback_at, AgentRun.feedback_comment, AppUser.email)
        .join(AppUser, AppUser.id == AgentRun.user_id)
        .filter(
            AgentRun.tenant_id == tenant_id,
            AgentRun.feedback == "down",
            AgentRun.feedback_at >= since,
        )
        .order_by(AgentRun.feedback_at.desc())
        .limit(20)
        .all()
    )
    return {
        "days": days,
        "replies": len(messages),
        "confirmations": len(runs) - len(messages),
        "failure_rate": round(len(failed) / len(finished), 3) if finished else None,
        "errors": Counter(run.error_code for run in failed if run.error_code).most_common(8),
        "latency_p50": _percentile(durations, 0.5),
        "latency_p95": _percentile(durations, 0.95),
        "tools": sorted(tool_rows.items(), key=lambda item: -item[1]["calls"]),
        "users": [
            {"email": email, "runs": int(count), "tokens": int(tokens)}
            for email, count, tokens in users
        ],
        "feedback": dict(feedback),
        "negative_feedback": [
            {"at": at, "comment": comment, "email": email} for at, comment, email in negative
        ],
    }

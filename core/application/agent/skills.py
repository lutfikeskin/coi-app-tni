"""Reviewed task guidance loaded into the assistant's instructions."""

from __future__ import annotations

from sqlalchemy.orm import Session

from core.application.context import RequestContext


def skill_catalog_text(session: Session, context: RequestContext) -> str:
    return ""

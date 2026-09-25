"""Reviewed agent features. Each module exports one ``FEATURE``."""

from __future__ import annotations

from core.application.agent.actions import ActionRegistry


def build_default_actions() -> ActionRegistry:
    from core.application.agent.features import coi, reports, skills

    return ActionRegistry([*coi.ACTIONS, *reports.ACTIONS, *skills.ACTIONS])

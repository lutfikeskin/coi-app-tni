"""Reviewed agent features. Each module exports one ``FEATURE``."""

from __future__ import annotations

from core.application.agent.actions import ActionRegistry


def build_default_actions() -> ActionRegistry:
    return ActionRegistry([])

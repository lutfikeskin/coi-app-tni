"""Typed application-shell contracts for React clients."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class ShellNavigationItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    href: str
    group: Literal["primary", "admin"]


class ShellGmailStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configured: bool
    state: str
    label: str
    authorized_email: str | None
    connect_allowed: bool
    disconnect_allowed: bool


class ShellServiceStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: str
    label: str


class ShellUsageStatus(ShellServiceStatus):
    daily_cost: float | None
    daily_calls: int | None


class ShellData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    navigation: list[ShellNavigationItem]
    settings_href: str | None
    gmail: ShellGmailStatus
    gemini: ShellServiceStatus
    usage: ShellUsageStatus


class ShellResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: ShellData

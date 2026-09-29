"""View models for the notification popover and inbox page."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from core import business_time
from core.application.notifications import NotificationView

# Icon (ui.icon name) and tone per notification kind; unknown kinds stay neutral.
_KIND_STYLES = {
    "policy.canceled": ("circle-x", "danger"),
    "policy.bitrix_canceled": ("alert", "warning"),
    "policy.cancellation_requested": ("alert", "warning"),
    "policy.reinstated": ("rotate", "success"),
    "policy.pending_cancellation_dismissed": ("check-circle", "neutral"),
}


@dataclass(frozen=True)
class NotificationRowView:
    title: str
    body: str
    icon: str
    tone: str
    when_label: str
    when_full: str
    when_iso: str
    read: bool
    open_action: str


@dataclass(frozen=True)
class NotificationGroupView:
    label: str
    rows: tuple[NotificationRowView, ...]


def when_label(created_at: datetime, now: datetime) -> str:
    """Short Eastern-time label: "Just now", "12 min ago", "Yesterday, 4:15 PM", "Sep 28"."""
    local = business_time.to_eastern(created_at)
    now_local = business_time.to_eastern(now)
    elapsed = now_local - local
    if local.date() == now_local.date():
        minutes = max(0, int(elapsed.total_seconds() // 60))
        if minutes < 1:
            return "Just now"
        if minutes < 60:
            return f"{minutes} min ago"
        return f"{minutes // 60} h ago"
    time_text = local.strftime("%I:%M %p").lstrip("0")
    if local.date() == now_local.date() - timedelta(days=1):
        return f"Yesterday, {time_text}"
    if local.year == now_local.year:
        return f"{local.strftime('%b')} {local.day}, {time_text}"
    return f"{local.strftime('%b')} {local.day}, {local.year}"


def _group_label(created_at: datetime, now: datetime) -> str:
    day = business_time.eastern_date(created_at)
    today = business_time.eastern_date(now)
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    return "Earlier"


def present_notification_groups(
    items: Iterable[NotificationView], *, now: datetime
) -> tuple[NotificationGroupView, ...]:
    """Rows grouped by Eastern day, newest first, keeping the given order."""
    groups: dict[str, list[NotificationRowView]] = {}
    for item in items:
        icon, tone = _KIND_STYLES.get(item.kind, ("bell", "neutral"))
        groups.setdefault(_group_label(item.created_at, now), []).append(
            NotificationRowView(
                title=item.title,
                body=item.body,
                icon=icon,
                tone=tone,
                when_label=when_label(item.created_at, now),
                when_full=business_time.format_datetime(item.created_at),
                when_iso=business_time.to_eastern(item.created_at).isoformat(timespec="minutes"),
                read=item.read,
                open_action=f"/notifications/{item.id}/open",
            )
        )
    return tuple(NotificationGroupView(label, tuple(rows)) for label, rows in groups.items())

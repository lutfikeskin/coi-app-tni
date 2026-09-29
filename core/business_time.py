"""The business time zone: US Eastern.

Timestamps are stored as naive UTC (``datetime.utcnow()``) and stay that way.
Every date or time a person sees, every "what is today" decision, and every
date printed on a document uses US Eastern time (America/New_York: EST in
winter, EDT in summer). Servers run in UTC, so never use ``date.today()`` or a
bare ``datetime.now()`` for business decisions; use this module.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
# Shown next to times; covers both EST and EDT.
ZONE_LABEL = "ET"

DATE_FORMAT = "%b %d, %Y"
DATETIME_FORMAT = "%b %d, %Y · %I:%M %p"


def now() -> datetime:
    """The current Eastern time (timezone-aware)."""
    return datetime.now(EASTERN)


def today() -> date:
    """Today's date in Eastern time."""
    return now().date()


def to_eastern(value: datetime) -> datetime:
    """Convert a stored timestamp to Eastern; a naive value is taken as UTC."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(EASTERN)


def eastern_date(value: datetime) -> date:
    """The Eastern calendar date of a stored timestamp."""
    return to_eastern(value).date()


def start_of_day_utc(day: date | None = None) -> datetime:
    """Midnight Eastern at the start of ``day`` (default today), as naive UTC for queries."""
    midnight = datetime.combine(day or today(), time.min, tzinfo=EASTERN)
    return midnight.astimezone(UTC).replace(tzinfo=None)


def format_datetime(
    value: datetime | None,
    fmt: str = DATETIME_FORMAT,
    *,
    empty: str = "",
    label: bool = True,
) -> str:
    """A stored timestamp as Eastern text, e.g. "Sep 29, 2026 · 04:15 AM ET"."""
    if value is None:
        return empty
    text = to_eastern(value).strftime(fmt)
    return f"{text} {ZONE_LABEL}" if label else text

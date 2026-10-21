"""Display models for the admin telemetry workspace."""

from __future__ import annotations

from dataclasses import dataclass, replace
from urllib.parse import urlencode

from core import business_time
from core.application.telemetry_queries import RANGE_OPTIONS, TelemetrySnapshot, delta


@dataclass(frozen=True)
class MetricView:
    label: str
    value: str
    delta: str
    note: str
    tone: str = "neutral"


@dataclass(frozen=True)
class BarView:
    label: str
    count: int
    percent: float
    tone: str = "brand"


@dataclass(frozen=True)
class PageLinks:
    previous: str | None
    next: str | None
    label: str


@dataclass(frozen=True)
class LinkOption:
    label: str
    short: str
    href: str
    current: bool


# The operational detail card shows one table at a time.
DETAIL_TABS = (
    ("summary", "Event summary"),
    ("events", "Raw app events"),
    ("usage", "Raw LLM usage"),
)
DETAIL_TAB_KEYS = frozenset(key for key, _ in DETAIL_TABS)

_RANGE_SHORT = {
    "Last 24 hours": "24 h",
    "Last 7 days": "7 d",
    "Last 30 days": "30 d",
    "Last 90 days": "90 d",
    "All time": "All",
}

_ALERT_STATUSES = frozenset({"failure", "failed", "error", "critical"})
_WATCH_STATUSES = frozenset({"retrying", "started", "watch"})


def status_badge(status: str | None) -> str:
    value = (status or "").lower()
    if value in _ALERT_STATUSES:
        return "status-canceled"
    if value in _WATCH_STATUSES:
        return "status-review"
    if value == "success":
        return "status-active"
    return ""


def duration(ms: float | None) -> str:
    if ms is None:
        return "—"
    if ms >= 1000:
        return f"{ms / 1000:,.1f} s"
    return f"{int(ms):,} ms"


def _url(range_label: str, event_page: int, usage_page: int, tab: str = "summary") -> str:
    params = {"range": range_label, "event_page": event_page, "usage_page": usage_page}
    if tab != "summary":
        params["tab"] = tab
    return "/admin/telemetry?" + urlencode(params)


def present_telemetry(
    snapshot: TelemetrySnapshot, *, tab: str = "summary", retention_days: int | None = None
) -> dict:
    dashboard = snapshot.dashboard
    extraction = dashboard.extraction
    usage = dashboard.usage
    coi = dashboard.coi

    def metric(label: str, value: str, change: tuple[str, str], note: str) -> MetricView:
        change_label, tone = change
        return MetricView(label, value, change_label, note, tone)

    metrics = (
        metric(
            "Extractions",
            f"{extraction['total']:,}",
            delta(extraction["total"], dashboard.previous_extraction["total"]),
            "Started or completed jobs",
        ),
        metric(
            "Failure rate",
            f"{extraction['failure_rate']:.1f}%",
            delta(
                extraction["failure_rate"],
                dashboard.previous_extraction["failure_rate"],
                inverse=True,
            ),
            f"{extraction['failed']} failures",
        ),
        metric(
            "COIs generated",
            f"{coi['total']:,}",
            delta(coi["total"], dashboard.previous_coi["total"]),
            f"{coi['single']} single · {coi['bulk']} bulk",
        ),
        metric(
            "LLM spend",
            f"${usage.spend:.4f}",
            delta(usage.spend, dashboard.previous_usage.spend, inverse=True),
            f"{usage.calls} calls",
        ),
        metric(
            "Cache hits",
            f"{extraction['cache_hits']:,}",
            delta(extraction["cache_hits"], dashboard.previous_extraction["cache_hits"]),
            "Avoided extraction calls",
        ),
        MetricView(
            "LLM calls",
            f"{usage.calls:,}",
            f"{usage.success} ok / {usage.issues} issue",
            "API usage ledger",
            "critical" if usage.issues else "healthy",
        ),
        metric(
            "Retries",
            f"{dashboard.retries:,}",
            delta(dashboard.retries, dashboard.previous_retries, inverse=True),
            "Retry pressure",
        ),
        metric(
            "Avg LLM latency",
            duration(usage.avg_latency_ms),
            delta(usage.avg_latency_ms, dashboard.previous_usage.avg_latency_ms, inverse=True),
            "Mean request latency",
        ),
    )
    extraction_counts = (
        ("API success", extraction["completed_success"], "ok"),
        ("Cache hit", extraction["completed_cache"], "info"),
        ("Non-extractable", extraction["completed_non_extractable"], "warn"),
        ("Protection blocked", extraction["completed_protection_blocked"], "warn"),
        ("Failed", extraction["failed"], "bad"),
    )
    coi_counts = (
        ("Single COIs", coi["single"], "brand"),
        ("Bulk-generated COIs", coi["bulk"], "info"),
        ("Failures", coi["failures"], "bad"),
    )

    def bars(values):
        maximum = max((count for _, count, _ in values), default=0)
        return tuple(
            BarView(label, count, count / maximum * 100 if maximum else 0, tone)
            for label, count, tone in values
        )

    event_page = snapshot.events
    usage_page = snapshot.usage_rows
    range_label = dashboard.window.label
    return {
        "range_label": range_label,
        "range_options": tuple(
            LinkOption(
                label, _RANGE_SHORT.get(label, label), _url(label, 1, 1, tab), label == range_label
            )
            for label in RANGE_OPTIONS
        ),
        "refresh_href": _url(range_label, event_page.page, usage_page.page, tab),
        "tab": tab,
        "tabs": tuple(
            LinkOption(
                label, label, _url(range_label, event_page.page, usage_page.page, key), key == tab
            )
            for key, label in DETAIL_TABS
        ),
        "refreshed_label": business_time.format_datetime(snapshot.refreshed_at),
        # Old events are removed by the cleanup in Settings, not on a schedule.
        "retention_note": (
            f"Retention {retention_days} days · All time covers events not yet cleared"
            if retention_days
            else "All time covers events not yet cleared"
        ),
        "health_label": dashboard.health_label,
        "health_tone": dashboard.health_tone,
        "health_note": dashboard.health_note,
        "metrics": metrics,
        "extraction_bars": bars(extraction_counts),
        "coi_bars": bars(coi_counts),
        "extraction_duration": duration(extraction["avg_duration_ms"]),
        "duration": duration,
        "status_badge": status_badge,
        "usage": usage,
        "usage_by_type": snapshot.usage_by_type,
        "incidents": _eastern_rows(snapshot.incidents),
        "event_summary": snapshot.event_summary,
        "events": _eastern_rows(event_page.items),
        "usage_rows": _eastern_rows(usage_page.items),
        "event_links": PageLinks(
            _url(range_label, event_page.page - 1, usage_page.page, tab)
            if event_page.has_previous
            else None,
            _url(range_label, event_page.page + 1, usage_page.page, tab)
            if event_page.has_next
            else None,
            f"Page {event_page.page} of {max(1, event_page.total_pages)} · {event_page.total_items} rows",
        ),
        "usage_links": PageLinks(
            _url(range_label, event_page.page, usage_page.page - 1, tab)
            if usage_page.has_previous
            else None,
            _url(range_label, event_page.page, usage_page.page + 1, tab)
            if usage_page.has_next
            else None,
            f"Page {usage_page.page} of {max(1, usage_page.total_pages)} · {usage_page.total_items} rows",
        ),
    }


def _eastern_rows(rows):
    """Rows with their stored UTC ``timestamp`` in Eastern time, for display."""
    return tuple(replace(row, timestamp=business_time.to_eastern(row.timestamp)) for row in rows)

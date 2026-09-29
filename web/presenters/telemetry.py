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
    detail: str = ""


@dataclass(frozen=True)
class PageLinks:
    previous: str | None
    next: str | None
    label: str


def _url(range_label: str, event_page: int, usage_page: int) -> str:
    return "/admin/telemetry?" + urlencode(
        {"range": range_label, "event_page": event_page, "usage_page": usage_page}
    )


def present_telemetry(snapshot: TelemetrySnapshot) -> dict:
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
            f"{usage.avg_latency_ms:,} ms",
            delta(usage.avg_latency_ms, dashboard.previous_usage.avg_latency_ms, inverse=True),
            "Mean request latency",
        ),
    )
    extraction_counts = (
        ("API success", extraction["completed_success"]),
        ("Cache hit", extraction["completed_cache"]),
        ("Non-extractable", extraction["completed_non_extractable"]),
        ("Failed", extraction["failed"]),
    )
    coi_counts = (
        ("Single COIs", coi["single"]),
        ("Bulk-generated COIs", coi["bulk"]),
        ("Failures", coi["failures"]),
    )

    def bars(values):
        maximum = max((count for _, count in values), default=0)
        return tuple(
            BarView(label, count, count / maximum * 100 if maximum else 0)
            for label, count in values
        )

    event_page = snapshot.events
    usage_page = snapshot.usage_rows
    return {
        "range_label": dashboard.window.label,
        "range_options": tuple(RANGE_OPTIONS),
        "refreshed_label": business_time.format_datetime(snapshot.refreshed_at),
        "retention_note": "Telemetry is retained for 90 days; All time reflects retained rows only.",
        "health_label": dashboard.health_label,
        "health_tone": dashboard.health_tone,
        "health_note": dashboard.health_note,
        "metrics": metrics,
        "extraction_bars": bars(extraction_counts),
        "coi_bars": bars(coi_counts),
        "extraction_duration": f"{extraction['avg_duration_ms']:,} ms",
        "usage": usage,
        "usage_by_type": snapshot.usage_by_type,
        "incidents": _eastern_rows(snapshot.incidents),
        "event_summary": snapshot.event_summary,
        "events": _eastern_rows(event_page.items),
        "usage_rows": _eastern_rows(usage_page.items),
        "event_links": PageLinks(
            _url(dashboard.window.label, event_page.page - 1, usage_page.page)
            if event_page.has_previous
            else None,
            _url(dashboard.window.label, event_page.page + 1, usage_page.page)
            if event_page.has_next
            else None,
            f"Page {event_page.page} of {max(1, event_page.total_pages)} · {event_page.total_items} rows",
        ),
        "usage_links": PageLinks(
            _url(dashboard.window.label, event_page.page, usage_page.page - 1)
            if usage_page.has_previous
            else None,
            _url(dashboard.window.label, event_page.page, usage_page.page + 1)
            if usage_page.has_next
            else None,
            f"Page {usage_page.page} of {max(1, usage_page.total_pages)} · {usage_page.total_items} rows",
        ),
    }


def _eastern_rows(rows):
    """Rows with their stored UTC ``timestamp`` in Eastern time, for display."""
    return tuple(replace(row, timestamp=business_time.to_eastern(row.timestamp)) for row in rows)

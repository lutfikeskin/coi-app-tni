"""Read-only telemetry aggregates for UI and future web callers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from core.application.dto.common import PageResult
from core.database import ApiUsage, AppEvent


RANGE_OPTIONS = {
    "Last 24 hours": 1,
    "Last 7 days": 7,
    "Last 30 days": 30,
    "Last 90 days": 90,
    "All time": None,
}


@dataclass(frozen=True)
class TelemetryWindow:
    label: str
    days: int | None
    cutoff: datetime | None
    previous_start: datetime | None
    previous_end: datetime | None


@dataclass(frozen=True)
class UsageAggregate:
    calls: int = 0
    success: int = 0
    issues: int = 0
    spend: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    avg_latency_ms: int = 0


@dataclass(frozen=True)
class TelemetryDashboard:
    window: TelemetryWindow
    usage: UsageAggregate
    previous_usage: UsageAggregate
    extraction: dict[str, Any]
    previous_extraction: dict[str, Any]
    coi: dict[str, int]
    previous_coi: dict[str, int]
    retries: int
    previous_retries: int
    health_label: str
    health_tone: str
    health_note: str


@dataclass(frozen=True)
class TelemetryBreakdownRow:
    label: str
    status: str
    count: int
    cost: float = 0.0
    avg_latency_ms: int = 0
    aggregate_value: int = 0


@dataclass(frozen=True)
class TelemetryIncidentRow:
    timestamp: datetime
    source: str
    event: str
    status: str
    detail: str
    correlation_id: str | None


@dataclass(frozen=True)
class TelemetryEventRow:
    timestamp: datetime
    event: str
    category: str | None
    status: str | None
    correlation_id: str | None
    count: int | None
    duration_ms: int | None


@dataclass(frozen=True)
class TelemetryUsageRow:
    timestamp: datetime
    model: str
    request_type: str
    status: str
    input_tokens: int
    output_tokens: int
    cost: float
    latency_ms: int
    correlation_id: str | None


@dataclass(frozen=True)
class TelemetrySnapshot:
    dashboard: TelemetryDashboard
    usage_by_type: tuple[TelemetryBreakdownRow, ...]
    incidents: tuple[TelemetryIncidentRow, ...]
    event_summary: tuple[TelemetryBreakdownRow, ...]
    events: PageResult[TelemetryEventRow]
    usage_rows: PageResult[TelemetryUsageRow]
    refreshed_at: datetime


@dataclass(frozen=True)
class TelemetryUsageSection:
    usage: UsageAggregate
    usage_by_type: tuple[TelemetryBreakdownRow, ...]
    rows: PageResult[TelemetryUsageRow]
    refreshed_at: datetime


@dataclass(frozen=True)
class TelemetryEventSection:
    summary: tuple[TelemetryBreakdownRow, ...]
    rows: PageResult[TelemetryEventRow]
    refreshed_at: datetime


class TelemetryQueryService:
    def __init__(self, session: Session):
        self.session = session

    def build_window(self, label: str) -> TelemetryWindow:
        return build_window(label)

    def dashboard(self, label: str) -> TelemetryDashboard:
        window = build_window(label)
        usage = usage_aggregate(self.session, window)
        previous_usage = usage_aggregate(self.session, window, previous=True)
        extraction = extraction_stats(self.session, window)
        previous_extraction = extraction_stats(self.session, window, previous=True)
        coi = coi_stats(self.session, window)
        previous_coi = coi_stats(self.session, window, previous=True)
        retries = retry_count(self.session, window)
        previous_retries = retry_count(self.session, window, previous=True)
        health_label, health_tone, health_note = health_status(
            extraction["failure_rate"],
            usage.issues,
            retries,
        )
        return TelemetryDashboard(
            window=window,
            usage=usage,
            previous_usage=previous_usage,
            extraction=extraction,
            previous_extraction=previous_extraction,
            coi=coi,
            previous_coi=previous_coi,
            retries=retries,
            previous_retries=previous_retries,
            health_label=health_label,
            health_tone=health_tone,
            health_note=health_note,
        )

    def snapshot(
        self,
        label: str,
        *,
        event_page: int = 1,
        usage_page: int = 1,
        page_size: int = 25,
    ) -> TelemetrySnapshot:
        if label not in RANGE_OPTIONS:
            raise ValueError("Unsupported telemetry range.")
        if event_page < 1 or usage_page < 1:
            raise ValueError("Telemetry pages must be at least 1.")
        size = min(max(int(page_size), 1), 100)
        dashboard = self.dashboard(label)
        window = dashboard.window

        usage_by_type = self._usage_by_type(window)
        incidents = self._incidents(window)
        event_summary = self._event_summary(window)
        events = self._event_page(window, page=event_page, page_size=size)
        usage_rows = self._usage_page(window, page=usage_page, page_size=size)
        return TelemetrySnapshot(
            dashboard=dashboard,
            usage_by_type=usage_by_type,
            incidents=incidents,
            event_summary=event_summary,
            events=events,
            usage_rows=usage_rows,
            refreshed_at=datetime.utcnow(),
        )

    def usage_section(
        self,
        label: str,
        *,
        page: int = 1,
        page_size: int = 25,
    ) -> TelemetryUsageSection:
        window = self._validated_window(label, page=page, page_size=page_size)
        size = min(max(int(page_size), 1), 100)
        return TelemetryUsageSection(
            usage=usage_aggregate(self.session, window),
            usage_by_type=self._usage_by_type(window),
            rows=self._usage_page(window, page=page, page_size=size),
            refreshed_at=datetime.utcnow(),
        )

    def incident_rows(self, label: str) -> tuple[TelemetryIncidentRow, ...]:
        return self._incidents(self._validated_window(label))

    def event_section(
        self,
        label: str,
        *,
        page: int = 1,
        page_size: int = 25,
    ) -> TelemetryEventSection:
        window = self._validated_window(label, page=page, page_size=page_size)
        size = min(max(int(page_size), 1), 100)
        return TelemetryEventSection(
            summary=self._event_summary(window),
            rows=self._event_page(window, page=page, page_size=size),
            refreshed_at=datetime.utcnow(),
        )

    @staticmethod
    def _validated_window(
        label: str,
        *,
        page: int = 1,
        page_size: int = 25,
    ) -> TelemetryWindow:
        if label not in RANGE_OPTIONS:
            raise ValueError("Unsupported telemetry range.")
        if page < 1:
            raise ValueError("Telemetry pages must be at least 1.")
        if page_size < 1 or page_size > 100:
            raise ValueError("Telemetry page size must be between 1 and 100.")
        return build_window(label)

    def _usage_by_type(
        self,
        window: TelemetryWindow,
    ) -> tuple[TelemetryBreakdownRow, ...]:
        usage_groups = (
            usage_query(self.session, window)
            .with_entities(
                ApiUsage.request_type,
                ApiUsage.status,
                func.count(ApiUsage.id),
                func.sum(ApiUsage.cost),
                func.avg(ApiUsage.latency_ms),
            )
            .group_by(ApiUsage.request_type, ApiUsage.status)
            .order_by(ApiUsage.request_type.asc(), ApiUsage.status.asc())
            .all()
        )
        return tuple(
            TelemetryBreakdownRow(
                label=str(request_type or "unknown"),
                status=str(status or "unknown"),
                count=int(count or 0),
                cost=float(cost or 0.0),
                avg_latency_ms=int(avg_latency or 0),
            )
            for request_type, status, count, cost, avg_latency in usage_groups
        )

    def _incidents(
        self,
        window: TelemetryWindow,
    ) -> tuple[TelemetryIncidentRow, ...]:
        incidents_frame = self.incident_dataframe(window)
        return tuple(
            TelemetryIncidentRow(
                timestamp=row["timestamp"],
                source=str(row.get("source") or "unknown"),
                event=str(row.get("event") or "unknown"),
                status=str(row.get("status") or "unknown"),
                detail=str(row.get("detail") or ""),
                correlation_id=str(row.get("correlation_id")) if row.get("correlation_id") else None,
            )
            for row in incidents_frame.to_dict("records")
        )

    def _event_summary(
        self,
        window: TelemetryWindow,
    ) -> tuple[TelemetryBreakdownRow, ...]:
        summary_frame = self.event_summary_dataframe(days=window.days or 36500)
        return tuple(
            TelemetryBreakdownRow(
                label=str(row.get("event_name") or "unknown"),
                status=str(row.get("status") or "unknown"),
                count=int(row.get("events") or 0),
                aggregate_value=int(row.get("count_value") or 0),
            )
            for row in summary_frame.to_dict("records")
        )

    def _event_page(
        self,
        window: TelemetryWindow,
        *,
        page: int,
        page_size: int,
    ) -> PageResult[TelemetryEventRow]:
        event_query = apply_window(self.session.query(AppEvent), AppEvent, window)
        event_total = event_query.count()
        event_models = (
            event_query.order_by(AppEvent.timestamp.desc(), AppEvent.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return PageResult(
            items=tuple(
                TelemetryEventRow(
                    timestamp=row.timestamp,
                    event=str(row.event_name),
                    category=str(row.category) if row.category else None,
                    status=str(row.status) if row.status else None,
                    correlation_id=str(row.correlation_id) if row.correlation_id else None,
                    count=row.count_value,
                    duration_ms=row.duration_ms,
                )
                for row in event_models
            ),
            page=page,
            page_size=page_size,
            total_items=event_total,
        )

    def _usage_page(
        self,
        window: TelemetryWindow,
        *,
        page: int,
        page_size: int,
    ) -> PageResult[TelemetryUsageRow]:
        raw_usage_query = usage_query(self.session, window)
        usage_total = raw_usage_query.count()
        usage_models = (
            raw_usage_query.order_by(ApiUsage.timestamp.desc(), ApiUsage.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return PageResult(
            items=tuple(
                TelemetryUsageRow(
                    timestamp=row.timestamp,
                    model=str(row.model_name or "unknown"),
                    request_type=str(row.request_type or "unknown"),
                    status=str(row.status or "unknown"),
                    input_tokens=int(row.input_tokens or 0),
                    output_tokens=int(row.output_tokens or 0),
                    cost=float(row.cost or 0.0),
                    latency_ms=int(row.latency_ms or 0),
                    correlation_id=str(row.correlation_id) if row.correlation_id else None,
                )
                for row in usage_models
            ),
            page=page,
            page_size=page_size,
            total_items=usage_total,
        )

    def event_dataframe(self, window: TelemetryWindow) -> pd.DataFrame:
        rows = apply_window(
            self.session.query(AppEvent),
            AppEvent,
            window,
        ).order_by(AppEvent.timestamp.desc()).limit(100).all()
        return pd.DataFrame(
            [
                {
                    "timestamp": row.timestamp,
                    "event": row.event_name,
                    "category": row.category,
                    "status": row.status,
                    "correlation_id": row.correlation_id,
                    "count": row.count_value,
                    "duration_ms": row.duration_ms,
                    "metadata": row.metadata_json,
                }
                for row in rows
            ]
        )

    def usage_dataframe(self, window: TelemetryWindow) -> pd.DataFrame:
        rows = usage_query(self.session, window).order_by(ApiUsage.timestamp.desc()).limit(100).all()
        return pd.DataFrame(
            [
                {
                    "timestamp": row.timestamp,
                    "model": row.model_name,
                    "type": row.request_type,
                    "status": row.status,
                    "input_tokens": row.input_tokens,
                    "output_tokens": row.output_tokens,
                    "cost": f"${float(row.cost or 0):.5f}",
                    "latency_ms": f"{int(row.latency_ms or 0):,}",
                    "correlation_id": row.correlation_id,
                }
                for row in rows
            ]
        )

    def usage_by_type_dataframe(self, window: TelemetryWindow) -> pd.DataFrame:
        rows = (
            usage_query(self.session, window)
            .with_entities(
                ApiUsage.request_type,
                ApiUsage.status,
                func.count(ApiUsage.id),
                func.sum(ApiUsage.cost),
                func.avg(ApiUsage.latency_ms),
            )
            .group_by(ApiUsage.request_type, ApiUsage.status)
            .all()
        )
        return pd.DataFrame(
            [
                {
                    "request_type": request_type,
                    "status": status,
                    "calls": int(count or 0),
                    "cost": f"${float(cost or 0.0):.5f}",
                    "avg_latency_ms": int(avg_latency or 0),
                }
                for request_type, status, count, cost, avg_latency in rows
            ]
        )

    def incident_dataframe(self, window: TelemetryWindow) -> pd.DataFrame:
        event_rows = (
            apply_window(self.session.query(AppEvent), AppEvent, window)
            .filter(
                (AppEvent.event_name == "extraction_failed")
                | (
                    AppEvent.event_name.in_(
                        ["coi_generated_single", "coi_generated_bulk"]
                    )
                    & (AppEvent.status == "failure")
                )
            )
            .order_by(AppEvent.timestamp.desc())
            .limit(40)
            .all()
        )
        usage_rows = (
            usage_query(self.session, window)
            .filter(ApiUsage.status != "success")
            .order_by(ApiUsage.timestamp.desc())
            .limit(40)
            .all()
        )
        rows: list[dict[str, Any]] = []
        for event in event_rows:
            meta = metadata_dict(event.metadata_json)
            rows.append(
                {
                    "timestamp": event.timestamp,
                    "source": "app_event",
                    "event": event.event_name,
                    "status": event.status,
                    "detail": event.message
                    or meta.get("error")
                    or meta.get("document_type")
                    or "",
                    "correlation_id": event.correlation_id,
                }
            )
        for usage in usage_rows:
            rows.append(
                {
                    "timestamp": usage.timestamp,
                    "source": "llm_usage",
                    "event": usage.request_type,
                    "status": usage.status,
                    "detail": usage.error_message or "",
                    "correlation_id": usage.correlation_id,
                }
            )
        rows.sort(key=lambda row: row.get("timestamp") or datetime.min, reverse=True)
        return pd.DataFrame(rows[:50])

    def event_summary_dataframe(self, days: int) -> pd.DataFrame:
        cutoff = datetime.utcnow() - timedelta(days=max(1, int(days)))
        rows = (
            self.session.query(
                AppEvent.event_name,
                AppEvent.category,
                AppEvent.status,
                func.count(AppEvent.id),
                func.sum(AppEvent.count_value),
            )
            .filter(AppEvent.timestamp >= cutoff)
            .group_by(AppEvent.event_name, AppEvent.category, AppEvent.status)
            .order_by(AppEvent.event_name.asc())
            .all()
        )
        return pd.DataFrame(
            [
                {
                    "event_name": event_name,
                    "category": category,
                    "status": status,
                    "events": int(count or 0),
                    "count_value": int(total or 0),
                }
                for event_name, category, status, count, total in rows
            ]
        )


def metadata_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def build_window(label: str) -> TelemetryWindow:
    days = RANGE_OPTIONS[label]
    if days is None:
        return TelemetryWindow(label, None, None, None, None)
    now = datetime.utcnow()
    cutoff = now - timedelta(days=days)
    return TelemetryWindow(
        label=label,
        days=days,
        cutoff=cutoff,
        previous_start=cutoff - timedelta(days=days),
        previous_end=cutoff,
    )


def apply_window(query, model, window: TelemetryWindow):
    if window.cutoff is not None:
        query = query.filter(model.timestamp >= window.cutoff)
    return query


def apply_previous_window(query, model, window: TelemetryWindow):
    if window.previous_start is None or window.previous_end is None:
        return query.filter(False)
    return query.filter(
        model.timestamp >= window.previous_start,
        model.timestamp < window.previous_end,
    )


def event_count(
    session,
    event_name: str,
    *,
    window: TelemetryWindow,
    status: str | None = None,
    previous: bool = False,
) -> int:
    query = session.query(func.count(AppEvent.id)).filter(AppEvent.event_name == event_name)
    query = apply_previous_window(query, AppEvent, window) if previous else apply_window(query, AppEvent, window)
    if status is not None:
        query = query.filter(AppEvent.status == status)
    return int(query.scalar() or 0)


def event_sum_count_value(
    session,
    event_names: list[str],
    *,
    window: TelemetryWindow,
    status: str | None = None,
    previous: bool = False,
) -> int:
    query = session.query(func.sum(AppEvent.count_value)).filter(AppEvent.event_name.in_(event_names))
    query = apply_previous_window(query, AppEvent, window) if previous else apply_window(query, AppEvent, window)
    if status is not None:
        query = query.filter(AppEvent.status == status)
    return int(query.scalar() or 0)


def usage_query(session, window: TelemetryWindow, *, previous: bool = False):
    query = session.query(ApiUsage)
    return apply_previous_window(query, ApiUsage, window) if previous else apply_window(query, ApiUsage, window)


def usage_aggregate(session, window: TelemetryWindow, *, previous: bool = False) -> UsageAggregate:
    base = usage_query(session, window, previous=previous).subquery()
    row = session.query(
        func.count(base.c.id),
        func.sum(case((base.c.status == "success", 1), else_=0)),
        func.sum(case((base.c.status != "success", 1), else_=0)),
        func.sum(base.c.cost),
        func.sum(base.c.input_tokens),
        func.sum(base.c.output_tokens),
        func.avg(base.c.latency_ms),
    ).one()
    return UsageAggregate(
        calls=int(row[0] or 0),
        success=int(row[1] or 0),
        issues=int(row[2] or 0),
        spend=float(row[3] or 0.0),
        input_tokens=int(row[4] or 0),
        output_tokens=int(row[5] or 0),
        avg_latency_ms=int(row[6] or 0),
    )


def batch_totals(session, window: TelemetryWindow, *, previous: bool = False) -> dict[str, int]:
    query = session.query(AppEvent).filter(AppEvent.event_name == "extraction_batch_summary")
    query = apply_previous_window(query, AppEvent, window) if previous else apply_window(query, AppEvent, window)
    totals = {"cache_hits": 0, "retries": 0, "successes": 0, "failures": 0, "total_files": 0}
    for event in query.all():
        metadata = metadata_dict(event.metadata_json)
        for key in totals:
            try:
                totals[key] += int(metadata.get(key) or 0)
            except (TypeError, ValueError):
                pass
    return totals


def duration_avg_ms(
    session,
    event_name: str,
    *,
    window: TelemetryWindow,
    status: str | None = None,
    previous: bool = False,
) -> int:
    query = session.query(func.avg(AppEvent.duration_ms)).filter(AppEvent.event_name == event_name)
    query = apply_previous_window(query, AppEvent, window) if previous else apply_window(query, AppEvent, window)
    if status is not None:
        query = query.filter(AppEvent.status == status)
    return int(query.scalar() or 0)


def safe_metric_count(started: int, completed_total: int, failed: int) -> int:
    return max(started, completed_total + failed)


def extraction_stats(session, window: TelemetryWindow, *, previous: bool = False) -> dict[str, Any]:
    started = event_count(session, "extraction_started", window=window, previous=previous)
    completed_success = event_count(
        session, "extraction_completed", window=window, status="success", previous=previous
    )
    completed_cache = event_count(
        session, "extraction_completed", window=window, status="cache_hit", previous=previous
    )
    completed_non_extractable = event_count(
        session, "extraction_completed", window=window, status="non_extractable", previous=previous
    )
    failed = event_count(session, "extraction_failed", window=window, previous=previous)
    completed_total = completed_success + completed_cache + completed_non_extractable
    total = safe_metric_count(started, completed_total, failed)
    batch = batch_totals(session, window, previous=previous)
    cache_hits = completed_cache if completed_cache else batch["cache_hits"]
    return {
        "started": started,
        "completed_success": completed_success,
        "completed_cache": completed_cache,
        "completed_non_extractable": completed_non_extractable,
        "completed_total": completed_total,
        "failed": failed,
        "total": total,
        "failure_rate": (failed / total * 100.0) if total else 0.0,
        "cache_hits": cache_hits,
        "batch": batch,
        "avg_duration_ms": duration_avg_ms(
            session,
            "extraction_completed",
            window=window,
            status="success",
            previous=previous,
        ),
    }


def coi_success_count(session, event_name: str, window: TelemetryWindow, *, previous: bool = False) -> int:
    query = session.query(AppEvent).filter(
        AppEvent.event_name == event_name,
        AppEvent.status == "success",
    )
    query = apply_previous_window(query, AppEvent, window) if previous else apply_window(query, AppEvent, window)
    total = 0
    for event in query.all():
        metadata = metadata_dict(event.metadata_json)
        count_candidates = [event.count_value]
        if event_name == "coi_generated_bulk":
            count_candidates.extend([metadata.get("generated_count"), metadata.get("requested_count")])
        else:
            count_candidates.append(1)
        counts: list[int] = []
        for value in count_candidates:
            try:
                parsed = int(value)
            except (TypeError, ValueError):
                continue
            if parsed > 0:
                counts.append(parsed)
        total += max(counts) if counts else 0
    return total


def coi_stats(session, window: TelemetryWindow, *, previous: bool = False) -> dict[str, int]:
    single = coi_success_count(session, "coi_generated_single", window, previous=previous)
    bulk = coi_success_count(session, "coi_generated_bulk", window, previous=previous)
    failures = event_count(
        session, "coi_generated_single", window=window, status="failure", previous=previous
    ) + event_count(
        session, "coi_generated_bulk", window=window, status="failure", previous=previous
    )
    return {"single": single, "bulk": bulk, "failures": failures, "total": single + bulk}


def retry_count(session, window: TelemetryWindow, *, previous: bool = False) -> int:
    durable = event_count(session, "llm_retry", window=window, previous=previous)
    if durable:
        return durable
    return batch_totals(session, window, previous=previous)["retries"]


def delta(current: float, previous: float, *, inverse: bool = False, suffix: str = "") -> tuple[str, str]:
    if previous in (0, 0.0):
        if current in (0, 0.0):
            return "0" + suffix, "neutral"
        return "new" if not suffix else f"new {suffix}", "watch"
    change = ((current - previous) / previous) * 100.0
    direction_good = change < 0 if inverse else change >= 0
    tone = "healthy" if direction_good else "critical"
    sign = "+" if change >= 0 else ""
    return f"{sign}{change:.1f}%", tone


def health_status(failure_rate: float, llm_issues: int, retries: int) -> tuple[str, str, str]:
    if failure_rate >= 15 or llm_issues > 0:
        return "Critical", "critical", "Immediate attention needed"
    if failure_rate >= 5 or retries > 2:
        return "Watch", "watch", "Monitor extraction quality and retry behavior"
    return "Healthy", "healthy", "Telemetry within normal operating bounds"

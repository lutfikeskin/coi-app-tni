"""Read-only telemetry aggregates for UI and future web callers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from core.database import AdditionalInterest, ApiUsage, AppEvent, COIIssuance, Policy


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

    def top_additional_insureds_dataframe(
        self,
        window: TelemetryWindow,
        *,
        interest_type: str | None = None,
        limit: int = 25,
    ) -> pd.DataFrame:
        holder_key = func.lower(func.trim(AdditionalInterest.name)).label("holder_key")
        interest_query = (
            self.session.query(
                holder_key,
                func.max(AdditionalInterest.name).label("holder"),
                func.count(func.distinct(AdditionalInterest.policy_id)).label("policies"),
                func.count(func.distinct(Policy.customer_id)).label("customers"),
            )
            .join(Policy, AdditionalInterest.policy_id == Policy.id)
            .filter(AdditionalInterest.name.isnot(None))
        )
        if interest_type is not None:
            interest_query = interest_query.filter(
                func.lower(AdditionalInterest.interest_type) == interest_type.casefold()
            )
        interest_rows = interest_query.group_by(holder_key).all()

        issuance_key = COIIssuance.holder_name_key.label("holder_key")
        issuance_query = (
            apply_window(
                self.session.query(
                    issuance_key,
                    func.count(COIIssuance.id).label("cois_issued"),
                    func.max(COIIssuance.issued_at).label("last_issued"),
                ),
                COIIssuance,
                window,
                column=COIIssuance.issued_at,
            )
            .filter(COIIssuance.holder_name_key.isnot(None))
        )
        if interest_type is not None:
            issuance_query = issuance_query.filter(
                func.lower(COIIssuance.interest_type) == interest_type.casefold()
            )
        issuance_rows = issuance_query.group_by(issuance_key).all()

        columns = ["holder_key", "holder", "policies", "customers"]
        interest_df = pd.DataFrame(interest_rows, columns=columns)
        issuance_df = pd.DataFrame(
            issuance_rows,
            columns=["holder_key", "cois_issued", "last_issued"],
        )
        if interest_df.empty:
            return pd.DataFrame(
                columns=["holder", "policies", "customers", "cois_issued", "last_issued"]
            )
        result = interest_df.merge(issuance_df, on="holder_key", how="left")
        result["cois_issued"] = result["cois_issued"].fillna(0).astype(int)
        result = result.sort_values(
            ["policies", "cois_issued"],
            ascending=[False, False],
        ).head(max(0, int(limit)))
        return result[
            ["holder", "policies", "customers", "cois_issued", "last_issued"]
        ].reset_index(drop=True)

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


def apply_window(query, model, window: TelemetryWindow, *, column=None):
    if window.cutoff is not None:
        timestamp_column = column if column is not None else model.timestamp
        query = query.filter(timestamp_column >= window.cutoff)
    return query


def apply_previous_window(query, model, window: TelemetryWindow, *, column=None):
    if window.previous_start is None or window.previous_end is None:
        return query.filter(False)
    timestamp_column = column if column is not None else model.timestamp
    return query.filter(
        timestamp_column >= window.previous_start,
        timestamp_column < window.previous_end,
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
    issued = coi_issuance_count(session, window, previous=previous)
    return {
        "single": single,
        "bulk": bulk,
        "failures": failures,
        "total": single + bulk,
        "issued": issued,
    }


def coi_issuance_count(session, window: TelemetryWindow, *, previous: bool = False) -> int:
    query = session.query(func.count(COIIssuance.id))
    query = (
        apply_previous_window(query, COIIssuance, window, column=COIIssuance.issued_at)
        if previous
        else apply_window(query, COIIssuance, window, column=COIIssuance.issued_at)
    )
    return int(query.scalar() or 0)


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

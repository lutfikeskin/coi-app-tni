"""Typed, read-only telemetry contracts for React clients."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class TelemetryUsageAggregate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    calls: int
    success: int
    issues: int
    spend: float
    input_tokens: int
    output_tokens: int
    avg_latency_ms: int


class TelemetryExtractionMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    started: int
    completed_success: int
    completed_cache: int
    completed_non_extractable: int
    completed_total: int
    failed: int
    total: int
    failure_rate: float
    cache_hits: int
    avg_duration_ms: int


class TelemetryCoiMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    single: int
    bulk: int
    failures: int
    total: int


class TelemetryHealth(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    tone: str
    note: str


class TelemetryOverviewData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    range_label: str
    range_options: list[str]
    retention_days: int
    refreshed_at: datetime
    health: TelemetryHealth
    usage: TelemetryUsageAggregate
    previous_usage: TelemetryUsageAggregate
    extraction: TelemetryExtractionMetrics
    previous_extraction: TelemetryExtractionMetrics
    coi: TelemetryCoiMetrics
    previous_coi: TelemetryCoiMetrics
    retries: int
    previous_retries: int


class TelemetryOverviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: TelemetryOverviewData


class TelemetryBreakdownItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    status: str
    count: int
    cost: float
    avg_latency_ms: int
    aggregate_value: int


class TelemetryUsageItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp: datetime
    model: str
    request_type: str
    status: str
    input_tokens: int
    output_tokens: int
    cost: float
    latency_ms: int
    correlation_id: str | None


class TelemetryEventItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp: datetime
    event: str
    category: str | None
    status: str | None
    correlation_id: str | None
    count: int | None
    duration_ms: int | None


class TelemetryIncidentItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp: datetime
    source: str
    event: str
    status: str
    detail: str
    correlation_id: str | None


class TelemetryPageMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page: int
    page_size: int
    total_items: int
    total_pages: int
    has_previous: bool
    has_next: bool


class TelemetryUsageData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    range_label: str
    refreshed_at: datetime
    aggregate: TelemetryUsageAggregate
    breakdown: list[TelemetryBreakdownItem]
    rows: list[TelemetryUsageItem]
    page: TelemetryPageMeta


class TelemetryUsageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: TelemetryUsageData


class TelemetryIncidentsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    range_label: str
    refreshed_at: datetime
    items: list[TelemetryIncidentItem]


class TelemetryIncidentsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: TelemetryIncidentsData


class TelemetryEventsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    range_label: str
    refreshed_at: datetime
    summary: list[TelemetryBreakdownItem]
    rows: list[TelemetryEventItem]
    page: TelemetryPageMeta


class TelemetryEventsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: TelemetryEventsData

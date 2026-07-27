"""Capability-protected operational telemetry endpoints for React."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request

from core.application.authorization import Capability
from core.application.context import RequestContext
from core.application.errors import ApplicationValidationError, FieldError
from core.application.telemetry_queries import RANGE_OPTIONS
from web.api.v1.schemas.telemetry import (
    TelemetryBreakdownItem,
    TelemetryCoiMetrics,
    TelemetryEventItem,
    TelemetryEventsData,
    TelemetryEventsResponse,
    TelemetryExtractionMetrics,
    TelemetryHealth,
    TelemetryIncidentItem,
    TelemetryIncidentsData,
    TelemetryIncidentsResponse,
    TelemetryOverviewData,
    TelemetryOverviewResponse,
    TelemetryPageMeta,
    TelemetryUsageAggregate,
    TelemetryUsageData,
    TelemetryUsageItem,
    TelemetryUsageResponse,
)
from web.security.authorization import require_http_capability


router = APIRouter(prefix="/telemetry", tags=["api-v1-telemetry"])


def _validate_range(range_label: str) -> str:
    if range_label not in RANGE_OPTIONS:
        raise ApplicationValidationError(
            "The telemetry options are invalid.",
            field_errors=(FieldError("range", "Unsupported telemetry range."),),
        )
    return range_label


def _usage(value) -> TelemetryUsageAggregate:
    return TelemetryUsageAggregate.model_validate(value, from_attributes=True)


def _breakdown(value) -> TelemetryBreakdownItem:
    return TelemetryBreakdownItem.model_validate(value, from_attributes=True)


def _page(value) -> TelemetryPageMeta:
    return TelemetryPageMeta(
        page=value.page,
        page_size=value.page_size,
        total_items=value.total_items,
        total_pages=value.total_pages,
        has_previous=value.has_previous,
        has_next=value.has_next,
    )


@router.get("/overview", response_model=TelemetryOverviewResponse)
def get_telemetry_overview(
    request: Request,
    range: str = Query(default="Last 30 days", max_length=30),
    _context: RequestContext = Depends(require_http_capability(Capability.TELEMETRY_READ)),
) -> TelemetryOverviewResponse:
    range_label = _validate_range(range)
    with request.app.state.runtime.unit_of_work() as uow:
        dashboard = request.app.state.runtime.telemetry_queries(uow.session).dashboard(range_label)
    extraction = {key: value for key, value in dashboard.extraction.items() if key != "batch"}
    previous_extraction = {
        key: value for key, value in dashboard.previous_extraction.items() if key != "batch"
    }
    return TelemetryOverviewResponse(
        data=TelemetryOverviewData(
            range_label=dashboard.window.label,
            range_options=list(RANGE_OPTIONS),
            retention_days=90,
            refreshed_at=datetime.utcnow(),
            health=TelemetryHealth(
                label=dashboard.health_label,
                tone=dashboard.health_tone,
                note=dashboard.health_note,
            ),
            usage=_usage(dashboard.usage),
            previous_usage=_usage(dashboard.previous_usage),
            extraction=TelemetryExtractionMetrics(**extraction),
            previous_extraction=TelemetryExtractionMetrics(**previous_extraction),
            coi=TelemetryCoiMetrics(**dashboard.coi),
            previous_coi=TelemetryCoiMetrics(**dashboard.previous_coi),
            retries=dashboard.retries,
            previous_retries=dashboard.previous_retries,
        )
    )


@router.get("/usage", response_model=TelemetryUsageResponse)
def get_telemetry_usage(
    request: Request,
    range: str = Query(default="Last 30 days", max_length=30),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    _context: RequestContext = Depends(require_http_capability(Capability.TELEMETRY_READ)),
) -> TelemetryUsageResponse:
    range_label = _validate_range(range)
    with request.app.state.runtime.unit_of_work() as uow:
        section = request.app.state.runtime.telemetry_queries(uow.session).usage_section(
            range_label, page=page, page_size=page_size
        )
    return TelemetryUsageResponse(
        data=TelemetryUsageData(
            range_label=range_label,
            refreshed_at=section.refreshed_at,
            aggregate=_usage(section.usage),
            breakdown=[_breakdown(item) for item in section.usage_by_type],
            rows=[TelemetryUsageItem.model_validate(item, from_attributes=True) for item in section.rows.items],
            page=_page(section.rows),
        )
    )


@router.get("/incidents", response_model=TelemetryIncidentsResponse)
def get_telemetry_incidents(
    request: Request,
    range: str = Query(default="Last 30 days", max_length=30),
    _context: RequestContext = Depends(require_http_capability(Capability.TELEMETRY_READ)),
) -> TelemetryIncidentsResponse:
    range_label = _validate_range(range)
    with request.app.state.runtime.unit_of_work() as uow:
        rows = request.app.state.runtime.telemetry_queries(uow.session).incident_rows(range_label)
    return TelemetryIncidentsResponse(
        data=TelemetryIncidentsData(
            range_label=range_label,
            refreshed_at=datetime.utcnow(),
            items=[TelemetryIncidentItem.model_validate(item, from_attributes=True) for item in rows],
        )
    )


@router.get("/events", response_model=TelemetryEventsResponse)
def get_telemetry_events(
    request: Request,
    range: str = Query(default="Last 30 days", max_length=30),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    _context: RequestContext = Depends(require_http_capability(Capability.TELEMETRY_READ)),
) -> TelemetryEventsResponse:
    range_label = _validate_range(range)
    with request.app.state.runtime.unit_of_work() as uow:
        section = request.app.state.runtime.telemetry_queries(uow.session).event_section(
            range_label, page=page, page_size=page_size
        )
    return TelemetryEventsResponse(
        data=TelemetryEventsData(
            range_label=range_label,
            refreshed_at=section.refreshed_at,
            summary=[_breakdown(item) for item in section.summary],
            rows=[TelemetryEventItem.model_validate(item, from_attributes=True) for item in section.rows.items],
            page=_page(section.rows),
        )
    )

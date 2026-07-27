"""Typed read-only dashboard contracts for React clients."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class DashboardPolicyItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    policy_number: str
    insured_name: str
    carrier_name: str | None
    expiration_date: date | None
    status: str
    updated_at: datetime
    days_until_expiration: int | None


class DashboardMetricsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_policies: int
    active_policies: int
    total_vehicles: int
    total_premium: float
    expiring_soon_count: int
    refreshed_at: datetime


class DashboardMetricsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: DashboardMetricsData


class DashboardExpirationGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_items: int
    items: list[DashboardPolicyItem]


class DashboardExpirationsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    within_30_days: DashboardExpirationGroup
    days_31_to_60: DashboardExpirationGroup


class DashboardExpirationsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: DashboardExpirationsData


class DashboardBreakdownItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    count: int


class DashboardAnalyticsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    carrier_distribution: list[DashboardBreakdownItem]
    expiration_timeline: list[DashboardBreakdownItem]


class DashboardAnalyticsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: DashboardAnalyticsData


class DashboardActivityData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[DashboardPolicyItem]


class DashboardActivityResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: DashboardActivityData


class DashboardPolicyLookupData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str
    total_items: int
    items: list[DashboardPolicyItem]


class DashboardPolicyLookupResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: DashboardPolicyLookupData

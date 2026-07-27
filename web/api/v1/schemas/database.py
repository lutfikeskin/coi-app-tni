"""Typed read contracts for the React Database workspace."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class DatabasePageData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: int
    page_size: int
    total_items: int
    total_pages: int
    has_previous: bool
    has_next: bool


class PolicyListItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    policy_number: str
    insured_name: str
    carrier_name: str | None
    underwriter_name: str | None
    policy_type: str | None
    effective_date: date | None
    expiration_date: date | None
    status: str
    updated_at: datetime
    matched_interest_names: str
    matched_interest_types: str


class PolicyListData(DatabasePageData):
    query: str
    status: str
    sort: str
    items: list[PolicyListItem]


class PolicyListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: PolicyListData


class CoverageItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    code: str | None
    per_person: int | None
    per_accident: int | None
    per_occurrence: int | None
    combined_single_limit: int | None
    aggregate: int | None
    deductible: int | None
    descriptor: str | None
    family: str | None
    vehicle_vin: str | None


class VehicleItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    year: int | None
    make: str | None
    model: str | None
    vin: str | None
    vehicle_type: str | None
    gvw: int | None
    chassis: str | None
    body: str | None


class DriverItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: str
    is_excluded: bool
    license_number: str | None


class InterestItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    address: str | None
    interest_type: str | None


class PolicyDetailData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    version: int
    policy_number: str
    insured_name: str
    business_name: str | None
    carrier_name: str | None
    underwriter_name: str | None
    naic_number: str | None
    policy_type: str | None
    status: str
    effective_date: date | None
    expiration_date: date | None
    premium: str | None
    address: str
    financial_responsibility_name: str | None
    insured_address: str | None
    insured_city: str | None
    insured_state_code: str | None
    insured_zip: str | None
    coverages: list[CoverageItem]
    vehicles: list[VehicleItem]
    drivers: list[DriverItem]
    additional_interests: list[InterestItem]


class PolicyDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: PolicyDetailData


class CustomerListItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    full_name: str
    primary_email: str | None
    primary_phone: str | None
    needs_real_name_entry: bool
    account_name: str | None
    party_name: str | None
    policy_count: int
    active_policy_count: int
    is_orphan: bool
    alternate_names: list[str]


class CustomerListData(DatabasePageData):
    query: str
    filter: str
    items: list[CustomerListItem]


class CustomerListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: CustomerListData


class CustomerEntityItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    name: str
    entity_type: str | None
    is_primary: bool
    source: str | None


class CustomerAliasItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    text: str
    alias_type: str
    is_primary: bool


class CustomerPolicyItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    policy_number: str
    policy_type: str | None
    carrier_name: str | None
    effective_date: date | None
    expiration_date: date | None
    status: str


class CustomerDetailData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    version: int
    full_name: str
    primary_email: str | None
    primary_phone: str | None
    needs_real_name_entry: bool
    created_at: datetime | None
    account_name: str | None
    account_type: str | None
    account_status: str | None
    party_name: str | None
    party_type: str | None
    party_status: str | None
    entities: list[CustomerEntityItem]
    aliases: list[CustomerAliasItem]
    policies: list[CustomerPolicyItem]
    is_orphan: bool


class CustomerDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: CustomerDetailData


class ReportEstimateItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    label: str
    row_count: int
    row_limit: int
    within_limit: bool
    synchronous_downloads: dict[str, str]
    job_creation_href: str | None = None


class DatabaseReportsData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int
    query: str
    jobs_enabled: bool
    can_export: bool
    reports: list[ReportEstimateItem]


class DatabaseReportsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    data: DatabaseReportsData

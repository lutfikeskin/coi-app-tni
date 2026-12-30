"""Detached policy search and detail read models."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from core.application.dto.customers import ServicingContactSummary

POLICY_SORTS = frozenset(
    {
        # Most or least recently updated first, also while searching.
        "updated_desc",
        "updated_asc",
        "policy_number_asc",
        "policy_number_desc",
        "insured_name_asc",
        "insured_name_desc",
        "carrier_asc",
        "carrier_desc",
        "expiration_asc",
        "expiration_desc",
        "servicing_asc",
        "servicing_desc",
        "effective_asc",
        "effective_desc",
        # When the record was added to the application.
        "created_asc",
        "created_desc",
        # By recorded amount; policies without one are always listed last.
        "premium_asc",
        "premium_desc",
        # The default: best match first for a search term, otherwise most
        # recently updated first.
        "relevance",
    }
)
POLICY_STATUSES = frozenset(
    {"active", "expired", "future", "canceled", "lapsed", "non_renewed", "replaced", "rescinded"}
)
# List-view segments layered over the lifecycle statuses. "expiring" is an
# active policy expiring inside EXPIRING_SEGMENT_DAYS; "inactive" is any
# status other than active or future.
POLICY_SEGMENTS = frozenset({"expiring", "inactive"})
EXPIRING_SEGMENT_DAYS = 60
# Why a policy is on Needs customer assignment: its Bitrix deal's contact needs
# review, or no Bitrix deal matched its policy number.
ASSIGNMENT_REASONS = ("bitrix", "no_deal")
# What policy counts can be grouped by.
POLICY_COUNT_GROUPS = (
    "status",
    "carrier",
    "policy_type",
    "state",
    "responsible_agent",
    "sales_manager",
    "effective_month",
    "expiration_month",
)


@dataclass(frozen=True)
class PolicyFilters:
    """Column filters layered over the Database search. Empty values do not filter.

    Text filters match part of the value, ignoring case. ``state`` is a
    two-letter code matched against the insured's address state, or the
    policy's recorded state when the address has none. Date ranges are
    inclusive; ``created_*`` are US Eastern days of when the record was added.
    ``canceled_*`` match the effective date of a cancellation recorded through
    the cancellation workflow in ``tenant_id``, which they require.
    """

    carrier: str = ""
    policy_type: str = ""
    state: str = ""
    responsible_agent: str = ""
    sales_manager: str = ""
    customer_id: int | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    expiration_from: date | None = None
    expiration_to: date | None = None
    created_from: date | None = None
    created_to: date | None = None
    canceled_from: date | None = None
    canceled_to: date | None = None
    tenant_id: int | None = None

    def __post_init__(self) -> None:
        if (self.canceled_from or self.canceled_to) and self.tenant_id is None:
            raise ValueError("Cancellation dates need a tenant.")


@dataclass(frozen=True)
class PolicySearchQuery:
    query: str = ""
    status: str = ""
    sort: str = "relevance"
    page: int = 1
    page_size: int = 25
    filters: PolicyFilters = PolicyFilters()

    def __post_init__(self) -> None:
        object.__setattr__(self, "query", self.query.strip())
        object.__setattr__(self, "status", self.status.strip().lower())
        if self.status and self.status not in POLICY_STATUSES | POLICY_SEGMENTS:
            raise ValueError("Unsupported policy status filter.")
        if self.sort not in POLICY_SORTS:
            raise ValueError("Unsupported policy sort.")
        if self.page < 1:
            raise ValueError("page must be at least 1")
        if self.page_size < 1 or self.page_size > 100:
            raise ValueError("page_size must be between 1 and 100")


@dataclass(frozen=True)
class PolicySummary:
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
    matched_interest_names: str = ""
    matched_interest_types: str = ""
    servicing_name: str | None = None
    premium: str | None = None
    customer_email: str = ""
    sales_manager: str = ""
    responsible_agent: str = ""
    bitrix_deal_id: str = ""
    customer_id: int | None = None
    # Fields the search text matched (PolicyQueryService.policy_search_matches).
    matched_on: tuple[str, ...] = ()


@dataclass(frozen=True)
class PolicyGroupCount:
    """Policies sharing one value of the grouped field; ``value`` None is not recorded."""

    value: str | None
    policies: int
    premium_usd_sum: float
    policies_with_usd_premium: int


@dataclass(frozen=True)
class PolicyCounts:
    total: int
    premium_usd_sum: float
    policies_with_usd_premium: int
    groups: tuple[PolicyGroupCount, ...] = ()


@dataclass(frozen=True)
class PolicySegmentCounts:
    all: int
    active: int
    expiring: int
    future: int
    inactive: int
    canceled: int


@dataclass(frozen=True)
class AssignmentReasonCounts:
    all: int
    bitrix: int
    no_deal: int


@dataclass(frozen=True)
class CoverageSummary:
    name: str
    code: str | None
    per_person: int | None
    per_accident: int | None
    per_occurrence: int | None
    combined_single_limit: int | None
    aggregate: int | None
    deductible: int | None
    descriptor: str | None
    family: str | None = None
    vehicle_vin: str | None = None


@dataclass(frozen=True)
class VehicleSummary:
    year: int | None
    make: str | None
    model: str | None
    vin: str | None
    vehicle_type: str | None
    gvw: int | None = None
    chassis: str | None = None
    body: str | None = None
    id: int | None = None


@dataclass(frozen=True)
class DriverSummary:
    full_name: str
    is_excluded: bool
    license_number: str | None = None


@dataclass(frozen=True)
class DashboardPolicySummary:
    id: int
    policy_number: str
    insured_name: str
    carrier_name: str | None
    expiration_date: date | None
    status: str
    updated_at: datetime
    days_until_expiration: int | None


@dataclass(frozen=True)
class AdditionalInterestSummary:
    name: str
    address: str | None
    interest_type: str | None


@dataclass(frozen=True)
class PolicyDeletionImpact:
    policy_id: int
    version: int
    policy_number: str
    vehicles: int
    drivers: int
    coverages: int
    additional_interests: int
    history_entries: int
    endorsements: int
    relationships: int
    premium_snapshots: int
    documents: int
    extraction_runs: int
    coi_email_operations: int
    inbound_replacements: int
    customer_cleanup_reason: str


@dataclass(frozen=True)
class PolicyHistoryChange:
    field: str
    old_value: object
    new_value: object


@dataclass(frozen=True)
class PolicyHistoryEntry:
    id: int
    timestamp: datetime
    source: str | None
    event_type: str
    policy_version: int
    changes: tuple[PolicyHistoryChange, ...]
    display_kind: str = "material_change"
    entry_key: str = ""


@dataclass(frozen=True)
class PolicyDetail:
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
    coverages: tuple[CoverageSummary, ...]
    vehicles: tuple[VehicleSummary, ...]
    drivers: tuple[DriverSummary, ...]
    financial_responsibility_name: str | None = None
    insured_address: str | None = None
    insured_city: str | None = None
    insured_state_code: str | None = None
    insured_zip: str | None = None
    additional_interests: tuple[AdditionalInterestSummary, ...] = ()
    bitrix_deal_id: str | None = None
    bitrix_contact_email: str | None = None
    bitrix_sales_manager_name: str | None = None
    bitrix_responsible_agent_name: str | None = None
    bitrix_synced_at: datetime | None = None
    servicing_contact: ServicingContactSummary | None = None
    product_extensions: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AssignmentCandidate:
    """Operator-selectable identity candidate identified only by durable ID."""

    id: int
    label: str
    secondary: str | None = None


@dataclass(frozen=True)
class CustomerAssignmentContext:
    """Detached facts needed to resolve a Needs customer assignment item."""

    policy_id: int
    version: int
    policy_number: str
    named_insured: str
    account_id: int | None
    account_display_name: str | None
    customer_id: int | None


@dataclass(frozen=True)
class AssignmentGroup:
    """Active unassigned policies grouped by account or insured name."""

    group_key: str
    display_name: str
    account_id: int | None
    policy_count: int
    policies: tuple[PolicySummary, ...]

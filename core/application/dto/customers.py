"""Detached customer search and detail read models."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

CUSTOMER_FILTERS = frozenset({"active", "all", "orphans"})
CUSTOMER_SORTS = frozenset(
    {
        "name_asc",
        "name_desc",
        "policies_asc",
        "policies_desc",
        "next_expiration_asc",
        "next_expiration_desc",
    }
)


@dataclass(frozen=True)
class CustomerSearchQuery:
    query: str = ""
    filter: str = "active"
    page: int = 1
    page_size: int = 25
    sort: str = "name_asc"

    def __post_init__(self) -> None:
        object.__setattr__(self, "query", self.query.strip())
        object.__setattr__(self, "filter", self.filter.strip().lower())
        if self.filter not in CUSTOMER_FILTERS:
            raise ValueError("Unsupported customer filter.")
        if self.sort not in CUSTOMER_SORTS:
            raise ValueError("Unsupported customer sort.")
        if self.page < 1:
            raise ValueError("page must be at least 1")
        if self.page_size < 1 or self.page_size > 100:
            raise ValueError("page_size must be between 1 and 100")


@dataclass(frozen=True)
class CustomerSummary:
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
    alternate_names: tuple[str, ...]
    next_expiration: date | None = None


@dataclass(frozen=True)
class CustomerSegmentCounts:
    active: int
    all: int
    orphans: int


@dataclass(frozen=True)
class CustomerEntitySummary:
    id: int
    name: str
    entity_type: str | None
    is_primary: bool
    source: str | None


@dataclass(frozen=True)
class PartyAliasSummary:
    id: int
    text: str
    alias_type: str
    is_primary: bool


@dataclass(frozen=True)
class CustomerPolicySummary:
    id: int
    policy_number: str
    policy_type: str | None
    carrier_name: str | None
    effective_date: date | None
    expiration_date: date | None
    status: str
    insured_name: str | None = None
    premium: str | None = None
    # Normalized amount and ISO currency, when the premium was parsed.
    premium_amount: str | None = None
    premium_currency: str | None = None


@dataclass(frozen=True)
class CustomerCertificateSummary:
    """One certificate issued on a policy this customer services."""

    issued_at: datetime
    holder_name: str
    policy_id: int | None
    policy_number: str | None
    delivery_channel: str
    actor_email: str | None
    policies: tuple[tuple[int | None, str], ...] = ()


@dataclass(frozen=True)
class CustomerDetail:
    id: int
    full_name: str
    primary_email: str | None
    primary_phone: str | None
    needs_real_name_entry: bool
    version: int
    created_at: datetime | None
    account_name: str | None
    account_type: str | None
    account_status: str | None
    party_name: str | None
    party_type: str | None
    party_status: str | None
    entities: tuple[CustomerEntitySummary, ...]
    aliases: tuple[PartyAliasSummary, ...]
    policies: tuple[CustomerPolicySummary, ...]
    is_orphan: bool
    recent_certificates: tuple[CustomerCertificateSummary, ...] = ()
    certificate_count: int = 0
    certificates_last_year: int = 0


@dataclass(frozen=True)
class ContactPointSummary:
    kind: str  # "phone" or "email"
    value: str
    label: str | None
    source: str
    is_primary: bool


@dataclass(frozen=True)
class ServicingContactSummary:
    """A servicing customer's name and how to reach them.

    ``phone`` and ``email`` come from the party's active contact points first
    and fall back to the legacy ``customers.primary_*`` columns.
    """

    customer_id: int | None
    name: str
    phone: str | None
    email: str | None
    points: tuple[ContactPointSummary, ...] = ()

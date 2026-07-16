"""Detached read models for the Create COI web shell (Wave 4)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from core.application.dto.common import PageResult
from core.application.dto.policies import PolicySummary


COI_MODES = frozenset({"single", "bulk"})
COI_TYPES = frozenset({"Certificate Holder", "Additional Insured", "Lienholder"})


@dataclass(frozen=True)
class CoiHolderOption:
    name: str
    address_summary: str
    email: str = ""
    selected: bool = False


@dataclass(frozen=True)
class CoiPolicyContext:
    policy_id: int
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
    insured_address: str | None
    insured_city: str | None
    insured_state_code: str | None
    insured_zip: str | None
    vehicle_count: int
    driver_count: int
    eligible: bool
    ineligible_reason: str | None = None


@dataclass(frozen=True)
class CoiPageRead:
    """Display-safe Create COI page snapshot; never includes PDF bytes or secrets."""

    mode: str
    search_query: str
    selected_policy_id: int | None
    selected_holder_name: str | None
    policy: CoiPolicyContext | None
    holders: tuple[CoiHolderOption, ...] = ()
    search_results: PageResult[PolicySummary] | None = None
    notice: str = ""
    missing_policy: bool = False
    validation_errors: tuple[str, ...] = ()
    validation_warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class CoiValidationResult:
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass(frozen=True)
class CoiCompositionJobRead:
    """Metadata for a generated COI PDF job; never includes PDF bytes or storage keys."""

    job_uuid: str
    status: str
    policy_id: int | None
    policy_number: str
    insured_name: str
    holder_name: str
    coi_type: str
    filename: str
    warnings: tuple[str, ...] = ()
    byte_count: int | None = None
    expires_at: datetime | None = None
    correlation_id: str | None = None
    created: bool = False
    artifact_ready: bool = False

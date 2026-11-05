"""Validated contracts for bounded database report generation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

EXPIRING_REPORT_WINDOWS = frozenset({30, 60, 90, 120})
REPORT_FORMATS = frozenset({"csv", "xlsx"})
CERTIFICATE_REPORT_MAX_DAYS = 366


@dataclass(frozen=True)
class ExpiringPoliciesReportRequest:
    days: int = 30
    report_format: str = "xlsx"
    # Part of the carrier name; empty means every carrier.
    carrier: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "report_format", self.report_format.strip().lower())
        object.__setattr__(self, "carrier", " ".join((self.carrier or "").split())[:120])
        if self.days not in EXPIRING_REPORT_WINDOWS:
            raise ValueError("Expiring policy reports support only 30, 60, 90, or 120 days.")
        if self.report_format not in REPORT_FORMATS:
            raise ValueError("Report format must be csv or xlsx.")


@dataclass(frozen=True)
class ReportEstimate:
    days: int
    row_count: int
    row_limit: int

    @property
    def within_limit(self) -> bool:
        return self.row_count <= self.row_limit


@dataclass(frozen=True)
class ExpiringPolicyReportRow:
    policy_number: str
    insured_name: str
    carrier_name: str
    effective_date: str
    expiration_date: str
    days_remaining: int | str

    def as_dict(self) -> dict[str, object]:
        return {
            "policy_number": self.policy_number,
            "insured_name": self.insured_name,
            "carrier_name": self.carrier_name,
            "effective_date": self.effective_date,
            "expiration_date": self.expiration_date,
            "days_remaining": self.days_remaining,
        }


@dataclass(frozen=True)
class PreparedExpiringPoliciesReport:
    days: int
    rows: tuple[ExpiringPolicyReportRow, ...]

    @property
    def row_count(self) -> int:
        return len(self.rows)

    @property
    def estimated_text_bytes(self) -> int:
        return sum(
            len(str(value).encode("utf-8")) for row in self.rows for value in row.as_dict().values()
        )


@dataclass(frozen=True)
class DatabaseReportFile:
    content: bytes
    filename: str
    media_type: str
    report_format: str
    scope: str
    policy_count: int


@dataclass(frozen=True)
class CustomerDirectoryReportRequest:
    report_format: str = "xlsx"

    def __post_init__(self) -> None:
        object.__setattr__(self, "report_format", self.report_format.strip().lower())
        if self.report_format not in REPORT_FORMATS:
            raise ValueError("Report format must be csv or xlsx.")


@dataclass(frozen=True)
class CustomerDirectoryReportEstimate:
    row_count: int
    row_limit: int

    @property
    def within_limit(self) -> bool:
        return self.row_count <= self.row_limit


@dataclass(frozen=True)
class CustomerDirectoryReportRow:
    full_name: str
    business_entities: str
    total_policies: int
    active_policies: int
    expired_policies: int
    canceled_policies: int
    replaced_policies: int
    created_at: str

    def as_dict(self) -> dict[str, object]:
        return {
            "full_name": self.full_name,
            "business_entities": self.business_entities,
            "total_policies": self.total_policies,
            "active_policies": self.active_policies,
            "expired_policies": self.expired_policies,
            "canceled_policies": self.canceled_policies,
            "replaced_policies": self.replaced_policies,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class PreparedCustomerDirectoryReport:
    rows: tuple[CustomerDirectoryReportRow, ...]

    @property
    def row_count(self) -> int:
        return len(self.rows)

    @property
    def estimated_text_bytes(self) -> int:
        return sum(
            len(str(value).encode("utf-8")) for row in self.rows for value in row.as_dict().values()
        )


@dataclass(frozen=True)
class FullPolicyDatabaseReportRequest:
    report_format: str = "xlsx"

    def __post_init__(self) -> None:
        object.__setattr__(self, "report_format", self.report_format.strip().lower())
        if self.report_format not in REPORT_FORMATS:
            raise ValueError("Report format must be csv or xlsx.")


@dataclass(frozen=True)
class FullPolicyDatabaseReportEstimate:
    row_count: int
    row_limit: int

    @property
    def within_limit(self) -> bool:
        return self.row_count <= self.row_limit


@dataclass(frozen=True)
class PreparedFullPolicyDatabaseReport:
    """Prepared full-portfolio export entries for offline rendering."""

    export_entries: tuple[dict, ...]
    policy_count: int

    @property
    def row_count(self) -> int:
        return self.policy_count


@dataclass(frozen=True)
class SearchResultsReportRequest:
    search_term: str
    report_format: str = "xlsx"

    def __post_init__(self) -> None:
        cleaned = self.search_term.strip() if self.search_term else ""
        object.__setattr__(self, "search_term", cleaned)
        object.__setattr__(self, "report_format", self.report_format.strip().lower())
        if not cleaned:
            raise ValueError("A non-empty search term is required.")
        if self.report_format not in REPORT_FORMATS:
            raise ValueError("Report format must be csv or xlsx.")


@dataclass(frozen=True)
class SearchResultsReportEstimate:
    search_term: str
    row_count: int
    row_limit: int

    @property
    def within_limit(self) -> bool:
        return self.row_count <= self.row_limit


@dataclass(frozen=True)
class PreparedSearchResultsReport:
    """Prepared search-scoped export entries for offline rendering."""

    search_term: str
    export_entries: tuple[dict, ...]
    policy_count: int

    @property
    def row_count(self) -> int:
        return self.policy_count


@dataclass(frozen=True)
class AdditionalInterestsReportRequest:
    name: str = ""
    interest_type: str = ""
    report_format: str = "xlsx"

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", (self.name or "").strip())
        object.__setattr__(self, "interest_type", (self.interest_type or "").strip())
        object.__setattr__(self, "report_format", self.report_format.strip().lower())
        if self.report_format not in REPORT_FORMATS:
            raise ValueError("Report format must be csv or xlsx.")


@dataclass(frozen=True)
class AdditionalInterestsReportEstimate:
    name: str
    interest_type: str
    row_count: int
    row_limit: int

    @property
    def within_limit(self) -> bool:
        return self.row_count <= self.row_limit


@dataclass(frozen=True)
class ReportPreview:
    """First rows of a report, shaped for display before generation."""

    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class CertificateIssuancesReportRequest:
    """Certificates issued between two Eastern calendar days, both included."""

    date_from: str
    date_to: str
    report_format: str = "xlsx"

    def __post_init__(self) -> None:
        object.__setattr__(self, "report_format", self.report_format.strip().lower())
        try:
            start, end = date.fromisoformat(self.date_from), date.fromisoformat(self.date_to)
        except (TypeError, ValueError) as exc:
            raise ValueError("Dates must be YYYY-MM-DD.") from exc
        if end < start:
            raise ValueError("The end date is before the start date.")
        if (end - start).days >= CERTIFICATE_REPORT_MAX_DAYS:
            raise ValueError(
                f"A certificate report covers at most {CERTIFICATE_REPORT_MAX_DAYS} days."
            )
        if self.report_format not in REPORT_FORMATS:
            raise ValueError("Report format must be csv or xlsx.")

    @property
    def start(self) -> date:
        return date.fromisoformat(self.date_from)

    @property
    def end(self) -> date:
        return date.fromisoformat(self.date_to)

"""Validated contracts for bounded database report generation."""

from __future__ import annotations

from dataclasses import dataclass


EXPIRING_REPORT_WINDOWS = frozenset({30, 60, 90})
REPORT_FORMATS = frozenset({"csv", "xlsx"})


@dataclass(frozen=True)
class ExpiringPoliciesReportRequest:
    days: int = 30
    report_format: str = "xlsx"

    def __post_init__(self) -> None:
        object.__setattr__(self, "report_format", self.report_format.strip().lower())
        if self.days not in EXPIRING_REPORT_WINDOWS:
            raise ValueError("Expiring policy reports support only 30, 60, or 90 days.")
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
            len(str(value).encode("utf-8"))
            for row in self.rows
            for value in row.as_dict().values()
        )


@dataclass(frozen=True)
class DatabaseReportFile:
    content: bytes
    filename: str
    media_type: str
    report_format: str
    scope: str
    policy_count: int

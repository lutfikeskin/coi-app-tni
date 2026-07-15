"""Whole-database report generation for the Database page."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from core.application.dto.reports import (
    DatabaseReportFile,
    ExpiringPoliciesReportRequest,
    ExpiringPolicyReportRow,
    PreparedExpiringPoliciesReport,
    ReportEstimate,
)
from core.application.policy_export import build_policy_export_entries
from core.application.policy_lifecycle import resolve_policy_status
from core.application.policy_query import PolicyQueryService
from core.application.portfolio import PortfolioService
from core.audit import AuditActor
from core.constants import DATABASE_REPORT_PAGE_SIZE
from core.database import Customer, Policy
from utils.exporter import (
    create_customer_directory_csv,
    create_customer_directory_excel,
    create_expiring_policies_csv,
    create_expiring_policies_excel,
    create_excel_report,
    create_policy_csv_bundle,
    create_portfolio_summary_csv,
    create_portfolio_summary_excel,
)


@dataclass(frozen=True)
class DatabaseReportBundle:
    excel_bytes: bytes
    csv_bytes: bytes
    filename_stem: str
    scope: str
    policy_count: int = 0
    customer_count: int = 0
    search_term: str | None = None


def _clean_search_term(term: str | None) -> str | None:
    if term is None:
        return None
    cleaned = term.strip()
    return cleaned or None


def _customer_directory_row(customer: Customer) -> dict:
    status_counts = {"active": 0, "expired": 0, "canceled": 0, "replaced": 0}
    for policy in customer.policies:
        status = resolve_policy_status(policy)
        if status in status_counts:
            status_counts[status] += 1

    entity_names = sorted(
        {
            entity.entity_name.strip()
            for entity in customer.entities
            if entity.entity_name and entity.entity_name.strip()
        }
    )
    created_at = customer.created_at.strftime("%Y-%m-%d %H:%M") if customer.created_at else ""

    return {
        "full_name": customer.full_name,
        "business_entities": "; ".join(entity_names),
        "total_policies": len(customer.policies),
        "active_policies": status_counts["active"],
        "expired_policies": status_counts["expired"],
        "canceled_policies": status_counts["canceled"],
        "replaced_policies": status_counts["replaced"],
        "created_at": created_at,
    }


def _expiring_policy_row(policy: Policy, *, today: date) -> dict:
    days_remaining = ""
    if policy.expiration_date:
        days_remaining = (policy.expiration_date - today).days
    return {
        "policy_number": policy.policy_number,
        "insured_name": policy.insured_name,
        "carrier_name": policy.carrier_name,
        "effective_date": str(policy.effective_date) if policy.effective_date else "",
        "expiration_date": str(policy.expiration_date) if policy.expiration_date else "",
        "days_remaining": days_remaining,
    }


class DatabaseReportService:
    """Build whole-database exports for the Database page Reports menu."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor
        self.query = PolicyQueryService(session, actor=actor)
        self.portfolio = PortfolioService(session, actor=actor)

    def _collect_policy_export_data(self, term: str | None) -> tuple[list[dict], int]:
        cleaned_term = _clean_search_term(term)
        export_data: list[dict] = []
        for page in self.query.iter_policy_search_pages(
            cleaned_term,
            page_size=DATABASE_REPORT_PAGE_SIZE,
        ):
            export_data.extend(build_policy_export_entries(page))
        return export_data, self.query.count_policies(cleaned_term)

    def build_policy_database_report(self, *, term: str | None = None) -> DatabaseReportBundle:
        cleaned_term = _clean_search_term(term)
        export_data, policy_count = self._collect_policy_export_data(cleaned_term)
        if cleaned_term:
            scope = "search_results_all"
            filename_stem = "insurance_search_results"
        else:
            scope = "full_policy_database"
            filename_stem = "insurance_database_full"

        return DatabaseReportBundle(
            excel_bytes=create_excel_report(export_data),
            csv_bytes=create_policy_csv_bundle(export_data),
            filename_stem=filename_stem,
            scope=scope,
            policy_count=policy_count,
            search_term=cleaned_term,
        )

    def build_portfolio_summary_report(self) -> DatabaseReportBundle:
        dashboard = self.portfolio.dashboard()
        return DatabaseReportBundle(
            excel_bytes=create_portfolio_summary_excel(dashboard),
            csv_bytes=create_portfolio_summary_csv(dashboard),
            filename_stem="portfolio_summary",
            scope="portfolio_summary",
            policy_count=dashboard.total_policies,
        )

    def prepare_expiring_policies_report(
        self,
        *,
        days: int,
    ) -> PreparedExpiringPoliciesReport:
        request = ExpiringPoliciesReportRequest(days=days)
        today = date.today()
        rows = []
        for policy in self.query.get_expiring_policies(days=request.days):
            row = _expiring_policy_row(policy, today=today)
            rows.append(
                ExpiringPolicyReportRow(
                    policy_number=str(row["policy_number"] or ""),
                    insured_name=str(row["insured_name"] or ""),
                    carrier_name=str(row["carrier_name"] or ""),
                    effective_date=str(row["effective_date"] or ""),
                    expiration_date=str(row["expiration_date"] or ""),
                    days_remaining=row["days_remaining"],
                )
            )
        return PreparedExpiringPoliciesReport(days=request.days, rows=tuple(rows))

    def estimate_expiring_policies_report(self, *, days: int, row_limit: int) -> ReportEstimate:
        request = ExpiringPoliciesReportRequest(days=days)
        if row_limit < 1:
            raise ValueError("row_limit must be at least 1")
        return ReportEstimate(
            days=request.days,
            row_count=self.query.count_expiring_policies(request.days),
            row_limit=row_limit,
        )

    @staticmethod
    def render_expiring_policies_file(
        prepared: PreparedExpiringPoliciesReport,
        request: ExpiringPoliciesReportRequest,
    ) -> DatabaseReportFile:
        if prepared.days != request.days:
            raise ValueError("Prepared report window does not match the download request.")
        rows = [row.as_dict() for row in prepared.rows]
        filename_stem = f"expiring_policies_{request.days}d"
        if request.report_format == "csv":
            content = create_expiring_policies_csv(rows)
            filename = f"{filename_stem}.csv"
            media_type = "text/csv; charset=utf-8"
        else:
            content = create_expiring_policies_excel(rows)
            filename = f"{filename_stem}.xlsx"
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return DatabaseReportFile(
            content=content,
            filename=filename,
            media_type=media_type,
            report_format=request.report_format,
            scope=f"expiring_{request.days}d",
            policy_count=prepared.row_count,
        )

    def build_expiring_policies_file(
        self,
        request: ExpiringPoliciesReportRequest,
    ) -> DatabaseReportFile:
        prepared = self.prepare_expiring_policies_report(days=request.days)
        return self.render_expiring_policies_file(prepared, request)

    def build_expiring_policies_report(self, *, days: int) -> DatabaseReportBundle:
        request = ExpiringPoliciesReportRequest(days=days)
        prepared = self.prepare_expiring_policies_report(days=request.days)
        rows = [row.as_dict() for row in prepared.rows]
        return DatabaseReportBundle(
            excel_bytes=create_expiring_policies_excel(rows),
            csv_bytes=create_expiring_policies_csv(rows),
            filename_stem=f"expiring_policies_{request.days}d",
            scope=f"expiring_{request.days}d",
            policy_count=prepared.row_count,
        )

    def build_customer_directory_report(self) -> DatabaseReportBundle:
        rows: list[dict] = []
        for page in self.query.iter_customer_pages(
            None,
            orphan_filter="all",
            page_size=DATABASE_REPORT_PAGE_SIZE,
        ):
            rows.extend(_customer_directory_row(customer) for customer in page)

        customer_count = self.query.count_customers(None, orphan_filter="all")
        return DatabaseReportBundle(
            excel_bytes=create_customer_directory_excel(rows),
            csv_bytes=create_customer_directory_csv(rows),
            filename_stem="customer_directory",
            scope="customer_directory",
            customer_count=customer_count,
        )

    def estimate_report_size(self, report_key: str, *, search_term: str | None = None, days: int = 30) -> int:
        if report_key in {"full_policy_database", "search_results_all"}:
            return self.query.count_policies(_clean_search_term(search_term))
        if report_key == "portfolio_summary":
            return self.query.count_policies(None)
        if report_key == "expiring_policies":
            return self.query.count_expiring_policies(days=days)
        if report_key == "customer_directory":
            return self.query.count_customers(None, orphan_filter="all")
        return 0

    def build_report(
        self,
        report_key: str,
        *,
        search_term: str | None = None,
        days: int = 30,
    ) -> DatabaseReportBundle:
        if report_key == "full_policy_database":
            return self.build_policy_database_report(term=None)
        if report_key == "search_results_all":
            return self.build_policy_database_report(term=search_term)
        if report_key == "portfolio_summary":
            return self.build_portfolio_summary_report()
        if report_key == "expiring_policies":
            return self.build_expiring_policies_report(days=days)
        if report_key == "customer_directory":
            return self.build_customer_directory_report()
        raise ValueError(f"Unknown report key: {report_key}")

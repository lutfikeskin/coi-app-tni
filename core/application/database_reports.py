"""Whole-database report generation for the Database page."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from core.application.policy_export import build_policy_export_entries
from core.application.policy_lifecycle import resolve_policy_status
from core.application.policy_query import PolicyQueryService
from core.application.portfolio import PortfolioService
from core.audit import AuditActor
from core.constants import DATABASE_REPORT_PAGE_SIZE
from core.database import AdditionalInterest, Customer, Policy
from utils.exporter import (
    create_additional_interests_csv,
    create_additional_interests_excel,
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
class AdditionalInterestReportFilters:
    name: str | None = None
    interest_type: str | None = None

    def normalized(self) -> "AdditionalInterestReportFilters":
        return AdditionalInterestReportFilters(
            name=_clean_search_term(self.name),
            interest_type=_clean_search_term(self.interest_type),
        )


@dataclass(frozen=True)
class DatabaseReportBundle:
    excel_bytes: bytes
    csv_bytes: bytes
    filename_stem: str
    scope: str
    policy_count: int = 0
    customer_count: int = 0
    additional_interest_count: int = 0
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


def _additional_interest_row(interest: AdditionalInterest) -> dict:
    policy = interest.policy
    return {
        "policy_number": policy.policy_number,
        "insured_name": policy.insured_name,
        "interest_name": interest.name,
        "interest_type": interest.interest_type,
        "interest_address": interest.address,
        "effective_date": str(policy.effective_date) if policy.effective_date else "",
        "expiration_date": str(policy.expiration_date) if policy.expiration_date else "",
        "status": resolve_policy_status(policy),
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

    def build_expiring_policies_report(self, *, days: int) -> DatabaseReportBundle:
        today = date.today()
        policies = self.query.get_expiring_policies(days=days)
        rows = [_expiring_policy_row(policy, today=today) for policy in policies]
        return DatabaseReportBundle(
            excel_bytes=create_expiring_policies_excel(rows),
            csv_bytes=create_expiring_policies_csv(rows),
            filename_stem=f"expiring_policies_{days}d",
            scope=f"expiring_{days}d",
            policy_count=len(rows),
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

    def _additional_interest_query(self, filters: AdditionalInterestReportFilters):
        normalized = filters.normalized()
        query = (
            self.session.query(AdditionalInterest)
            .join(AdditionalInterest.policy)
            .options(joinedload(AdditionalInterest.policy))
        )
        if normalized.name:
            pattern = PolicyQueryService._literal_policy_search_pattern(normalized.name)
            query = query.filter(
                AdditionalInterest.name.ilike(pattern, escape="\\")
            )
        if normalized.interest_type:
            query = query.filter(
                func.lower(AdditionalInterest.interest_type)
                == normalized.interest_type.casefold()
            )
        return query

    def count_additional_interests(
        self,
        filters: AdditionalInterestReportFilters,
    ) -> int:
        return self._additional_interest_query(filters).count()

    def build_additional_interests_report(
        self,
        *,
        filters: AdditionalInterestReportFilters,
    ) -> DatabaseReportBundle:
        rows: list[dict] = []
        last_id = 0
        while True:
            page = (
                self._additional_interest_query(filters)
                .filter(AdditionalInterest.id > last_id)
                .order_by(AdditionalInterest.id.asc())
                .limit(DATABASE_REPORT_PAGE_SIZE)
                .all()
            )
            if not page:
                break
            rows.extend(_additional_interest_row(interest) for interest in page)
            last_id = page[-1].id

        return DatabaseReportBundle(
            excel_bytes=create_additional_interests_excel(rows),
            csv_bytes=create_additional_interests_csv(rows),
            filename_stem="additional_interests",
            scope="additional_interests",
            additional_interest_count=len(rows),
        )

    def estimate_report_size(
        self,
        report_key: str,
        *,
        search_term: str | None = None,
        days: int = 30,
        additional_interest_name: str | None = None,
        additional_interest_type: str | None = None,
    ) -> int:
        if report_key in {"full_policy_database", "search_results_all"}:
            return self.query.count_policies(_clean_search_term(search_term))
        if report_key == "portfolio_summary":
            return self.query.count_policies(None)
        if report_key == "expiring_policies":
            return len(self.query.get_expiring_policies(days=days))
        if report_key == "customer_directory":
            return self.query.count_customers(None, orphan_filter="all")
        if report_key == "additional_interests":
            return self.count_additional_interests(
                AdditionalInterestReportFilters(
                    name=additional_interest_name,
                    interest_type=additional_interest_type,
                )
            )
        return 0

    def build_report(
        self,
        report_key: str,
        *,
        search_term: str | None = None,
        days: int = 30,
        additional_interest_name: str | None = None,
        additional_interest_type: str | None = None,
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
        if report_key == "additional_interests":
            return self.build_additional_interests_report(
                filters=AdditionalInterestReportFilters(
                    name=additional_interest_name,
                    interest_type=additional_interest_type,
                )
            )
        raise ValueError(f"Unknown report key: {report_key}")

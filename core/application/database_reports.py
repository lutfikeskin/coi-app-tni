"""Whole-database report generation for the Database page."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload, selectinload

from core import business_time
from core.application.document_issuances import DOCUMENT_KIND_CERTIFICATE
from core.application.dto.reports import (
    AdditionalInterestsReportEstimate,
    AdditionalInterestsReportRequest,
    CertificateIssuancesReportRequest,
    CustomerDirectoryReportEstimate,
    CustomerDirectoryReportRequest,
    CustomerDirectoryReportRow,
    DatabaseReportFile,
    ExpiringPoliciesReportRequest,
    ExpiringPolicyReportRow,
    FullPolicyDatabaseReportEstimate,
    FullPolicyDatabaseReportRequest,
    PreparedCustomerDirectoryReport,
    PreparedExpiringPoliciesReport,
    PreparedFullPolicyDatabaseReport,
    PreparedSearchResultsReport,
    ReportEstimate,
    ReportPreview,
    SearchResultsReportEstimate,
    SearchResultsReportRequest,
)
from core.application.policy_export import build_policy_export_entries
from core.application.policy_lifecycle import resolve_policy_status
from core.application.policy_query import PolicyQueryService
from core.application.portfolio import PortfolioService
from core.audit import AuditActor
from core.constants import DATABASE_REPORT_PAGE_SIZE
from core.database import AdditionalInterest, Customer, DocumentIssuance, Policy
from utils.exporter import (
    create_additional_interests_csv,
    create_additional_interests_excel,
    create_certificate_issuances_csv,
    create_certificate_issuances_excel,
    create_customer_directory_csv,
    create_customer_directory_excel,
    create_excel_report,
    create_expiring_policies_csv,
    create_expiring_policies_excel,
    create_policy_csv_bundle,
    create_portfolio_summary_csv,
    create_portfolio_summary_excel,
)

SELECTED_POLICIES_EXPORT_LIMIT = 100


@dataclass(frozen=True)
class AdditionalInterestReportFilters:
    name: str | None = None
    interest_type: str | None = None

    def normalized(self) -> AdditionalInterestReportFilters:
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
    created_at = (
        business_time.format_datetime(customer.created_at, "%Y-%m-%d %H:%M", label=False)
        if customer.created_at
        else ""
    )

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
        return export_data, self.query.count_database_policies(cleaned_term)

    def prepare_full_policy_database_report(self) -> PreparedFullPolicyDatabaseReport:
        export_data, policy_count = self._collect_policy_export_data(None)
        return PreparedFullPolicyDatabaseReport(
            export_entries=tuple(export_data),
            policy_count=policy_count,
        )

    def estimate_full_policy_database_report(
        self, *, row_limit: int
    ) -> FullPolicyDatabaseReportEstimate:
        if row_limit < 1:
            raise ValueError("row_limit must be at least 1")
        return FullPolicyDatabaseReportEstimate(
            row_count=self.query.count_database_policies(None),
            row_limit=row_limit,
        )

    @staticmethod
    def render_full_policy_database_file(
        prepared: PreparedFullPolicyDatabaseReport,
        request: FullPolicyDatabaseReportRequest,
    ) -> DatabaseReportFile:
        export_data = list(prepared.export_entries)
        if request.report_format == "csv":
            content = create_policy_csv_bundle(export_data)
            filename = "insurance_database_full.zip"
            media_type = "application/zip"
        else:
            content = create_excel_report(export_data)
            filename = "insurance_database_full.xlsx"
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return DatabaseReportFile(
            content=content,
            filename=filename,
            media_type=media_type,
            report_format=request.report_format,
            scope="full_policy_database",
            policy_count=prepared.policy_count,
        )

    def prepare_search_results_report(self, search_term: str) -> PreparedSearchResultsReport:
        request = SearchResultsReportRequest(search_term=search_term, report_format="xlsx")
        export_data, policy_count = self._collect_policy_export_data(request.search_term)
        return PreparedSearchResultsReport(
            search_term=request.search_term,
            export_entries=tuple(export_data),
            policy_count=policy_count,
        )

    def estimate_search_results_report(
        self, *, search_term: str, row_limit: int
    ) -> SearchResultsReportEstimate:
        if row_limit < 1:
            raise ValueError("row_limit must be at least 1")
        request = SearchResultsReportRequest(search_term=search_term, report_format="xlsx")
        return SearchResultsReportEstimate(
            search_term=request.search_term,
            row_count=self.query.count_database_policies(request.search_term),
            row_limit=row_limit,
        )

    @staticmethod
    def render_search_results_file(
        prepared: PreparedSearchResultsReport,
        request: SearchResultsReportRequest,
    ) -> DatabaseReportFile:
        if prepared.search_term != request.search_term:
            raise ValueError("Prepared search term does not match the download request.")
        export_data = list(prepared.export_entries)
        if request.report_format == "csv":
            content = create_policy_csv_bundle(export_data)
            filename = "insurance_search_results.zip"
            media_type = "application/zip"
        else:
            content = create_excel_report(export_data)
            filename = "insurance_search_results.xlsx"
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return DatabaseReportFile(
            content=content,
            filename=filename,
            media_type=media_type,
            report_format=request.report_format,
            scope="search_results_all",
            policy_count=prepared.policy_count,
        )

    def build_policy_database_report(self, *, term: str | None = None) -> DatabaseReportBundle:
        cleaned_term = _clean_search_term(term)
        if cleaned_term is None:
            prepared = self.prepare_full_policy_database_report()
            export_data = list(prepared.export_entries)
            policy_count = prepared.policy_count
            scope = "full_policy_database"
            filename_stem = "insurance_database_full"
        else:
            prepared = self.prepare_search_results_report(cleaned_term)
            export_data = list(prepared.export_entries)
            policy_count = prepared.policy_count
            scope = "search_results_all"
            filename_stem = "insurance_search_results"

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

    def _expiring_policies(self, days: int, carrier: str | None = None) -> list[Policy]:
        policies = self.query.get_expiring_policies(days=days)
        needle = (carrier or "").strip().casefold()
        if not needle:
            return policies
        return [policy for policy in policies if needle in (policy.carrier_name or "").casefold()]

    def count_expiring_policies(self, days: int, carrier: str | None = None) -> int:
        if not (carrier or "").strip():
            return self.query.count_expiring_policies(days)
        return len(self._expiring_policies(days, carrier))

    def prepare_expiring_policies_report(
        self,
        *,
        days: int,
        carrier: str | None = None,
    ) -> PreparedExpiringPoliciesReport:
        request = ExpiringPoliciesReportRequest(days=days, carrier=carrier or "")
        today = business_time.today()
        rows = []
        for policy in self._expiring_policies(request.days, request.carrier):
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
        prepared = self.prepare_customer_directory_report()
        rows = [row.as_dict() for row in prepared.rows]
        return DatabaseReportBundle(
            excel_bytes=create_customer_directory_excel(rows),
            csv_bytes=create_customer_directory_csv(rows),
            filename_stem="customer_directory",
            scope="customer_directory",
            customer_count=prepared.row_count,
        )

    def prepare_customer_directory_report(self) -> PreparedCustomerDirectoryReport:
        rows: list[CustomerDirectoryReportRow] = []
        for page in self.query.iter_customer_pages(
            None,
            orphan_filter="all",
            page_size=DATABASE_REPORT_PAGE_SIZE,
        ):
            for customer in page:
                raw = _customer_directory_row(customer)
                rows.append(
                    CustomerDirectoryReportRow(
                        full_name=str(raw["full_name"] or ""),
                        business_entities=str(raw["business_entities"] or ""),
                        total_policies=int(raw["total_policies"] or 0),
                        active_policies=int(raw["active_policies"] or 0),
                        expired_policies=int(raw["expired_policies"] or 0),
                        canceled_policies=int(raw["canceled_policies"] or 0),
                        replaced_policies=int(raw["replaced_policies"] or 0),
                        created_at=str(raw["created_at"] or ""),
                    )
                )
        return PreparedCustomerDirectoryReport(rows=tuple(rows))

    def estimate_customer_directory_report(
        self, *, row_limit: int
    ) -> CustomerDirectoryReportEstimate:
        if row_limit < 1:
            raise ValueError("row_limit must be at least 1")
        return CustomerDirectoryReportEstimate(
            row_count=self.query.count_customers(None, orphan_filter="all"),
            row_limit=row_limit,
        )

    @staticmethod
    def render_customer_directory_file(
        prepared: PreparedCustomerDirectoryReport,
        request: CustomerDirectoryReportRequest,
    ) -> DatabaseReportFile:
        rows = [row.as_dict() for row in prepared.rows]
        if request.report_format == "csv":
            content = create_customer_directory_csv(rows)
            filename = "customer_directory.csv"
            media_type = "text/csv; charset=utf-8"
        else:
            content = create_customer_directory_excel(rows)
            filename = "customer_directory.xlsx"
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return DatabaseReportFile(
            content=content,
            filename=filename,
            media_type=media_type,
            report_format=request.report_format,
            scope="customer_directory",
            policy_count=prepared.row_count,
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
            query = query.filter(AdditionalInterest.name.ilike(pattern, escape="\\"))
        if normalized.interest_type:
            query = query.filter(
                func.lower(AdditionalInterest.interest_type) == normalized.interest_type.casefold()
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

    def estimate_additional_interests_report(
        self,
        *,
        name: str | None = None,
        interest_type: str | None = None,
        row_limit: int,
    ) -> AdditionalInterestsReportEstimate:
        if row_limit < 1:
            raise ValueError("row_limit must be at least 1")
        filters = AdditionalInterestReportFilters(
            name=name,
            interest_type=interest_type,
        ).normalized()
        return AdditionalInterestsReportEstimate(
            name=filters.name or "",
            interest_type=filters.interest_type or "",
            row_count=self.count_additional_interests(filters),
            row_limit=row_limit,
        )

    def build_additional_interests_file(
        self,
        request: AdditionalInterestsReportRequest,
    ) -> DatabaseReportFile:
        bundle = self.build_additional_interests_report(
            filters=AdditionalInterestReportFilters(
                name=request.name or None,
                interest_type=request.interest_type or None,
            )
        )
        if request.report_format == "csv":
            content = bundle.csv_bytes
            filename = f"{bundle.filename_stem}.csv"
            media_type = "text/csv; charset=utf-8"
        else:
            content = bundle.excel_bytes
            filename = f"{bundle.filename_stem}.xlsx"
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return DatabaseReportFile(
            content=content,
            filename=filename,
            media_type=media_type,
            report_format=request.report_format,
            scope=bundle.scope,
            policy_count=bundle.additional_interest_count,
        )

    def _certificate_issuance_query(self, request: CertificateIssuancesReportRequest):
        # issued_at is naive UTC; the request's days are Eastern calendar days.
        return (
            self.session.query(DocumentIssuance, Policy.policy_number, Policy.insured_name)
            .outerjoin(Policy, Policy.id == DocumentIssuance.policy_id)
            .filter(
                DocumentIssuance.document_kind == DOCUMENT_KIND_CERTIFICATE,
                DocumentIssuance.issued_at >= business_time.start_of_day_utc(request.start),
                DocumentIssuance.issued_at
                < business_time.start_of_day_utc(request.end + timedelta(days=1)),
            )
        )

    def count_certificate_issuances(self, request: CertificateIssuancesReportRequest) -> int:
        return self._certificate_issuance_query(request).count()

    def build_certificate_issuances_file(
        self,
        request: CertificateIssuancesReportRequest,
    ) -> DatabaseReportFile:
        rows = [
            {
                "issued_at": business_time.format_datetime(
                    issuance.issued_at, "%Y-%m-%d %H:%M", label=False
                ),
                "policy_number": policy_number or "",
                "insured_name": insured_name or "",
                "holder_name": issuance.holder_name,
                "holder_address": issuance.holder_address or "",
                "interest_type": issuance.interest_type or "",
                "delivery_channel": issuance.delivery_channel,
                "issued_by": issuance.actor_email or "",
            }
            for issuance, policy_number, insured_name in self._certificate_issuance_query(request)
            .order_by(DocumentIssuance.issued_at.asc(), DocumentIssuance.id.asc())
            .all()
        ]
        stem = f"certificates_issued_{request.date_from}_{request.date_to}"
        if request.report_format == "csv":
            content = create_certificate_issuances_csv(rows)
            filename = f"{stem}.csv"
            media_type = "text/csv; charset=utf-8"
        else:
            content = create_certificate_issuances_excel(rows)
            filename = f"{stem}.xlsx"
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return DatabaseReportFile(
            content=content,
            filename=filename,
            media_type=media_type,
            report_format=request.report_format,
            scope="certificate_issuances",
            policy_count=len(rows),
        )

    def build_selected_policies_file(
        self,
        policy_ids: tuple[int, ...],
    ) -> DatabaseReportFile:
        """Export an operator-selected set of policies as one Excel workbook."""
        unique_ids = tuple(dict.fromkeys(policy_ids))
        if not unique_ids:
            raise ValueError("Select at least one policy to export.")
        if len(unique_ids) > SELECTED_POLICIES_EXPORT_LIMIT:
            raise ValueError(f"Select at most {SELECTED_POLICIES_EXPORT_LIMIT} policies to export.")
        policies = (
            self.session.query(Policy)
            .filter(Policy.id.in_(unique_ids))
            .options(
                selectinload(Policy.vehicles),
                selectinload(Policy.drivers),
                selectinload(Policy.coverages),
                selectinload(Policy.additional_interests),
            )
            .order_by(Policy.policy_number.asc(), Policy.id.asc())
            .all()
        )
        if len(policies) != len(unique_ids):
            raise ValueError(
                "Some selected policies no longer exist. Refresh the list and select again."
            )
        return DatabaseReportFile(
            content=create_excel_report(build_policy_export_entries(policies)),
            filename="policies_selected.xlsx",
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            report_format="xlsx",
            scope="selected_policies",
            policy_count=len(policies),
        )

    def preview_expiring_policies(self, *, days: int, limit: int) -> ReportPreview:
        request = ExpiringPoliciesReportRequest(days=days)
        today = business_time.today()
        policies = self.query.get_expiring_policies(days=request.days, limit=limit)
        rows = []
        for policy in policies:
            row = _expiring_policy_row(policy, today=today)
            rows.append(
                (
                    str(row["policy_number"] or ""),
                    str(row["insured_name"] or ""),
                    str(row["carrier_name"] or ""),
                    str(row["expiration_date"] or ""),
                    str(row["days_remaining"]),
                )
            )
        return ReportPreview(
            columns=("Policy", "Insured", "Carrier", "Expiration", "Days left"),
            rows=tuple(rows),
        )

    def preview_additional_interests(
        self,
        *,
        name: str | None,
        interest_type: str | None,
        limit: int,
    ) -> ReportPreview:
        interests = (
            self._additional_interest_query(
                AdditionalInterestReportFilters(name=name, interest_type=interest_type)
            )
            .order_by(AdditionalInterest.id.asc())
            .limit(limit)
            .all()
        )
        rows = []
        for interest in interests:
            row = _additional_interest_row(interest)
            rows.append(
                (
                    str(row["policy_number"] or ""),
                    str(row["insured_name"] or ""),
                    str(row["interest_name"] or ""),
                    str(row["interest_type"] or ""),
                    str(row["status"] or "").replace("_", " ").title(),
                )
            )
        return ReportPreview(
            columns=("Policy", "Insured", "Interest", "Type", "Status"),
            rows=tuple(rows),
        )

    def preview_customer_directory(self, *, limit: int) -> ReportPreview:
        customers = self.query.search_customers(None, orphan_filter="all", limit=limit, eager=True)
        rows = []
        for customer in customers:
            row = _customer_directory_row(customer)
            rows.append(
                (
                    str(row["full_name"] or ""),
                    str(row["business_entities"] or ""),
                    str(row["total_policies"]),
                    str(row["active_policies"]),
                )
            )
        return ReportPreview(
            columns=("Customer", "Business entities", "Policies", "Active"),
            rows=tuple(rows),
        )

    def preview_policies(self, *, search_term: str | None, limit: int) -> ReportPreview:
        policies = self.query.search_database_policies(_clean_search_term(search_term), limit=limit)
        rows = tuple(
            (
                str(policy.policy_number or ""),
                str(policy.insured_name or policy.business_name or ""),
                str(policy.policy_type or "").replace("_", " ").title(),
                str(policy.carrier_name or policy.underwriter_name or ""),
                resolve_policy_status(policy).replace("_", " ").title(),
                str(policy.expiration_date or ""),
            )
            for policy in policies
        )
        return ReportPreview(
            columns=("Policy", "Insured", "Type", "Carrier", "Status", "Expiration"),
            rows=rows,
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
            return self.query.count_database_policies(_clean_search_term(search_term))
        if report_key == "portfolio_summary":
            return self.query.count_database_policies(None)
        if report_key == "expiring_policies":
            return self.query.count_expiring_policies(days=days)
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

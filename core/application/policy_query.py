"""Read-only policy and customer query service."""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterator
from datetime import date, timedelta

from google import genai
from google.genai import types
from sqlalchemy import case, func, or_, text
from sqlalchemy.orm import Session, selectinload

from core.application.dto.common import PageResult
from core.application.dto.customers import (
    CustomerDetail,
    CustomerEntitySummary,
    CustomerPolicySummary,
    CustomerSearchQuery,
    CustomerSummary,
    PartyAliasSummary,
)
from core.application.dto.policies import (
    AdditionalInterestSummary,
    AssignmentCandidate,
    CoverageSummary,
    CustomerAssignmentContext,
    DriverSummary,
    PolicyDeletionImpact,
    PolicyDetail,
    PolicyHistoryChange,
    PolicyHistoryEntry,
    PolicySearchQuery,
    PolicySummary,
    VehicleSummary,
)
from core.application.policy_factory import normalize_policy_data
from core.collection_compare import policy_collection_payload
from core.application.policy_lifecycle import resolve_policy_status
from core.application.policy_normalization import SQL_SCHEMA_CONTEXT
from core.application.policy_service_support import (
    RELATIONSHIP_CANDIDATE_LIMIT,
    RELATIONSHIP_SCORE_THRESHOLD,
    score_policy_relationship,
    preview_orphan_customer_cleanup,
)
from core.application.usage_service import UsageService
from core.audit import AuditActor
from core.database import (
    Account,
    AccountPartyRole,
    AdditionalInterest,
    COIEmailOperation,
    Coverage,
    Customer,
    CustomerEntity,
    Document,
    Driver,
    ExternalPremiumSnapshot,
    ExtractionRun,
    Party,
    PartyAlias,
    Policy,
    PolicyEndorsement,
    PolicyRelationship,
    Vehicle,
)
from core.duplicate_detection import DuplicateDetectionService
from core.history_model import PolicyHistory
from core.history_service import HistoryService
from utils.naic_utils import normalize_policy_naic_fields


_BITRIX_HISTORY_SOURCES = frozenset({"bitrix_premium_import"})
_BITRIX_HISTORY_EVENTS = frozenset({"bitrix_premium_import"})
_PREMIUM_ONLY_HISTORY_FIELDS = frozenset(
    {"premium", "premium_amount", "premium_currency", "premium_source"}
)


class PolicyQueryService:
    """Read-only policy and customer queries for UI/API callers."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor

    def get_dashboard_metrics(self):
        total_policies = self.session.query(Policy).count()
        total_vehicles = self.session.query(Vehicle).count()

        all_premiums = self.session.query(Policy.premium).all()
        total_premium = 0.0
        for (p_str,) in all_premiums:
            if p_str:
                try:
                    clean_val = re.sub(r"[^\d.]", "", p_str)
                    if clean_val:
                        total_premium += float(clean_val)
                except ValueError:
                    pass

        return total_policies, total_vehicles, total_premium

    def get_recent_policies(self, limit=10):
        return (
            self.session.query(Policy)
            .order_by(Policy.updated_at.desc(), Policy.id.desc())
            .limit(limit)
            .all()
        )

    @staticmethod
    def _literal_policy_search_pattern(term: str) -> str:
        escaped = str(term).strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return f"%{escaped}%"

    @classmethod
    def _core_policy_term_clauses(cls, pattern: str):
        return (
            Policy.policy_number.ilike(pattern, escape="\\"),
            Policy.insured_name.ilike(pattern, escape="\\"),
            Policy.vehicles.any(Vehicle.vin.ilike(pattern, escape="\\")),
            Policy.additional_interests.any(
                or_(
                    AdditionalInterest.name.ilike(pattern, escape="\\"),
                    AdditionalInterest.interest_type.ilike(pattern, escape="\\"),
                )
            ),
        )

    def _policy_search_query(self, term: str | None = None):
        q = self.session.query(Policy)
        if term and str(term).strip():
            pattern = self._literal_policy_search_pattern(term)
            q = q.filter(or_(*self._core_policy_term_clauses(pattern)))
        return q

    def search_policies(
        self,
        term: str | None = None,
        *,
        limit: int = 100,
        offset: int = 0,
        eager: bool = False,
    ):
        q = self._policy_search_query(term)
        if eager:
            q = q.options(
                selectinload(Policy.vehicles),
                selectinload(Policy.drivers),
                selectinload(Policy.coverages),
                selectinload(Policy.additional_interests),
            )
        return (
            q.order_by(Policy.updated_at.desc(), Policy.id.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

    def iter_policy_search_pages(
        self,
        term: str | None,
        *,
        page_size: int,
    ) -> Iterator[list[Policy]]:
        total = self.count_policies(term)
        if total <= 0 or page_size <= 0:
            return
        for offset in range(0, total, page_size):
            page = self.search_policies(
                term,
                limit=page_size,
                offset=offset,
                eager=True,
            )
            if not page:
                break
            yield page

    def count_policies(self, term: str | None = None) -> int:
        return self._policy_search_query(term).count()

    @staticmethod
    def _policy_status_expression():
        today = date.today()
        policy_status = func.lower(
            func.replace(func.replace(func.coalesce(Policy.policy_status, ""), "-", "_"), " ", "_")
        )
        legacy_status = func.lower(
            func.replace(func.replace(func.coalesce(Policy.status, ""), "-", "_"), " ", "_")
        )
        explicit = ("canceled", "cancelled", "expired", "future", "lapsed", "non_renewed", "nonrenewed", "replaced", "rescinded")
        return case(
            (policy_status.in_(explicit), case((policy_status == "cancelled", "canceled"), (policy_status == "nonrenewed", "non_renewed"), else_=policy_status)),
            (legacy_status.in_(explicit), case((legacy_status == "cancelled", "canceled"), (legacy_status == "nonrenewed", "non_renewed"), else_=legacy_status)),
            (Policy.effective_date > today, "future"),
            (Policy.expiration_date < today, "expired"),
            else_="active",
        )

    def count_policies_by_status(self, status: str) -> int:
        return (
            self.session.query(Policy)
            .filter(self._policy_status_expression() == status)
            .count()
        )

    def count_needs_customer_assignment(self) -> int:
        """Count policies with no persisted servicing Customer.

        A null foreign key is the only signal used here. Names, drivers, VINs,
        addresses, and extracted suggestions are not identity proof.
        """
        return self.session.query(Policy).filter(Policy.customer_id.is_(None)).count()

    def list_needs_customer_assignment(
        self, query: PolicySearchQuery
    ) -> PageResult[PolicySummary]:
        """Return detached policies structurally known to lack a Customer."""
        policies = (
            self.session.query(Policy)
            .filter(Policy.customer_id.is_(None))
            .order_by(Policy.updated_at.desc(), Policy.id.desc())
        )
        total = policies.count()
        page_items = (
            policies.offset((query.page - 1) * query.page_size)
            .limit(query.page_size)
            .all()
        )
        return PageResult(
            items=tuple(
                PolicySummary(
                    id=int(policy.id),
                    policy_number=str(policy.policy_number or ""),
                    insured_name=str(policy.insured_name or policy.business_name or "Unknown insured"),
                    carrier_name=str(policy.carrier_name) if policy.carrier_name else None,
                    underwriter_name=str(policy.underwriter_name) if policy.underwriter_name else None,
                    policy_type=str(policy.policy_type) if policy.policy_type else None,
                    effective_date=policy.effective_date,
                    expiration_date=policy.expiration_date,
                    status=resolve_policy_status(policy),
                    updated_at=policy.updated_at,
                )
                for policy in page_items
            ),
            page=query.page,
            page_size=query.page_size,
            total_items=total,
        )

    def get_customer_assignment_context(
        self, policy_id: int, *, tenant_id: int
    ) -> CustomerAssignmentContext | None:
        """Return detached assignment facts only for trusted account tenant."""
        policy = (
            self.session.query(Policy)
            .options(selectinload(Policy.account))
            .filter(Policy.id == policy_id)
            .one_or_none()
        )
        if policy is None:
            return None
        account = policy.account
        if account is not None and int(account.tenant_id) != int(tenant_id):
            return None
        return CustomerAssignmentContext(
            policy_id=int(policy.id),
            version=int(policy.version),
            policy_number=str(policy.policy_number or ""),
            named_insured=str(policy.insured_name or policy.business_name or "Unknown insured"),
            account_id=int(account.id) if account is not None else None,
            account_display_name=str(account.display_name) if account is not None else None,
            customer_id=int(policy.customer_id) if policy.customer_id is not None else None,
        )

    def search_assignment_customer_candidates(
        self,
        term: str,
        *,
        tenant_id: int,
        limit: int = 10,
    ) -> tuple[AssignmentCandidate, ...]:
        """Suggest active person Customers by name; selection remains ID-only."""
        clean = (term or "").strip()
        if not clean or limit < 1:
            return ()
        pattern = f"%{clean}%"
        rows = (
            self.session.query(Customer)
            .join(Party, Customer.party_id == Party.id)
            .filter(
                Party.party_type == "person",
                Party.status == "active",
                Party.tenant_id == tenant_id,
                or_(
                    Customer.full_name.ilike(pattern, escape="\\"),
                    Party.legal_name.ilike(pattern, escape="\\"),
                    Party.display_name.ilike(pattern, escape="\\"),
                ),
            )
            .order_by(Customer.full_name.asc(), Customer.id.asc())
            .limit(min(limit, 25))
            .all()
        )
        return tuple(
            AssignmentCandidate(
                id=int(customer.id),
                label=str(customer.full_name or customer.party.display_name or "Person"),
                secondary=f"Customer #{customer.id}",
            )
            for customer in rows
        )

    def search_assignment_account_candidates(
        self,
        term: str,
        *,
        tenant_id: int,
        limit: int = 10,
    ) -> tuple[AssignmentCandidate, ...]:
        """Suggest active commercial accounts with an organization named insured."""
        clean = (term or "").strip()
        if not clean or limit < 1:
            return ()
        pattern = f"%{clean}%"
        rows = (
            self.session.query(Account)
            .join(AccountPartyRole, AccountPartyRole.account_id == Account.id)
            .join(Party, Party.id == AccountPartyRole.party_id)
            .filter(
                Account.status == "active",
                Account.account_type == "commercial",
                Account.tenant_id == tenant_id,
                AccountPartyRole.tenant_id == tenant_id,
                AccountPartyRole.role_code == "named_insured",
                AccountPartyRole.ended_at.is_(None),
                Party.party_type == "organization",
                Party.status == "active",
                Party.tenant_id == tenant_id,
                or_(
                    Account.display_name.ilike(pattern, escape="\\"),
                    Party.legal_name.ilike(pattern, escape="\\"),
                    Party.display_name.ilike(pattern, escape="\\"),
                ),
            )
            .order_by(Account.display_name.asc(), Account.id.asc())
            .limit(min(limit, 25))
            .all()
        )
        return tuple(
            AssignmentCandidate(
                id=int(account.id),
                label=str(account.display_name or "Commercial account"),
                secondary=f"Account #{account.id}",
            )
            for account in rows
        )

    def list_policy_summaries(self, query: PolicySearchQuery) -> PageResult[PolicySummary]:
        q = self.session.query(Policy)
        search_term = str(query.query or "").strip()
        if search_term:
            pattern = self._literal_policy_search_pattern(search_term)
            q = q.filter(
                or_(
                    *self._core_policy_term_clauses(pattern),
                    Policy.business_name.ilike(pattern, escape="\\"),
                    Policy.carrier_name.ilike(pattern, escape="\\"),
                    Policy.underwriter_name.ilike(pattern, escape="\\"),
                    Policy.customer.has(Customer.full_name.ilike(pattern, escape="\\")),
                )
            )
        status_expression = self._policy_status_expression()
        if query.status:
            q = q.filter(status_expression == query.status)
        total = q.count()
        if query.sort == "policy_number_asc":
            q = q.order_by(Policy.policy_number.asc(), Policy.id.asc())
        elif query.sort == "insured_name_asc":
            q = q.order_by(Policy.insured_name.asc(), Policy.id.asc())
        elif query.sort == "expiration_asc":
            q = q.order_by(Policy.expiration_date.is_(None), Policy.expiration_date.asc(), Policy.id.asc())
        else:
            q = q.order_by(Policy.updated_at.desc(), Policy.id.desc())
        if search_term:
            q = q.options(selectinload(Policy.additional_interests))
        policies = q.offset((query.page - 1) * query.page_size).limit(query.page_size).all()
        needle = search_term.casefold()
        return PageResult(
            items=tuple(
                PolicySummary(
                    id=int(policy.id),
                    policy_number=str(policy.policy_number or ""),
                    insured_name=str(policy.insured_name or policy.business_name or "Unknown insured"),
                    carrier_name=str(policy.carrier_name) if policy.carrier_name else None,
                    underwriter_name=str(policy.underwriter_name) if policy.underwriter_name else None,
                    policy_type=str(policy.policy_type) if policy.policy_type else None,
                    effective_date=policy.effective_date,
                    expiration_date=policy.expiration_date,
                    status=resolve_policy_status(policy),
                    updated_at=policy.updated_at,
                    matched_interest_names=self._matched_interest_names(policy, needle),
                    matched_interest_types=self._matched_interest_types(policy, needle),
                )
                for policy in policies
            ),
            page=query.page,
            page_size=query.page_size,
            total_items=total,
        )

    @staticmethod
    def _matched_interest_rows(policy: Policy, needle: str) -> list:
        if not needle:
            return []
        matched = []
        for interest in getattr(policy, "additional_interests", None) or ():
            name = str(getattr(interest, "name", "") or "")
            interest_type = str(getattr(interest, "interest_type", "") or "")
            if needle in name.casefold() or needle in interest_type.casefold():
                matched.append(interest)
        return matched

    @classmethod
    def _matched_interest_names(cls, policy: Policy, needle: str) -> str:
        return "; ".join(
            str(interest.name)
            for interest in cls._matched_interest_rows(policy, needle)
            if str(getattr(interest, "name", "") or "").strip()
        )

    @classmethod
    def _matched_interest_types(cls, policy: Policy, needle: str) -> str:
        return "; ".join(
            str(interest.interest_type)
            for interest in cls._matched_interest_rows(policy, needle)
            if str(getattr(interest, "interest_type", "") or "").strip()
        )

    def get_policy_detail_dto(self, policy_id: int) -> PolicyDetail | None:
        policy = (
            self.session.query(Policy)
            .options(
                selectinload(Policy.vehicles),
                selectinload(Policy.drivers),
                selectinload(Policy.coverages),
                selectinload(Policy.additional_interests),
            )
            .filter(Policy.id == policy_id)
            .one_or_none()
        )
        if policy is None:
            return None
        address = ", ".join(
            part
            for part in (
                str(policy.insured_address or "").strip(),
                str(policy.insured_city or "").strip(),
                " ".join(
                    part
                    for part in (
                        str(policy.insured_state_code or "").strip(),
                        str(policy.insured_zip or "").strip(),
                    )
                    if part
                ),
            )
            if part
        )
        return PolicyDetail(
            id=int(policy.id),
            version=int(policy.version),
            policy_number=str(policy.policy_number or ""),
            insured_name=str(policy.insured_name or "Unknown insured"),
            business_name=str(policy.business_name) if policy.business_name else None,
            carrier_name=str(policy.carrier_name) if policy.carrier_name else None,
            underwriter_name=str(policy.underwriter_name) if policy.underwriter_name else None,
            naic_number=str(policy.naic_number) if policy.naic_number else None,
            policy_type=str(policy.policy_type) if policy.policy_type else None,
            status=resolve_policy_status(policy),
            effective_date=policy.effective_date,
            expiration_date=policy.expiration_date,
            premium=str(policy.premium) if policy.premium else None,
            address=address,
            coverages=tuple(
                CoverageSummary(
                    name=str(coverage.type or coverage.coverage_code or "Coverage"),
                    code=str(coverage.coverage_code) if coverage.coverage_code else None,
                    per_person=coverage.per_person,
                    per_accident=coverage.per_accident,
                    per_occurrence=coverage.per_occurrence,
                    combined_single_limit=coverage.combined_single_limit,
                    aggregate=coverage.aggregate,
                    deductible=coverage.deductible,
                    descriptor=str(coverage.limit_descriptor) if coverage.limit_descriptor else None,
                    family=str(coverage.family) if coverage.family else None,
                    vehicle_vin=(
                        str(coverage.vehicle.vin)
                        if coverage.vehicle is not None and coverage.vehicle.vin
                        else None
                    ),
                )
                for coverage in policy.coverages
            ),
            vehicles=tuple(
                VehicleSummary(
                    year=vehicle.year,
                    make=str(vehicle.make) if vehicle.make else None,
                    model=str(vehicle.model) if vehicle.model else None,
                    vin=str(vehicle.vin) if vehicle.vin else None,
                    vehicle_type=str(vehicle.vehicle_type) if vehicle.vehicle_type else None,
                    gvw=vehicle.gvw,
                    chassis=str(vehicle.chassis) if vehicle.chassis else None,
                    body=str(vehicle.body) if vehicle.body else None,
                )
                for vehicle in policy.vehicles
            ),
            drivers=tuple(
                DriverSummary(
                    full_name=str(driver.full_name or "Unnamed driver"),
                    is_excluded=bool(driver.is_excluded),
                    license_number=(
                        str(driver.license_number) if driver.license_number else None
                    ),
                )
                for driver in policy.drivers
            ),
            financial_responsibility_name=(
                str(policy.financial_responsibility_name)
                if policy.financial_responsibility_name
                else None
            ),
            insured_address=str(policy.insured_address) if policy.insured_address else None,
            insured_city=str(policy.insured_city) if policy.insured_city else None,
            insured_state_code=(
                str(policy.insured_state_code) if policy.insured_state_code else None
            ),
            insured_zip=str(policy.insured_zip) if policy.insured_zip else None,
            additional_interests=tuple(
                AdditionalInterestSummary(
                    name=str(interest.name or "Unnamed interest"),
                    address=str(interest.address) if interest.address else None,
                    interest_type=(
                        str(interest.interest_type) if interest.interest_type else None
                    ),
                )
                for interest in policy.additional_interests
            ),
        )

    def get_policy_deletion_impact(self, policy_id: int) -> PolicyDeletionImpact | None:
        policy = self.session.get(Policy, policy_id)
        if policy is None:
            return None
        cleanup = preview_orphan_customer_cleanup(
            self.session,
            policy.customer_id,
            excluding_policy_id=policy_id,
        )
        relationships = self.session.query(PolicyRelationship).filter(
            or_(
                PolicyRelationship.policy_id == policy_id,
                PolicyRelationship.related_policy_id == policy_id,
            )
        ).count()
        return PolicyDeletionImpact(
            policy_id=policy_id,
            version=int(policy.version),
            policy_number=str(policy.policy_number),
            vehicles=self.session.query(Vehicle).filter_by(policy_id=policy_id).count(),
            drivers=self.session.query(Driver).filter_by(policy_id=policy_id).count(),
            coverages=self.session.query(Coverage).filter_by(policy_id=policy_id).count(),
            additional_interests=self.session.query(AdditionalInterest).filter_by(policy_id=policy_id).count(),
            history_entries=self.session.query(PolicyHistory).filter_by(policy_id=policy_id).count(),
            endorsements=self.session.query(PolicyEndorsement).filter_by(parent_policy_id=policy_id).count(),
            relationships=relationships,
            premium_snapshots=self.session.query(ExternalPremiumSnapshot).filter_by(policy_id=policy_id).count(),
            documents=self.session.query(Document).filter_by(policy_id=policy_id).count(),
            extraction_runs=self.session.query(ExtractionRun).filter_by(policy_id=policy_id).count(),
            coi_email_operations=self.session.query(COIEmailOperation).filter_by(policy_id=policy_id).count(),
            inbound_replacements=self.session.query(Policy).filter(Policy.replaced_by_policy_id == policy_id).count(),
            customer_cleanup_reason=str(cleanup.get("reason") or "unknown"),
        )

    def list_policy_history(
        self,
        policy_id: int,
        *,
        page: int = 1,
        page_size: int = 25,
    ) -> PageResult[PolicyHistoryEntry] | None:
        if page < 1:
            raise ValueError("page must be at least 1")
        if page_size < 1 or page_size > 100:
            raise ValueError("page_size must be between 1 and 100")
        if self.session.get(Policy, policy_id) is None:
            return None
        query = self.session.query(PolicyHistory).filter(PolicyHistory.policy_id == policy_id)
        total = query.count()
        rows = (
            query.order_by(PolicyHistory.timestamp.desc(), PolicyHistory.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        entries = []
        for row in rows:
            changes = []
            for item in row.changes if isinstance(row.changes, list) else []:
                if not isinstance(item, dict):
                    continue
                changes.append(
                    PolicyHistoryChange(
                        field=str(item.get("field") or "Unknown field"),
                        old_value=item.get("old_value"),
                        new_value=item.get("new_value"),
                    )
                )
            source = str(row.source) if row.source else None
            event_type = str(row.event_type or "UPDATE")
            change_fields = {change.field.casefold() for change in changes}
            is_bitrix_premium_only = bool(change_fields) and change_fields.issubset(
                _PREMIUM_ONLY_HISTORY_FIELDS
            ) and (
                (source or "").casefold() in _BITRIX_HISTORY_SOURCES
                or event_type.casefold() in _BITRIX_HISTORY_EVENTS
            )
            entries.append(
                PolicyHistoryEntry(
                    id=int(row.id),
                    timestamp=row.timestamp,
                    source=source,
                    event_type=event_type,
                    policy_version=int(row.policy_version or 1),
                    changes=tuple(changes),
                    display_kind=(
                        "bitrix_premium_sync"
                        if is_bitrix_premium_only
                        else "material_change"
                    ),
                )
            )
        return PageResult(
            items=tuple(entries),
            page=page,
            page_size=page_size,
            total_items=total,
        )

    def _customer_dto_query(self, query: CustomerSearchQuery):
        q = self.session.query(Customer)
        if query.query:
            pattern = self._literal_policy_search_pattern(query.query)
            q = q.filter(
                or_(
                    Customer.full_name.ilike(pattern, escape="\\"),
                    Customer.entities.any(CustomerEntity.entity_name.ilike(pattern, escape="\\")),
                    Customer.account.has(Account.display_name.ilike(pattern, escape="\\")),
                    Customer.party.has(
                        or_(
                            Party.legal_name.ilike(pattern, escape="\\"),
                            Party.display_name.ilike(pattern, escape="\\"),
                            Party.aliases.any(PartyAlias.alias_text.ilike(pattern, escape="\\")),
                        )
                    ),
                )
            )
        if query.filter == "active":
            q = q.filter(Customer.policies.any())
        elif query.filter == "orphans":
            q = q.filter(~Customer.policies.any())
        return q

    def list_customer_summaries(
        self,
        query: CustomerSearchQuery,
    ) -> PageResult[CustomerSummary]:
        q = self._customer_dto_query(query)
        total = q.count()
        rows = (
            q.options(
                selectinload(Customer.policies),
                selectinload(Customer.entities),
                selectinload(Customer.account),
                selectinload(Customer.party),
            )
            .order_by(func.lower(Customer.full_name), Customer.id)
            .offset((query.page - 1) * query.page_size)
            .limit(query.page_size)
            .all()
        )
        items = []
        for customer in rows:
            policy_statuses = [resolve_policy_status(policy) for policy in customer.policies]
            alternate_names = tuple(
                entity.entity_name
                for entity in sorted(
                    customer.entities,
                    key=lambda entity: (
                        not bool(entity.is_primary),
                        str(entity.entity_name or "").lower(),
                        int(entity.id),
                    ),
                )
            )
            party_name = None
            if customer.party is not None:
                party_name = str(customer.party.display_name or customer.party.legal_name or "") or None
            items.append(
                CustomerSummary(
                    id=int(customer.id),
                    full_name=str(customer.full_name or "Unknown customer"),
                    primary_email=str(customer.primary_email) if customer.primary_email else None,
                    primary_phone=str(customer.primary_phone) if customer.primary_phone else None,
                    needs_real_name_entry=bool(customer.needs_real_name_entry),
                    account_name=(
                        str(customer.account.display_name) if customer.account is not None else None
                    ),
                    party_name=party_name,
                    policy_count=len(customer.policies),
                    active_policy_count=sum(status == "active" for status in policy_statuses),
                    is_orphan=not customer.policies,
                    alternate_names=alternate_names,
                )
            )
        return PageResult(
            items=tuple(items),
            page=query.page,
            page_size=query.page_size,
            total_items=total,
        )

    def get_customer_detail_dto(self, customer_id: int) -> CustomerDetail | None:
        customer = (
            self.session.query(Customer)
            .options(
                selectinload(Customer.policies),
                selectinload(Customer.entities),
                selectinload(Customer.account),
                selectinload(Customer.party).selectinload(Party.aliases),
            )
            .filter(Customer.id == customer_id)
            .one_or_none()
        )
        if customer is None:
            return None
        entities = tuple(
            CustomerEntitySummary(
                id=int(entity.id),
                name=str(entity.entity_name),
                entity_type=str(entity.entity_type) if entity.entity_type else None,
                is_primary=bool(entity.is_primary),
                source=str(entity.source) if entity.source else None,
            )
            for entity in sorted(
                customer.entities,
                key=lambda entity: (
                    not bool(entity.is_primary),
                    str(entity.entity_name or "").lower(),
                    int(entity.id),
                ),
            )
        )
        aliases = tuple(
            PartyAliasSummary(
                id=int(alias.id),
                text=str(alias.alias_text),
                alias_type=str(alias.alias_type),
                is_primary=bool(alias.is_primary),
            )
            for alias in sorted(
                customer.party.aliases if customer.party is not None else (),
                key=lambda alias: (str(alias.alias_text or "").lower(), int(alias.id)),
            )
        )
        policies = tuple(
            CustomerPolicySummary(
                id=int(policy.id),
                policy_number=str(policy.policy_number or "Unknown policy"),
                policy_type=str(policy.policy_type) if policy.policy_type else None,
                carrier_name=str(policy.carrier_name) if policy.carrier_name else None,
                effective_date=policy.effective_date,
                expiration_date=policy.expiration_date,
                status=resolve_policy_status(policy),
            )
            for policy in sorted(
                customer.policies,
                key=lambda policy: (
                    policy.effective_date or date.min,
                    int(policy.id),
                ),
                reverse=True,
            )
        )
        party_name = None
        if customer.party is not None:
            party_name = str(customer.party.display_name or customer.party.legal_name or "") or None
        return CustomerDetail(
            id=int(customer.id),
            full_name=str(customer.full_name or "Unknown customer"),
            primary_email=str(customer.primary_email) if customer.primary_email else None,
            primary_phone=str(customer.primary_phone) if customer.primary_phone else None,
            needs_real_name_entry=bool(customer.needs_real_name_entry),
            version=int(customer.version or 1),
            created_at=customer.created_at,
            account_name=(str(customer.account.display_name) if customer.account is not None else None),
            account_type=(str(customer.account.account_type) if customer.account is not None else None),
            account_status=(str(customer.account.status) if customer.account is not None else None),
            party_name=party_name,
            party_type=(str(customer.party.party_type) if customer.party is not None else None),
            party_status=(str(customer.party.status) if customer.party is not None else None),
            entities=entities,
            aliases=aliases,
            policies=policies,
            is_orphan=not policies,
        )

    def _customer_query(self, term: str | None = None, *, orphan_filter: str = "active"):
        q = self.session.query(Customer)
        if term and str(term).strip():
            t = f"%{str(term).strip()}%"
            q = q.filter(
                or_(
                    Customer.full_name.ilike(t),
                    Customer.entities.any(CustomerEntity.entity_name.ilike(t)),
                    Customer.account.has(Account.display_name.ilike(t)),
                    Customer.party.has(
                        or_(
                            Party.legal_name.ilike(t),
                            Party.display_name.ilike(t),
                            Party.aliases.any(PartyAlias.alias_text.ilike(t)),
                        )
                    ),
                )
            )
        if orphan_filter == "active":
            q = q.filter(Customer.policies.any())
        elif orphan_filter == "orphans":
            q = q.filter(~Customer.policies.any())
        return q

    def search_customers(
        self,
        term: str | None = None,
        *,
        orphan_filter: str = "active",
        limit: int = 25,
        offset: int = 0,
        eager: bool = False,
    ):
        q = self._customer_query(term, orphan_filter=orphan_filter)
        if eager:
            q = q.options(
                selectinload(Customer.policies),
                selectinload(Customer.entities),
                selectinload(Customer.account),
                selectinload(Customer.party).selectinload(Party.aliases),
            )
        return (
            q.order_by(Customer.full_name)
            .offset(offset)
            .limit(limit)
            .all()
        )

    def iter_customer_pages(
        self,
        term: str | None,
        *,
        orphan_filter: str = "all",
        page_size: int,
    ) -> Iterator[list[Customer]]:
        total = self.count_customers(term, orphan_filter=orphan_filter)
        if total <= 0 or page_size <= 0:
            return
        for offset in range(0, total, page_size):
            page = self.search_customers(
                term,
                orphan_filter=orphan_filter,
                limit=page_size,
                offset=offset,
                eager=True,
            )
            if not page:
                break
            yield page

    def count_customers(self, term: str | None = None, *, orphan_filter: str = "active") -> int:
        return self._customer_query(term, orphan_filter=orphan_filter).count()

    def get_all_policies(self):
        return self.search_policies(None, limit=10000, offset=0)

    def get_policy_by_number(self, policy_number):
        return DuplicateDetectionService(self.session).find_policy_by_normalized_number(policy_number)

    def get_policy_by_id(self, policy_id):
        return self.session.get(Policy, policy_id)

    def get_policy_for_edit(self, policy_id: int):
        return (
            self.session.query(Policy)
            .options(
                selectinload(Policy.vehicles),
                selectinload(Policy.drivers),
                selectinload(Policy.coverages),
                selectinload(Policy.additional_interests),
                selectinload(Policy.history),
            )
            .filter(Policy.id == policy_id)
            .one_or_none()
        )

    def get_policy(self, policy_id):
        """Alias for get_policy_by_id used by database views."""
        return self.get_policy_by_id(policy_id)

    def get_policy_relationships(self, policy_id: int):
        return (
            self.session.query(PolicyRelationship)
            .filter(
                or_(
                    PolicyRelationship.policy_id == policy_id,
                    PolicyRelationship.related_policy_id == policy_id,
                )
            )
            .all()
        )

    def _expiring_policies_query(self, days: int):
        today = date.today()
        cutoff = today + timedelta(days=days)
        return self.session.query(Policy).filter(
            Policy.expiration_date.isnot(None),
            Policy.expiration_date >= today,
            Policy.expiration_date <= cutoff,
            self._policy_status_expression() == "active",
        )

    def count_expiring_policies(self, days: int = 30) -> int:
        return self._expiring_policies_query(days).count()

    def get_expiring_policies(self, days=30):
        return self._expiring_policies_query(days).order_by(
            Policy.expiration_date.asc(),
            Policy.id.asc(),
        ).all()

    def check_duplicate(self, policy_number):
        if not policy_number:
            return None
        return self.get_policy_by_number(policy_number)

    def detect_duplicate_for_extraction(self, extraction_result: dict, include_policy: bool = False) -> dict:
        return DuplicateDetectionService(self.session).analyze_payload(extraction_result).to_dict(
            include_policy=include_policy
        )

    def preview_update_from_extraction(self, existing_policy: Policy, extraction_result: dict) -> dict:
        normalized = normalize_policy_data(extraction_result)
        normalize_policy_naic_fields(normalized["policy"], existing_policy)
        is_changed, changes, collection_changes = HistoryService(self.session).preview_changes(
            existing_policy,
            normalized,
        )
        return {
            "is_changed": is_changed,
            "changes": changes,
            "collection_changes": collection_changes,
            "current_payload": policy_collection_payload(existing_policy),
        }

    def get_carrier_distribution(self):
        results = (
            self.session.query(Policy.carrier_name, func.count(Policy.id))  # pylint: disable=not-callable
            .group_by(Policy.carrier_name)
            .all()
        )
        ordered = sorted(
            ((name or "Unknown", int(count)) for name, count in results),
            key=lambda item: (-item[1], item[0].casefold()),
        )
        return dict(ordered)

    def get_expiration_timeline(self, months=6):
        today = date.today()
        start_month = today.replace(day=1)

        def month_at(offset: int) -> date:
            month_index = start_month.month - 1 + offset
            return date(start_month.year + month_index // 12, month_index % 12 + 1, 1)

        month_starts = [month_at(index) for index in range(months)]
        cutoff = month_at(months)
        expiring = (
            self.session.query(Policy.expiration_date)
            .filter(
                Policy.expiration_date != None,
                Policy.expiration_date >= today,
                Policy.expiration_date < cutoff,
            )
            .all()
        )
        monthly = {
            f"{calendar.month_abbr[month.month]} {month.year}": 0
            for month in month_starts
        }
        for (exp_date,) in expiring:
            if exp_date:
                label = f"{calendar.month_abbr[exp_date.month]} {exp_date.year}"
                if label in monthly:
                    monthly[label] += 1
        return monthly

    def find_related_policies(self, extraction_result: dict) -> list:
        p = extraction_result.get("policy", {})
        insured_name = p.get("insured_name", "")
        new_policy_number = p.get("policy_number", "")
        if not insured_name:
            return []

        candidates = []
        direct = (
            self.session.query(Policy)
            .filter(
                Policy.insured_name.ilike(f"%{insured_name}%"),
                Policy.policy_number != new_policy_number,
            )
            .all()
        )
        candidates.extend(direct)

        entity_policies = (
            self.session.query(Policy)
            .join(Customer)
            .join(CustomerEntity)
            .filter(
                CustomerEntity.entity_name.ilike(f"%{insured_name}%"),
                Policy.policy_number != new_policy_number,
            )
            .all()
        )
        candidates.extend(entity_policies)

        seen_ids = set()
        unique = []
        for candidate in candidates:
            if candidate.id in seen_ids:
                continue
            seen_ids.add(candidate.id)
            unique.append(candidate)

        scored = []
        for candidate in unique:
            rel_score, rel_type = score_policy_relationship(candidate, extraction_result)
            if rel_score >= RELATIONSHIP_SCORE_THRESHOLD:
                scored.append(
                    {
                        "policy": {
                            "id": candidate.id,
                            "policy_number": candidate.policy_number,
                            "insured_name": candidate.insured_name,
                            "policy_type": candidate.policy_type,
                            "effective_date": str(candidate.effective_date) if candidate.effective_date else None,
                            "expiration_date": str(candidate.expiration_date) if candidate.expiration_date else None,
                            "policy_status": candidate.policy_status,
                            "carrier_name": candidate.carrier_name,
                            "underwriter_name": candidate.underwriter_name,
                        },
                        "score": round(rel_score, 2),
                        "relationship_type": rel_type,
                    }
                )

        return sorted(scored, key=lambda item: item["score"], reverse=True)[:RELATIONSHIP_CANDIDATE_LIMIT]

    def ask_your_data(self, user_query, api_key):
        if not api_key:
            return None, "API Key missing."

        client = genai.Client(api_key=api_key)

        try:
            response = client.models.generate_content(
                model="gemini-3.1-flash-lite",
                contents=[
                    SQL_SCHEMA_CONTEXT,
                    f"User Question: {user_query}\nSQL:",
                ],
                config=types.GenerateContentConfig(
                    thinking_config=types.ThinkingConfig(thinking_budget=0)
                ),
            )
            usage_md = getattr(response, "usage_metadata", None)
            if usage_md:
                UsageService(self.session).log_usage(
                    model_name="gemini-3.1-flash-lite",
                    input_tokens=usage_md.prompt_token_count or 0,
                    output_tokens=usage_md.candidates_token_count or 0,
                    request_type="query_sql",
                )
            generated_sql = response.text.strip()

            generated_sql = generated_sql.replace("```sql", "").replace("```", "").strip()
            if generated_sql.endswith(";"):
                generated_sql = generated_sql[:-1].strip()

            if not generated_sql.lower().startswith("select"):
                return None, f"Safety Error: Only SELECT queries are allowed. Generated: {generated_sql}"
            if ";" in generated_sql:
                return None, f"Safety Error: Multiple statements (;) are not allowed. Generated: {generated_sql}"

            result = self.session.execute(text(generated_sql))
            columns = result.keys()
            rows = [dict(zip(columns, row)) for row in result.fetchall()]

            return rows, generated_sql

        except Exception as e:
            return None, f"Error: {e}"

"""Read-only policy and customer query service."""

from __future__ import annotations

import calendar
import json
import operator
import re
from collections.abc import Iterator, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Numeric, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session, selectinload

from core import business_time
from core.application.document_issuances import DOCUMENT_KIND_CERTIFICATE
from core.application.dto.common import PageResult
from core.application.dto.customers import (
    CustomerCertificateSummary,
    CustomerDetail,
    CustomerEntitySummary,
    CustomerPolicySummary,
    CustomerSearchQuery,
    CustomerSegmentCounts,
    CustomerSummary,
    PartyAliasSummary,
)
from core.application.dto.policies import (
    EXPIRING_SEGMENT_DAYS,
    AdditionalInterestSummary,
    AssignmentCandidate,
    AssignmentGroup,
    AssignmentReasonCounts,
    CoverageSummary,
    CustomerAssignmentContext,
    DriverSummary,
    PolicyCounts,
    PolicyDeletionImpact,
    PolicyDetail,
    PolicyFilters,
    PolicyGroupCount,
    PolicyHistoryEntry,
    PolicySearchQuery,
    PolicySegmentCounts,
    PolicySummary,
    VehicleSummary,
)
from core.application.errors import ApplicationValidationError, ConflictError, ResourceNotFoundError
from core.application.policy_factory import prepare_extraction_candidate
from core.application.policy_history_mapping import (
    is_synthetic_import_backfill,
    legacy_history_row_to_entry,
    revision_to_history_entry,
    validated_revision_paths,
)
from core.application.policy_lifecycle import resolve_policy_status
from core.application.policy_service_support import (
    RELATIONSHIP_CANDIDATE_LIMIT,
    RELATIONSHIP_SCORE_THRESHOLD,
    policy_contact_email,
    preview_orphan_customer_cleanup,
    score_policy_relationship,
    servicing_contact_summary,
)
from core.audit import AuditActor
from core.canonical_policy import (
    SNAPSHOT_VERSION,
    CanonicalPolicyError,
    canonical_snapshot_bytes,
    canonical_snapshot_hash,
    snapshot_from_dict,
)
from core.collection_compare import policy_collection_payload
from core.contact_points import normalize_email, normalize_phone
from core.database import (
    Account,
    AccountPartyRole,
    AdditionalInterest,
    COIEmailOperation,
    Coverage,
    Customer,
    CustomerEntity,
    Document,
    DocumentIssuance,
    Driver,
    ExternalPremiumSnapshot,
    ExtractionRun,
    Party,
    PartyAlias,
    PartyContactPoint,
    Policy,
    PolicyCancellationEvent,
    PolicyEndorsement,
    PolicyMaster,
    PolicyRelationship,
    PolicyRevision,
    PolicyRevisionChange,
    PolicyTerm,
    Vehicle,
)
from core.duplicate_detection import DuplicateDetectionService
from core.history_model import PolicyHistory
from core.history_service import HistoryService

_POLICY_NUMBER_SEPARATORS = ("-", " ", ".", "/", "_")
# Relationship types that make the related (older) policy a prior term of the policy.
SUCCESSOR_RELATIONSHIPS = ("renewal", "rewrite", "canceled_replaced")


class PolicyQueryService:
    """Read-only policy and customer queries for UI/API callers."""

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor

    def get_dashboard_metrics(self):
        vehicle_count = self.session.query(func.count(Vehicle.id)).scalar_subquery()
        status_expression = self._policy_status_expression()
        total_policies, total_vehicles, active_policies, needs_assignment = self.session.query(
            func.count(Policy.id),
            vehicle_count,
            func.coalesce(
                func.sum(
                    case(
                        (status_expression == "active", 1),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            and_(
                                Policy.customer_id.is_(None),
                                status_expression == "active",
                            ),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
        ).one()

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

        return (
            int(total_policies or 0),
            int(total_vehicles or 0),
            total_premium,
            int(active_policies or 0),
            int(needs_assignment or 0),
        )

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

    @staticmethod
    def _compact_policy_number(value: str) -> str:
        """Upper-case alphanumerics only, so CA-7713 and ca 7713 compare equal."""
        return "".join(ch for ch in str(value or "").upper() if ch.isalnum())

    @classmethod
    def _compact_policy_number_column(cls):
        expression = func.upper(func.coalesce(Policy.policy_number, ""))
        for separator in _POLICY_NUMBER_SEPARATORS:
            expression = func.replace(expression, separator, "")
        return expression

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
            q.order_by(Policy.updated_at.desc(), Policy.id.desc()).offset(offset).limit(limit).all()
        )

    def iter_policy_search_pages(
        self,
        term: str | None,
        *,
        page_size: int,
    ) -> Iterator[list[Policy]]:
        total = self.count_database_policies(term)
        if total <= 0 or page_size <= 0:
            return
        q = (
            self._database_policy_query(term)
            .options(
                selectinload(Policy.vehicles),
                selectinload(Policy.drivers),
                selectinload(Policy.coverages),
                selectinload(Policy.additional_interests),
            )
            .order_by(Policy.updated_at.desc(), Policy.id.desc())
        )
        for offset in range(0, total, page_size):
            page = q.offset(offset).limit(page_size).all()
            if not page:
                break
            yield page

    def count_policies(self, term: str | None = None) -> int:
        return self._policy_search_query(term).count()

    @staticmethod
    def _policy_status_expression():
        today = business_time.today()
        policy_status = func.lower(
            func.replace(func.replace(func.coalesce(Policy.policy_status, ""), "-", "_"), " ", "_")
        )
        legacy_status = func.lower(
            func.replace(func.replace(func.coalesce(Policy.status, ""), "-", "_"), " ", "_")
        )
        explicit = (
            "canceled",
            "cancelled",
            "expired",
            "future",
            "lapsed",
            "non_renewed",
            "nonrenewed",
            "replaced",
            "rescinded",
        )
        return case(
            (
                policy_status.in_(explicit),
                case(
                    (policy_status == "cancelled", "canceled"),
                    (policy_status == "nonrenewed", "non_renewed"),
                    else_=policy_status,
                ),
            ),
            (
                legacy_status.in_(explicit),
                case(
                    (legacy_status == "cancelled", "canceled"),
                    (legacy_status == "nonrenewed", "non_renewed"),
                    else_=legacy_status,
                ),
            ),
            (Policy.effective_date > today, "future"),
            (Policy.expiration_date < today, "expired"),
            else_="active",
        )

    def count_policies_by_status(self, status: str) -> int:
        return self.session.query(Policy).filter(self._policy_status_expression() == status).count()

    def count_needs_customer_assignment(self) -> int:
        """Count active policies with no persisted servicing Customer.

        A null foreign key is the only signal used here. Names, drivers, VINs,
        addresses, and extracted suggestions are not identity proof.
        Expired, canceled, and other non-active policies are excluded.
        """
        return (
            self.session.query(Policy)
            .filter(Policy.customer_id.is_(None))
            .filter(self._policy_status_expression() == "active")
            .count()
        )

    def _needs_customer_assignment_query(self, search_term: str = ""):
        return (
            self._database_policy_query(search_term)
            .filter(Policy.customer_id.is_(None))
            .filter(self._policy_status_expression() == "active")
        )

    @staticmethod
    def _has_bitrix_deal_clause():
        return and_(Policy.bitrix_deal_id.isnot(None), Policy.bitrix_deal_id != "")

    def count_needs_customer_assignment_reasons(
        self, search_term: str = ""
    ) -> AssignmentReasonCounts:
        """Count the queue by why each policy is there, for the current search term."""
        term = str(search_term or "").strip()
        reason = case((self._has_bitrix_deal_clause(), "bitrix"), else_="no_deal").label("reason")
        counts = {
            str(key): int(total)
            for key, total in self._needs_customer_assignment_query(term)
            .with_entities(reason, func.count(Policy.id))
            .group_by(reason)
            .all()
        }
        return AssignmentReasonCounts(
            all=sum(counts.values()),
            bitrix=counts.get("bitrix", 0),
            no_deal=counts.get("no_deal", 0),
        )

    def list_needs_customer_assignment(
        self, query: PolicySearchQuery, *, reason: str = ""
    ) -> PageResult[PolicySummary]:
        """Return detached active policies structurally known to lack a Customer.

        ``reason`` narrows to policies with a Bitrix deal (``bitrix``: its contact
        needs review) or without one (``no_deal``).
        """
        search_term = str(query.query or "").strip()
        policies = self._needs_customer_assignment_query(search_term)
        if reason == "bitrix":
            policies = policies.filter(self._has_bitrix_deal_clause())
        elif reason == "no_deal":
            policies = policies.filter(~self._has_bitrix_deal_clause())
        total = policies.count()
        policies = self._order_policy_list(policies, query.sort, search_term)
        page_items = (
            policies.offset((query.page - 1) * query.page_size).limit(query.page_size).all()
        )
        return PageResult(
            items=tuple(
                PolicySummary(
                    id=int(policy.id),
                    policy_number=str(policy.policy_number or ""),
                    insured_name=str(
                        policy.insured_name or policy.business_name or "Unknown insured"
                    ),
                    carrier_name=str(policy.carrier_name) if policy.carrier_name else None,
                    underwriter_name=str(policy.underwriter_name)
                    if policy.underwriter_name
                    else None,
                    policy_type=str(policy.policy_type) if policy.policy_type else None,
                    effective_date=policy.effective_date,
                    expiration_date=policy.expiration_date,
                    status=resolve_policy_status(policy),
                    updated_at=policy.updated_at,
                    bitrix_deal_id=str(policy.bitrix_deal_id or ""),
                )
                for policy in page_items
            ),
            page=query.page,
            page_size=query.page_size,
            total_items=total,
        )

    def list_needs_customer_assignment_grouped(self) -> tuple[AssignmentGroup, ...]:
        """Group active unassigned policies by account or insured name.

        Only groups with two or more policies are returned: a group exists to
        assign several policies at once, and a one-policy group would repeat
        the queue's own row.
        """
        policies = (
            self.session.query(Policy)
            .outerjoin(Account, Policy.account_id == Account.id)
            .filter(Policy.customer_id.is_(None))
            .filter(self._policy_status_expression() == "active")
            .order_by(Policy.account_id.desc(), Policy.insured_name, Policy.id)
            .all()
        )
        groups: dict[str, list[Policy]] = {}
        group_meta: dict[str, tuple[str, int | None]] = {}
        for policy in policies:
            if policy.account_id is not None:
                key = f"account:{policy.account_id}"
                display = (
                    policy.account.display_name
                    if policy.account is not None
                    else str(policy.insured_name or "Unknown")
                )
                group_meta[key] = (display, int(policy.account_id))
            else:
                normalized = (policy.insured_name or "Unknown insured").strip().upper()
                key = f"name:{normalized}"
                group_meta[key] = (
                    str(policy.insured_name or "Unknown insured"),
                    None,
                )
            groups.setdefault(key, []).append(policy)

        result = []
        for key, group_policies in groups.items():
            if len(group_policies) < 2:
                continue
            display_name, account_id = group_meta[key]
            result.append(
                AssignmentGroup(
                    group_key=key,
                    display_name=display_name,
                    account_id=account_id,
                    policy_count=len(group_policies),
                    policies=tuple(
                        PolicySummary(
                            id=int(p.id),
                            policy_number=str(p.policy_number or ""),
                            insured_name=str(
                                p.insured_name or p.business_name or "Unknown insured"
                            ),
                            carrier_name=str(p.carrier_name) if p.carrier_name else None,
                            underwriter_name=str(p.underwriter_name)
                            if p.underwriter_name
                            else None,
                            policy_type=str(p.policy_type) if p.policy_type else None,
                            effective_date=p.effective_date,
                            expiration_date=p.expiration_date,
                            status=resolve_policy_status(p),
                            updated_at=p.updated_at,
                        )
                        for p in group_policies
                    ),
                )
            )
        result.sort(key=lambda g: (-g.policy_count, g.display_name))
        return tuple(result)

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

    def _database_policy_query(self, term: str | None = None):
        """Database page search; the list, report estimates and exports share it."""
        q = self.session.query(Policy)
        search_term = str(term or "").strip()
        if search_term:
            q = q.filter(self.database_policy_search_clause(search_term))
        return q

    @classmethod
    def database_policy_search_clause(cls, search_term: str):
        """The Database search over one policy row, for queries that select Policy.

        ``policy_search_matches`` names the fields this matched on a loaded row;
        keep the two in step.
        """
        pattern = cls._literal_policy_search_pattern(search_term)
        code = search_term.strip().upper()
        return or_(
            *cls._core_policy_term_clauses(pattern),
            Policy.business_name.ilike(pattern, escape="\\"),
            Policy.carrier_name.ilike(pattern, escape="\\"),
            Policy.underwriter_name.ilike(pattern, escape="\\"),
            Policy.customer.has(Customer.full_name.ilike(pattern, escape="\\")),
            Policy.customer.has(Customer.primary_email.ilike(pattern, escape="\\")),
            Policy.bitrix_contact_email.ilike(pattern, escape="\\"),
            Policy.bitrix_sales_manager_name.ilike(pattern, escape="\\"),
            Policy.bitrix_responsible_agent_name.ilike(pattern, escape="\\"),
            Policy.drivers.any(Driver.full_name.ilike(pattern, escape="\\")),
            Policy.insured_address.ilike(pattern, escape="\\"),
            Policy.insured_city.ilike(pattern, escape="\\"),
            Policy.insured_zip.ilike(pattern, escape="\\"),
            # A state matches whole ("TX"), so a short search is not every state.
            func.upper(func.trim(Policy.insured_state_code)) == code,
            func.upper(func.trim(Policy.state)) == code,
            *cls._compact_policy_number_clauses(search_term),
            *cls._contact_point_clauses(search_term),
        )

    @classmethod
    def policy_search_matches(
        cls, policy: Policy, search_term: str, contact_customer_ids: frozenset[int] = frozenset()
    ) -> tuple[str, ...]:
        """The fields of a loaded policy that ``database_policy_search_clause`` matched.

        Case is folded in Python, which can differ from the database's ILIKE on
        rare non-ASCII text. ``contact_customer_ids`` comes from
        ``contact_point_customer_ids``.
        """
        needle = search_term.strip().casefold()
        if not needle:
            return ()

        def found(value) -> bool:
            return needle in str(value or "").casefold()

        customer = policy.customer
        compact = cls._compact_policy_number(search_term)
        code = search_term.strip().upper()
        checks = (
            (
                "policy_number",
                found(policy.policy_number)
                or (
                    len(compact) >= 3
                    and compact in cls._compact_policy_number(policy.policy_number or "")
                ),
            ),
            ("insured_name", found(policy.insured_name)),
            ("business_name", found(policy.business_name)),
            ("carrier_name", found(policy.carrier_name)),
            ("underwriter_name", found(policy.underwriter_name)),
            ("vin", any(found(vehicle.vin) for vehicle in policy.vehicles)),
            ("driver_name", any(found(driver.full_name) for driver in policy.drivers)),
            (
                "additional_interest",
                any(
                    found(item.name) or found(item.interest_type)
                    for item in policy.additional_interests
                ),
            ),
            ("customer_name", customer is not None and found(customer.full_name)),
            ("customer_email", customer is not None and found(customer.primary_email)),
            (
                "customer_contact_point",
                policy.customer_id is not None and policy.customer_id in contact_customer_ids,
            ),
            ("contact_email", found(policy.bitrix_contact_email)),
            ("sales_manager", found(policy.bitrix_sales_manager_name)),
            ("responsible_agent", found(policy.bitrix_responsible_agent_name)),
            ("insured_address", found(policy.insured_address)),
            ("insured_city", found(policy.insured_city)),
            ("insured_state", str(policy.insured_state_code or "").strip().upper() == code),
            ("insured_zip", found(policy.insured_zip)),
            ("policy_state", str(policy.state or "").strip().upper() == code),
        )
        return tuple(name for name, matched in checks if matched)

    def contact_point_customer_ids(self, search_term: str) -> frozenset[int]:
        """Customers with an active phone or email contact point equal to the search."""
        customer_ids = self._contact_point_customer_ids_select(search_term)
        if customer_ids is None:
            return frozenset()
        return frozenset(int(row[0]) for row in self.session.execute(customer_ids))

    def contact_point_customer_ids_many(
        self, search_terms: list[str] | tuple[str, ...]
    ) -> dict[str, frozenset[int]]:
        """Batch contact-point lookup for several search terms in at most one query."""
        term_keys: dict[str, list[tuple[str, str]]] = {}
        all_keys: set[tuple[str, str]] = set()
        for term in search_terms:
            wanted = [
                (k, v)
                for k, v in (
                    ("email", normalize_email(term)),
                    ("phone", normalize_phone(term) if "@" not in term else None),
                )
                if v
            ]
            if wanted:
                term_keys[term] = wanted
                all_keys.update(wanted)
        if not all_keys:
            return {}
        cond = or_(
            *(
                and_(PartyContactPoint.kind == k, PartyContactPoint.normalized_value == v)
                for k, v in sorted(all_keys)
            )
        )
        rows = self.session.execute(
            select(Customer.id, PartyContactPoint.kind, PartyContactPoint.normalized_value)
            .join(PartyContactPoint, PartyContactPoint.party_id == Customer.party_id)
            .where(PartyContactPoint.ended_at.is_(None), cond)
        ).all()
        by_key: dict[tuple[str, str], set[int]] = {}
        for cid, kind, val in rows:
            by_key.setdefault((str(kind), str(val)), set()).add(int(cid))
        return {
            t: frozenset(cid for k in ks for cid in by_key.get(k, ()))
            for t, ks in term_keys.items()
        }

    @staticmethod
    def _contact_point_customer_ids_select(search_term: str):
        wanted = [
            (kind, value)
            for kind, value in (
                ("email", normalize_email(search_term)),
                ("phone", normalize_phone(search_term) if "@" not in search_term else None),
            )
            if value
        ]
        if not wanted:
            return None
        return (
            select(Customer.id)
            .join(PartyContactPoint, PartyContactPoint.party_id == Customer.party_id)
            .where(
                PartyContactPoint.ended_at.is_(None),
                or_(
                    *(
                        and_(
                            PartyContactPoint.kind == kind,
                            PartyContactPoint.normalized_value == value,
                        )
                        for kind, value in wanted
                    )
                ),
            )
        )

    @classmethod
    def _contact_point_clauses(cls, search_term: str) -> tuple:
        """Match servicing customers by an exact phone or email contact point."""
        customer_ids = cls._contact_point_customer_ids_select(search_term)
        if customer_ids is None:
            return ()
        return (Policy.customer_id.in_(customer_ids),)

    @classmethod
    def _compact_policy_number_clauses(cls, search_term: str) -> tuple:
        """Match policy numbers regardless of dashes, spaces, dots or slashes."""
        compact = cls._compact_policy_number(search_term)
        if len(compact) < 3:
            return ()
        return (cls._compact_policy_number_column().contains(compact, autoescape=True),)

    @classmethod
    def _relevance_rank(cls, search_term: str):
        """0 = exact policy number, rising to 5 = matched only on another field."""
        compact = cls._compact_policy_number(search_term)
        number = cls._compact_policy_number_column()
        insured = func.lower(func.coalesce(Policy.insured_name, ""))
        needle = search_term.strip().lower()
        whens = []
        if compact:
            whens += [
                (number == compact, 0),
                (number.startswith(compact, autoescape=True), 1),
                (number.contains(compact, autoescape=True), 2),
            ]
        whens += [
            (insured.startswith(needle, autoescape=True), 3),
            (insured.contains(needle, autoescape=True), 4),
        ]
        return case(*whens, else_=5)

    def count_database_policies(self, term: str | None = None) -> int:
        return self._database_policy_query(term).count()

    def search_database_policies(self, term: str | None = None, *, limit: int) -> list[Policy]:
        return (
            self._database_policy_query(term)
            .order_by(Policy.updated_at.desc(), Policy.id.desc())
            .limit(limit)
            .all()
        )

    def _policy_segment_clause(self, segment: str):
        status_expression = self._policy_status_expression()
        if segment == "expiring":
            today = business_time.today()
            return and_(
                status_expression == "active",
                Policy.expiration_date >= today,
                Policy.expiration_date <= today + timedelta(days=EXPIRING_SEGMENT_DAYS),
            )
        if segment == "inactive":
            return status_expression.notin_(("active", "future"))
        return status_expression == segment

    def count_policy_segments(self, search_term: str = "") -> PolicySegmentCounts:
        """Count list segments for the current search term in one grouped query."""
        term = str(search_term or "").strip()
        status_expression = self._policy_status_expression().label("segment_status")
        by_status: dict[str, int] = {}
        grouped = (
            self._database_policy_query(term)
            .with_entities(status_expression, func.count(Policy.id))
            .group_by(status_expression)
            .all()
        )
        for status, count in grouped:
            by_status[str(status)] = int(count)
        expiring = (
            self._database_policy_query(term)
            .filter(self._policy_segment_clause("expiring"))
            .count()
        )
        total = sum(by_status.values())
        active = by_status.get("active", 0)
        future = by_status.get("future", 0)
        return PolicySegmentCounts(
            all=total,
            active=active,
            expiring=expiring,
            future=future,
            inactive=total - active - future,
            canceled=by_status.get("canceled", 0),
        )

    def _order_policy_list(self, q, sort: str, search_term: str):
        """Apply a POLICY_SORTS order to a query over Policy."""
        sort_field, _, direction = sort.rpartition("_")
        descending = direction == "desc"

        def ordered(column):
            return column.desc() if descending else column.asc()

        tie_break = Policy.id.desc() if descending else Policy.id.asc()
        # While searching, a recency order would bury the best match behind newer
        # partial matches, so the default ranks by relevance; a chosen sort still wins.
        if search_term and sort == "relevance":
            return q.order_by(
                self._relevance_rank(search_term),
                Policy.updated_at.desc(),
                Policy.id.desc(),
            )
        if sort_field == "updated":
            return q.order_by(ordered(Policy.updated_at), tie_break)
        if sort_field == "policy_number":
            return q.order_by(ordered(Policy.policy_number), tie_break)
        if sort_field == "insured_name":
            return q.order_by(ordered(Policy.insured_name), tie_break)
        if sort_field == "carrier":
            return q.order_by(
                ordered(func.coalesce(Policy.carrier_name, Policy.underwriter_name, "")),
                tie_break,
            )
        if sort_field == "expiration":
            return q.order_by(
                Policy.expiration_date.is_(None), ordered(Policy.expiration_date), tie_break
            )
        if sort_field == "effective":
            return q.order_by(
                Policy.effective_date.is_(None), ordered(Policy.effective_date), tie_break
            )
        if sort_field == "created":
            return q.order_by(Policy.created_at.is_(None), ordered(Policy.created_at), tie_break)
        if sort_field == "servicing":
            return q.outerjoin(Policy.customer).order_by(
                Customer.full_name.is_(None), ordered(Customer.full_name), tie_break
            )
        if sort_field == "premium":
            amount = self._sortable_premium_amount()
            return q.order_by(amount.is_(None), ordered(amount), tie_break)
        return q.order_by(Policy.updated_at.desc(), Policy.id.desc())

    def _sortable_premium_amount(self):
        """The stored USD premium amount as a number, or NULL.

        Older policies have premium text but no stored amount, and a stored
        amount the parser could not read may not be numeric. PostgreSQL rejects
        casting such text, so only numeric-looking values are cast there;
        SQLite's cast never fails. Other currencies are left out.
        """
        amount = Policy.premium_amount
        if self.session.get_bind().dialect.name == "postgresql":
            numeric = amount.op("~")(r"^[0-9]+(\.[0-9]+)?$")
        else:
            # The same shape without regex: digits with at most one inner dot.
            numeric = and_(
                amount.op("GLOB")("[0-9]*"),
                ~amount.op("GLOB")("*[^0-9.]*"),
                ~amount.op("GLOB")("*."),
                func.length(amount) - func.length(func.replace(amount, ".", "")) <= 1,
            )
        usable = and_(func.coalesce(Policy.premium_currency, "USD") == "USD", numeric)
        return case((usable, cast(amount, Numeric(14, 2))), else_=None)

    @staticmethod
    def _policy_type_expression():
        """The recorded policy type, lower-cased and trimmed; '' when not recorded."""
        return func.lower(func.trim(func.coalesce(Policy.policy_type, "")))

    @staticmethod
    def _policy_state_expression():
        """The insured address state, else the policy's recorded state, upper-cased; or NULL."""
        insured = func.upper(func.trim(func.coalesce(Policy.insured_state_code, "")))
        recorded = func.upper(func.trim(func.coalesce(Policy.state, "")))
        return case((insured != "", insured), (recorded != "", recorded), else_=None)

    def _month_expression(self, column):
        """``YYYY-MM`` of a date column, or NULL."""
        if self.session.get_bind().dialect.name == "postgresql":
            return func.to_char(column, "YYYY-MM")
        return func.strftime("%Y-%m", column)

    @staticmethod
    def _latest_cancellation_column(column, tenant_id: int):
        """``column`` of the policy's latest canceled or reinstated event."""
        return (
            select(column)
            .where(
                PolicyCancellationEvent.tenant_id == tenant_id,
                PolicyCancellationEvent.policy_id == Policy.id,
                PolicyCancellationEvent.event_type.in_(("canceled", "reinstated")),
            )
            .order_by(PolicyCancellationEvent.created_at.desc(), PolicyCancellationEvent.id.desc())
            .limit(1)
            .correlate(Policy)
            .scalar_subquery()
        )

    def _policy_filter_clauses(self, filters: PolicyFilters) -> list:
        clauses = []
        for value, column in (
            (filters.carrier, Policy.carrier_name),
            (filters.responsible_agent, Policy.bitrix_responsible_agent_name),
            (filters.sales_manager, Policy.bitrix_sales_manager_name),
        ):
            if value.strip():
                pattern = self._literal_policy_search_pattern(value)
                clauses.append(column.ilike(pattern, escape="\\"))
        policy_type = filters.policy_type.strip().lower()
        if policy_type == "unknown":
            clauses.append(self._policy_type_expression().in_(("", "unknown")))
        elif policy_type:
            clauses.append(self._policy_type_expression() == policy_type)
        if filters.state.strip():
            clauses.append(self._policy_state_expression() == filters.state.strip().upper())
        if filters.customer_id is not None:
            clauses.append(Policy.customer_id == filters.customer_id)
        for column, start, end in (
            (Policy.effective_date, filters.effective_from, filters.effective_to),
            (Policy.expiration_date, filters.expiration_from, filters.expiration_to),
        ):
            if start is not None:
                clauses.append(column >= start)
            if end is not None:
                clauses.append(column <= end)
        # created_at is naive UTC; the range is whole US Eastern days.
        if filters.created_from is not None:
            clauses.append(
                Policy.created_at >= business_time.start_of_day_utc(filters.created_from)
            )
        if filters.created_to is not None:
            next_day = filters.created_to + timedelta(days=1)
            clauses.append(Policy.created_at < business_time.start_of_day_utc(next_day))
        if filters.canceled_from is not None or filters.canceled_to is not None:
            tenant_id = int(filters.tenant_id)
            event_type = self._latest_cancellation_column(
                PolicyCancellationEvent.event_type, tenant_id
            )
            effective = self._latest_cancellation_column(
                PolicyCancellationEvent.effective_date, tenant_id
            )
            clauses += [self._policy_status_expression() == "canceled", event_type == "canceled"]
            if filters.canceled_from is not None:
                clauses.append(effective >= filters.canceled_from)
            if filters.canceled_to is not None:
                clauses.append(effective <= filters.canceled_to)
        return clauses

    def _filtered_policy_query(self, query: PolicySearchQuery):
        """The Database search narrowed by status and column filters."""
        q = self._database_policy_query(query.query)
        if query.status:
            q = q.filter(self._policy_segment_clause(query.status))
        clauses = self._policy_filter_clauses(query.filters)
        return q.filter(*clauses) if clauses else q

    def _policy_group_expression(self, group_by: str):
        if group_by == "status":
            return self._policy_status_expression()
        if group_by == "carrier":
            return Policy.carrier_name
        if group_by == "policy_type":
            kind = self._policy_type_expression()
            return case((kind == "", None), else_=kind)
        if group_by == "state":
            return self._policy_state_expression()
        if group_by == "responsible_agent":
            return Policy.bitrix_responsible_agent_name
        if group_by == "sales_manager":
            return Policy.bitrix_sales_manager_name
        if group_by == "effective_month":
            return self._month_expression(Policy.effective_date)
        if group_by == "expiration_month":
            return self._month_expression(Policy.expiration_date)
        raise ValueError("Unsupported policy grouping.")

    def count_policies_grouped(
        self, query: PolicySearchQuery, group_by: str | None = None
    ) -> PolicyCounts:
        """Count the filtered list, overall and per value of ``group_by``.

        Premium sums add the stored USD amount (see ``_sortable_premium_amount``);
        ``policies_with_usd_premium`` says how many policies had one. Month
        groups are in calendar order, the others largest first.
        """
        q = self._filtered_policy_query(query)
        amount = self._sortable_premium_amount()
        measures = (func.count(Policy.id), func.sum(amount), func.count(amount))

        def money(value) -> float:
            return round(float(value or 0), 2)

        total, premium, with_premium = q.with_entities(*measures).one()
        groups: tuple[PolicyGroupCount, ...] = ()
        if group_by:
            key = self._policy_group_expression(group_by).label("group_key")
            rows = q.with_entities(key, *measures).group_by(key).all()
            items = [
                PolicyGroupCount(
                    value=str(value) if value not in (None, "") else None,
                    policies=int(count),
                    premium_usd_sum=money(group_premium),
                    policies_with_usd_premium=int(group_with_premium or 0),
                )
                for value, count, group_premium, group_with_premium in rows
            ]
            if group_by.endswith("_month"):
                items.sort(key=lambda item: (item.value is None, item.value or ""))
            else:
                items.sort(key=lambda item: (-item.policies, (item.value or "").casefold()))
            groups = tuple(items)
        return PolicyCounts(
            total=int(total or 0),
            premium_usd_sum=money(premium),
            policies_with_usd_premium=int(with_premium or 0),
            groups=groups,
        )

    def count_active_vehicles(self) -> tuple[int, int]:
        """Distinct VINs on active policies, and vehicles on them without a VIN."""
        vin = func.upper(func.trim(func.coalesce(Vehicle.vin, "")))
        active = (
            self.session.query(Vehicle)
            .join(Policy, Policy.id == Vehicle.policy_id)
            .filter(self._policy_status_expression() == "active")
        )
        distinct_vins = active.filter(vin != "").with_entities(func.count(func.distinct(vin)))
        without_vin = active.filter(vin == "").count()
        return int(distinct_vins.scalar() or 0), int(without_vin)

    def count_customers_with_active_policies(self) -> int:
        return (
            self.session.query(Customer)
            .filter(Customer.policies.any(self._policy_status_expression() == "active"))
            .count()
        )

    def list_policy_summaries(self, query: PolicySearchQuery) -> PageResult[PolicySummary]:
        search_term = str(query.query or "").strip()
        q = self._filtered_policy_query(query)
        total = q.count()
        q = self._order_policy_list(q, query.sort, search_term)
        q = q.options(selectinload(Policy.customer))
        if search_term:
            q = q.options(
                selectinload(Policy.additional_interests),
                selectinload(Policy.vehicles),
                selectinload(Policy.drivers),
            )
        policies = q.offset((query.page - 1) * query.page_size).limit(query.page_size).all()
        needle = search_term.casefold()
        contact_ids = self.contact_point_customer_ids(search_term) if search_term else frozenset()
        return PageResult(
            items=tuple(
                PolicySummary(
                    id=int(policy.id),
                    policy_number=str(policy.policy_number or ""),
                    insured_name=str(
                        policy.insured_name or policy.business_name or "Unknown insured"
                    ),
                    carrier_name=str(policy.carrier_name) if policy.carrier_name else None,
                    underwriter_name=str(policy.underwriter_name)
                    if policy.underwriter_name
                    else None,
                    policy_type=str(policy.policy_type) if policy.policy_type else None,
                    effective_date=policy.effective_date,
                    expiration_date=policy.expiration_date,
                    status=resolve_policy_status(policy),
                    updated_at=policy.updated_at,
                    matched_interest_names=self._matched_interest_names(policy, needle),
                    matched_interest_types=self._matched_interest_types(policy, needle),
                    servicing_name=(
                        str(policy.customer.full_name)
                        if policy.customer is not None and policy.customer.full_name
                        else None
                    ),
                    premium=str(policy.premium).strip() if policy.premium else None,
                    customer_email=policy_contact_email(policy),
                    sales_manager=str(policy.bitrix_sales_manager_name or ""),
                    responsible_agent=str(policy.bitrix_responsible_agent_name or ""),
                    bitrix_deal_id=str(policy.bitrix_deal_id or ""),
                    customer_id=int(policy.customer_id) if policy.customer_id else None,
                    matched_on=self.policy_search_matches(policy, search_term, contact_ids),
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
        raw_extras = policy.extraction_extras
        product_extensions: dict[str, object] = {}
        if raw_extras:
            try:
                parsed_extras = json.loads(raw_extras)
                if isinstance(parsed_extras, dict) and isinstance(
                    parsed_extras.get("product_extensions"), dict
                ):
                    product_extensions = dict(parsed_extras["product_extensions"])
            except (TypeError, ValueError):
                product_extensions = {}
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
            bitrix_deal_id=str(policy.bitrix_deal_id) if policy.bitrix_deal_id else None,
            bitrix_contact_email=policy.bitrix_contact_email or None,
            bitrix_sales_manager_name=policy.bitrix_sales_manager_name or None,
            bitrix_responsible_agent_name=policy.bitrix_responsible_agent_name or None,
            bitrix_synced_at=policy.premium_synced_at,
            servicing_contact=servicing_contact_summary(policy.customer),
            product_extensions=product_extensions,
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
                    descriptor=str(coverage.limit_descriptor)
                    if coverage.limit_descriptor
                    else None,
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
                    id=int(vehicle.id) if vehicle.id is not None else None,
                )
                for vehicle in policy.vehicles
            ),
            drivers=tuple(
                DriverSummary(
                    full_name=str(driver.full_name or "Unnamed driver"),
                    is_excluded=bool(driver.is_excluded),
                    license_number=(str(driver.license_number) if driver.license_number else None),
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
                    interest_type=(str(interest.interest_type) if interest.interest_type else None),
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
        relationships = (
            self.session.query(PolicyRelationship)
            .filter(
                or_(
                    PolicyRelationship.policy_id == policy_id,
                    PolicyRelationship.related_policy_id == policy_id,
                )
            )
            .count()
        )
        return PolicyDeletionImpact(
            policy_id=policy_id,
            version=int(policy.version),
            policy_number=str(policy.policy_number),
            vehicles=self.session.query(Vehicle).filter_by(policy_id=policy_id).count(),
            drivers=self.session.query(Driver).filter_by(policy_id=policy_id).count(),
            coverages=self.session.query(Coverage).filter_by(policy_id=policy_id).count(),
            additional_interests=self.session.query(AdditionalInterest)
            .filter_by(policy_id=policy_id)
            .count(),
            history_entries=self._history_entry_count(policy_id),
            endorsements=self.session.query(PolicyEndorsement)
            .filter_by(parent_policy_id=policy_id)
            .count(),
            relationships=relationships,
            premium_snapshots=self.session.query(ExternalPremiumSnapshot)
            .filter_by(policy_id=policy_id)
            .count(),
            documents=self.session.query(Document).filter_by(policy_id=policy_id).count(),
            extraction_runs=self.session.query(ExtractionRun)
            .filter_by(policy_id=policy_id)
            .count(),
            coi_email_operations=self.session.query(COIEmailOperation)
            .filter_by(policy_id=policy_id)
            .count(),
            inbound_replacements=self.session.query(Policy)
            .filter(Policy.replaced_by_policy_id == policy_id)
            .count(),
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

        policy, term, _master = self._resolve_policy_term_for_history(policy_id)
        if policy is None:
            return None

        has_revisions = term is not None and self._term_has_revisions(
            int(term.tenant_id), int(term.id)
        )
        if not has_revisions:
            return self._list_legacy_policy_history(policy_id, page=page, page_size=page_size)

        assert term is not None
        legacy_count = (
            self.session.query(func.count(PolicyHistory.id))
            .filter(PolicyHistory.policy_id == policy_id)
            .scalar()
        )
        if int(legacy_count or 0) > 0:
            return self._list_merged_policy_history(
                policy_id,
                term,
                page=page,
                page_size=page_size,
            )
        return self._list_revision_history(term, page=page, page_size=page_size)

    @staticmethod
    def _tenant_clause(tid: int, checks):
        no_other = and_(*(~c for c in checks(operator.ne)))
        return no_other if tid == 1 else and_(no_other, or_(*checks(operator.eq)))

    @classmethod
    def policy_tenant_clause(cls, tenant_id: int):
        """SQL filter matching ``get_policy_tenant_id``: linked records match ``tenant_id``."""
        tid = int(tenant_id)
        return cls._tenant_clause(
            tid,
            lambda op: (
                Policy.account.has(op(Account.tenant_id, tid)),
                Policy.policy_term.has(op(PolicyTerm.tenant_id, tid)),
                Policy.policy_master.has(op(PolicyMaster.tenant_id, tid)),
                Policy.customer.has(Customer.account.has(op(Account.tenant_id, tid))),
            ),
        )

    @classmethod
    def customer_tenant_clause(cls, tenant_id: int):
        """SQL filter keeping customers whose linked account/party match ``tenant_id``."""
        tid = int(tenant_id)
        return cls._tenant_clause(
            tid,
            lambda op: (
                Customer.account.has(op(Account.tenant_id, tid)),
                Customer.party.has(op(Party.tenant_id, tid)),
            ),
        )

    def get_policy_tenant_id(self, policy_id: int) -> int:
        policy, term, _ = self._resolve_policy_term_for_history(policy_id)
        if policy is None:
            raise ResourceNotFoundError("That policy was not found.")
        links = (
            term,
            policy.policy_master,
            policy.account,
            policy.customer.account if policy.customer else None,
        )
        tenants = {link.tenant_id for link in links if link is not None}
        if len(tenants) > 1 or any(type(tenant) is not int or tenant < 1 for tenant in tenants):
            raise ConflictError("Policy ownership has inconsistent tenants.")
        return next(iter(tenants), 1)

    def _resolve_policy_term_for_history(
        self,
        policy_id: int,
    ) -> tuple[Policy | None, PolicyTerm | None, PolicyMaster | None]:
        """Resolve and validate the tenant boundary for policy history.

        ``Policy`` has no tenant column. A revision-backed read is authorized
        only after the complete ``Policy -> PolicyTerm -> PolicyMaster`` chain
        agrees on ownership. A policy with no term remains eligible for the
        legacy compatibility reader; a broken term chain fails closed rather
        than accidentally falling back to legacy rows.
        """

        policy = self.session.get(Policy, policy_id)
        if policy is None:
            return None, None, None
        if policy.policy_term_id is None:
            return policy, None, None

        term = (
            self.session.query(PolicyTerm)
            .filter(PolicyTerm.id == policy.policy_term_id)
            .one_or_none()
        )
        if term is None:
            raise ConflictError("policy history target policy term is missing")
        if not isinstance(term.tenant_id, int) or term.tenant_id <= 0:
            raise ConflictError("policy history target has an invalid term tenant")
        if term.policy_master_id is None:
            raise ConflictError("policy history target policy master is missing")

        master = (
            self.session.query(PolicyMaster)
            .filter(PolicyMaster.id == term.policy_master_id)
            .one_or_none()
        )
        if master is None:
            raise ConflictError("policy history target policy master is missing")
        if not isinstance(master.tenant_id, int) or master.tenant_id <= 0:
            raise ConflictError("policy history target has an invalid master tenant")
        if int(term.tenant_id) != int(master.tenant_id):
            raise ApplicationValidationError(
                "policy term tenant does not match the policy master tenant"
            )
        if policy.policy_master_id is None or int(policy.policy_master_id) != int(master.id):
            raise ApplicationValidationError("policy is not linked to the resolved policy master")

        return policy, term, master

    def _history_entry_count(self, policy_id: int) -> int:
        policy, term, _ = self._resolve_policy_term_for_history(policy_id)
        if policy is None:
            return 0
        has_revisions = term is not None and self._term_has_revisions(
            int(term.tenant_id), int(term.id)
        )
        if not has_revisions:
            return self.session.query(PolicyHistory).filter_by(policy_id=policy_id).count()
        assert term is not None
        legacy_count = (
            self.session.query(func.count(PolicyHistory.id))
            .filter(PolicyHistory.policy_id == policy_id)
            .scalar()
        )
        legacy_count = int(legacy_count or 0)
        if legacy_count > 0:
            revisions = (
                self.session.query(PolicyRevision)
                .filter(
                    PolicyRevision.tenant_id == int(term.tenant_id),
                    PolicyRevision.policy_term_id == int(term.id),
                )
                .all()
            )
            visible = sum(1 for row in revisions if not is_synthetic_import_backfill(row))
            return legacy_count + visible
        return (
            self.session.query(PolicyRevision)
            .filter_by(
                tenant_id=int(term.tenant_id),
                policy_term_id=int(term.id),
            )
            .count()
        )

    def _term_has_revisions(self, tenant_id: int, policy_term_id: int) -> bool:
        rows = (
            self.session.query(PolicyRevision.tenant_id)
            .filter(PolicyRevision.policy_term_id == policy_term_id)
            .distinct()
            .all()
        )
        for (row_tenant_id,) in rows:
            if not isinstance(row_tenant_id, int) or row_tenant_id <= 0:
                raise ConflictError("policy revision has an invalid tenant")
            if int(row_tenant_id) != int(tenant_id):
                raise ConflictError(
                    "policy revision tenant does not match the validated policy term"
                )
        return bool(rows)

    def _list_legacy_policy_history(
        self,
        policy_id: int,
        *,
        page: int,
        page_size: int,
    ) -> PageResult[PolicyHistoryEntry]:
        query = self.session.query(PolicyHistory).filter(PolicyHistory.policy_id == policy_id)
        total = query.count()
        rows = (
            query.order_by(PolicyHistory.timestamp.desc(), PolicyHistory.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        entries = [legacy_history_row_to_entry(row) for row in rows]
        return PageResult(
            items=tuple(entries),
            page=page,
            page_size=page_size,
            total_items=total,
        )

    def _list_merged_policy_history(
        self,
        policy_id: int,
        term: PolicyTerm,
        *,
        page: int,
        page_size: int,
    ) -> PageResult[PolicyHistoryEntry]:
        """Legacy operational events plus non-baseline revisions, newest first."""
        tenant_id = int(term.tenant_id)
        policy_term_id = int(term.id)

        legacy_keys = (
            self.session.query(PolicyHistory.id, PolicyHistory.timestamp)
            .filter(PolicyHistory.policy_id == policy_id)
            .all()
        )
        revisions = (
            self.session.query(PolicyRevision)
            .filter(
                PolicyRevision.tenant_id == tenant_id,
                PolicyRevision.policy_term_id == policy_term_id,
            )
            .all()
        )
        revision_by_id = {int(row.id): row for row in revisions}
        index: list[tuple[str, int, object, int]] = [
            ("legacy", int(row_id), timestamp, int(row_id)) for row_id, timestamp in legacy_keys
        ]
        for row in revisions:
            if is_synthetic_import_backfill(row):
                continue
            revision_id = int(row.id)
            index.append(("revision", revision_id, row.recorded_at, revision_id))
        index.sort(
            key=lambda item: (
                item[2] is not None,
                item[2],
                item[3],
            ),
            reverse=True,
        )
        total = len(index)
        page_slice = index[(page - 1) * page_size : page * page_size]

        legacy_ids = [item[1] for item in page_slice if item[0] == "legacy"]
        revision_ids = [item[1] for item in page_slice if item[0] == "revision"]

        legacy_map: dict[int, PolicyHistoryEntry] = {}
        if legacy_ids:
            legacy_rows = (
                self.session.query(PolicyHistory).filter(PolicyHistory.id.in_(legacy_ids)).all()
            )
            legacy_map = {int(row.id): legacy_history_row_to_entry(row) for row in legacy_rows}

        revision_entries = self._history_entries_for_revisions(
            term,
            [revision_by_id[revision_id] for revision_id in revision_ids],
        )
        revision_map = {entry.id: entry for entry in revision_entries}

        entries: list[PolicyHistoryEntry] = []
        for kind, item_id, _timestamp, _tie in page_slice:
            if kind == "legacy":
                entry = legacy_map.get(item_id)
            else:
                entry = revision_map.get(item_id)
            if entry is None:
                raise ConflictError("policy history page entry is missing")
            entries.append(entry)

        return PageResult(
            items=tuple(entries),
            page=page,
            page_size=page_size,
            total_items=total,
        )

    def _list_revision_history(
        self,
        term: PolicyTerm,
        *,
        page: int,
        page_size: int,
    ) -> PageResult[PolicyHistoryEntry]:
        tenant_id = int(term.tenant_id)
        policy_term_id = int(term.id)

        total = (
            self.session.query(func.count(PolicyRevision.id))
            .filter(
                PolicyRevision.tenant_id == tenant_id,
                PolicyRevision.policy_term_id == policy_term_id,
            )
            .scalar()
        )

        page_items = (
            self.session.query(PolicyRevision)
            .filter(
                PolicyRevision.tenant_id == tenant_id,
                PolicyRevision.policy_term_id == policy_term_id,
            )
            .order_by(PolicyRevision.revision_number.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        entries = self._history_entries_for_revisions(term, page_items)
        return PageResult(
            items=tuple(entries),
            page=page,
            page_size=page_size,
            total_items=total,
        )

    def _history_entries_for_revisions(
        self,
        term: PolicyTerm,
        page_items: list[PolicyRevision],
    ) -> list[PolicyHistoryEntry]:
        if not page_items:
            return []

        tenant_id = int(term.tenant_id)
        policy_term_id = int(term.id)

        # Load the exact predecessor for every page item, plus the predecessor of
        # the oldest item on the page. This keeps the query bounded while still
        # resolving old values across page boundaries.
        predecessor_ids: set[int] = set()
        for row in page_items:
            if row.previous_revision_id is not None:
                predecessor_ids.add(int(row.previous_revision_id))

        predecessor_map: dict[int, PolicyRevision] = {}
        if predecessor_ids:
            predecessors = (
                self.session.query(PolicyRevision)
                .filter(
                    PolicyRevision.tenant_id == tenant_id,
                    PolicyRevision.policy_term_id == policy_term_id,
                    PolicyRevision.id.in_(predecessor_ids),
                )
                .all()
            )
            for predecessor in predecessors:
                predecessor_map[int(predecessor.id)] = predecessor

        # Load the change rows for this page in one bounded query. The
        # uniqueness constraint is defense in depth; the reader still checks
        # cardinality so a malformed database never silently overwrites a row
        # in ``change_map``.
        to_revision_ids = [int(row.id) for row in page_items]
        change_rows = (
            self.session.query(PolicyRevisionChange)
            .filter(
                PolicyRevisionChange.tenant_id == tenant_id,
                PolicyRevisionChange.policy_term_id == policy_term_id,
                PolicyRevisionChange.to_revision_id.in_(to_revision_ids),
            )
            .all()
        )
        change_map: dict[int, list[PolicyRevisionChange]] = {}
        for change in change_rows:
            change_map.setdefault(int(change.to_revision_id), []).append(change)

        entries: list[PolicyHistoryEntry] = []
        for row in page_items:
            revision_id = int(row.id)
            matching_changes = change_map.get(revision_id, [])
            if len(matching_changes) != 1:
                detail = (
                    "missing its change metadata"
                    if not matching_changes
                    else "has duplicate change metadata"
                )
                raise ConflictError(f"revision {row.revision_number} {detail}")
            change = matching_changes[0]
            if row.previous_revision_id is None:
                if int(row.revision_number) != 1 or change.from_revision_id is not None:
                    raise ConflictError(
                        f"revision {row.revision_number} predecessor chain is inconsistent"
                    )
                previous = None
            else:
                if change.from_revision_id is None or int(row.previous_revision_id) != int(
                    change.from_revision_id
                ):
                    raise ConflictError(
                        f"revision {row.revision_number} predecessor chain is inconsistent"
                    )
                previous = predecessor_map.get(int(row.previous_revision_id))
                if previous is None:
                    raise ConflictError(f"revision {row.revision_number} predecessor is missing")
                if (
                    int(previous.tenant_id) != tenant_id
                    or int(previous.policy_term_id) != policy_term_id
                    or int(previous.revision_number) != int(row.revision_number) - 1
                ):
                    raise ConflictError(
                        f"revision {row.revision_number} predecessor chain is inconsistent"
                    )

            # Validate the snapshot before rendering any changed path. A
            # malformed predecessor is as authoritative as the current row and
            # must fail closed rather than produce null before-values.
            self._snapshot_content(
                row,
                tenant_id=tenant_id,
                policy_term_id=policy_term_id,
            )
            if previous is not None:
                self._snapshot_content(
                    previous,
                    tenant_id=tenant_id,
                    policy_term_id=policy_term_id,
                )
            validated_revision_paths(change, row)
            entries.append(revision_to_history_entry(row, previous, change))
        return entries

    def _snapshot_content(
        self,
        revision: PolicyRevision,
        *,
        tenant_id: int,
        policy_term_id: int,
    ) -> Mapping[str, Any]:
        """Validate and return one stored canonical v1 content snapshot.

        ``PolicyRevision.canonical_snapshot`` stores the content portion of a
        ``CanonicalPolicySnapshot``. Reconstructing the public snapshot shape
        here lets the canonical contract validate required fields and JSON
        types before a history row is rendered. The raw stored bytes and hash
        are then checked as well so normalization cannot make malformed data
        appear valid.
        """

        revision_number = int(revision.revision_number)
        if int(revision.tenant_id) != tenant_id or int(revision.policy_term_id) != policy_term_id:
            raise ConflictError(f"revision {revision_number} is outside the validated policy term")
        if str(revision.snapshot_schema_version or "") != SNAPSHOT_VERSION:
            raise ConflictError(
                f"revision {revision_number} has an unsupported snapshot schema version"
            )
        value = revision.canonical_snapshot
        if not isinstance(value, Mapping):
            raise ConflictError(
                f"revision {revision_number} snapshot is malformed (expected a mapping)"
            )

        try:
            snapshot = snapshot_from_dict(
                {
                    "version": SNAPSHOT_VERSION,
                    "tenant_id": tenant_id,
                    "source": {"source_kind": "import"},
                    "content": value,
                }
            )
            stored_bytes = json.dumps(
                value,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
            canonical_bytes = canonical_snapshot_bytes(snapshot)
        except (CanonicalPolicyError, TypeError, ValueError) as exc:
            raise ConflictError(
                f"revision {revision_number} snapshot is malformed or not canonical"
            ) from exc

        if stored_bytes != canonical_bytes:
            raise ConflictError(f"revision {revision_number} snapshot is not canonical v1 content")
        if str(revision.content_hash or "") != canonical_snapshot_hash(snapshot):
            raise ConflictError(
                f"revision {revision_number} snapshot content hash does not match stored content_hash"
            )
        return value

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

    def _next_expiration_subquery(self):
        """Earliest upcoming expiration among a customer's active policies."""
        return (
            select(func.min(Policy.expiration_date))
            .where(
                Policy.customer_id == Customer.id,
                Policy.expiration_date >= business_time.today(),
                self._policy_status_expression() == "active",
            )
            .correlate(Customer)
            .scalar_subquery()
        )

    def count_customer_segments(self, search_term: str = "") -> CustomerSegmentCounts:
        base = self._customer_dto_query(CustomerSearchQuery(query=search_term, filter="all"))
        total = base.count()
        with_policies = base.filter(Customer.policies.any()).count()
        return CustomerSegmentCounts(
            active=with_policies,
            all=total,
            orphans=total - with_policies,
        )

    def list_customer_summaries(
        self,
        query: CustomerSearchQuery,
    ) -> PageResult[CustomerSummary]:
        q = self._customer_dto_query(query)
        total = q.count()
        sort_field, _, direction = query.sort.rpartition("_")
        descending = direction == "desc"
        tie_break = Customer.id.desc() if descending else Customer.id.asc()
        if sort_field == "policies":
            policy_count = (
                select(func.count(Policy.id))
                .where(Policy.customer_id == Customer.id)
                .correlate(Customer)
                .scalar_subquery()
            )
            ordering = (policy_count.desc() if descending else policy_count.asc(), tie_break)
        elif sort_field == "next_expiration":
            next_expiration = self._next_expiration_subquery()
            ordering = (
                next_expiration.is_(None),
                next_expiration.desc() if descending else next_expiration.asc(),
                tie_break,
            )
        else:
            name = func.lower(Customer.full_name)
            ordering = (name.desc() if descending else name.asc(), tie_break)
        today = business_time.today()
        rows = (
            q.options(
                selectinload(Customer.policies),
                selectinload(Customer.entities),
                selectinload(Customer.account),
                selectinload(Customer.party).selectinload(Party.contact_points),
            )
            .order_by(*ordering)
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
                party_name = (
                    str(customer.party.display_name or customer.party.legal_name or "") or None
                )
            contact = servicing_contact_summary(customer)
            items.append(
                CustomerSummary(
                    id=int(customer.id),
                    full_name=str(customer.full_name or "Unknown customer"),
                    primary_email=contact.email,
                    primary_phone=contact.phone,
                    needs_real_name_entry=bool(customer.needs_real_name_entry),
                    account_name=(
                        str(customer.account.display_name) if customer.account is not None else None
                    ),
                    party_name=party_name,
                    policy_count=len(customer.policies),
                    active_policy_count=sum(status == "active" for status in policy_statuses),
                    is_orphan=not customer.policies,
                    alternate_names=alternate_names,
                    next_expiration=min(
                        (
                            policy.expiration_date
                            for policy, status in zip(
                                customer.policies, policy_statuses, strict=True
                            )
                            if status == "active"
                            and policy.expiration_date is not None
                            and policy.expiration_date >= today
                        ),
                        default=None,
                    ),
                )
            )
        return PageResult(
            items=tuple(items),
            page=query.page,
            page_size=query.page_size,
            total_items=total,
        )

    def get_customer_detail_dto(self, customer_id: int, *, tenant_id: int) -> CustomerDetail | None:
        customer = (
            self.session.query(Customer)
            .options(
                selectinload(Customer.policies),
                selectinload(Customer.entities),
                selectinload(Customer.account),
                selectinload(Customer.party).selectinload(Party.aliases),
                selectinload(Customer.party).selectinload(Party.contact_points),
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
                insured_name=str(policy.insured_name) if policy.insured_name else None,
                premium=str(policy.premium) if policy.premium else None,
                premium_amount=str(policy.premium_amount) if policy.premium_amount else None,
                premium_currency=(
                    str(policy.premium_currency) if policy.premium_currency else None
                ),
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
        contact = servicing_contact_summary(customer)
        certificates, certificate_count, certificates_last_year = self._customer_certificates(
            tuple(policy.id for policy in policies), tenant_id=tenant_id
        )
        return CustomerDetail(
            id=int(customer.id),
            full_name=str(customer.full_name or "Unknown customer"),
            primary_email=contact.email,
            primary_phone=contact.phone,
            needs_real_name_entry=bool(customer.needs_real_name_entry),
            version=int(customer.version or 1),
            created_at=customer.created_at,
            account_name=(
                str(customer.account.display_name) if customer.account is not None else None
            ),
            account_type=(
                str(customer.account.account_type) if customer.account is not None else None
            ),
            account_status=(str(customer.account.status) if customer.account is not None else None),
            party_name=party_name,
            party_type=(str(customer.party.party_type) if customer.party is not None else None),
            party_status=(str(customer.party.status) if customer.party is not None else None),
            entities=entities,
            aliases=aliases,
            policies=policies,
            is_orphan=not policies,
            recent_certificates=certificates,
            certificate_count=certificate_count,
            certificates_last_year=certificates_last_year,
        )

    def _customer_certificates(
        self, policy_ids: tuple[int, ...], *, tenant_id: int, limit: int = 5
    ) -> tuple[tuple[CustomerCertificateSummary, ...], int, int]:
        """Certificates issued on the customer's current policies: latest, total, last year.

        Scoped to the tenant too: issuances reference policies by id only, so a
        row from another tenant must never count here. Matches the
        (tenant_id, policy_id, issued_at) index.
        """
        if not policy_ids:
            return (), 0, 0
        scope = (
            DocumentIssuance.tenant_id == tenant_id,
            DocumentIssuance.policy_id.in_(policy_ids),
            DocumentIssuance.document_kind == DOCUMENT_KIND_CERTIFICATE,
        )
        # issued_at is stored as naive UTC.
        year_ago = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=365)
        total, last_year = self.session.execute(
            select(
                func.count(DocumentIssuance.id),
                func.coalesce(
                    func.sum(case((DocumentIssuance.issued_at >= year_ago, 1), else_=0)), 0
                ),
            ).where(*scope)
        ).one()
        rows = self.session.execute(
            select(
                DocumentIssuance.issued_at,
                DocumentIssuance.holder_name,
                DocumentIssuance.policy_id,
                Policy.policy_number,
                DocumentIssuance.delivery_channel,
                DocumentIssuance.actor_email,
            )
            .outerjoin(Policy, Policy.id == DocumentIssuance.policy_id)
            .where(*scope)
            .order_by(DocumentIssuance.issued_at.desc(), DocumentIssuance.id.desc())
            .limit(limit)
        ).all()
        recent = tuple(
            CustomerCertificateSummary(
                issued_at=row.issued_at,
                holder_name=str(row.holder_name),
                policy_id=int(row.policy_id) if row.policy_id is not None else None,
                policy_number=str(row.policy_number) if row.policy_number else None,
                delivery_channel=str(row.delivery_channel),
                actor_email=str(row.actor_email) if row.actor_email else None,
            )
            for row in rows
        )
        return recent, int(total or 0), int(last_year or 0)

    @classmethod
    def customer_search_clause(cls, term: str):
        """Customer search over one Customer row (mirrors ``customer_matches_term``)."""
        t = cls._literal_policy_search_pattern(term)
        return or_(
            Customer.full_name.ilike(t, escape="\\"),
            Customer.entities.any(CustomerEntity.entity_name.ilike(t, escape="\\")),
            Customer.account.has(Account.display_name.ilike(t, escape="\\")),
            Customer.party.has(
                or_(
                    Party.legal_name.ilike(t, escape="\\"),
                    Party.display_name.ilike(t, escape="\\"),
                    Party.aliases.any(PartyAlias.alias_text.ilike(t, escape="\\")),
                )
            ),
        )

    @classmethod
    def customer_matches_term(cls, customer: Customer, term: str) -> bool:
        """Whether a loaded Customer matches ``customer_search_clause(term)``."""
        if not (needle := term.strip().casefold()):
            return False
        values = [
            customer.full_name,
            *(e.entity_name for e in customer.entities),
            customer.account.display_name if customer.account else None,
            *(
                (
                    customer.party.legal_name,
                    customer.party.display_name,
                    *(a.alias_text for a in customer.party.aliases),
                )
                if customer.party
                else ()
            ),
        ]
        return any(needle in str(v or "").casefold() for v in values)

    def _customer_query(self, term: str | None = None, *, orphan_filter: str = "active"):
        q = self.session.query(Customer)
        if term and str(term).strip():
            q = q.filter(self.customer_search_clause(term))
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
        return q.order_by(Customer.full_name).offset(offset).limit(limit).all()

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

    def count_unlinked_policies_by_insured(self, term: str) -> int:
        """Policies with no servicing customer whose insured or business name contains ``term``."""
        pattern = self._literal_policy_search_pattern(term)
        return (
            self.session.query(Policy)
            .filter(
                Policy.customer_id.is_(None),
                or_(
                    Policy.insured_name.ilike(pattern, escape="\\"),
                    Policy.business_name.ilike(pattern, escape="\\"),
                ),
            )
            .count()
        )

    def get_all_policies(self):
        return self.search_policies(None, limit=10000, offset=0)

    def get_policy_by_number(self, policy_number, carrier_name=None):
        return DuplicateDetectionService(self.session).find_policy_by_normalized_number(
            policy_number, carrier_name
        )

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

    @staticmethod
    def _has_successor_clause():
        """A later policy is recorded as this policy's renewal, rewrite or replacement."""
        return or_(
            Policy.replaced_by_policy_id.isnot(None),
            Policy.related_policy_relationships.any(
                PolicyRelationship.relationship_type.in_(SUCCESSOR_RELATIONSHIPS)
            ),
        )

    def renewal_links(self, policy_ids) -> dict[int, tuple[int | None, int | None]]:
        """``{policy_id: (prior_policy_id, successor_policy_id)}`` as recorded.

        A renewal is stored on the new policy only (new -> old), and a rewrite or
        replacement also sets ``replaced_by_policy_id`` on the old one. The
        newest relationship wins when there are several.
        """
        ids = {int(policy_id) for policy_id in policy_ids}
        if not ids:
            return {}
        prior: dict[int, int] = {}
        successor: dict[int, int] = {}
        replaced = (
            self.session.query(Policy.id, Policy.replaced_by_policy_id)
            .filter(
                or_(Policy.id.in_(ids), Policy.replaced_by_policy_id.in_(ids)),
                Policy.replaced_by_policy_id.isnot(None),
            )
            .order_by(Policy.id.desc())
        )
        for old_id, new_id in replaced:
            if old_id in ids:
                successor[int(old_id)] = int(new_id)
            if new_id in ids:
                prior.setdefault(int(new_id), int(old_id))
        relations = (
            self.session.query(PolicyRelationship.policy_id, PolicyRelationship.related_policy_id)
            .filter(
                PolicyRelationship.relationship_type.in_(SUCCESSOR_RELATIONSHIPS),
                or_(
                    PolicyRelationship.policy_id.in_(ids),
                    PolicyRelationship.related_policy_id.in_(ids),
                ),
                PolicyRelationship.policy_id.isnot(None),
                PolicyRelationship.related_policy_id.isnot(None),
            )
            .order_by(PolicyRelationship.id.asc())
        )
        for new_id, old_id in relations:
            # Ascending ids: a later relationship overwrites an earlier one.
            if new_id in ids:
                prior[int(new_id)] = int(old_id)
            if old_id in ids:
                successor[int(old_id)] = int(new_id)
        return {policy_id: (prior.get(policy_id), successor.get(policy_id)) for policy_id in ids}

    def _expiring_policies_query(self, days: int):
        today = business_time.today()
        cutoff = today + timedelta(days=days)
        return self.session.query(Policy).filter(
            Policy.expiration_date.isnot(None),
            Policy.expiration_date >= today,
            Policy.expiration_date <= cutoff,
            self._policy_status_expression() == "active",
        )

    def count_expiring_policies(self, days: int = 30) -> int:
        return self._expiring_policies_query(days).count()

    def get_expiring_policies(self, days=30, *, limit: int | None = None):
        query = self._expiring_policies_query(days).order_by(
            Policy.expiration_date.asc(),
            Policy.id.asc(),
        )
        if limit is not None:
            query = query.limit(limit)
        return query.all()

    def check_duplicate(self, policy_number):
        if not policy_number:
            return None
        return self.get_policy_by_number(policy_number)

    def detect_duplicate_for_extraction(
        self, extraction_result: dict, include_policy: bool = False
    ) -> dict:
        return (
            DuplicateDetectionService(self.session)
            .analyze_payload(extraction_result)
            .to_dict(include_policy=include_policy)
        )

    def preview_update_from_extraction(
        self, existing_policy: Policy, extraction_result: dict
    ) -> dict:
        from core.canonical_policy import content_to_dict
        from policyextract.model.from_payload import content_from_normalized_payload

        normalized = prepare_extraction_candidate(extraction_result, existing_policy)
        is_changed, changes, collection_changes = HistoryService(self.session).preview_changes(
            existing_policy,
            normalized,
        )
        latest = (
            (
                self.session.query(PolicyRevision)
                .filter_by(policy_term_id=existing_policy.policy_term_id)
                .order_by(PolicyRevision.revision_number.desc())
                .first()
            )
            if existing_policy.policy_term_id
            else None
        )
        if latest is not None:
            is_changed = (
                latest.snapshot_schema_version != SNAPSHOT_VERSION
                or latest.canonical_snapshot
                != content_to_dict(content_from_normalized_payload(normalized))
            )
        return {
            "is_changed": is_changed,
            "changes": changes,
            "collection_changes": collection_changes,
            "current_payload": policy_collection_payload(existing_policy),
            "prepared_candidate": normalized,
            "prepared_policy_id": existing_policy.id,
            "prepared_policy_version": existing_policy.version,
            "save_blocker": (
                "This policy's history has not been initialized. An administrator must run the existing policy-history backfill before it can be updated."
                if latest is None
                else ""
            ),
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

    def get_expiration_timeline(self, months=6, *, active_only: bool = False):
        """Expirations per month from today; every status unless ``active_only``."""
        today = business_time.today()
        start_month = today.replace(day=1)

        def month_at(offset: int) -> date:
            month_index = start_month.month - 1 + offset
            return date(start_month.year + month_index // 12, month_index % 12 + 1, 1)

        month_starts = [month_at(index) for index in range(months)]
        cutoff = month_at(months)
        expiring = self.session.query(Policy.expiration_date).filter(
            Policy.expiration_date != None,
            Policy.expiration_date >= today,
            Policy.expiration_date < cutoff,
        )
        if active_only:
            expiring = expiring.filter(self._policy_status_expression() == "active")
        expiring = expiring.all()
        monthly = {f"{calendar.month_abbr[month.month]} {month.year}": 0 for month in month_starts}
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
                            "effective_date": str(candidate.effective_date)
                            if candidate.effective_date
                            else None,
                            "expiration_date": str(candidate.expiration_date)
                            if candidate.expiration_date
                            else None,
                            "policy_status": candidate.policy_status,
                            "carrier_name": candidate.carrier_name,
                            "underwriter_name": candidate.underwriter_name,
                        },
                        "score": round(rel_score, 2),
                        "relationship_type": rel_type,
                    }
                )

        return sorted(scored, key=lambda item: item["score"], reverse=True)[
            :RELATIONSHIP_CANDIDATE_LIMIT
        ]

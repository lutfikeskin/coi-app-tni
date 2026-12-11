"""Policy cancellation lifecycle: cancel, reinstate, dismiss a pending cancellation.

Every step is an append-only ``PolicyCancellationEvent`` with a mandatory
comment. The current state is mirrored onto ``policies.policy_status`` (so
existing lists, counts, and queues keep working), onto the policy term's
status, and as a transaction on the term. A pending cancellation is not a
status: it is a policy with a cancellation request letter issued after its
latest cancellation event, and not canceled.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import case, func
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.exc import StaleDataError

from core import business_time
from core.application.document_issuances import DOCUMENT_KIND_CANCELLATION
from core.application.dto.common import PageResult
from core.application.dto.customers import ServicingContactSummary
from core.application.errors import StaleVersionError
from core.application.policy_lifecycle import (
    normalize_policy_status,
    resolve_policy_status,
    sync_policy_status_fields,
)
from core.application.policy_service_support import (
    record_policy_event,
    servicing_contact_summary,
)
from core.application.policy_transactions import PolicyTransactionService
from core.audit import AuditActor, AuditService
from core.database import (
    Account,
    Customer,
    DocumentIssuance,
    Party,
    Policy,
    PolicyCancellationEvent,
    PolicyMaster,
    PolicyTerm,
)
from core.telemetry import TelemetryService

CANCELED = "canceled"
REINSTATED = "reinstated"
PENDING_DISMISSED = "pending_dismissed"
SOURCE_MANUAL = "manual"
SOURCE_BITRIX = "bitrix"
INSURED = "insured"
CARRIER = "carrier"
COMMENT_MAX_CHARS = 2000


@dataclass(frozen=True)
class CancellationReason:
    code: str
    label: str
    canceled_by: str
    bitrix_enum_id: str | None


# The Bitrix "Canceled Reason" dropdown, each reason belonging to one side,
# plus an "Other" on each side that the mandatory comment explains.
REASONS: tuple[CancellationReason, ...] = (
    CancellationReason("insured_request", "Insured request", INSURED, "3760"),
    CancellationReason("left_business", "Left the business", INSURED, "3762"),
    CancellationReason("found_better_carrier", "Found a better carrier", INSURED, "3764"),
    CancellationReason("found_better_agent", "Found a better agent", INSURED, "3766"),
    CancellationReason("vehicle_issue", "Vehicle issue", INSURED, "3768"),
    CancellationReason("other_insured", "Other (insured)", INSURED, None),
    CancellationReason("non_payment", "Non-payment", CARRIER, "3758"),
    CancellationReason("cant_reach", "Can't reach the insured", CARRIER, "3770"),
    CancellationReason("carrier_decision", "Canceled by the carrier", CARRIER, "3772"),
    CancellationReason("other_carrier", "Other (carrier)", CARRIER, None),
)
REASONS_BY_CODE = {reason.code: reason for reason in REASONS}
REASONS_BY_BITRIX_ID = {r.bitrix_enum_id: r for r in REASONS if r.bitrix_enum_id}
SIDE_LABELS = {INSURED: "Canceled by the insured", CARRIER: "Canceled by the carrier"}


class CancellationError(ValueError):
    """A cancellation request that cannot be applied, with a message for staff."""

    def __init__(self, message: str, *, field: str = "form"):
        super().__init__(message)
        self.field = field


PENDING_SORTS = frozenset(
    {
        "letter_desc",
        "letter_asc",
        "policy_number_asc",
        "policy_number_desc",
        "insured_name_asc",
        "insured_name_desc",
        "expiration_asc",
        "expiration_desc",
    }
)
PENDING_DEFAULT_SORT = "letter_desc"
# How long the latest letter has been waiting, in Eastern calendar days.
PENDING_RECENT_DAYS = 7
PENDING_OVERDUE_DAYS = 30
PENDING_AGES = ("recent", "waiting", "overdue")
# Letters and earlier decisions carried per row for the list preview.
PENDING_PREVIEW_LIMIT = 5


@dataclass(frozen=True)
class PendingLetter:
    issued_at: datetime
    actor_email: str | None


@dataclass(frozen=True)
class PendingDecision:
    """An earlier cancellation event, detached for the Pending list preview."""

    event_type: str
    created_at: datetime
    effective_date: date | None
    reason_code: str | None
    canceled_by: str | None
    comment: str
    source: str


@dataclass(frozen=True)
class PendingCancellation:
    policy_id: int
    policy_number: str
    insured_name: str
    carrier_name: str | None
    status: str
    expiration_date: date | None
    letter_issued_at: datetime
    letter_count: int
    servicing_name: str | None
    version: int = 1
    policy_type: str | None = None
    effective_date: date | None = None
    bitrix_deal_id: str = ""
    servicing_contact: ServicingContactSummary | None = None
    letters: tuple[PendingLetter, ...] = ()
    decisions: tuple[PendingDecision, ...] = ()


@dataclass(frozen=True)
class PendingAgeCounts:
    all: int
    recent: int
    waiting: int
    overdue: int


# Called after a cancellation event is written, inside the same transaction.
EventListener = Callable[[PolicyCancellationEvent, Policy], None]


def _clean_comment(comment: str | None) -> str:
    text = (comment or "").strip()
    if not text:
        raise CancellationError("A comment is required.", field="comment")
    if len(text) > COMMENT_MAX_CHARS:
        raise CancellationError(
            f"Keep the comment under {COMMENT_MAX_CHARS} characters.", field="comment"
        )
    return text


def _day_start(value: date) -> datetime:
    return datetime.combine(value, time.min)


class PolicyCancellationService:
    def __init__(
        self,
        session,
        actor: AuditActor | None = None,
        *,
        listeners: tuple[EventListener, ...] = (),
    ):
        self.session = session
        self.actor = actor
        self.audit = AuditService(session)
        self.telemetry = TelemetryService(session)
        self.listeners = listeners

    # -- reads ---------------------------------------------------------------

    def history(self, *, policy_id: int, tenant_id: int) -> list[PolicyCancellationEvent]:
        return (
            self.session.query(PolicyCancellationEvent)
            .filter_by(tenant_id=int(tenant_id), policy_id=int(policy_id))
            .order_by(PolicyCancellationEvent.created_at.desc(), PolicyCancellationEvent.id.desc())
            .all()
        )

    def latest_cancellation(
        self, *, policy_id: int, tenant_id: int
    ) -> PolicyCancellationEvent | None:
        """The canceled event behind the current canceled state, if any."""
        return (
            self.session.query(PolicyCancellationEvent)
            .filter(
                PolicyCancellationEvent.tenant_id == int(tenant_id),
                PolicyCancellationEvent.policy_id == int(policy_id),
                PolicyCancellationEvent.event_type.in_((CANCELED, REINSTATED)),
            )
            .order_by(PolicyCancellationEvent.created_at.desc(), PolicyCancellationEvent.id.desc())
            .first()
        )

    def _pending_query(self, *, tenant_id: int, search: str = ""):
        """(query over Policy with its last letter and letter count, last-letter column)."""
        from core.application.policy_query import PolicyQueryService

        letters = (
            self.session.query(
                DocumentIssuance.policy_id.label("policy_id"),
                func.max(DocumentIssuance.issued_at).label("last_letter"),
                func.count(DocumentIssuance.id).label("letters"),
            )
            .filter(
                DocumentIssuance.tenant_id == tenant_id,
                DocumentIssuance.document_kind == DOCUMENT_KIND_CANCELLATION,
                DocumentIssuance.policy_id.isnot(None),
            )
            .group_by(DocumentIssuance.policy_id)
            .subquery()
        )
        events = (
            self.session.query(
                PolicyCancellationEvent.policy_id.label("policy_id"),
                func.max(PolicyCancellationEvent.created_at).label("last_event"),
            )
            .filter(PolicyCancellationEvent.tenant_id == tenant_id)
            .group_by(PolicyCancellationEvent.policy_id)
            .subquery()
        )
        status = PolicyQueryService._policy_status_expression()
        query = (
            self.session.query(Policy, letters.c.last_letter, letters.c.letters)
            .join(letters, letters.c.policy_id == Policy.id)
            .outerjoin(events, events.c.policy_id == Policy.id)
            .filter(status != CANCELED)
            .filter((events.c.last_event.is_(None)) | (letters.c.last_letter > events.c.last_event))
        )
        term = str(search or "").strip()
        if term:
            # The same search as the Policies list.
            query = query.filter(PolicyQueryService.database_policy_search_clause(term))
        return query, letters.c.last_letter

    @staticmethod
    def _age_cutoffs() -> tuple[datetime, datetime]:
        """(recent from, overdue before) as naive UTC, on Eastern day boundaries."""
        today = business_time.today()
        return (
            business_time.start_of_day_utc(today - timedelta(days=PENDING_RECENT_DAYS)),
            business_time.start_of_day_utc(today - timedelta(days=PENDING_OVERDUE_DAYS)),
        )

    def pending_cancellations(
        self,
        *,
        tenant_id: int,
        page: int = 1,
        page_size: int = 25,
        search: str = "",
        age: str = "",
        sort: str = PENDING_DEFAULT_SORT,
    ) -> PageResult[PendingCancellation]:
        """Policies with a cancellation letter after their latest event, not canceled."""
        tenant_id = int(tenant_id)
        query, last_letter = self._pending_query(tenant_id=tenant_id, search=search)
        recent_from, overdue_before = self._age_cutoffs()
        if age == "recent":
            query = query.filter(last_letter >= recent_from)
        elif age == "waiting":
            query = query.filter(last_letter < recent_from, last_letter >= overdue_before)
        elif age == "overdue":
            query = query.filter(last_letter < overdue_before)
        total = query.count()
        sort = sort if sort in PENDING_SORTS else PENDING_DEFAULT_SORT
        field, _, direction = sort.rpartition("_")
        descending = direction == "desc"

        def ordered(column):
            return column.desc() if descending else column.asc()

        tie_break = Policy.id.desc() if descending else Policy.id.asc()
        if field == "policy_number":
            ordering = (ordered(Policy.policy_number), tie_break)
        elif field == "insured_name":
            ordering = (
                ordered(func.coalesce(Policy.insured_name, Policy.business_name, "")),
                tie_break,
            )
        elif field == "expiration":
            ordering = (
                Policy.expiration_date.is_(None),
                ordered(Policy.expiration_date),
                tie_break,
            )
        else:
            ordering = (ordered(last_letter), tie_break)
        rows = query.order_by(*ordering).offset((page - 1) * page_size).limit(page_size).all()
        policy_ids = [int(policy.id) for policy, _, _ in rows]
        customer_ids = {p.customer_id for p, _, _ in rows if p.customer_id}
        customers = {
            c.id: c
            for c in (
                self.session.query(Customer)
                .options(selectinload(Customer.party).selectinload(Party.contact_points))
                .filter(Customer.id.in_(customer_ids))
                .all()
                if customer_ids
                else []
            )
        }
        letters_by_policy: dict[int, list[PendingLetter]] = {}
        decisions_by_policy: dict[int, list[PendingDecision]] = {}
        if policy_ids:
            for letter in (
                self.session.query(DocumentIssuance)
                .filter(
                    DocumentIssuance.tenant_id == tenant_id,
                    DocumentIssuance.document_kind == DOCUMENT_KIND_CANCELLATION,
                    DocumentIssuance.policy_id.in_(policy_ids),
                )
                .order_by(DocumentIssuance.issued_at.desc(), DocumentIssuance.id.desc())
            ):
                bucket = letters_by_policy.setdefault(int(letter.policy_id), [])
                if len(bucket) < PENDING_PREVIEW_LIMIT:
                    bucket.append(PendingLetter(letter.issued_at, letter.actor_email))
            for event in (
                self.session.query(PolicyCancellationEvent)
                .filter(
                    PolicyCancellationEvent.tenant_id == tenant_id,
                    PolicyCancellationEvent.policy_id.in_(policy_ids),
                )
                .order_by(
                    PolicyCancellationEvent.created_at.desc(), PolicyCancellationEvent.id.desc()
                )
            ):
                bucket = decisions_by_policy.setdefault(int(event.policy_id), [])
                if len(bucket) < PENDING_PREVIEW_LIMIT:
                    bucket.append(
                        PendingDecision(
                            event_type=str(event.event_type),
                            created_at=event.created_at,
                            effective_date=event.effective_date,
                            reason_code=event.reason_code,
                            canceled_by=event.canceled_by,
                            comment=str(event.comment or ""),
                            source=str(event.source or ""),
                        )
                    )
        items = []
        for policy, letter_at, count in rows:
            customer = customers.get(policy.customer_id)
            items.append(
                PendingCancellation(
                    policy_id=int(policy.id),
                    policy_number=str(policy.policy_number or ""),
                    insured_name=str(policy.insured_name or policy.business_name or ""),
                    carrier_name=str(policy.carrier_name) if policy.carrier_name else None,
                    status=resolve_policy_status(policy),
                    expiration_date=policy.expiration_date,
                    letter_issued_at=letter_at,
                    letter_count=int(count),
                    servicing_name=(
                        str(customer.full_name) if customer and customer.full_name else None
                    ),
                    version=int(policy.version),
                    policy_type=str(policy.policy_type) if policy.policy_type else None,
                    effective_date=policy.effective_date,
                    bitrix_deal_id=str(policy.bitrix_deal_id or ""),
                    servicing_contact=servicing_contact_summary(customer),
                    letters=tuple(letters_by_policy.get(int(policy.id), ())),
                    decisions=tuple(decisions_by_policy.get(int(policy.id), ())),
                )
            )
        return PageResult(
            items=tuple(items),
            page=page,
            page_size=page_size,
            total_items=total,
        )

    def count_pending(self, *, tenant_id: int) -> int:
        return self._pending_query(tenant_id=int(tenant_id))[0].count()

    def count_pending_by_age(self, *, tenant_id: int, search: str = "") -> PendingAgeCounts:
        """Pending policies per waiting-time filter, for the current search, in one query."""
        query, last_letter = self._pending_query(tenant_id=int(tenant_id), search=search)
        recent_from, overdue_before = self._age_cutoffs()
        bucket = case(
            (last_letter >= recent_from, "recent"),
            (last_letter < overdue_before, "overdue"),
            else_="waiting",
        ).label("age")
        counts = {
            str(key): int(total)
            for key, total in query.with_entities(bucket, func.count(Policy.id))
            .group_by(bucket)
            .all()
        }
        return PendingAgeCounts(
            all=sum(counts.values()),
            recent=counts.get("recent", 0),
            waiting=counts.get("waiting", 0),
            overdue=counts.get("overdue", 0),
        )

    # -- writes --------------------------------------------------------------

    def cancel(
        self,
        *,
        policy_id: int,
        tenant_id: int,
        reason_code: str,
        effective_date: date | None,
        comment: str,
        expected_version: int,
        idempotency_key: str,
        source: str = SOURCE_MANUAL,
        actor_user_id: int | None = None,
        bitrix_deal_id: str | None = None,
        bitrix_reason_text: str | None = None,
        correlation_id: str | None = None,
    ) -> PolicyCancellationEvent:
        reason = REASONS_BY_CODE.get((reason_code or "").strip())
        if reason is None:
            raise CancellationError("Choose a cancellation reason.", field="reason_code")
        if effective_date is None:
            raise CancellationError(
                "Enter the cancellation effective date.", field="effective_date"
            )
        text = _clean_comment(comment)
        replay = self._replay(tenant_id, idempotency_key, policy_id, CANCELED)
        if replay is not None:
            return replay
        policy = self._policy(policy_id, tenant_id, expected_version)
        if resolve_policy_status(policy) == CANCELED:
            raise CancellationError("This policy is already canceled.")
        event = PolicyCancellationEvent(
            tenant_id=int(tenant_id),
            policy_id=policy.id,
            event_type=CANCELED,
            canceled_by=reason.canceled_by,
            reason_code=reason.code,
            effective_date=effective_date,
            comment=text,
            source=self._source(source),
            bitrix_deal_id=bitrix_deal_id,
            bitrix_reason_text=(bitrix_reason_text or "").strip() or None,
            actor_user_id=actor_user_id,
            idempotency_key=idempotency_key,
        )
        return self._write(
            policy,
            event,
            status="canceled",
            legacy_status="Canceled",
            term_status="canceled",
            transaction_type="cancellation",
            summary=f"Canceled: {reason.label}",
            correlation_id=correlation_id,
        )

    def reinstate(
        self,
        *,
        policy_id: int,
        tenant_id: int,
        effective_date: date | None,
        comment: str,
        expected_version: int,
        idempotency_key: str,
        source: str = SOURCE_MANUAL,
        actor_user_id: int | None = None,
        correlation_id: str | None = None,
    ) -> PolicyCancellationEvent:
        if effective_date is None:
            raise CancellationError(
                "Enter the reinstatement effective date.", field="effective_date"
            )
        text = _clean_comment(comment)
        replay = self._replay(tenant_id, idempotency_key, policy_id, REINSTATED)
        if replay is not None:
            return replay
        policy = self._policy(policy_id, tenant_id, expected_version)
        if resolve_policy_status(policy) != CANCELED:
            raise CancellationError("Only a canceled policy can be reinstated.")
        event = PolicyCancellationEvent(
            tenant_id=int(tenant_id),
            policy_id=policy.id,
            event_type=REINSTATED,
            effective_date=effective_date,
            comment=text,
            source=self._source(source),
            actor_user_id=actor_user_id,
            idempotency_key=idempotency_key,
        )
        return self._write(
            policy,
            event,
            status="active",
            legacy_status="Active",
            term_status="active",
            transaction_type="reinstatement",
            summary="Reinstated",
            correlation_id=correlation_id,
        )

    def is_pending(self, *, policy: Policy, tenant_id: int) -> bool:
        """A cancellation letter came after the latest event, and the policy is not canceled."""
        if resolve_policy_status(policy) == CANCELED:
            return False
        last_letter = (
            self.session.query(func.max(DocumentIssuance.issued_at))
            .filter(
                DocumentIssuance.tenant_id == int(tenant_id),
                DocumentIssuance.policy_id == policy.id,
                DocumentIssuance.document_kind == DOCUMENT_KIND_CANCELLATION,
            )
            .scalar()
        )
        if last_letter is None:
            return False
        last_event = (
            self.session.query(func.max(PolicyCancellationEvent.created_at))
            .filter(
                PolicyCancellationEvent.tenant_id == int(tenant_id),
                PolicyCancellationEvent.policy_id == policy.id,
            )
            .scalar()
        )
        return last_event is None or last_letter > last_event

    def dismiss_pending(
        self,
        *,
        policy_id: int,
        tenant_id: int,
        comment: str,
        expected_version: int,
        idempotency_key: str,
        actor_user_id: int | None = None,
        correlation_id: str | None = None,
    ) -> PolicyCancellationEvent:
        """Take a policy off Pending Cancellations without changing its status.

        Refused when the policy changed since the list was shown, or is no
        longer pending (canceled, or already dismissed by someone else).
        """
        text = _clean_comment(comment)
        replay = self._replay(tenant_id, idempotency_key, policy_id, PENDING_DISMISSED)
        if replay is not None:
            return replay
        policy = self._policy(policy_id, tenant_id, expected_version)
        if not self.is_pending(policy=policy, tenant_id=tenant_id):
            raise StaleVersionError(
                "This policy is no longer pending cancellation. Reload and try again."
            )
        event = PolicyCancellationEvent(
            tenant_id=int(tenant_id),
            policy_id=policy.id,
            event_type=PENDING_DISMISSED,
            comment=text,
            source=SOURCE_MANUAL,
            actor_user_id=actor_user_id,
            idempotency_key=idempotency_key,
        )
        self.session.add(event)
        self.session.flush()
        self._record(policy, event, correlation_id=correlation_id)
        for listener in self.listeners:
            listener(event, policy)
        return event

    # -- helpers -------------------------------------------------------------

    @staticmethod
    def _source(source: str) -> str:
        if source not in {SOURCE_MANUAL, SOURCE_BITRIX}:
            raise CancellationError("Unknown cancellation source.")
        return source

    def _replay(
        self, tenant_id: int, idempotency_key: str, policy_id: int, event_type: str
    ) -> PolicyCancellationEvent | None:
        if not (idempotency_key or "").strip():
            raise ValueError("An idempotency key is required.")
        existing = (
            self.session.query(PolicyCancellationEvent)
            .filter_by(tenant_id=int(tenant_id), idempotency_key=idempotency_key)
            .one_or_none()
        )
        if existing is None:
            return None
        if existing.policy_id != int(policy_id) or existing.event_type != event_type:
            raise CancellationError("This request was already used for a different change.")
        return existing

    def _policy(self, policy_id: int, tenant_id: int, expected_version: int | None) -> Policy:
        policy = self.session.get(Policy, int(policy_id))
        if policy is None:
            raise CancellationError("Policy not found.")
        master = (
            self.session.get(PolicyMaster, policy.policy_master_id)
            if policy.policy_master_id
            else None
        )
        account = self.session.get(Account, policy.account_id) if policy.account_id else None
        for owner in (master, account):
            if owner is not None and int(owner.tenant_id) != int(tenant_id):
                raise CancellationError("Policy is outside the active tenant.")
        if expected_version is not None and int(policy.version) != int(expected_version):
            raise StaleVersionError(
                "This policy changed after you opened it. Reload and try again."
            )
        return policy

    def _write(
        self,
        policy: Policy,
        event: PolicyCancellationEvent,
        *,
        status: str,
        legacy_status: str,
        term_status: str,
        transaction_type: str,
        summary: str,
        correlation_id: str | None,
    ) -> PolicyCancellationEvent:
        try:
            with self.session.begin_nested():
                self.session.add(event)
                canonical_status = sync_policy_status_fields(
                    policy,
                    policy_status=status,
                    status=legacy_status,
                )
                policy.version = int(policy.version) + 1
                if policy.policy_term_id:
                    term = self.session.get(PolicyTerm, policy.policy_term_id)
                    if term is not None:
                        term.term_status = normalize_policy_status(term_status)
                        master = (
                            self.session.get(PolicyMaster, policy.policy_master_id)
                            if policy.policy_master_id
                            else self.session.get(PolicyMaster, term.policy_master_id)
                        )
                        if master is not None:
                            has_newer_term = (
                                self.session.query(PolicyTerm.id)
                                .filter(
                                    PolicyTerm.policy_master_id == master.id,
                                    PolicyTerm.term_sequence > term.term_sequence,
                                )
                                .first()
                                is not None
                            )
                            if not has_newer_term:
                                master.status = canonical_status
                    self.session.flush()
                    PolicyTransactionService(self.session)._add_transaction(
                        policy_term_id=policy.policy_term_id,
                        transaction_type=transaction_type,
                        change_summary=summary,
                        raw_payload={
                            "cancellation_event_id": event.id,
                            "canceled_by": event.canceled_by,
                            "reason_code": event.reason_code,
                            "source": event.source,
                        },
                        effective_at=_day_start(event.effective_date),
                    )
                self.session.flush()
                self._record(policy, event, correlation_id=correlation_id)
                for listener in self.listeners:
                    listener(event, policy)
        except StaleDataError as exc:
            raise StaleVersionError(
                "This policy changed after you opened it. Reload and try again."
            ) from exc
        return event

    def _record(self, policy: Policy, event: PolicyCancellationEvent, *, correlation_id) -> None:
        # Comments may name people; audit keeps codes and dates only.
        record_policy_event(
            self.telemetry,
            self.audit,
            self.actor,
            f"policy_{event.event_type}",
            policy=policy,
            correlation_id=correlation_id,
            metadata={
                "source": event.source,
                "status": event.event_type,
                "reason_code": event.reason_code,
                "canceled_by": event.canceled_by,
                "effective_date": event.effective_date.isoformat()
                if event.effective_date
                else None,
            },
            commit=False,
        )

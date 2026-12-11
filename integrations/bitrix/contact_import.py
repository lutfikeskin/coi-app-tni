"""Import the contact person on each policy's Bitrix deal as its servicing contact.

Preview reads local policies, closes the transaction, then asks Bitrix; it
writes nothing. Apply uses only the preview's data, re-checks each policy,
and writes through IdentityService, ExternalReferenceService, and
PartyContactService. Identity is chosen by Bitrix contact ID only; names
never select an existing person.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy.orm import Session

from core.application.errors import StaleVersionError
from core.application.external_references import (
    ExternalReferenceConflict,
    ExternalReferenceService,
)
from core.application.identity_service import IdentityService
from core.application.party_contacts import PartyContactService
from core.audit import AuditActor, AuditService
from core.contact_points import ContactPointInput, contact_point_inputs
from core.database import Account, Customer, ExternalReference, Party, Policy, PolicyMaster
from core.insured_entity import is_organization_name
from core.telemetry import TelemetryService
from integrations.bitrix.client import BitrixApiError, BitrixClient
from integrations.bitrix.contacts import BitrixContact, BitrixDealContacts
from policyextract._redaction import private_hash

SOURCE_SYSTEM = "bitrix"
EXTERNAL_TYPE = "contact"
POINT_SOURCE = "bitrix"
SHARED_CONTACT_LIMIT = 5
APPLY_BATCH_SIZE = 50
EVIDENCE_CATEGORY = "bitrix_deal_contact"

READY_NEW = "ready_new"
READY_EXISTING = "ready_existing"
REFRESH = "refresh"
ADOPTABLE = "adoptable"
CONFLICT = "conflict"
REVIEW = "review"
NO_DEAL = "no_deal"
STATUSES = (READY_NEW, READY_EXISTING, REFRESH, ADOPTABLE, CONFLICT, REVIEW, NO_DEAL)

REVIEW_REASONS = {
    "deal_missing_in_bitrix": "Bitrix has no deal with the linked deal ID",
    "no_contact": "The Bitrix deal has no contact",
    "account_not_commercial": "The policy's account is not a commercial account",
    "contact_missing_in_bitrix": "Bitrix did not return the deal's contact",
    "contact_name_unusable": "Bitrix contact has no first or last name, or looks like a business",
    "contact_shared": "The Bitrix contact is on too many policies to be their servicing contact",
    "contact_linked_elsewhere": "The Bitrix contact is already linked to another person",
    "customer_without_person_party": "The servicing customer has no person record to attach details to",
    "lookup_failed": "Bitrix could not be read; try the preview again",
}
CONFLICT_REASON = "The servicing customer is already linked to a different Bitrix contact"
SKIP_REASONS = {
    "stale": "The policy changed after the preview",
    "assignment_rejected": "The assignment was rejected",
    "reference_conflict": "The Bitrix contact was linked to someone else meanwhile",
}


@dataclass(frozen=True)
class BitrixContactRow:
    policy_id: int
    policy_version: int
    policy_number: str
    insured_name: str
    deal_id: str | None
    customer_id: int | None
    status: str
    reason: str | None = None
    contact_id: str | None = None
    contact_name: str = ""
    first_name: str = ""
    last_name: str = ""
    points: tuple[ContactPointInput, ...] = ()
    name_differs: bool = False

    @property
    def assigned(self) -> bool:
        return self.customer_id is not None

    @property
    def primary_phone(self) -> str:
        return next((p.value for p in self.points if p.kind == "phone"), "")

    @property
    def primary_email(self) -> str:
        return next((p.value for p in self.points if p.kind == "email"), "")


@dataclass(frozen=True)
class BitrixContactPreview:
    rows: tuple[BitrixContactRow, ...]
    complete: bool
    created_at: datetime

    def counts(self) -> dict[str, int]:
        counted = Counter(row.status for row in self.rows)
        return {status: counted.get(status, 0) for status in STATUSES}


@dataclass
class BitrixContactApplyResult:
    linked_new: int = 0
    linked_existing: int = 0
    adopted: int = 0
    refreshed: int = 0
    unchanged: int = 0
    skipped: list[tuple[int, str, str]] = field(default_factory=list)

    @property
    def applied(self) -> int:
        return self.linked_new + self.linked_existing + self.adopted + self.refreshed


@dataclass(frozen=True)
class _LocalPolicy:
    policy_id: int
    version: int
    policy_number: str
    insured_name: str
    deal_id: str | None
    customer_id: int | None
    account_type: str | None
    customer_party_id: int | None
    customer_party_is_person: bool
    customer_name: str


def _clean_deal_id(value) -> str | None:
    text = str(value or "").strip()
    return text if text.isdigit() and text != "0" else None


def _usable_name(contact: BitrixContact) -> bool:
    if not contact.first_name or not contact.last_name:
        return False
    return not is_organization_name(f"{contact.first_name} {contact.last_name}")


def _same_name(local: str, contact: BitrixContact) -> bool:
    remote = f"{contact.first_name} {contact.last_name}".strip()
    return " ".join(local.split()).casefold() == " ".join(remote.split()).casefold()


class BitrixContactImportService:
    READY_NEW = READY_NEW
    READY_EXISTING = READY_EXISTING
    REFRESH = REFRESH
    ADOPTABLE = ADOPTABLE
    CONFLICT = CONFLICT
    REVIEW = REVIEW
    NO_DEAL = NO_DEAL

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor
        self.audit = AuditService(session)
        self.telemetry = TelemetryService(session)

    # -- preview -------------------------------------------------------------

    def _load_local(self, tenant_id: int) -> tuple[list[_LocalPolicy], dict[str, int]]:
        rows = (
            self.session.query(Policy, Account, PolicyMaster)
            .outerjoin(Account, Policy.account_id == Account.id)
            .outerjoin(PolicyMaster, Policy.policy_master_id == PolicyMaster.id)
            .order_by(Policy.id)
            .all()
        )
        customer_ids = {policy.customer_id for policy, _, _ in rows if policy.customer_id}
        customers = {
            customer.id: customer
            for customer in (
                self.session.query(Customer).filter(Customer.id.in_(customer_ids)).all()
                if customer_ids
                else []
            )
        }
        party_ids = {c.party_id for c in customers.values() if c.party_id}
        parties = {
            party.id: party
            for party in (
                self.session.query(Party).filter(Party.id.in_(party_ids)).all() if party_ids else []
            )
        }
        local: list[_LocalPolicy] = []
        for policy, account, master in rows:
            if master is not None and int(master.tenant_id) != tenant_id:
                continue
            if account is not None and int(account.tenant_id) != tenant_id:
                continue
            customer = customers.get(policy.customer_id) if policy.customer_id else None
            party = parties.get(customer.party_id) if customer and customer.party_id else None
            person = (
                party is not None
                and party.party_type == "person"
                and party.status == "active"
                and int(party.tenant_id) == tenant_id
            )
            local.append(
                _LocalPolicy(
                    policy_id=int(policy.id),
                    version=int(policy.version),
                    policy_number=str(policy.policy_number or ""),
                    insured_name=str(policy.insured_name or policy.business_name or ""),
                    deal_id=_clean_deal_id(policy.bitrix_deal_id),
                    customer_id=int(policy.customer_id) if policy.customer_id else None,
                    account_type=account.account_type if account is not None else None,
                    customer_party_id=int(party.id) if person else None,
                    customer_party_is_person=person,
                    customer_name=str(customer.full_name or "") if customer else "",
                )
            )
        linked = {
            str(ref.external_id): int(ref.party_id)
            for ref in self.session.query(ExternalReference).filter_by(
                tenant_id=tenant_id, source_system=SOURCE_SYSTEM, external_type=EXTERNAL_TYPE
            )
            if ref.party_id is not None
        }
        return local, linked

    def end_read_transaction(self) -> None:
        """Release the connection before slow, rate-limited Bitrix calls."""
        if self.session.in_transaction():
            self.session.commit()

    def fetch_preview(self, client: BitrixClient, *, tenant_id: int) -> BitrixContactPreview:
        tenant_id = int(tenant_id)
        local, linked = self._load_local(tenant_id)
        self.end_read_transaction()

        deal_ids = sorted({p.deal_id for p in local if p.deal_id}, key=int)
        links: dict[str, BitrixDealContacts] = {}
        contacts: dict[str, BitrixContact] = {}
        links_ok = contacts_ok = True
        try:
            links = client.deal_contact_links(deal_ids)
            links_ok = client.last_links_complete
        except BitrixApiError:
            links_ok = False
        primary_ids = sorted(
            {link.primary_contact_id for link in links.values() if link.primary_contact_id},
            key=int,
        )
        try:
            contacts = client.contact_details(primary_ids)
        except BitrixApiError:
            contacts_ok = False

        per_contact = Counter(
            links[p.deal_id].primary_contact_id
            for p in local
            if p.deal_id in links and links[p.deal_id].primary_contact_id
        )
        rows = [
            row
            for policy in local
            if (
                row := self._classify(
                    policy,
                    links=links,
                    links_ok=links_ok,
                    contacts=contacts,
                    contacts_ok=contacts_ok,
                    linked=linked,
                    per_contact=per_contact,
                )
            )
            is not None
        ]
        return BitrixContactPreview(
            rows=tuple(rows),
            complete=links_ok and contacts_ok,
            created_at=datetime.utcnow(),
        )

    def _classify(
        self,
        policy: _LocalPolicy,
        *,
        links: dict[str, BitrixDealContacts],
        links_ok: bool,
        contacts: dict[str, BitrixContact],
        contacts_ok: bool,
        linked: dict[str, int],
        per_contact: Counter,
    ) -> BitrixContactRow | None:
        base = {
            "policy_id": policy.policy_id,
            "policy_version": policy.version,
            "policy_number": policy.policy_number,
            "insured_name": policy.insured_name,
            "deal_id": policy.deal_id,
            "customer_id": policy.customer_id,
        }

        def review(reason: str, **extra) -> BitrixContactRow:
            return BitrixContactRow(**base, status=REVIEW, reason=reason, **extra)

        if not policy.deal_id:
            # Assigned policies without a deal have nothing to import.
            return None if policy.customer_id else BitrixContactRow(**base, status=NO_DEAL)
        link = links.get(policy.deal_id)
        if link is None:
            return review("deal_missing_in_bitrix" if links_ok else "lookup_failed")
        contact_id = link.primary_contact_id
        if contact_id is None:
            return review("no_contact")
        contact = contacts.get(contact_id)
        if contact is None:
            return review(
                "contact_missing_in_bitrix" if contacts_ok else "lookup_failed",
                contact_id=contact_id,
            )
        shown = {
            "contact_id": contact_id,
            "contact_name": f"{contact.first_name} {contact.last_name}".strip(),
            "first_name": contact.first_name,
            "last_name": contact.last_name,
            "points": tuple(contact_point_inputs(contact.phones, contact.emails)),
        }
        shared = per_contact[contact_id] > SHARED_CONTACT_LIMIT
        linked_party = linked.get(contact_id)

        if not policy.customer_id:
            if policy.account_type != "commercial":
                return review("account_not_commercial", **shown)
            if shared:
                return review("contact_shared", **shown)
            if linked_party is not None:
                return BitrixContactRow(**base, status=READY_EXISTING, **shown)
            if not _usable_name(contact):
                return review("contact_name_unusable", **shown)
            return BitrixContactRow(**base, status=READY_NEW, **shown)

        if not policy.customer_party_is_person or policy.customer_party_id is None:
            return review("customer_without_person_party", **shown)
        name_differs = not _same_name(policy.customer_name, contact)
        if linked_party == policy.customer_party_id:
            return BitrixContactRow(**base, status=REFRESH, name_differs=name_differs, **shown)
        own_contact = next(
            (cid for cid, pid in linked.items() if pid == policy.customer_party_id), None
        )
        if own_contact is not None:
            return BitrixContactRow(
                **base, status=CONFLICT, reason="linked_to_other_contact", **shown
            )
        if linked_party is not None:
            return review("contact_linked_elsewhere", **shown)
        if shared:
            return review("contact_shared", **shown)
        return BitrixContactRow(**base, status=ADOPTABLE, name_differs=name_differs, **shown)

    # -- apply ---------------------------------------------------------------

    def apply(
        self,
        preview: BitrixContactPreview,
        *,
        tenant_id: int,
        selected_adoptions: set[int],
        correlation_id: str | None,
    ) -> BitrixContactApplyResult:
        tenant_id = int(tenant_id)
        result = BitrixContactApplyResult()
        rows = sorted(
            (
                row
                for row in preview.rows
                if row.status in {READY_NEW, READY_EXISTING, REFRESH}
                or (row.status == ADOPTABLE and row.policy_id in selected_adoptions)
            ),
            key=lambda row: row.policy_id,
        )
        seen_at = datetime.utcnow()
        for start in range(0, len(rows), APPLY_BATCH_SIZE):
            audits: list[tuple[BitrixContactRow, str, object]] = []
            for row in rows[start : start + APPLY_BATCH_SIZE]:
                try:
                    with self.session.begin_nested():
                        outcome, points = self._apply_row(
                            row, tenant_id=tenant_id, seen_at=seen_at, correlation_id=correlation_id
                        )
                except _Skip as skip:
                    result.skipped.append((row.policy_id, skip.reason, skip.detail))
                    continue
                except ExternalReferenceConflict:
                    result.skipped.append(
                        (row.policy_id, "reference_conflict", SKIP_REASONS["reference_conflict"])
                    )
                    continue
                except StaleVersionError:
                    result.skipped.append((row.policy_id, "stale", SKIP_REASONS["stale"]))
                    continue
                except ValueError as exc:
                    result.skipped.append((row.policy_id, "assignment_rejected", str(exc)))
                    continue
                if outcome == "unchanged":
                    result.unchanged += 1
                    continue
                setattr(result, outcome, getattr(result, outcome) + 1)
                audits.append((row, outcome, points))
            for row, outcome, points in audits:
                self._record_audit(row, outcome, points, correlation_id=correlation_id)
            self.session.commit()

        self.telemetry.record_event(
            "bitrix_contact_import_applied",
            category="integration",
            status="success" if not result.skipped else "partial_failure",
            count_value=result.applied,
            correlation_id=correlation_id,
            metadata={
                "source": "bitrix",
                "linked_new_count": result.linked_new,
                "linked_existing_count": result.linked_existing,
                "adopted_count": result.adopted,
                "refreshed_count": result.refreshed,
                "unchanged_count": result.unchanged,
                "skipped_count": len(result.skipped),
            },
        )
        return result

    def _apply_row(
        self,
        row: BitrixContactRow,
        *,
        tenant_id: int,
        seen_at: datetime,
        correlation_id: str | None,
    ):
        policy = self.session.get(Policy, row.policy_id)
        if (
            policy is None
            or int(policy.version) != row.policy_version
            or policy.customer_id != row.customer_id
            or _clean_deal_id(policy.bitrix_deal_id) != row.deal_id
        ):
            raise _Skip("stale")
        refs = ExternalReferenceService(self.session)
        identity = IdentityService(self.session, actor=self.actor)
        link = {
            "tenant_id": tenant_id,
            "source_system": SOURCE_SYSTEM,
            "external_type": EXTERNAL_TYPE,
            "external_id": row.contact_id,
        }

        if row.status in {READY_NEW, READY_EXISTING}:
            # An earlier row of this apply may have created the person already.
            party = refs.find_party(**link)
            if party is None and row.status == READY_EXISTING:
                raise _Skip("stale")
            key = f"bitrix-contact:{policy.id}:{row.contact_id}"
            if party is None:
                decision = identity.resolve_customer_assignment(
                    policy_id=policy.id,
                    customer_id=None,
                    account_id=None,
                    expected_version=row.policy_version,
                    idempotency_key=key,
                    tenant_id=tenant_id,
                    correlation_id=correlation_id,
                    create_first_name=row.first_name,
                    create_last_name=row.last_name,
                    evidence_categories=[EVIDENCE_CATEGORY],
                )
                customer = self.session.get(Customer, decision.customer_id)
                party_id = int(customer.party_id)
                refs.link_party(party_id=party_id, seen_at=seen_at, **link)
                outcome = "linked_new"
            else:
                customer = identity.ensure_customer_for_party(
                    tenant_id=tenant_id, party_id=party.id
                )
                identity.resolve_customer_assignment(
                    policy_id=policy.id,
                    customer_id=customer.id,
                    account_id=None,
                    expected_version=row.policy_version,
                    idempotency_key=key,
                    tenant_id=tenant_id,
                    correlation_id=correlation_id,
                    evidence_categories=[EVIDENCE_CATEGORY],
                )
                party_id = int(party.id)
                refs.link_party(party_id=party_id, seen_at=seen_at, **link)
                outcome = "linked_existing"
        else:
            customer = self.session.get(Customer, row.customer_id)
            if customer is None or customer.party_id is None:
                raise _Skip("stale")
            party_id = int(customer.party_id)
            refs.link_party(party_id=party_id, seen_at=seen_at, **link)
            outcome = "adopted" if row.status == ADOPTABLE else "refreshed"

        points = PartyContactService(self.session).sync_source_points(
            tenant_id=tenant_id,
            party_id=party_id,
            source=POINT_SOURCE,
            points=list(row.points),
            seen_at=seen_at,
            complete=True,
        )
        if outcome == "refreshed" and not points.changed:
            outcome = "unchanged"
        return outcome, points

    def _record_audit(self, row: BitrixContactRow, outcome: str, points, *, correlation_id):
        self.audit.record(
            "integration.bitrix_contact_points_updated"
            if outcome == "refreshed"
            else "integration.bitrix_contact_linked",
            category="integration",
            outcome="success",
            actor=self.actor,
            correlation_id=correlation_id,
            object_type="policy",
            object_id=row.policy_id,
            metadata={
                "source": "bitrix",
                "contact_ref": f"bitrix_contact#{private_hash(row.contact_id)}",
                "import_status": outcome,
                "points_added": points.added,
                "points_updated": points.updated,
                "points_ended": points.ended,
            },
            commit=False,
        )


class _Skip(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason
        self.detail = SKIP_REASONS.get(reason, reason)

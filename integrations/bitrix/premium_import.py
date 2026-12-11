"""Bitrix premium import matching and apply workflow."""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from core.application.policy_persistence import PolicyPersistenceService
from core.audit import AuditActor, AuditService
from core.database import ExternalPremiumSnapshot, Policy
from core.duplicate_detection import normalize_policy_number
from core.external_premium import INTEGRATION_BITRIX_PREMIUM, premium_values_differ
from core.history_service import HistoryService
from core.premium_metadata import PREMIUM_SOURCE_BITRIX, should_apply_bitrix_premium, utcnow
from core.telemetry import TelemetryService
from integrations.bitrix.client import (
    NEW_EXPIRATION_DATE_FIELD,
    NEW_INSURANCE_COMPANY_FIELD,
    NEW_POLICY_NUMBER_FIELD,
    PREMIUM_PRICE_FIELD,
    RESPONSIBLE_AGENT_FIELD,
    SALES_MANAGER_FIELD,
    BitrixApiError,
    BitrixClient,
    parse_bitrix_money,
)
from integrations.bitrix.policy_numbers import read_policy_number
from policyextract._redaction import private_hash

logger = logging.getLogger(__name__)


def _first_id(value) -> str | None:
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    text = str(value or "").strip()
    return text if text.isdigit() and text != "0" else None


@dataclass(frozen=True)
class BitrixPremiumRecord:
    deal_id: str
    policy_number: str
    premium: str
    premium_amount: str
    premium_currency: str
    has_premium: bool = True
    expiration_date: str | None = None
    carrier_id: str | None = None
    carrier_name: str | None = None
    stage_id: str | None = None
    stage_name: str | None = None
    contact_id: str | None = None
    sales_manager_id: str | None = None
    responsible_agent_id: str | None = None
    contact_email: str | None = None
    sales_manager_name: str | None = None
    responsible_agent_name: str | None = None
    # True when the lookup ran and answered; an empty value then means "none".
    contact_lookup_ok: bool = False
    user_lookup_ok: bool = False

    @classmethod
    def from_item(
        cls,
        item: dict,
        *,
        carrier_options: dict[str, str] | None = None,
        stage_options: dict[str, str] | None = None,
    ) -> BitrixPremiumRecord | None:
        money = parse_bitrix_money(item.get(PREMIUM_PRICE_FIELD))
        # A note typed after the number is ignored; an unreadable field matches nothing.
        policy_number = read_policy_number(item.get(NEW_POLICY_NUMBER_FIELD)).number or ""
        if not policy_number:
            return None
        carrier_id = str(item.get(NEW_INSURANCE_COMPANY_FIELD) or "").strip() or None
        carrier_name = (carrier_options or {}).get(carrier_id or "")
        stage_id = str(item.get("stageId") or "").strip() or None
        return cls(
            deal_id=str(item.get("id") or "").strip(),
            policy_number=policy_number,
            premium=money.display if money else "",
            premium_amount=str(money.amount) if money else "",
            premium_currency=money.currency.upper() if money else "",
            has_premium=bool(money),
            expiration_date=str(item.get(NEW_EXPIRATION_DATE_FIELD) or "").strip() or None,
            carrier_id=carrier_id,
            carrier_name=carrier_name,
            stage_id=stage_id,
            stage_name=(stage_options or {}).get(stage_id or ""),
            contact_id=_first_id(item.get("contactIds")) or _first_id(item.get("contactId")),
            sales_manager_id=_first_id(item.get(SALES_MANAGER_FIELD)),
            responsible_agent_id=_first_id(item.get(RESPONSIBLE_AGENT_FIELD)),
        )


@dataclass(frozen=True)
class BitrixPremiumMatch:
    status: str
    reason: str
    bitrix: BitrixPremiumRecord
    policy_id: int | None = None
    local_policy_number: str | None = None
    local_premium: str | None = None
    premium_changed: bool = False
    # The Bitrix amount differs, but the local premium was entered manually
    # or by extraction, so import keeps it (see should_apply_bitrix_premium).
    premium_protected: bool = False
    # One local policy and one Bitrix deal share this number, so the deal link and
    # deal people can be stored even when the premium itself is not imported.
    links_policy: bool = False
    # Policy.version at preview time. Apply refuses a match whose policy has
    # been edited since, so a stale preview cannot roll back a newer premium.
    policy_version: int | None = None


@dataclass(frozen=True)
class BitrixPremiumApplyResult:
    updated_count: int
    unchanged_count: int
    skipped_count: int
    skipped_protected_count: int
    protected_mismatch_count: int
    metadata_updated_count: int
    failed_count: int
    messages: list[str]
    # Deals that failed or went stale before they could be applied: worth
    # reading again on the next run.
    retry_deal_ids: tuple[str, ...] = ()
    # Deals left alone because Bitrix no longer shows what the preview showed.
    changed_in_bitrix_count: int = 0


def records_from_client(
    client: BitrixClient,
    *,
    max_records: int | None = 500,
    stage_ids: list[str] | None = None,
    require_premium: bool = True,
) -> list[BitrixPremiumRecord]:
    return records_from_items(
        client,
        client.fetch_premium_deals(
            max_records=max_records,
            stage_ids=stage_ids,
            require_premium=require_premium,
        ),
    )


def records_from_items(client: BitrixClient, items: Iterable[dict]) -> list[BitrixPremiumRecord]:
    """Premium records for already-fetched deal items (carrier and stage names resolved)."""
    items = list(items)
    if not items:
        return []
    carrier_options = client.enum_options(NEW_INSURANCE_COMPANY_FIELD)
    stage_options = client.stage_options()
    records: list[BitrixPremiumRecord] = []
    for item in items:
        record = BitrixPremiumRecord.from_item(
            item,
            carrier_options=carrier_options,
            stage_options=stage_options,
        )
        if record:
            records.append(record)
    return records


def listing_truncated(client: BitrixClient) -> bool:
    """Whether the last deal listing stopped at max_records before the end."""
    return getattr(client, "last_list_truncated", False) is True


def _still_matches(policy: Policy, match: BitrixPremiumMatch) -> bool:
    """Recheck a match made before provider calls; the policy may have changed."""
    return bool(policy.policy_number) and normalize_policy_number(
        policy.policy_number
    ) == normalize_policy_number(match.bitrix.policy_number)


def _preview_is_current(policy: Policy, match: BitrixPremiumMatch) -> bool:
    """False when the policy was edited after the preview that produced ``match``.

    A preview without a recorded version predates the guard and cannot prove
    freshness, so it must be fetched again.
    """
    if match.policy_version is None:
        return False
    return int(policy.version or 0) == int(match.policy_version)


def _amount(value: str) -> Decimal | str:
    try:
        return Decimal(value)
    except (InvalidOperation, ValueError):
        return value


def _deal_state(record: BitrixPremiumRecord) -> tuple:
    """The deal fields apply acts on: the number it matches by, the premium it
    writes, the people it links, and the stage the preview was filtered by.

    Carrier and expiration are shown but never written, so they are left out.
    """
    return (
        normalize_policy_number(record.policy_number),
        record.has_premium,
        _amount(record.premium_amount or ""),
        (record.premium_currency or "").upper(),
        record.stage_id or None,
        record.contact_id or None,
        record.sales_manager_id or None,
        record.responsible_agent_id or None,
    )


@dataclass(frozen=True)
class BitrixRecheck:
    """Previewed matches split by whether Bitrix still shows the same deal."""

    current: list[BitrixPremiumMatch]
    changed: list[BitrixPremiumMatch]


def recheck_with_bitrix(
    client: BitrixClient, matches: Iterable[BitrixPremiumMatch]
) -> BitrixRecheck:
    """Read the previewed deals again just before apply.

    A stored preview can be up to its TTL old, and someone may have edited the
    deal in Bitrix since. A deal that is gone, lost its number, or differs in a
    field apply acts on goes to ``changed``. Call this with no database
    transaction open. Raises ``BitrixApiError`` when Bitrix cannot answer in
    full, so the caller applies nothing rather than unverified values.
    """
    matches = list(matches)
    if not matches:
        return BitrixRecheck(current=[], changed=[])
    items = client.fetch_deals_by_ids([match.bitrix.deal_id for match in matches])
    if listing_truncated(client):
        raise BitrixApiError("Bitrix did not return every previewed deal.")
    fresh: dict[str, tuple | None] = {}
    for item in items:
        deal_id = str(item.get("id") or "").strip()
        record = BitrixPremiumRecord.from_item(item)
        fresh[deal_id] = _deal_state(record) if record is not None else None
    current: list[BitrixPremiumMatch] = []
    changed: list[BitrixPremiumMatch] = []
    for match in matches:
        state = fresh.get(match.bitrix.deal_id)
        if state is not None and state == _deal_state(match.bitrix):
            current.append(match)
        else:
            changed.append(match)
    # The deal still names the same people, but their email or display name
    # may have changed since the preview: look them up again, as the preview
    # did, so apply never writes a stale contact email. A failed lookup marks
    # the values unknown and apply keeps what the policy has.
    current, _ = resolve_deal_people(client, current)
    return BitrixRecheck(current=current, changed=changed)


def with_bitrix_changes(
    result: BitrixPremiumApplyResult, changed: Iterable[BitrixPremiumMatch]
) -> BitrixPremiumApplyResult:
    """Count deals that ``recheck_with_bitrix`` held back as skipped, with a reason."""
    changed = list(changed)
    if not changed:
        return result
    deal_ids = {match.bitrix.deal_id for match in changed if match.bitrix.deal_id}
    return replace(
        result,
        skipped_count=result.skipped_count + len(changed),
        changed_in_bitrix_count=result.changed_in_bitrix_count + len(changed),
        messages=[
            *result.messages,
            f"{len(changed):,} deal(s) changed in Bitrix since the preview and were not "
            "applied; fetch the preview again.",
        ],
        retry_deal_ids=tuple(sorted(set(result.retry_deal_ids) | deal_ids)),
    )


@dataclass(frozen=True)
class BitrixPeopleLookup:
    resolved: int = 0
    contact_lookup_failed: bool = False
    user_lookup_failed: bool = False


def resolve_deal_people(
    client: BitrixClient,
    matches: list[BitrixPremiumMatch],
) -> tuple[list[BitrixPremiumMatch], BitrixPeopleLookup]:
    """Fill contact email and employee names for deals linked to one policy.

    A failed lookup (for example a webhook without the user_basic scope) leaves
    the values empty; premium sync still proceeds.
    """
    targets = [match for match in matches if match.links_policy]
    if not targets:
        return matches, BitrixPeopleLookup()
    emails: dict[str, str] = {}
    names: dict[str, str] = {}
    contact_failed = False
    user_failed = False
    try:
        emails = client.contact_emails(match.bitrix.contact_id for match in targets)
    except BitrixApiError as exc:
        contact_failed = True
        logger.warning("Bitrix contact lookup failed: %s", type(exc).__name__)
    try:
        names = client.user_names(
            user_id
            for match in targets
            for user_id in (match.bitrix.sales_manager_id, match.bitrix.responsible_agent_id)
        )
    except BitrixApiError as exc:
        user_failed = True
        logger.warning("Bitrix user lookup failed: %s", type(exc).__name__)

    resolved = 0
    enriched: list[BitrixPremiumMatch] = []
    for match in matches:
        if not match.links_policy:
            enriched.append(match)
            continue
        record = match.bitrix
        people = replace(
            record,
            contact_email=emails.get(record.contact_id or ""),
            sales_manager_name=names.get(record.sales_manager_id or ""),
            responsible_agent_name=names.get(record.responsible_agent_id or ""),
            contact_lookup_ok=not contact_failed,
            user_lookup_ok=not user_failed,
        )
        if people.contact_email or people.sales_manager_name or people.responsible_agent_name:
            resolved += 1
        enriched.append(replace(match, bitrix=people))
    return enriched, BitrixPeopleLookup(
        resolved=resolved,
        contact_lookup_failed=contact_failed,
        user_lookup_failed=user_failed,
    )


def apply_bitrix_metadata(
    policy: Policy, match: BitrixPremiumMatch, *, synced_at: datetime | None = None
) -> bool:
    """Update Bitrix link metadata on a matched policy. Returns True when fields changed.

    ``premium_synced_at`` is stamped only when something changed, so a sync
    that finds nothing new leaves the policy row (and its version) alone.
    """
    synced = synced_at or utcnow()
    changed = False
    deal_changed = policy.bitrix_deal_id != match.bitrix.deal_id
    if deal_changed:
        policy.bitrix_deal_id = match.bitrix.deal_id
        changed = True
    if policy.premium_match_status != match.status:
        policy.premium_match_status = match.status
        changed = True
    # A successful lookup is authoritative, so an empty answer clears the old
    # value (a removed contact must not keep receiving COI CCs). A failed lookup
    # keeps what we had, unless the policy now points at a different deal.
    record = match.bitrix
    # The sales manager is a field of the deal itself, not a lookup.
    manager_id = record.sales_manager_id or None
    if policy.bitrix_sales_manager_id != manager_id:
        policy.bitrix_sales_manager_id = manager_id
        changed = True
    for column, value, looked_up in (
        ("bitrix_contact_email", record.contact_email, record.contact_lookup_ok),
        ("bitrix_sales_manager_name", record.sales_manager_name, record.user_lookup_ok),
        ("bitrix_responsible_agent_name", record.responsible_agent_name, record.user_lookup_ok),
    ):
        if not (looked_up or deal_changed):
            continue
        new_value = value or None
        if getattr(policy, column) != new_value:
            setattr(policy, column, new_value)
            changed = True
    if changed:
        policy.premium_synced_at = synced
    return changed


def apply_bitrix_external_premium_cache(policy: Policy, match: BitrixPremiumMatch) -> bool:
    """Persist latest CRM premium on the policy row for comparison."""
    if not match.bitrix.has_premium:
        return False
    changed = False
    if policy.bitrix_premium != match.bitrix.premium:
        policy.bitrix_premium = match.bitrix.premium
        changed = True
    if policy.bitrix_premium_amount != match.bitrix.premium_amount:
        policy.bitrix_premium_amount = match.bitrix.premium_amount
        changed = True
    if policy.bitrix_premium_currency != match.bitrix.premium_currency:
        policy.bitrix_premium_currency = match.bitrix.premium_currency
        changed = True
    return changed


def record_external_premium_snapshot(
    session: Session,
    policy: Policy,
    match: BitrixPremiumMatch,
    *,
    applied: bool,
    sync_run_id: int | None = None,
    synced_at: datetime | None = None,
) -> ExternalPremiumSnapshot | None:
    if not match.bitrix.has_premium:
        return None
    snapshot = ExternalPremiumSnapshot(
        policy_id=policy.id,
        integration=INTEGRATION_BITRIX_PREMIUM,
        external_deal_id=match.bitrix.deal_id,
        premium=match.bitrix.premium,
        premium_amount=match.bitrix.premium_amount,
        premium_currency=match.bitrix.premium_currency,
        match_status=match.status,
        applied_to_policy=applied,
        sync_run_id=sync_run_id,
        synced_at=synced_at or utcnow(),
    )
    session.add(snapshot)
    return snapshot


class BitrixPremiumImportService:
    """Matches Bitrix premium records to local policies by normalized policy number."""

    AUTO_MATCH = "auto_match"
    NEEDS_REVIEW = "needs_review"
    NO_MATCH = "no_match"

    def __init__(self, session: Session, actor: AuditActor | None = None):
        self.session = session
        self.actor = actor
        self.audit = AuditService(session)
        self.telemetry = TelemetryService(session)

    def fetch_preview(
        self,
        client: BitrixClient,
        *,
        max_records: int | None = 500,
        stage_ids: list[str] | None = None,
        require_premium: bool = True,
    ) -> list[BitrixPremiumMatch]:
        records = records_from_client(
            client,
            max_records=max_records,
            stage_ids=stage_ids,
            require_premium=require_premium,
        )
        matches = self.preview(records, complete=not listing_truncated(client))
        self.end_read_transaction()
        matches, _ = resolve_deal_people(client, matches)
        return matches

    def end_read_transaction(self) -> None:
        """Release the connection before slow, rate-limited provider calls."""
        if self.session.in_transaction():
            self.session.commit()

    def preview(
        self,
        records: Iterable[BitrixPremiumRecord],
        *,
        complete: bool = True,
        duplicate_counts: Mapping[str, int] | None = None,
    ) -> list[BitrixPremiumMatch]:
        """Match Bitrix records to local policies.

        ``complete`` says a deal's uniqueness for its number can be proven. A
        capped fetch cannot, so it never links deal people to a policy. By
        default uniqueness is counted within ``records``; a changed-only sync
        passes ``duplicate_counts`` from the deal index instead.
        """
        rows = list(records)
        if duplicate_counts is None:
            duplicate_counts = Counter(
                normalized
                for normalized in (normalize_policy_number(row.policy_number) for row in rows)
                if normalized
            )
        else:
            duplicate_counts = Counter(dict(duplicate_counts))
        policies_by_number = self._policies_by_normalized_number()
        matches: list[BitrixPremiumMatch] = []

        for record in rows:
            normalized = normalize_policy_number(record.policy_number)
            if not normalized:
                matches.append(
                    BitrixPremiumMatch("no_match", "Bitrix policy number is blank.", record)
                )
                continue
            candidates = policies_by_number.get(normalized, [])
            if not candidates:
                matches.append(
                    BitrixPremiumMatch(
                        self.NO_MATCH, "No local policy has this policy number.", record
                    )
                )
                continue
            if len(candidates) > 1:
                matches.append(
                    BitrixPremiumMatch(
                        self.NEEDS_REVIEW,
                        "Multiple local policies normalize to this number.",
                        record,
                    )
                )
                continue
            policy = candidates[0]
            unique_deal = duplicate_counts[normalized] == 1
            if not record.has_premium:
                matches.append(
                    BitrixPremiumMatch(
                        status=self.NEEDS_REVIEW,
                        reason="Bitrix record has no premium price.",
                        bitrix=record,
                        policy_id=policy.id,
                        local_policy_number=policy.policy_number,
                        local_premium=policy.premium or None,
                        premium_changed=False,
                        links_policy=unique_deal and complete,
                        policy_version=int(policy.version),
                    )
                )
                continue
            local_premium = policy.premium or ""
            premium_changed = premium_values_differ(local_premium, record.premium)
            premium_protected = premium_changed and not should_apply_bitrix_premium(policy)
            status = self.AUTO_MATCH
            reason = "Exact normalized policy number match."
            if duplicate_counts[normalized] > 1:
                status = self.NEEDS_REVIEW
                reason = "Multiple Bitrix premium records share this policy number."
            matches.append(
                BitrixPremiumMatch(
                    status=status,
                    reason=reason,
                    bitrix=record,
                    policy_id=policy.id,
                    local_policy_number=policy.policy_number,
                    local_premium=local_premium or None,
                    premium_changed=premium_changed,
                    premium_protected=premium_protected,
                    links_policy=complete and status == self.AUTO_MATCH,
                    policy_version=int(policy.version),
                )
            )

        return matches

    def apply_auto_matches(
        self,
        matches: Iterable[BitrixPremiumMatch],
        *,
        sync_run_id: int | None = None,
    ) -> BitrixPremiumApplyResult:
        updated = 0
        unchanged = 0
        skipped = 0
        skipped_protected = 0
        protected_mismatch = 0
        metadata_updated = 0
        failed = 0
        messages: list[str] = []
        history = HistoryService(self.session)
        pending_premium: list[tuple[Policy, BitrixPremiumMatch, list[dict]]] = []
        pending_metadata: list[tuple[Policy, BitrixPremiumMatch]] = []
        pending_snapshots: list[tuple[Policy, BitrixPremiumMatch, bool]] = []
        retry: set[str] = set()
        synced_at = utcnow()

        for match in matches:
            if match.status != self.AUTO_MATCH or match.policy_id is None:
                # Link-only deals (e.g. no premium) still carry the deal link and people.
                linked = self.session.get(Policy, match.policy_id) if match.links_policy else None
                if linked is not None and not _still_matches(linked, match):
                    retry.add(match.bitrix.deal_id)
                    skipped += 1
                elif linked is not None and not _preview_is_current(linked, match):
                    # Same guard as a premium: a stale preview must not put back
                    # a deal link or people someone changed since.
                    retry.add(match.bitrix.deal_id)
                    skipped += 1
                    messages.append(
                        f"Policy id {linked.id} changed since the preview; fetch again."
                    )
                elif linked is not None and apply_bitrix_metadata(
                    linked, match, synced_at=synced_at
                ):
                    linked.updated_at = synced_at
                    pending_metadata.append((linked, match))
                elif linked is not None:
                    unchanged += 1
                else:
                    skipped += 1
                continue
            policy = self.session.get(Policy, match.policy_id)
            if not policy:
                failed += 1
                messages.append(f"Policy id {match.policy_id} no longer exists.")
                continue
            if not _still_matches(policy, match):
                skipped += 1
                retry.add(match.bitrix.deal_id)
                messages.append(f"Policy id {policy.id} changed since the match; fetch again.")
                continue
            if not _preview_is_current(policy, match):
                skipped += 1
                retry.add(match.bitrix.deal_id)
                messages.append(f"Policy id {policy.id} changed since the preview; fetch again.")
                continue

            # Check and apply canonical premium content before touching
            # Bitrix-only metadata/cache fields. A legacy policy with no M5
            # baseline must fail closed without any mutation.
            metadata_changed = False
            cache_changed = False
            apply_premium = should_apply_bitrix_premium(policy)
            premium_payload: dict = {}
            premium_applied = False
            if apply_premium and match.bitrix.has_premium:
                premium_payload = {
                    "premium": match.bitrix.premium,
                    "premium_amount": match.bitrix.premium_amount,
                    "premium_currency": match.bitrix.premium_currency,
                    "premium_source": PREMIUM_SOURCE_BITRIX,
                }
            elif not apply_premium and match.bitrix.has_premium:
                skipped_protected += 1
                if premium_values_differ(policy.premium, match.bitrix.premium):
                    protected_mismatch += 1

            is_changed = False
            changes: list[dict] = []
            if premium_payload:
                is_changed, changes, _ = history.preview_changes(
                    policy, {"policy": premium_payload}
                )

            if is_changed and apply_premium and match.bitrix.has_premium:
                try:
                    result = PolicyPersistenceService(
                        self.session, actor=self.actor
                    ).apply_bitrix_premium_update(policy, match, premium_payload, synced_at)
                except Exception as exc:
                    failed += 1
                    retry.add(match.bitrix.deal_id)
                    messages.append(
                        f"Policy id {policy.id} premium update failed: {type(exc).__name__}"
                    )
                    continue
                if not result.success:
                    failed += 1
                    retry.add(match.bitrix.deal_id)
                    messages.append(
                        f"Policy id {policy.id} premium update failed: {result.message}"
                    )
                    continue
                premium_applied = not result.no_change
                if not result.no_change:
                    is_changed = True
                else:
                    is_changed = False

            metadata_changed = apply_bitrix_metadata(policy, match, synced_at=synced_at)
            cache_changed = apply_bitrix_external_premium_cache(policy, match)
            if (cache_changed or premium_applied) and not metadata_changed:
                policy.premium_synced_at = synced_at

            # A snapshot records a new Bitrix premium, or one applied here; a
            # sync that reads the same premium again adds nothing.
            if match.bitrix.has_premium and (premium_applied or cache_changed):
                pending_snapshots.append((policy, match, premium_applied))

            if is_changed:
                policy.updated_at = synced_at
                pending_premium.append((policy, match, changes))
            elif metadata_changed or cache_changed:
                policy.updated_at = synced_at
                pending_metadata.append((policy, match))
            else:
                unchanged += 1

        if pending_premium or pending_metadata or pending_snapshots:
            try:
                for policy, match, applied in pending_snapshots:
                    record_external_premium_snapshot(
                        self.session,
                        policy,
                        match,
                        applied=applied,
                        sync_run_id=sync_run_id,
                        synced_at=synced_at,
                    )
                for policy, match, changes in pending_premium:
                    self._record_policy_update(policy, match, changes)
                for policy, match in pending_metadata:
                    self._record_metadata_update(policy, match)
                self.session.commit()
                updated = len(pending_premium)
                metadata_updated = len(pending_metadata)
            except Exception as exc:
                self.session.rollback()
                failed_ids = {policy.id for policy, _, _ in pending_premium}
                failed_ids |= {policy.id for policy, _ in pending_metadata}
                failed_ids |= {policy.id for policy, _, _ in pending_snapshots}
                failed = len(failed_ids)
                retry |= {match.bitrix.deal_id for _, match, _ in pending_premium}
                retry |= {match.bitrix.deal_id for _, match in pending_metadata}
                retry |= {match.bitrix.deal_id for _, match, _ in pending_snapshots}
                messages.append(f"Batch premium import failed: {type(exc).__name__}: {exc}")

        self.telemetry.record_event(
            "bitrix_premium_import_applied",
            category="integration",
            status="success" if failed == 0 else "partial_failure",
            count_value=updated,
            metadata={
                "source": "bitrix",
                "succeeded_count": updated,
                "metadata_updated_count": metadata_updated,
                "skipped_protected_count": skipped_protected,
                "protected_mismatch_count": protected_mismatch,
                "failed_count": failed,
                "queued_count": skipped,
            },
        )
        return BitrixPremiumApplyResult(
            updated_count=updated,
            unchanged_count=unchanged,
            skipped_count=skipped,
            skipped_protected_count=skipped_protected,
            protected_mismatch_count=protected_mismatch,
            metadata_updated_count=metadata_updated,
            failed_count=failed,
            messages=messages,
            retry_deal_ids=tuple(sorted(deal_id for deal_id in retry if deal_id)),
        )

    def _policies_by_normalized_number(self) -> dict[str, list[Policy]]:
        mapping: dict[str, list[Policy]] = defaultdict(list)
        for policy in self.session.query(Policy).filter(Policy.policy_number.isnot(None)).all():
            normalized = normalize_policy_number(policy.policy_number)
            if normalized:
                mapping[normalized].append(policy)
        return mapping

    def _record_policy_update(
        self, policy: Policy, match: BitrixPremiumMatch, changes: list[dict]
    ) -> None:
        self.audit.record(
            "integration.bitrix_premium_updated",
            category="integration",
            outcome="success",
            actor=self.actor,
            object_type="policy",
            object_id=policy.id,
            metadata={
                "source": "bitrix",
                "changed_fields": [change.get("field") for change in changes],
                "reason": f"bitrix_deal#{private_hash(match.bitrix.deal_id)}",
            },
        )

    def _record_metadata_update(self, policy: Policy, match: BitrixPremiumMatch) -> None:
        self.audit.record(
            "integration.bitrix_premium_metadata_updated",
            category="integration",
            outcome="success",
            actor=self.actor,
            object_type="policy",
            object_id=policy.id,
            metadata={
                "source": "bitrix",
                "reason": f"bitrix_deal#{private_hash(match.bitrix.deal_id)}",
                "premium_protected": True,
            },
        )

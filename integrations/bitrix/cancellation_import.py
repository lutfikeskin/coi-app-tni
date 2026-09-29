"""Import Bitrix deals in the Canceled stage as policy cancellations.

Preview reads local policies, closes the transaction, then lists the canceled
deals; it writes nothing. A deal matches a local policy by the same normalized
policy number rule as the premium sync, or by the policy's existing deal link.
Reasons come only from Bitrix's "Canceled Reason" dropdown or from the admin;
the free text is shown and becomes the comment, never parsed into a reason.
Apply cancels through PolicyCancellationService with source ``bitrix``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime

from sqlalchemy.orm import Session

from core.application.errors import StaleVersionError
from core.application.policy_cancellations import (
    REASONS_BY_BITRIX_ID,
    REASONS_BY_CODE,
    SOURCE_BITRIX,
    CancellationError,
    PolicyCancellationService,
)
from core.application.policy_lifecycle import resolve_policy_status
from core.database import Account, Policy, PolicyCancellationEvent, PolicyMaster
from core.duplicate_detection import normalize_policy_number
from core.telemetry import TelemetryService
from integrations.bitrix.client import (
    CANCELED_DATE_FIELD,
    CANCELED_REASON_FIELD,
    CANCELED_REASON_TEXT_FIELD,
    NEW_POLICY_NUMBER_FIELD,
    BitrixClient,
)
from integrations.bitrix.policy_numbers import read_policy_number

READY = "ready"
NEEDS_REASON = "needs_reason"
ALREADY_CANCELED = "already_canceled"
REVIEW = "review"
STATUSES = (READY, NEEDS_REASON, ALREADY_CANCELED, REVIEW)
APPLY_BATCH_SIZE = 50
COMMENT_LIMIT = 2000

REVIEW_REASONS = {
    "several_local_policies": "The policy number matches more than one policy here",
    "several_canceled_deals": "More than one canceled Bitrix deal matches this policy",
    "linked_to_other_deal": "The policy is linked to a different Bitrix deal",
    "no_cancel_date": "Bitrix has no cancellation date on this deal",
    "date_outside_term": "The Bitrix cancellation date is outside this policy's term",
}


class IncompletePreviewError(ValueError):
    """The preview was built from a partial Bitrix listing and must not be applied."""


@dataclass(frozen=True)
class BitrixCancellationRow:
    policy_id: int
    policy_version: int
    policy_number: str
    insured_name: str
    deal_id: str
    status: str
    cancel_date: date | None
    reason_code: str | None
    bitrix_reason_text: str
    default_comment: str
    review_reason: str | None = None


@dataclass(frozen=True)
class BitrixCancellationPreview:
    rows: tuple[BitrixCancellationRow, ...]
    canceled_deals: int
    unmatched_deals: int
    complete: bool
    created_at: datetime

    def counts(self) -> dict[str, int]:
        counted: dict[str, int] = defaultdict(int)
        for row in self.rows:
            counted[row.status] += 1
        return {status: counted.get(status, 0) for status in STATUSES}


@dataclass
class BitrixCancellationApplyResult:
    canceled: int = 0
    skipped: list[tuple[int, str]] = field(default_factory=list)


@dataclass(frozen=True)
class _LocalPolicy:
    policy_id: int
    version: int
    policy_number: str
    insured_name: str
    deal_id: str | None
    effective_date: date | None
    expiration_date: date | None
    canceled: bool


def _parse_bitrix_date(value) -> date | None:
    text = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _text(value) -> str:
    return " ".join(str(value or "").split())[:COMMENT_LIMIT]


class BitrixCancellationImportService:
    def __init__(self, session: Session, cancellations: PolicyCancellationService):
        self.session = session
        self.cancellations = cancellations
        self.telemetry = TelemetryService(session)

    # -- preview -------------------------------------------------------------

    def _load_local(self, tenant_id: int) -> tuple[dict[str, list[_LocalPolicy]], set[str]]:
        rows = (
            self.session.query(Policy, Account, PolicyMaster)
            .outerjoin(Account, Policy.account_id == Account.id)
            .outerjoin(PolicyMaster, Policy.policy_master_id == PolicyMaster.id)
            .all()
        )
        by_number: dict[str, list[_LocalPolicy]] = defaultdict(list)
        for policy, account, master in rows:
            if master is not None and int(master.tenant_id) != tenant_id:
                continue
            if account is not None and int(account.tenant_id) != tenant_id:
                continue
            number = normalize_policy_number(policy.policy_number)
            local = _LocalPolicy(
                policy_id=int(policy.id),
                version=int(policy.version),
                policy_number=str(policy.policy_number or ""),
                insured_name=str(policy.insured_name or policy.business_name or ""),
                deal_id=str(policy.bitrix_deal_id).strip() if policy.bitrix_deal_id else None,
                effective_date=policy.effective_date,
                expiration_date=policy.expiration_date,
                canceled=resolve_policy_status(policy) == "canceled",
            )
            if number:
                by_number[number].append(local)
            if local.deal_id:
                by_number[f"deal:{local.deal_id}"].append(local)
        imported = {
            str(deal_id)
            for (deal_id,) in self.session.query(PolicyCancellationEvent.bitrix_deal_id).filter(
                PolicyCancellationEvent.tenant_id == tenant_id,
                PolicyCancellationEvent.bitrix_deal_id.isnot(None),
            )
        }
        return by_number, imported

    def not_yet_canceled(self, deals: list[dict], *, tenant_id: int) -> list[BitrixCancellationRow]:
        """Canceled deals that match a policy here that is not canceled yet. Writes nothing.

        Used to tell people about new Bitrix cancellations; applying them stays
        with the preview and a person's choice of reason.
        """
        by_number, imported = self._load_local(int(tenant_id))
        rows = []
        for deal in deals:
            deal_id = str(deal.get("id") or "").strip()
            if not deal_id:
                continue
            number = normalize_policy_number(
                read_policy_number(deal.get(NEW_POLICY_NUMBER_FIELD)).number
            )
            candidates = {p.policy_id: p for p in by_number.get(f"deal:{deal_id}", [])}
            for policy in by_number.get(number, []) if number else []:
                candidates.setdefault(policy.policy_id, policy)
            if not candidates:
                continue
            row = self._classify(deal, deal_id, list(candidates.values()), imported)
            if row.status != ALREADY_CANCELED:
                rows.append(row)
        return rows

    def fetch_preview(self, client: BitrixClient, *, tenant_id: int) -> BitrixCancellationPreview:
        tenant_id = int(tenant_id)
        by_number, imported = self._load_local(tenant_id)
        if self.session.in_transaction():
            # Release the connection before slow, rate-limited Bitrix calls.
            self.session.commit()
        deals = client.fetch_canceled_deals(client.canceled_stage_ids())
        complete = not client.last_list_truncated
        rows: list[BitrixCancellationRow] = []
        unmatched = 0
        for deal in deals:
            deal_id = str(deal.get("id") or "").strip()
            if not deal_id:
                continue
            number = normalize_policy_number(
                read_policy_number(deal.get(NEW_POLICY_NUMBER_FIELD)).number
            )
            candidates = {p.policy_id: p for p in by_number.get(f"deal:{deal_id}", [])}
            for policy in by_number.get(number, []) if number else []:
                candidates.setdefault(policy.policy_id, policy)
            if not candidates:
                unmatched += 1
                continue
            rows.append(self._classify(deal, deal_id, list(candidates.values()), imported))
        # Two canceled deals for one policy: which cancellation is real is a
        # human decision, so neither is applied.
        per_policy: dict[int, int] = defaultdict(int)
        for row in rows:
            per_policy[row.policy_id] += 1
        rows = [
            replace(row, status=REVIEW, review_reason="several_canceled_deals")
            if per_policy[row.policy_id] > 1 and row.status in {READY, NEEDS_REASON}
            else row
            for row in rows
        ]
        rows.sort(key=lambda row: (STATUSES.index(row.status), row.policy_number))
        return BitrixCancellationPreview(
            rows=tuple(rows),
            canceled_deals=len(deals),
            unmatched_deals=unmatched,
            complete=complete,
            created_at=datetime.utcnow(),
        )

    def _classify(
        self, deal: dict, deal_id: str, candidates: list[_LocalPolicy], imported: set[str]
    ) -> BitrixCancellationRow:
        policy = min(candidates, key=lambda p: p.policy_id)
        reason = REASONS_BY_BITRIX_ID.get(str(deal.get(CANCELED_REASON_FIELD) or "").strip())
        text = _text(deal.get(CANCELED_REASON_TEXT_FIELD))
        comment = text or _text(deal.get("comments"))
        cancel_date = _parse_bitrix_date(deal.get(CANCELED_DATE_FIELD))
        row = {
            "policy_id": policy.policy_id,
            "policy_version": policy.version,
            "policy_number": policy.policy_number,
            "insured_name": policy.insured_name,
            "deal_id": deal_id,
            "cancel_date": cancel_date,
            "reason_code": reason.code if reason else None,
            "bitrix_reason_text": text,
            "default_comment": comment,
        }
        review = None
        if len(candidates) > 1:
            review = "several_local_policies"
        elif policy.deal_id and policy.deal_id != deal_id:
            review = "linked_to_other_deal"
        elif policy.canceled or deal_id in imported:
            return BitrixCancellationRow(**row, status=ALREADY_CANCELED)
        elif cancel_date is None:
            review = "no_cancel_date"
        elif (policy.effective_date and cancel_date < policy.effective_date) or (
            policy.expiration_date and cancel_date > policy.expiration_date
        ):
            review = "date_outside_term"
        if review:
            return BitrixCancellationRow(**row, status=REVIEW, review_reason=review)
        return BitrixCancellationRow(**row, status=READY if reason else NEEDS_REASON)

    # -- apply ---------------------------------------------------------------

    def apply(
        self,
        preview: BitrixCancellationPreview,
        *,
        tenant_id: int,
        choices: dict[str, tuple[str, str]],
        actor_user_id: int | None,
        correlation_id: str | None,
    ) -> BitrixCancellationApplyResult:
        """Cancel ready rows, and needs-reason rows the admin gave a reason.

        ``choices`` maps Bitrix deal id to (reason code, comment) from the form;
        a chosen reason or edited comment overrides the preview's. A preview
        from an incomplete Bitrix read is refused.
        """
        if not preview.complete:
            raise IncompletePreviewError(
                "This preview came from an incomplete Bitrix read. Preview again."
            )
        result = BitrixCancellationApplyResult()
        rows = [row for row in preview.rows if row.status in {READY, NEEDS_REASON}]
        for start in range(0, len(rows), APPLY_BATCH_SIZE):
            for row in rows[start : start + APPLY_BATCH_SIZE]:
                chosen_reason, chosen_comment = choices.get(row.deal_id, ("", ""))
                reason_code = (chosen_reason or row.reason_code or "").strip()
                comment = (chosen_comment or "").strip() or row.default_comment
                if reason_code not in REASONS_BY_CODE:
                    result.skipped.append((row.policy_id, "No reason chosen"))
                    continue
                if not comment:
                    result.skipped.append((row.policy_id, "No comment"))
                    continue
                try:
                    with self.session.begin_nested():
                        self.cancellations.cancel(
                            policy_id=row.policy_id,
                            tenant_id=int(tenant_id),
                            reason_code=reason_code,
                            effective_date=row.cancel_date,
                            comment=comment,
                            expected_version=row.policy_version,
                            idempotency_key=f"bitrix-cancel:{row.policy_id}:{row.deal_id}",
                            source=SOURCE_BITRIX,
                            actor_user_id=actor_user_id,
                            bitrix_deal_id=row.deal_id,
                            bitrix_reason_text=row.bitrix_reason_text or None,
                            correlation_id=correlation_id,
                        )
                except StaleVersionError:
                    result.skipped.append((row.policy_id, "The policy changed after the preview"))
                    continue
                except CancellationError as exc:
                    result.skipped.append((row.policy_id, str(exc)))
                    continue
                result.canceled += 1
            self.session.commit()
        self.telemetry.record_event(
            "bitrix_cancellation_import_applied",
            category="integration",
            status="success" if not result.skipped else "partial_failure",
            count_value=result.canceled,
            correlation_id=correlation_id,
            metadata={
                "source": "bitrix",
                "succeeded_count": result.canceled,
                "failed_count": len(result.skipped),
            },
        )
        return result

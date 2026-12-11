"""Policy master/term lifecycle helpers."""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func

from core import business_time
from core.database import Policy, PolicyMaster, PolicyTerm
from utils.policy_number_utils import (
    normalize_policy_number_for_master_key,
    normalize_policy_number_for_matching,
)

DEFAULT_TENANT_ID = 1
_STATUS_ALIASES = {
    "cancelled": "canceled",
    "non-renewed": "non_renewed",
    "non renewed": "non_renewed",
    "nonrenewed": "non_renewed",
    "pending_cancellation": "pending_cancel",
    "pendingcancel": "pending_cancel",
}
_EXPLICIT_STATUS_PRECEDENCE = {
    "canceled",
    "expired",
    "future",
    "lapsed",
    "non_renewed",
    "pending_cancel",
    "replaced",
    "rescinded",
}
_STATUS_LABELS = {
    "active": "Active",
    "canceled": "Canceled",
    "expired": "Expired",
    "future": "Future",
    "lapsed": "Lapsed",
    "non_renewed": "Non-renewed",
    "pending_cancel": "Pending Cancel",
    "replaced": "Replaced",
    "rescinded": "Rescinded",
}
_STATUS_ICONS = {
    "active": "✅",
    "canceled": "❌",
    "expired": "⏰",
    "future": "🕒",
    "lapsed": "⚠️",
    "non_renewed": "⚠️",
    "pending_cancel": "⚠️",
    "replaced": "🔄",
    "rescinded": "⚠️",
}
_CURRENCY_CODE_PREFIX_RE = re.compile(r"^(?:USD|CAD|EUR|GBP)\s+", re.IGNORECASE)
_CURRENCY_CODE_SUFFIX_RE = re.compile(r"\s+(?:USD|CAD|EUR|GBP)$", re.IGNORECASE)


def _normalize_status(value: str | None) -> str:
    normalized = (value or "").strip().lower()
    if not normalized:
        return ""
    normalized = normalized.replace("-", "_").replace(" ", "_")
    normalized = re.sub(r"_+", "_", normalized).strip("_")
    return _STATUS_ALIASES.get(normalized, normalized)


def normalize_policy_status(value: str | None, *, default: str = "active") -> str:
    """Return canonical lowercase snake_case policy status."""
    return _normalize_status(value) or default


def legacy_status_label(value: str | None) -> str:
    """Return the Title Case legacy ``Policy.status`` compat label for a status."""
    canonical = normalize_policy_status(value)
    return _STATUS_LABELS.get(canonical, canonical.replace("_", " ").title())


def sync_policy_status_fields(
    policy: Policy,
    *,
    policy_status: str | None = None,
    status: str | None = None,
) -> str:
    """Keep ``Policy.policy_status`` (snake_case) and ``Policy.status`` (Title Case) in sync."""
    explicit_canonical = _normalize_status(policy_status)
    explicit_legacy = _normalize_status(status)
    if explicit_canonical or explicit_legacy:
        canonical = explicit_canonical or explicit_legacy
    else:
        current_canonical = _normalize_status(getattr(policy, "policy_status", None))
        current_legacy = _normalize_status(getattr(policy, "status", None))
        if current_canonical in _EXPLICIT_STATUS_PRECEDENCE:
            canonical = current_canonical
        elif current_legacy in _EXPLICIT_STATUS_PRECEDENCE:
            canonical = current_legacy
        else:
            canonical = current_canonical or current_legacy or "active"
    policy.policy_status = canonical
    policy.status = legacy_status_label(canonical)
    return canonical


def parse_written_premium_cents(*values: Any) -> int | None:
    """Parse structured or display premium values into integer cents using Decimal.

    Returns ``None`` when all candidate values are blank or unparseable.
    Never uses binary floating-point arithmetic.
    """
    for raw in values:
        if raw is None or isinstance(raw, bool):
            continue
        if isinstance(raw, (int, Decimal)):
            amount = Decimal(raw)
            if not amount.is_finite():
                continue
            return int((amount * Decimal(100)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        text = str(raw).strip()
        if not text:
            continue
        if "|" in text:
            text = text.partition("|")[0].strip()
        cleaned = text.replace("$", "").replace(",", "").strip()
        cleaned = _CURRENCY_CODE_PREFIX_RE.sub("", cleaned)
        cleaned = _CURRENCY_CODE_SUFFIX_RE.sub("", cleaned).strip()
        if not cleaned:
            continue
        try:
            amount = Decimal(cleaned)
        except (InvalidOperation, ValueError):
            continue
        if not amount.is_finite():
            continue
        return int((amount * Decimal(100)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return None


def _clean_optional_text(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


def normalize_policy_number(value: str | None) -> str:
    """Normalize for master/term storage keys (alphanumeric only)."""
    return normalize_policy_number_for_master_key(value)


def map_policy_status_to_term_status(policy_status: str | None) -> str:
    mapping = {
        "active": "active",
        "expired": "expired",
        "canceled": "canceled",
        "pending_cancel": "pending_cancel",
        "replaced": "rescinded",
        "rescinded": "rescinded",
        "future": "future",
        "lapsed": "lapsed",
        "non_renewed": "non_renewed",
    }
    return mapping.get(normalize_policy_status(policy_status), "active")


def sync_master_and_term_from_policy(
    master: PolicyMaster,
    term: PolicyTerm,
    policy: Policy,
    *,
    has_newer_term: bool = False,
) -> None:
    """Synchronize linked ``PolicyMaster`` and ``PolicyTerm`` fields from ``Policy``."""
    policy.policy_number_normalized = normalize_policy_number_for_matching(policy.policy_number)
    canonical_status = sync_policy_status_fields(policy)

    master.carrier_name = policy.carrier_name
    master.naic_number = policy.naic_number
    if policy.policy_number is not None and str(policy.policy_number).strip():
        master.policy_number_raw = policy.policy_number
    normalized_key = normalize_policy_number(policy.policy_number)
    if normalized_key:
        master.policy_number_normalized = normalized_key
    lob_code = (policy.policy_type or "").strip()
    if lob_code:
        master.lob_code = lob_code
    elif not master.lob_code:
        master.lob_code = "unknown"
    if policy.account_id is not None:
        master.account_id = policy.account_id
    if not has_newer_term:
        master.status = canonical_status

    term.effective_date = policy.effective_date
    term.expiration_date = policy.expiration_date
    term.term_status = map_policy_status_to_term_status(canonical_status)
    term.written_premium_cents = parse_written_premium_cents(
        policy.premium_amount,
        policy.premium,
    )
    currency = (policy.premium_currency or "").strip().upper()[:3]
    if currency:
        term.currency = currency
    term.master_policy_number = _clean_optional_text(policy.master_policy_number)
    term.certificate_number = _clean_optional_text(policy.certificate_number)
    if policy.policy_data_source and not term.source_system:
        term.source_system = policy.policy_data_source


def resolve_policy_status(policy: Policy, today: date | None = None) -> str:
    """Resolve current display status without mutating the policy row."""
    today = today or business_time.today()
    policy_status = _normalize_status(getattr(policy, "policy_status", None))
    if policy_status in _EXPLICIT_STATUS_PRECEDENCE:
        return policy_status

    legacy_status = _normalize_status(getattr(policy, "status", None))
    if legacy_status in _EXPLICIT_STATUS_PRECEDENCE:
        return legacy_status

    effective_date = getattr(policy, "effective_date", None)
    expiration_date = getattr(policy, "expiration_date", None)
    if effective_date and effective_date > today:
        return "future"
    if expiration_date and expiration_date < today:
        return "expired"
    return "active"


def policy_status_display(
    policy: Policy,
    today: date | None = None,
) -> tuple[str, str, str]:
    """Return resolved status, UI display text, and plain text label."""
    status = resolve_policy_status(policy, today=today)
    label = _STATUS_LABELS.get(status, status.replace("_", " ").title())
    icon = _STATUS_ICONS.get(status, "⚠️")
    return status, f"{icon} {label}", label


class PolicyLifecycleService:
    def __init__(self, session):
        self.session = session

    def _has_newer_term(self, master: PolicyMaster, term: PolicyTerm) -> bool:
        return (
            self.session.query(PolicyTerm.id)
            .filter(
                PolicyTerm.policy_master_id == master.id,
                PolicyTerm.term_sequence > term.term_sequence,
            )
            .first()
            is not None
        )

    def _next_term_sequence(self, master_id: int) -> int:
        max_sequence = (
            self.session.query(func.max(PolicyTerm.term_sequence))
            .filter(PolicyTerm.policy_master_id == master_id)
            .scalar()
        )
        return int(max_sequence or 0) + 1

    def _find_unoccupied_term(
        self,
        *,
        master_id: int,
        policy: Policy,
        master_policy_number: str | None,
        certificate_number: str | None,
    ) -> PolicyTerm | None:
        candidates = (
            self.session.query(PolicyTerm)
            .filter_by(
                policy_master_id=master_id,
                effective_date=policy.effective_date,
                expiration_date=policy.expiration_date,
                master_policy_number=master_policy_number,
                certificate_number=certificate_number,
            )
            .order_by(PolicyTerm.term_sequence.asc())
            .all()
        )
        for candidate in candidates:
            occupied_query = self.session.query(Policy.id).filter(
                Policy.policy_term_id == candidate.id
            )
            if policy.id is not None:
                occupied_query = occupied_query.filter(Policy.id != policy.id)
            if occupied_query.first() is None:
                return candidate
        return None

    def ensure_master_and_term(
        self,
        policy: Policy,
        *,
        tenant_id: int | None = None,
    ) -> tuple[int, int]:
        normalized_number = normalize_policy_number(policy.policy_number)
        policy.policy_number_normalized = normalize_policy_number_for_matching(policy.policy_number)
        canonical_status = sync_policy_status_fields(policy)
        lob_code = (policy.policy_type or "unknown").strip() or "unknown"
        master_policy_number = _clean_optional_text(policy.master_policy_number)
        certificate_number = _clean_optional_text(policy.certificate_number)

        term = (
            self.session.get(PolicyTerm, policy.policy_term_id) if policy.policy_term_id else None
        )
        master = (
            self.session.get(PolicyMaster, policy.policy_master_id)
            if policy.policy_master_id
            else None
        )
        if master is None and term is not None:
            master = self.session.get(PolicyMaster, term.policy_master_id)

        explicit_tenant_id: int | None = None
        if tenant_id is not None:
            explicit_tenant_id = int(tenant_id)
        elif term is not None and term.tenant_id is not None:
            explicit_tenant_id = int(term.tenant_id)
        elif master is not None and master.tenant_id is not None:
            explicit_tenant_id = int(master.tenant_id)
        elif policy.tenant_id is not None:
            explicit_tenant_id = int(policy.tenant_id)

        if master is None:
            if explicit_tenant_id is not None:
                master = (
                    self.session.query(PolicyMaster)
                    .filter_by(
                        tenant_id=explicit_tenant_id,
                        carrier_name=policy.carrier_name,
                        policy_number_normalized=normalized_number,
                    )
                    .first()
                )
            else:
                master = (
                    self.session.query(PolicyMaster)
                    .filter_by(
                        tenant_id=DEFAULT_TENANT_ID,
                        carrier_name=policy.carrier_name,
                        policy_number_normalized=normalized_number,
                    )
                    .first()
                )
                if master is None:
                    # Backwards-compat for callers that pre-create a non-default
                    # tenant master/term before instantiating a transient Policy
                    # without setting Policy.tenant_id.
                    fallback_masters = (
                        self.session.query(PolicyMaster)
                        .filter_by(
                            carrier_name=policy.carrier_name,
                            policy_number_normalized=normalized_number,
                        )
                        .order_by(PolicyMaster.id.asc())
                        .all()
                    )
                    for candidate_master in fallback_masters:
                        if (
                            self._find_unoccupied_term(
                                master_id=candidate_master.id,
                                policy=policy,
                                master_policy_number=master_policy_number,
                                certificate_number=certificate_number,
                            )
                            is not None
                        ):
                            master = candidate_master
                            break

        resolved_tenant_id = (
            explicit_tenant_id
            if explicit_tenant_id is not None
            else (
                int(master.tenant_id)
                if master is not None and master.tenant_id is not None
                else DEFAULT_TENANT_ID
            )
        )
        policy.tenant_id = resolved_tenant_id

        if master is None:
            master = PolicyMaster(
                tenant_id=resolved_tenant_id,
                account_id=policy.account_id,
                carrier_name=policy.carrier_name,
                naic_number=policy.naic_number,
                policy_number_raw=policy.policy_number or "",
                policy_number_normalized=normalized_number,
                lob_code=lob_code,
                status=canonical_status,
            )
            self.session.add(master)
            self.session.flush()

        if term is None:
            term = self._find_unoccupied_term(
                master_id=master.id,
                policy=policy,
                master_policy_number=master_policy_number,
                certificate_number=certificate_number,
            )

        if term is None:
            next_sequence = self._next_term_sequence(master.id)
            term = PolicyTerm(
                tenant_id=resolved_tenant_id,
                policy_master_id=master.id,
                term_sequence=next_sequence,
                effective_date=policy.effective_date,
                expiration_date=policy.expiration_date,
                term_status=map_policy_status_to_term_status(canonical_status),
                written_premium_cents=parse_written_premium_cents(
                    policy.premium_amount,
                    policy.premium,
                ),
                currency=(policy.premium_currency or "USD").strip().upper()[:3] or "USD",
                source_system=policy.policy_data_source or "legacy_policy",
                master_policy_number=master_policy_number,
                certificate_number=certificate_number,
            )
            self.session.add(term)
            self.session.flush()

        policy.policy_master_id = master.id
        policy.policy_term_id = term.id
        sync_master_and_term_from_policy(
            master,
            term,
            policy,
            has_newer_term=self._has_newer_term(master, term),
        )
        self.session.flush()
        return master.id, term.id

    def create_renewal_term(
        self,
        master_id: int,
        *,
        effective_date,
        expiration_date,
        term_status: str = "active",
        tenant_id: int | None = None,
        written_premium_cents: int | None = None,
        master_policy_number: str | None = None,
        certificate_number: str | None = None,
    ) -> int:
        master = self.session.get(PolicyMaster, master_id)
        resolved_tenant_id = (
            int(tenant_id)
            if tenant_id is not None
            else (
                int(master.tenant_id)
                if master is not None and master.tenant_id is not None
                else DEFAULT_TENANT_ID
            )
        )
        next_sequence = self._next_term_sequence(master_id)
        term = PolicyTerm(
            tenant_id=resolved_tenant_id,
            policy_master_id=master_id,
            term_sequence=next_sequence,
            effective_date=effective_date,
            expiration_date=expiration_date,
            term_status=map_policy_status_to_term_status(term_status),
            written_premium_cents=written_premium_cents,
            currency="USD",
            source_system="renewal",
            master_policy_number=_clean_optional_text(master_policy_number),
            certificate_number=_clean_optional_text(certificate_number),
        )
        self.session.add(term)
        self.session.flush()
        return term.id

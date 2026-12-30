"""Test helper for seeding a policy master/term and M5 baseline revision."""

from __future__ import annotations

from core.application.policy_revision_backfill import (
    BACKFILL_CHANGE_KIND,
    BACKFILL_SOURCE_SYSTEM,
)
from core.application.policy_revisions import PolicyRevisionService
from core.canonical_policy import SourceProvenance, snapshot_from_policy_projection
from core.database import PolicyMaster, PolicyTerm


def seed_policy_master_term_and_baseline(
    session, policy, tenant_id: int = 1, *, product_extensions=None
) -> None:
    """Create master/term for a bare policy and seed an M5 backfill baseline."""
    resolved_tenant = tenant_id
    master = PolicyMaster(
        tenant_id=resolved_tenant,
        carrier_name=policy.carrier_name or "Carrier",
        policy_number_raw=policy.policy_number,
        policy_number_normalized=policy.policy_number,
        lob_code="commercial_auto",
        status="active",
    )
    session.add(master)
    session.flush()
    term = PolicyTerm(
        tenant_id=resolved_tenant,
        policy_master_id=master.id,
        term_sequence=1,
        effective_date=policy.effective_date,
        expiration_date=policy.expiration_date,
        term_status="active",
        currency="USD",
        source_system="manual",
    )
    session.add(term)
    session.flush()
    policy.policy_master_id = master.id
    policy.policy_term_id = term.id
    snapshot = snapshot_from_policy_projection(
        policy,
        resolved_tenant,
        SourceProvenance(
            source_kind="import",
            source_system=BACKFILL_SOURCE_SYSTEM,
        ),
        product_extensions=product_extensions or {},
        vehicles=tuple(policy.vehicles),
        drivers=tuple(policy.drivers),
        coverages=tuple(policy.coverages),
        additional_interests=tuple(policy.additional_interests),
    )
    PolicyRevisionService(session).create_revision(
        tenant_id=resolved_tenant,
        policy_term_id=int(term.id),
        snapshot=snapshot,
        change_kind=BACKFILL_CHANGE_KIND,
    )

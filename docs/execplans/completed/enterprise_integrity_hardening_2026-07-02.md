# Enterprise Integrity Hardening (Thermo Follow-up)

Completed ExecPlan per [`.agent/PLANS.md`](../../.agent/PLANS.md).

## Purpose / Big Picture

Close Thermos data-integrity gaps from the 2026-07-02 session: safe backup/import (null enterprise FKs + post-import backfill), complete enterprise dual-write on manual edits and relationship saves, unified policy-number normalization, and medium-risk hardening (identity partial bridge, Bitrix stale runs, Alembic stamp helper, endorsement exact-match).

## Progress

- [x] (2026-07-02) M0: Baseline gate — 446 passed, 3 skipped.
- [x] (2026-07-02) M1: `ENTERPRISE_FK_FIELDS` / `CUSTOMER_ENTERPRISE_FK_FIELDS` in `core/db_import.py`; `MergeResult.enterprise_fks_nulled`; `tests/test_db_import.py`; `docs/DATABASE.md` backfill steps.
- [x] (2026-07-02) M2: `record_relationship_link` wired in `save_with_relationship`; unified `normalize_policy_number_for_matching`; `record_manual_edit` + `_sync_enterprise_after_policy_change`; tests in `test_policy_transactions.py`, `test_duplicate_detection.py`, `test_policy_number_utils.py`.
- [x] (2026-07-02) M3: Manual `update_policy` enterprise sync; partial identity bridge in `identity_service.py`; tests in `test_policy_persistence_finalize.py`, `test_identity_service.py`.
- [x] (2026-07-02) M4: `BitrixSyncService.reconcile_stale_runs()`; `scripts/stamp_alembic_head_if_current.py`; endorsement exact-match-first in `process_policies_endorsement.py`; tests in `test_bitrix_sync.py`, `test_stamp_alembic_head.py`, `test_application_services.py`.
- [x] (2026-07-02) M5: Docs (`DATABASE.md`, `OPERATIONS.md`, `enterprise_database_evolution.md`, `AGENTS.md`, `ROADMAP.md`); archived here.

## Decision Log

- Scope: Phase 1 blockers + medium hardening only; defer view/persistence splits. (User, 2026-07-02)
- Import fix: null enterprise FKs + post-import backfill, not full enterprise table remapping. (User, 2026-07-02)
- Normalization: matching delegates to alphanumeric-only master key semantics. (Thermo audit)
- Alembic: existing migration files immutable; `stamp_alembic_head_if_current.py` for init_db coexistence.

## Outcomes & Retrospective

All scoped integrity items delivered. Final suite: **456 passed**, 3 skipped (`--ignore=test_accuracy.py`). Deferred: `policy_persistence.py` / `process_policies_review.py` decomposition, enterprise backfill script test harness.

## Validation

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py
# 456 passed, 3 skipped (2026-07-02)
```

Post-import backfill (after Settings merge):

```powershell
.\.venv\Scripts\python.exe scripts/backfill_party_account_from_customers.py --db insurance_data.db --apply
.\.venv\Scripts\python.exe scripts/backfill_policy_master_term.py --db insurance_data.db --apply
.\.venv\Scripts\python.exe scripts/backfill_policy_transactions.py --db insurance_data.db --apply
```

# Enterprise Database Evolution

Living ExecPlan for additive SQLite-first schema evolution toward enterprise insurance data model. PostgreSQL cutover is M6 only; production Streamlit stays on SQLite until explicit decision.

## Progress

- [x] M0: Baseline backup and test gate (`scripts/record_enterprise_baseline.py`, `backups/enterprise_db_baseline.db`)
- [x] M1: Identity quick fixes (`core/insured_entity.py`, `customer_resolver`, `policy_persistence`, review/database UI)
- [x] M2: Party/Account schema + `IdentityService` + dual-write + backfill
- [x] M3: Policy master/term schema + `PolicyLifecycleService` + backfill
- [x] M4: Document + `ExtractedField` provenance on extraction save
- [x] M5: Policy transaction ledger + endorsement backfill
- [x] M6: PostgreSQL profile (`core/db_config.py`), migrate/reconcile scripts, integration tests
- [x] M7: Enterprise integrity hardening — see [`completed/enterprise_integrity_hardening_2026-07-02.md`](completed/enterprise_integrity_hardening_2026-07-02.md)
- [x] M8: Thermo maintainability remediation — see [`completed/thermo_maintainability_remediation_2026-07-02.md`](completed/thermo_maintainability_remediation_2026-07-02.md)

## Architecture

Dual-write pattern: legacy `customers` and `policies` retained; new normalized tables written alongside via application services on save.

Save flow (`policy_persistence.py`):

1. `_link_customer_from_extraction()` (when `PolicySaveContext.link_customer`)
2. `_sync_identity_bridge()` → party/account
3. `_sync_policy_lifecycle()` → master/term
4. flush → `_sync_document_provenance()`
5. `PolicyTransactionService.record_issuance()` (new saves)

Manual entry (`save_manual_policy_from_payload`) and extraction saves both call `_finalize_new_policy()` (2026-07-02 thermo remediation).

## Backfill scripts (dry-run default)

| Script | Purpose |
|--------|---------|
| `scripts/backfill_party_account_from_customers.py` | Bridge customers → parties/accounts |
| `scripts/backfill_policy_master_term.py` | One master/term per policy |
| `scripts/backfill_policy_transactions.py` | Endorsement → transaction rows |

## PostgreSQL

See [`docs/OPERATIONS.md`](../OPERATIONS.md) and [`docs/DATABASE.md`](../DATABASE.md) § PostgreSQL cutover.

## Decision log

- SQLite-first additive evolution; PostgreSQL cutover in M6 only (2026-07-02).
- Keep `customers` and `policies` through M5; bridge via FK columns (2026-07-02).
- M1 quick fixes before M2 schema (2026-07-02).
- Defer vehicles/drivers/coverages FK to `policy_term_id` until post-M3 (2026-07-02).

## Verification

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py
```

With Postgres: `pytest tests/test_postgres_integration.py -m postgres`

## Outcomes & Retrospective

Milestones M0–M8 are complete. The plan established additive SQLite-first enterprise tables, provenance, lifecycle records, PostgreSQL development support, and verification coverage. Deferred `policy_term_id` foreign keys for vehicles, drivers, and coverages, plus production PostgreSQL migration and cutover, are current roadmap work rather than unfinished scope in this plan.

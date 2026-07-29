# Latest handoff — PostgreSQL HTMX local beta

## Branch and plan

Branch: `codex/postgres-htmx-local-beta`, child of the completed document-identity milestone. Living plan: `docs/execplans/postgres_htmx_local_beta.md`. Do not modify or commit `.claude/settings.local.json`, and do not merge this work into `main`.

## Implemented

- Empty PostgreSQL databases bootstrap from the checked-in `m9n0o1p2q3r4` schema snapshot and then follow immutable Alembic history. Nonempty unversioned databases are refused.
- PostgreSQL runtime startup verifies the sole repository Alembic head and never invokes `Base.metadata.create_all()`.
- Migration lineage is stored in `data_migration_runs` and `data_migration_row_maps`.
- The new CLI inventories a unified version-2 bundle or raw SQLite copy, requires a matching SHA-256 and empty target, preserves IDs, normalizes legacy identity without name merging, excludes security and live execution state, retains terminal job history with expired/non-routable artifact metadata, repairs sequences, and writes an ID/count/hash-only report.
- Strict reconciliation verifies source hash/accounting, recorded target counts and hashes, foreign-key validation, and sequence state.
- `COI_HOLDERS_PATH` is runtime configuration used by both COI query and composition services.
- PostgreSQL test fixtures verify the Alembic revision rather than creating schema, and browser E2E supports `E2E_DATABASE_URL`.

## Current evidence

- Complete suite: 1,013 passed, 14 skipped, and 9 pre-existing dependency warnings. The run includes all 36 Chromium workflows against SQLite; the 14 skips are provider or explicitly configured PostgreSQL gates.
- Local PostgreSQL lifecycle, integration, rollback, and contention: 13 passed. This includes disposable empty bootstrap, schema parity, upgrade from the baseline, rejection of a nonempty unversioned database, and whole-import rollback. Strict reconciliation still returned zero findings after the test fixture cleanup.
- PostgreSQL Chromium profile: all 36 workflows passed against a fresh Alembic-current database, including existing-person and new-person/separate-account assignment.
- The available version-2 bundle converted with 6,547 source rows mapped, 296 policies retained, and zero strict reconciliation findings.
- The newer 301-policy local SQLite copy converted transactionally with all 7,137 source rows classified, 301 policies retained, 393 independent Party/Account pairs, and 208 customer-assignment backlog items. Strict reconciliation returned zero findings after the final transaction fix.
- Terminal execution history was handled conservatively: 17 terminal jobs and 6 dispatched/failed outbox rows were retained, 20 artifact metadata rows were made expired and non-routable, and 23 sessions were excluded. A repeated conversion exited nonzero because the target was populated.
- The raw SQLite source checksum remained `ac1f69c23f9e764f980c2f69e50f87a614da1c6101a389603cf1a5f6f1be3019` after migration and the closure suite.
- No existing named PostgreSQL database from before this task was dropped, reset, or used as a migration target. Disposable databases created for this work are named with the `coi_app_codex_` prefix.

## Remaining before local-beta acceptance

1. Receive a copy of the newest authoritative unified backup, inventory it, obtain operator approval, migrate it into another fresh timestamped database, and review at least ten representative policies.
2. Configure a local `APP_PASSWORD` and Gemini key, then exercise representative live extraction with a local policy PDF. Gmail and Bitrix remain optional.

When creating the authoritative target, use `createdb -O coi_app <new_database>` so the application role owns the PostgreSQL 15 public schema. Do not reuse or overwrite a rehearsal database.

Production worker, object-storage, malware scanning, hosted staging, recovery, feature rollback, Wave 5 administration, and one-week soak remain separate release gates.

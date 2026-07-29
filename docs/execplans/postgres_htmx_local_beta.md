# Deliver a PostgreSQL-backed HTMX local beta with safe legacy conversion

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must remain current in accordance with [`.agent/PLANS.md`](../../.agent/PLANS.md).

## Purpose / Big Picture

The local FastAPI/Jinja/HTMX application must be usable against PostgreSQL without silently creating an unmanaged schema, and the operator must be able to convert one authoritative legacy SQLite backup without modifying it or treating matching names as identity proof. A successful rehearsal produces a fresh PostgreSQL database, a private ID/count/hash-only report, and an explicit customer-assignment backlog for ambiguous legacy identities. The existing SQLite and PostgreSQL databases remain untouched.

The observable result is a local Uvicorn server whose core policy, extraction, reporting, COI, audit, and telemetry workflows use PostgreSQL. The migration CLI inventories a version-2 unified backup, imports it only into an empty migrated PostgreSQL database, and the strict reconciliation command exits zero only when every source table and row is accounted for.

## Progress

- [x] (2026-07-29 16:00Z) Confirmed PostgreSQL 15 is installed and accepting connections; preserved the existing `coi_app`, `coi_app_import_20260729`, and `coi_app_restore_20260729` databases.
- [x] (2026-07-29 16:05Z) Confirmed the current Alembic root cannot bootstrap an empty database and the legacy importer mutates source schema, merges Customers by name, and drops enterprise relationships.
- [x] (2026-07-29 16:10Z) Created child branch `codex/postgres-htmx-local-beta` while leaving `.claude/settings.local.json` untouched.
- [x] (2026-07-29 17:10Z) Added the immutable `m9n0o1p2q3r4` PostgreSQL baseline, empty-schema bootstrap, dynamic-head upgrade, and runtime revision verification.
- [x] (2026-07-29 18:25Z) Added Alembic-managed migration lineage and the safe bundle/raw-SQLite inventory, migration, and strict reconciliation engine.
- [x] (2026-07-29 18:50Z) Added conservative identity normalization, terminal-job-history handling, artifact-byte exclusion, and configurable COI-holder storage.
- [x] (2026-07-29 20:50Z) Added centralized PostgreSQL lifecycle/test and browser profiles. The complete default suite passed with 1,013 tests, the separately configured PostgreSQL lifecycle/integration/contention profile passed 13 tests, and strict reconciliation remained green after those tests.
- [x] (2026-07-29 20:10Z) Rehearsed the available version-2 bundle into a fresh database: 6,547 source rows and 296 policies were accounted for with zero strict findings. Rehearsed the newer local raw SQLite copy separately: 7,137 rows and 301 policies were accounted for, 208 uncertain policies remained queued, and a repeated import was refused.
- [x] (2026-07-29 13:24+03:00) Inventoried and converted the operator-approved authoritative bundle into `coi_app_beta_20260729_131629`. Strict reconciliation accounted for all 13,427 source rows and 381 policies with zero findings; 262 policies remain intentionally queued for servicing-customer review.
- [x] (2026-07-29 13:24+03:00) Inspected 12 ID-only policy samples spanning commercial, legacy-unknown, renewal/relationship, document/provenance, coverage, vehicle, and history cases. The source contains no personal policies, so a personal-policy sample was impossible without manufacturing data.
- [x] (2026-07-29 13:24+03:00) Exercised login and every core FastAPI/Jinja/HTMX surface against the authoritative database, then used a disposable clone for a fresh Gemini upload, review, save, and exact-duplicate replay. Duplicate replay returned `noop=1`; policy, document, extracted-field, and history counts did not grow.

## Surprises & Discoveries

- Observation: `core.database.init_db()` currently calls `Base.metadata.create_all()` whenever `DATABASE_URL` is PostgreSQL.
  Evidence: The PostgreSQL branch at the end of `init_db()` returns immediately after `Base.metadata.create_all(engine)`.
- Observation: the immutable Alembic root revision assumes legacy tables already exist.
  Evidence: an empty-database upgrade fails while trying to alter `policy_history`; therefore a versioned PostgreSQL baseline is required before normal revisions can run.
- Observation: the current local 301-policy SQLite database already contains 37 application tables but no Alembic stamp, while the older unified bundle contains 18 tables at revision `b0c1d2e3f4a5`.
  Evidence: read-only SQLite catalog inspection on 2026-07-29.
- Observation: many legacy customers require manual identity review.
  Evidence: read-only aggregate inspection found 205 `needs_real_name_entry` rows and 295 customers without Party links; no names or other personal data were read into reports.
- Observation: SQLAlchemy 2 did not implicitly persist changes made through the normalization Session when that Session used a savepoint inside the converter's outer transaction.
  Evidence: the first raw-SQLite rehearsal reported 92 created person bridges but the target retained only three Parties. Explicitly committing the savepoint fixed the mismatch; a fresh rehearsal retained 393 Parties and Accounts and strict reconciliation passed.
- Observation: PostgreSQL 15 databases created by the macOS account are not necessarily writable by the `coi_app` role.
  Evidence: the first disposable database returned `permission denied for schema public`; creating it with `createdb -O coi_app` or assigning that database's owner to `coi_app` resolved bootstrap without changing existing databases.
- Observation: legacy vehicle rows can contain concatenated GVWR values too large for PostgreSQL integer columns.
  Evidence: the converter initially rejected one such row. Reusing the application's bounded vehicle-year and GVW parsers transformed invalid values to null instead of inventing a value.
- Observation: E2E COI-holder writes and default `AppRuntime` construction could mutate tracked/runtime source files during tests.
  Evidence: the E2E fixture now copies the holder library into its temporary work directory, and runtime tests inject their own engine; the source SQLite SHA-256 remains `ac1f69c23f9e764f980c2f69e50f87a614da1c6101a389603cf1a5f6f1be3019` after the closure suite.
- Observation: the authoritative bundle is commercial-only at its durable policy-classification boundary.
  Evidence: aggregate inspection found 342 `commercial_auto` and 39 legacy `unknown` policies, all with commercial account type, and no personal-policy rows. Acceptance therefore used 12 varied commercial/unknown records rather than inventing a personal sample.

## Decision Log

- Decision: deliver a PostgreSQL local beta before claiming production readiness.
  Rationale: the user needs to test real converted data now, while Redis/Celery/object-storage recovery and hosted cutover remain separate production gates.
  Date/Author: 2026-07-29 / Codex and user.
- Decision: import only into an empty, Alembic-current PostgreSQL database and preserve source row IDs where possible.
  Rationale: the input is one authoritative source, so merge heuristics create unnecessary identity and collision risks.
  Date/Author: 2026-07-29 / Codex.
- Decision: never merge identities by name. Ambiguous or organization-shaped servicing Customers become unassigned queue items.
  Rationale: names are suggestions, not durable identity proof.
  Date/Author: 2026-07-29 / Codex and user.
- Decision: retain durable application and forensic history but exclude active credentials, sessions, authentication attempts, live jobs/outbox records, artifact bytes, and obsolete mutation receipts from the active target.
  Rationale: historical business truth is useful; replayable security and execution state is unsafe.
  Date/Author: 2026-07-29 / Codex.
- Decision: retain terminal job and dispatched/failed outbox history, but convert related artifact metadata to `expired` with the non-routable `legacy_unavailable` backend while never copying artifact bytes.
  Rationale: this preserves forensic history without reviving executable work or presenting missing bytes as downloadable artifacts.
  Date/Author: 2026-07-29 / Codex.
- Decision: treat a repeat migration into a populated target as a clear rejection rather than a merge.
  Rationale: a fresh database is cheap and auditable; merging would introduce ID collisions and ambiguous partial-retry semantics.
  Date/Author: 2026-07-29 / Codex.

## Outcomes & Retrospective

The implementation is complete for a local PostgreSQL-backed HTMX beta. Empty PostgreSQL databases bootstrap through Alembic, runtime startup rejects schema drift, the converter preserves the source and accounts for every row, identity normalization never merges by name, and both SQLite and PostgreSQL browser profiles exercise the same FastAPI/Jinja/HTMX workflows.

The available version-2 bundle reconciled with 6,547 mapped rows, 296 policies, and zero findings. The newer raw SQLite rehearsal reconciled with 7,137 mapped rows, 301 policies, 393 independent Party/Account pairs, and 208 intentionally unassigned policies. Its 17 terminal jobs were retained, six terminal outbox entries remained, all 20 artifact metadata rows became expired/non-routable, and all 23 web sessions were excluded. A second migration attempt exited 2 because the target contained business data.

The operator-designated authoritative ZIP has now completed local-beta acceptance. Its SHA-256 is `4edfdedf6f1c4b4522a53a86e3cfd4e14ba062ab357e8867a8540545e0da1245`. The migration into `coi_app_beta_20260729_131629` retained 381 policies, created complete master/term bridges, accounted for every one of 13,427 rows, and left 262 uncertain policies in the assignment queue. The private inventory, migration, and reconciliation reports live under ignored `.migration_work/reports/`.

Twelve ID-only samples confirmed commercial, legacy-unknown, relationship, provenance, coverage, vehicle, and history structure. The source has no personal policy records, so that requested sample category was documented as unavailable rather than synthesized. Authenticated HTTP smoke passed for dashboard, Database, assignment queue, reports, Process Policies, Create COI, Bitrix's safe state, telemetry, audit, and HTMX fragments.

A disposable clone, `coi_app_beta_gemini_20260729_131629`, isolated provider testing from the reconciled target. A forced fresh Gemini extraction of a sanitized fixture completed with high confidence, passed through review and save, and created one test policy only in the clone. Replaying the exact PDF used the cache and produced a no-op; policy, document, extracted-field, and history counts stayed unchanged while the expected extraction execution record was retained.

This completes the local-beta milestone, not production readiness. The remaining work is the separate managed staging, worker, object-storage, malware, recovery, rollback, and soak milestone.

## Milestones

The schema-lifecycle milestone is complete. Running Alembic against an empty PostgreSQL database first installs the reviewed baseline and then upgrades to `n0o1p2q3r4s5`; application startup accepts only that sole repository head and refuses a nonempty unversioned schema.

The conversion milestone is complete. Inventory proves ZIP safety, SQLite integrity, schema support, and source checksum before writes. Migration performs one target transaction, records a row map for every source row, preserves compatible IDs, transforms conservative identity and lifecycle relationships, excludes replayable state, and resets sequences. Strict reconciliation independently verifies the recorded source and target hashes, counts, maps, foreign keys, and sequences.

The local-web milestone is complete. The same E2E seed and 36 Chromium scenarios run with SQLite or an Alembic-current PostgreSQL URL. Full-page and HTMX requests still share canonical routes and backend validation. Authoritative-data inspection, authenticated runtime smoke, and the live Gemini save/duplicate workflow are now also complete.

## Context and Orientation

`core/database.py` owns SQLAlchemy models and runtime engine creation. `alembic/env.py` and `alembic/versions/` own versioned schema changes. `core/backup_bundle.py` defines the existing version-2 ZIP containing `manifest.json`, `insurance_data.db`, `coi_holders.json`, and `telemetry.json`. The old `core/db_import.py` merge service remains for the current Settings compatibility workflow; the new one-time PostgreSQL converter must not call it.

`scripts/migrate_sqlite_to_postgres.py` is the operator entry point for inventory and migration. `scripts/reconcile_sqlite_postgres.py` verifies the result. `core/platform/runtime.py` constructs backend services used by both FastAPI and Streamlit. The HTMX routes continue returning a full page or HTML fragment from the same canonical endpoint; no business validation moves into templates or JavaScript.

A PostgreSQL baseline is a checked-in set of SQL statements representing the schema at revision `m9n0o1p2q3r4`. It exists because the historical first migration describes changes to a pre-Alembic schema and cannot run against an empty server database. On an exactly empty PostgreSQL database, Alembic applies the reviewed baseline, records revision `m9n0o1p2q3r4`, and then applies all later migrations. It refuses a nonempty database without an Alembic revision.

## Plan of Work

First, generate and review `alembic/postgres_baseline_m9n0o1p2q3r4.sql` from current SQLAlchemy metadata before adding migration-lineage models. Add a small bootstrap helper used by `alembic/env.py`: it recognizes only PostgreSQL, checks for an exactly empty public schema, executes the baseline transactionally, and inserts the baseline revision. Existing stamped databases follow the immutable migration chain. Change `init_db()` so PostgreSQL merely connects and verifies that its Alembic revision equals the repository head.

Next add `data_migration_runs` and `data_migration_row_maps` through a new revision after `m9n0o1p2q3r4`. Implement a migration module that safely opens a raw SQLite file or version-2 ZIP, validates its checksum and structure, inventories all tables, copies the database to a temporary file, and imports compatible durable rows in foreign-key order. It preserves IDs, adapts only shared columns, resets PostgreSQL sequences, and records every row as imported, transformed, or excluded. Unsupported tables and collisions fail the whole transaction.

Identity normalization runs inside that transaction after direct rows are copied. Existing valid same-tenant Party/Account bridges survive. Every clearly personal unlinked Customer receives its own Party and personal Account without a lookup by name. A Customer with `needs_real_name_entry` or an organization-shaped name remains preserved but its policies become unassigned. A commercial policy without an Account receives a new organization Party and commercial Account unique to that policy. Existing lifecycle services create missing PolicyMaster and PolicyTerm rows without manufacturing documents or provenance.

Then add `COI_HOLDERS_PATH` to runtime settings and pass it to COI query/composition services. The bundle holder sidecar is written atomically only after the database transaction succeeds. Telemetry JSON is imported with deterministic content signatures. Secrets and ephemeral state are excluded and counted. Reports remain free of names, policy numbers, contacts, VINs, addresses, and credentials.

Finally, introduce a disposable PostgreSQL pytest fixture and an `E2E_DATABASE_URL` browser profile. PostgreSQL tests bootstrap and upgrade with Alembic rather than ORM table creation. The standard SQLite unit profile remains unchanged. Documentation records local startup, migration, reconciliation, review, and recovery commands plus the remaining production gates.

## Concrete Steps

Run commands from the repository root. Create a fresh target database without altering any existing database, then bootstrap it:

    createdb -O coi_app coi_app_beta_<timestamp>
    export DATABASE_URL="postgresql+psycopg2://coi_app@127.0.0.1:5432/coi_app_beta_<timestamp>"
    .venv/bin/python -m alembic upgrade head

Inventory and migrate the copied bundle:

    .venv/bin/python scripts/migrate_sqlite_to_postgres.py inventory --bundle .migration_work/incoming/<backup>.zip --json-out .migration_work/reports/inventory.json
    .venv/bin/python scripts/migrate_sqlite_to_postgres.py migrate --bundle .migration_work/incoming/<backup>.zip --target-url "$DATABASE_URL" --expected-sha256 <sha256> --require-empty --json-out .migration_work/reports/migration.json
    .venv/bin/python scripts/reconcile_sqlite_postgres.py --bundle .migration_work/incoming/<backup>.zip --target-url "$DATABASE_URL" --strict --json

Start the beta with `APP_ENV=development`, a local `APP_PASSWORD`, configured `GEMINI_API_KEY`, inline report/extraction jobs, a local artifact directory, and `COI_HOLDERS_PATH` pointing into ignored runtime storage:

    .venv/bin/python -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080

## Validation and Acceptance

Focused migration tests must prove empty PostgreSQL bootstrap, refusal of nonempty unstamped databases, source-byte immutability, ZIP traversal and size rejection, exact ID preservation, same-name Customer separation, conservative assignment backlog behavior, explicit exclusions, strict row accounting, sequence repair, and rollback. Existing PostgreSQL contention tests must run rather than skip when the target URL is configured.

Run the full deterministic test suite with `pytest tests/ -v --ignore=tests/test_accuracy.py`, documentation contracts, and `git diff --check`. Run the Chromium E2E suite once with its default SQLite profile and once with `E2E_DATABASE_URL` pointing at a disposable PostgreSQL database. Acceptance requires all locally runnable tests to pass, strict reconciliation to exit zero, and the source bundle checksum to remain unchanged.

For the real-data rehearsal, inspect at least ten policies spanning personal, commercial, renewal, coverages, vehicles, and history. Exercise login, dashboard, database search/detail/edit, assignment queue, extraction upload/review/save/duplicate replay, reports, COI generation, audit, and telemetry. Gmail and Bitrix may remain safely unconfigured. Production readiness is not claimed until the separate worker, object-storage, malware, hosted staging, rollback, recovery, and soak gates are complete.

## Idempotence and Recovery

Inventory is read-only and repeatable. Migration accepts only an empty business target; a source hash plus target identity is unique in `data_migration_runs`. Failures roll back database rows. A holder-sidecar failure leaves an explicit failed report and can be retried atomically. Never drop or reset the known local databases. Use a new timestamped database for each rehearsal and retain the immutable input bundle and private reports until manual approval.

## Artifacts and Notes

Known local databases are evidence, not migration targets: `coi_app` is empty and stamped at the old head; `coi_app_import_20260729` contains 381 partially imported policies without an Alembic stamp; `coi_app_restore_20260729` is empty. They must not be modified by this plan.

## Interfaces and Dependencies

The migration CLI exposes `inventory` and `migrate` subcommands with `--bundle` or compatibility `--sqlite`, `--json-out`, `--target-url`, `--expected-sha256`, and `--require-empty`. Reconciliation accepts the same source selectors plus `--strict` and `--json`. New reports contain `read_only`, source hash/version, table counts/classifications, finding counts, ID-only row outcomes, target revision, and `ok`.

The implementation uses existing SQLAlchemy, Alembic, ZIP, SQLite, and hashing dependencies. It adds no provider dependency and never logs a PostgreSQL URL. `RuntimeSettings.coi_holders_path` is an optional `Path`; an unset value preserves the service default `data/coi_holders.json`, while `COI_HOLDERS_PATH` overrides it through `AppRuntime`.

Revision note (2026-07-29): created this focused child ExecPlan after environment and legacy-data inspection so implementation can proceed without treating the broader production cutover as local-beta acceptance.

Revision note (2026-07-29): updated all living sections after implementation and fresh conversion rehearsals. The note distinguishes completed code/test acceptance from the newest-backup and live-provider actions that require operator-supplied inputs.

Revision note (2026-07-29): closed local-beta acceptance after the operator supplied and approved the authoritative bundle and local secrets. Recorded strict reconciliation, the commercial-only sample exception, core HTTP smoke, and isolated live Gemini duplicate evidence.

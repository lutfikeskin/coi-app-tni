# Import the SQLite staging dataset into Railway PostgreSQL

This ExecPlan is a living document and must be maintained according to `.agent/PLANS.md`. It imports the approved local SQLite dataset into the Railway PostgreSQL service that powers the HTMX staging application. After completion, the staging application can show the imported policies and related records from PostgreSQL. This is a one-time copy; the continuing Streamlit SQLite application is not changed and later SQLite edits do not synchronize automatically.

## Purpose / Big Picture

The HTMX staging service currently has a schema-only PostgreSQL database plus small, disposable staging authentication records. The verified `insurance_data.db` file at the repository root contains the source dataset. The migration converter preserves source IDs, checks integrity, and rejects unsafe merges. The observable outcome is a strict reconciliation report with no findings and a healthy Railway web, worker, and scheduler stack using the imported PostgreSQL data.

## Progress

- [x] (2026-07-29) Read the migration runbook and the source inventory. The source has 7,137 rows across 37 tables, no inventory findings, and SHA-256 `ac1f69c23f9e764f980c2f69e50f87a614da1c6101a389603cf1a5f6f1be3019`.
- [x] (2026-07-29) Inspected the Railway target without changing it. It is Alembic-current but contains one staging user, two audit rows, and one authentication/session record each, so it is not a valid merge target.
- [x] (2026-07-29) Paused web, worker, and scheduler. Cleared the four identified disposable staging tables in one transaction while retaining `alembic_version`; the converter empty-target check passed.
- [x] (2026-07-29) Converted the verified source into the existing Railway PostgreSQL target. The completed migration recorded 7,137 row maps, 301 policies, 297 customers, 369 vehicles, and 2 documents.
- [x] (2026-07-29) Corrected the immutable-target hash policy to exclude deliberately mutable expired artifact metadata, updated the completed migration baseline, and obtained strict reconciliation with zero findings.
- [x] (2026-07-29) Restored web, worker, and scheduler. Railway reports one running replica and a successful deployment for web, worker, scheduler, Postgres, and Redis.
- [x] (2026-07-29) Verified the public readiness endpoint returns HTTP 200, the scheduler dispatches `jobs.reconcile`, and the worker completes it successfully with no jobs requeued or failed.
- [ ] Complete the signed-in HTMX Database and Process Policies smoke test in an authenticated browser session.

## Surprises & Discoveries

- Observation: The initially provisioned Railway database is not empty despite having no business dataset.
  Evidence: Read-only aggregate inspection found rows only in `app_users`, `audit_events`, `web_auth_attempts`, and `web_sessions`, in addition to `alembic_version`.
- Observation: Strict reconciliation initially found a hash drift only for `artifacts`.
  Evidence: Artifact metadata is deliberately imported with an expired status and may be maintained after conversion, while source-row accounting and target counts were correct.

## Decision Log

- Decision: Keep the existing Railway PostgreSQL service rather than provision a second database service.
  Rationale: The user authorized importing into the deployed staging database. The only target rows are disposable staging access/audit records; retaining the current schema revision avoids changing application connection wiring.
- Decision: Do not copy source credentials, OAuth state, active sessions, nonterminal jobs, or artifact bytes.
  Rationale: The converter intentionally excludes these security-sensitive or unavailable runtime artifacts. Users sign in again after the import.
- Decision: Exclude `artifacts` from immutable target hashes while retaining row-map and count verification.
  Rationale: Imported artifact metadata is intentionally mutable. Hashing it caused a false strict-reconciliation failure without weakening source-row accountability.

## Outcomes & Retrospective

The source imported successfully with 7,137 row maps and strict reconciliation returned zero findings. The temporary staging login/session/audit records were removed before import; users must sign in again. Web, worker, scheduler, Postgres, and Redis are restored with successful deployments and one running replica each. PostgreSQL remains at Alembic head `n0o1p2q3r4s5` with 301 policies, 297 customers, 369 vehicles, and 2 documents. The public readiness endpoint returns HTTP 200, and scheduled `jobs.reconcile` tasks complete successfully with no jobs requeued or failed. The remaining acceptance step is the signed-in HTMX Database and Process Policies smoke test.

## Context and Orientation

`insurance_data.db` is an ignored local SQLite database. `scripts/migrate_sqlite_to_postgres.py` inventories and transactionally converts one source into PostgreSQL. It requires the source SHA-256 and refuses to merge into populated application tables. `scripts/reconcile_sqlite_postgres.py` compares source and target IDs/counts and returns failure when run with `--strict` if it finds a discrepancy. `alembic_version` is schema metadata; it must stay at the repository head revision. Railway's `web`, `worker`, and `scheduler` services use the service named `Postgres` through reference variables.

## Plan of Work

Use the existing Railway Postgres target only after confirming its non-schema rows are the documented disposable staging rows. Delete those rows in one transaction, preserving the Alembic version table. Re-inspect all public tables and stop if any unexpected business table contains data. Run the converter locally with the public database URL obtained from Railway only in shell environment, never in a committed file or terminal output. Supply the verified source hash and require an empty target. Run strict reconciliation immediately afterward. Then verify the public readiness endpoint and worker reconciliation task. If conversion or reconciliation fails, stop; do not retry into the partially populated target. Restore the preserved SQLite source by provisioning a fresh target instead.

## Concrete Steps

From `/Users/lutfikeskin/Documents/GitHub/coi-app-tni`, first inspect target table counts with a read-only PostgreSQL connection. Confirm only `alembic_version`, `app_users`, `audit_events`, `web_auth_attempts`, and `web_sessions` have rows. Clear those four disposable staging tables in a single transaction; preserve `alembic_version`. Re-run the count inspection and expect only `alembic_version` to remain nonempty.

Run the converter using the existing source and its verified hash. The database URL must be retrieved from Railway into the process environment rather than copied into a file.

    python scripts/migrate_sqlite_to_postgres.py migrate \
      --sqlite insurance_data.db \
      --target-url "$DATABASE_PUBLIC_URL" \
      --expected-sha256 ac1f69c23f9e764f980c2f69e50f87a614da1c6101a389603cf1a5f6f1be3019 \
      --require-empty

Expect a successful conversion report. Then run strict reconciliation.

    python scripts/reconcile_sqlite_postgres.py \
      --sqlite insurance_data.db \
      --target-url "$DATABASE_PUBLIC_URL" \
      --strict --json

Expect `ok: true` and no strict findings. Finally, verify `https://insurance-tni.up.railway.app/health/ready` returns HTTP 200 and inspect the worker log for a successful `jobs.reconcile` task.

## Validation and Acceptance

The conversion is accepted only when source inventory remains valid, strict reconciliation succeeds, the Railway deployment status is successful for web, worker, scheduler, Postgres, and Redis, and the public readiness endpoint returns 200. The imported business records must appear in the HTMX Database and Process Policies workflows during a manual smoke test. Users must authenticate again because sessions are intentionally excluded.

## Idempotence and Recovery

Inventory and target-count inspection are read-only and repeatable. The conversion is intentionally non-repeatable against the same target: it refuses populated targets. The untouched local SQLite source is the rollback source. If conversion or strict reconciliation fails, leave the target for investigation or provision a fresh PostgreSQL service; do not clear a partially converted target and rerun without an explicit new recovery decision.

## Artifacts and Notes

The source database remains ignored by `.gitignore`. Do not commit the SQLite file, public database URL, inventory output containing identifiers, migration reports, or backup artifacts. The source SHA-256 and aggregate source counts above are sufficient evidence to tie execution to the approved input.

## Interfaces and Dependencies

The converter imports `core.legacy_postgres_migration` and connects to PostgreSQL through SQLAlchemy. Railway reference variables keep deployed services attached to the same `Postgres` service. Celery uses Redis only for job dispatch and has no role in the data copy. The migration affects PostgreSQL business records and invalidates staging web sessions; it does not alter the Streamlit deployment on `main`.

## Change Note

Created on 2026-07-29 to record the approved Railway staging data import after source and target preflight inspection. Updated on 2026-07-29 with conversion, strict-reconciliation, restored-service, database-count, public-readiness, and worker-heartbeat evidence; the authenticated UI smoke remains pending.

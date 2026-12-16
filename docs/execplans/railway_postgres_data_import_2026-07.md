# Import the SQLite staging dataset into Railway PostgreSQL

> Current status: FastAPI/Jinja/HTMX is deployed from `main` on Railway. The
> import narrative below records earlier staging work; references to Streamlit
> on `main` describe the former branch layout. Remaining evidence does not mean
> the application migration is unfinished. See [Roadmap](../ROADMAP.md).

This ExecPlan is a living document and must be maintained according to `docs/execplans/PLANS.md`. It records two sequential Railway PostgreSQL imports that power the HTMX staging application. The July 2026 import loaded the then-current local SQLite staging file. The September 2026 cutover replaced that dataset with the converted Sep 2 unified backup so the staging application shows the preserved 551-policy corpus at the current Alembic head. Each import is a one-time copy; later SQLite or zip edits do not synchronize automatically. The Streamlit application on `main` is not changed.

## Purpose / Big Picture

After the September 2026 cutover, a signed-in user of `https://insurance-tni.up.railway.app` should see the converted Sep 2 backup in the Database and Process Policies workflows: 551 policies, 538 customers, 654 vehicles, 2920 coverages, and 551 policy revisions at Alembic revision `p1q2r3s4t5u6`. Public readiness at `/health/ready` returns HTTP 200 with body `{"status":"ok"}`. Users sign in with Google OIDC; production forbids `APP_PASSWORD` local login. The forensic source remains the zip at `/Users/lutfikeskin/Downloads/insurance_app_backup_20260902_210840.zip` with SHA-256 `c5f15e78d8f657afa20f2a5285214dbf71de7d567140755cf66544ee3444392d`. Keep that zip and the local Docker database `coi_app_cutover` as rollback until the authenticated browser smoke is complete.

## Progress

- [x] (2026-07-29) Read the migration runbook and the source inventory. The source has 7,137 rows across 37 tables, no inventory findings, and SHA-256 `ac1f69c23f9e764f980c2f69e50f87a614da1c6101a389603cf1a5f6f1be3019`.
- [x] (2026-07-29) Inspected the Railway target without changing it. It is Alembic-current but contains one staging user, two audit rows, and one authentication/session record each, so it is not a valid merge target.
- [x] (2026-07-29) Paused web, worker, and scheduler. Cleared the four identified disposable staging tables in one transaction while retaining `alembic_version`; the converter empty-target check passed.
- [x] (2026-07-29) Converted the verified source into the existing Railway PostgreSQL target. The completed migration recorded 7,137 row maps, 301 policies, 297 customers, 369 vehicles, and 2 documents.
- [x] (2026-07-29) Corrected the immutable-target hash policy to exclude deliberately mutable expired artifact metadata, updated the completed migration baseline, and obtained strict reconciliation with zero findings.
- [x] (2026-07-29) Restored web, worker, and scheduler. Railway reports one running replica and a successful deployment for web, worker, scheduler, Postgres, and Redis.
- [x] (2026-07-29) Verified the public readiness endpoint returns HTTP 200, the scheduler dispatches `jobs.reconcile`, and the worker completes it successfully with no jobs requeued or failed.
- [x] (2026-09-03) Inventoried the Sep 2 unified backup zip (not a Postgres dump). Inventory accepted 551 policies with SHA-256 `c5f15e78d8f657afa20f2a5285214dbf71de7d567140755cf66544ee3444392d` after classifying obsolete `coi_issuances` as excluded.
- [x] (2026-09-03) Converted the same zip into a new local Docker database `coi_app_cutover` at Alembic `p1q2r3s4t5u6`, ran strict reconciliation with zero findings, applied M5 policy-revision backfill (551 revisions), pointed local `.env` at that database, and verified local `/health/ready` HTTP 200 with Database UI showing 551 policies.
- [x] (2026-09-03) Paused Railway `web`, `worker`, and `scheduler` with `railway down` until app replicas were zero. Postgres and Redis stayed running.
- [x] (2026-09-03) Upgraded empty Railway Postgres to Alembic `p1q2r3s4t5u6`, converted the same zip with `require_empty=True`, obtained `ok: true` and zero findings, then ran strict reconciliation (`row_map_count` 31812, `finding_count` 0).
- [x] (2026-09-03) Applied M5 on Railway: dry-run would create 551 revisions with 0 conflicting terms; apply created 551 revisions. Final counts: policies 551, customers 538, vehicles 654, coverages 2920, policy_masters 551, policy_terms 551, policy_revisions 551, identity assignment backlog 361 (`policies.customer_id` null).
- [x] (2026-09-03) Restored services on `pipeline-migration` at commit `70e3ef4`. Web was already on that branch; worker and scheduler were retargeted from `feat/htmx-jinja-migration` and redeployed. Latest deployments: web SUCCESS, worker SUCCESS, scheduler SUCCESS, Postgres SUCCESS, Redis SUCCESS.
- [x] (2026-09-03) Verified `https://insurance-tni.up.railway.app/health/ready` and `/health/live` return HTTP 200, `/` returns the Google sign-in page, `/database/policies` returns HTTP 401 `auth.unauthorized` without a session, and worker `jobs.reconcile` succeeded with `jobs_requeued=0` and `jobs_failed_exhausted=0`.
- [ ] Complete the signed-in HTMX Database and Process Policies smoke test in an authenticated Google browser session. Confirm 551 policies and the 361-item assignment queue. Production rejects `APP_PASSWORD`, so this step cannot be done with local-password login.
- [x] (verified 2026-09-24) Committed in 396d239: the converter now transforms `coi_issuances` instead of failing, covered by `test_inventory_maps_legacy_coi_issuances`. Original item: commit the local converter change that excludes obsolete `coi_issuances` (`core/legacy_postgres_migration.py` and `tests/test_legacy_postgres_migration.py`) so a future re-inventory of this zip does not depend on an uncommitted working tree.

## Surprises & Discoveries

- Observation: The initially provisioned Railway database is not empty despite having no business dataset.
  Evidence: Read-only aggregate inspection found rows only in `app_users`, `audit_events`, `web_auth_attempts`, and `web_sessions`, in addition to `alembic_version`.
- Observation: Strict reconciliation initially found a hash drift only for `artifacts`.
  Evidence: Artifact metadata is deliberately imported with an expired status and may be maintained after conversion, while source-row accounting and target counts were correct.
- Observation: The Sep 2 zip is a version-2 unified backup (`manifest.json` + `insurance_data.db` + sidecars), not a PostgreSQL dump, and it includes an obsolete Streamlit-era table `coi_issuances` (42 rows) plus two foreign-key findings against that table.
  Evidence: Inventory classified `coi_issuances` as excluded. The converter now counts those rows and skips them instead of merging into `coi_email_operations` or failing closed. After that change, inventory `ok` was true with `finding_count` 0.
- Observation: `railway environment edit --service-config <name> source.branch pipeline-migration` reported success but did not change worker or scheduler source. `railway redeploy --from-source` then rebuilt the previous `feat/htmx-jinja-migration` commit in about 25 seconds.
  Evidence: `get-service-config` still showed `feat/htmx-jinja-migration` until `connect-service-source` attached `lutfikeskin/coi-app-tni@pipeline-migration`, after which deployments `2185851c` (worker) and `4765f557` (scheduler) reported branch `pipeline-migration` commit `70e3ef4` and status SUCCESS.
- Observation: Web returned to `pipeline-migration` while M5 was still applying policy revisions.
  Evidence: Web deployment `0077fe4a` is SUCCESS at 2026-09-03T08:05:41Z; M5 apply finished at 2026-09-03T08:06:14Z. Final Railway counts still match the converter report (551 policies and 551 revisions). Subsequent `jobs.reconcile` runs succeeded with zero requeues and zero exhausted failures.

## Decision Log

- Decision: Keep the existing Railway PostgreSQL service rather than provision a second database service.
  Rationale: The user authorized importing into the deployed staging database. The only target rows in July were disposable staging access/audit records; retaining the current schema revision avoids changing application connection wiring.
  Date/Author: 2026-07-29 / cutover agent
- Decision: Do not copy source credentials, OAuth state, active sessions, nonterminal jobs, or artifact bytes.
  Rationale: The converter intentionally excludes these security-sensitive or unavailable runtime artifacts. Users sign in again after the import.
  Date/Author: 2026-07-29 / cutover agent
- Decision: Exclude `artifacts` from immutable target hashes while retaining row-map and count verification.
  Rationale: Imported artifact metadata is intentionally mutable. Hashing it caused a false strict-reconciliation failure without weakening source-row accountability.
  Date/Author: 2026-07-29 / cutover agent
- Decision: Treat the Sep 2 zip as the forensic source and convert it into the current Alembic PostgreSQL schema rather than rewriting the zip into a Postgres dump.
  Rationale: `scripts/migrate_sqlite_to_postgres.py` and `core/legacy_postgres_migration.py` already convert a version-2 backup bundle into head schema `p1q2r3s4t5u6` and refuse populated targets. Rewriting the zip would create a second source of truth.
  Date/Author: 2026-09-03 / cutover agent
- Decision: Count and exclude obsolete source table `coi_issuances` instead of dropping source rows or failing inventory.
  Rationale: The table is not in the current ORM. The 42 leftover rows would otherwise block conversion of 551 policies. Exclusion keeps the zip unmodified and preserves source-row accounting.
  Date/Author: 2026-09-03 / cutover agent
- Decision: Replace the July Railway dataset in place after pausing app services, rather than attaching a second Postgres service.
  Rationale: The user asked to keep the 540-plus policies and land them in the existing Railway staging database. The July 302-policy dataset at Alembic `n0o1p2q3r4s5` is superseded, not merged.
  Date/Author: 2026-09-03 / cutover agent
- Decision: Deploy Railway `web`, `worker`, and `scheduler` from `pipeline-migration` (`70e3ef4`) instead of `feat/htmx-jinja-migration`.
  Rationale: The replaced database is at Alembic `p1q2r3s4t5u6`. The older branch's Alembic head is `n0o1p2q3r4s5` and cannot run `alembic upgrade head` or speak the revision tables. The user asked to retarget the deploy branch.
  Date/Author: 2026-09-03 / cutover agent

## Outcomes & Retrospective

July 2026 imported 7,137 row maps into an empty-enough staging database and restored the stack at Alembic `n0o1p2q3r4s5` with 301 policies. September 2026 replaced that dataset with the Sep 2 backup converted to current head. Local Docker `coi_app_cutover` and Railway Postgres now both report Alembic `p1q2r3s4t5u6`, 551 policies, 538 customers, 654 vehicles, 2920 coverages, 551 policy masters, 551 policy terms, and 551 policy revisions. Converter row actions were 29975 imported, 1788 transformed, and 49 excluded. Strict reconciliation returned `ok: true` with zero findings and 31812 row maps. Railway web, worker, and scheduler are SUCCESS on `pipeline-migration` commit `70e3ef4`. Public `/health/ready` returns HTTP 200 `{"status":"ok"}`. Worker `jobs.reconcile` succeeded with no requeues and no exhausted failures. Production Google sign-in is required for the remaining Database UI confirmation; `/database/policies` currently returns HTTP 401 without a session. The zip and local `coi_app_cutover` remain the rollback sources until that smoke is done. The `coi_issuances` skip lives only in the local working tree until those two files are committed.

## Context and Orientation

The Sep 2 input is a version-2 unified backup zip, not `insurance_data.db` at the repository root and not a PostgreSQL dump. `scripts/migrate_sqlite_to_postgres.py` inventories and transactionally converts one source into PostgreSQL through `core/legacy_postgres_migration.py`. It requires the source SHA-256 and refuses to merge into populated application tables. Obsolete Streamlit-era table `coi_issuances` is counted and excluded. `scripts/reconcile_sqlite_postgres.py` compares source and target IDs and counts and returns failure when run with `--strict` if it finds a discrepancy. M5 policy-revision backfill is `core.application.policy_revision_backfill.PolicyRevisionBackfillService`; it must run after conversion because the converter leaves `policy_revisions` empty. `alembic_version` is schema metadata and must stay at repository head `p1q2r3s4t5u6`. Railway `web`, `worker`, and `scheduler` use the service named `Postgres` through reference variables. Web pre-deploy runs `scripts/railway-predeploy.sh`, which executes `python -m alembic upgrade head` only when `SERVICE_ROLE=web`.

## Plan of Work

For a replacement cutover, pause `web`, `worker`, and `scheduler` until their running replicas are zero, leaving Postgres and Redis up. Upgrade the target to repository Alembic head if it is behind. Truncate or drop application tables while preserving `alembic_version`, then re-inspect public tables and stop if unexpected business rows remain. Run the converter locally against the Railway public URL held in a chmod-600 file, never printed, with the verified source hash and `require_empty=True`. Run strict reconciliation immediately. Apply M5 dry-run then apply. Retarget worker and scheduler source to `pipeline-migration` with the Railway source-connect API (dot-path `environment edit` did not stick). Restore services, confirm public readiness, and inspect worker `jobs.reconcile`. If conversion or reconciliation fails, stop; do not retry into a partially populated target. Roll back by restoring the zip into a fresh empty target rather than merging.

## Concrete Steps

The July commands that imported `insurance_data.db` at hash `ac1f69c23f9e764f980c2f69e50f87a614da1c6101a389603cf1a5f6f1be3019` are historical. The September replacement used the zip and hash below from `/Users/lutfikeskin/Documents/GitHub/coi-app-tni`.

Pause app services and wait until web, worker, and scheduler have no running replicas:

    railway down -y -p 3a36fe75-faab-4c04-8c92-6f3608d3a5d0 --environment production --service web
    railway down -y -p 3a36fe75-faab-4c04-8c92-6f3608d3a5d0 --environment production --service worker
    railway down -y -p 3a36fe75-faab-4c04-8c92-6f3608d3a5d0 --environment production --service scheduler

Convert the zip into the empty Railway target at head, then reconcile strictly. Do not print the URL.

    python scripts/migrate_sqlite_to_postgres.py migrate \
      --bundle /Users/lutfikeskin/Downloads/insurance_app_backup_20260902_210840.zip \
      --target-url "$DATABASE_PUBLIC_URL" \
      --expected-sha256 c5f15e78d8f657afa20f2a5285214dbf71de7d567140755cf66544ee3444392d \
      --require-empty

    python scripts/reconcile_sqlite_postgres.py \
      --bundle /Users/lutfikeskin/Downloads/insurance_app_backup_20260902_210840.zip \
      --target-url "$DATABASE_PUBLIC_URL" \
      --strict --json

Expect `ok: true`, `finding_count` 0, 551 policies, and then 551 `policy_revisions` after M5 apply. Retarget worker and scheduler with Railway `connect-service-source` to `lutfikeskin/coi-app-tni` branch `pipeline-migration` rather than `railway environment edit` for `source.branch`. Verify:

    curl -sS -o /dev/null -w "%{http_code}\n" https://insurance-tni.up.railway.app/health/ready

Expect `200`. Worker logs should show `jobs.reconcile` succeeded with `jobs_requeued` 0 and `jobs_failed_exhausted` 0.

## Validation and Acceptance

The September replacement is accepted when the zip inventory remains valid at the recorded SHA-256, strict reconciliation succeeds, M5 created 551 revisions with zero conflicting terms, Railway deployment status is SUCCESS for web, worker, scheduler, Postgres, and Redis on `pipeline-migration`, and `/health/ready` returns 200. The remaining human check is a Google-authenticated Database and Process Policies session showing 551 policies. Users must authenticate again because sessions are excluded.

## Idempotence and Recovery

Inventory and target-count inspection are read-only and repeatable. The conversion is intentionally non-repeatable against the same target: it refuses populated targets. The Sep 2 zip and the local `coi_app_cutover` database are the rollback sources. If conversion or strict reconciliation fails, leave the target for investigation or provision a fresh PostgreSQL service; do not clear a partially converted target and rerun without an explicit new recovery decision. Do not redeploy `feat/htmx-jinja-migration` onto this database: that branch's Alembic head is `n0o1p2q3r4s5`.

## Artifacts and Notes

Do not commit the zip, SQLite file, public database URL, inventory output containing identifiers, migration reports under `.migration_work/`, or backup artifacts. The source SHA-256 and aggregate counts in this document are sufficient evidence. Converter reports used for this cutover (local only, not for commit) recorded `row_action_counts` imported 29975, transformed 1788, excluded 49, and `identity_assignment_backlog` 361.

Observed Railway restore evidence:

    health/ready 200 {"status":"ok"}
    health/live 200
    GET / 200 sign-in page (no local-login form)
    GET /database/policies 401 auth.unauthorized
    web 0077fe4a SUCCESS pipeline-migration 70e3ef4
    worker 2185851c SUCCESS pipeline-migration 70e3ef4
    scheduler 4765f557 SUCCESS pipeline-migration 70e3ef4
    jobs.reconcile succeeded; jobs_requeued=0 jobs_failed_exhausted=0

## Interfaces and Dependencies

The converter imports `core.legacy_postgres_migration` and connects to PostgreSQL through SQLAlchemy. M5 uses `PolicyRevisionBackfillService`. Railway reference variables keep deployed services attached to the same `Postgres` service. Celery uses Redis only for job dispatch and has no role in the data copy. The migration affects PostgreSQL business records and invalidates staging web sessions; it does not alter the Streamlit deployment on `main`.

## Change Note

Created on 2026-07-29 to record the approved Railway staging data import after source and target preflight inspection. Updated on 2026-07-29 with conversion, strict-reconciliation, restored-service, database-count, public-readiness, and worker-heartbeat evidence; the authenticated UI smoke remains pending. Updated on 2026-09-03 to record the replacement of that July dataset with the Sep 2 backup converted to Alembic `p1q2r3s4t5u6`, M5 backfill of 551 revisions, retarget of worker and scheduler to `pipeline-migration`, restored-service evidence, and the still-pending Google-authenticated UI smoke.

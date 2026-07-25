# HTMX/Jinja migration handoff — 2026-07-14

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

## Session objective

Continue the FastAPI/Jinja/HTMX migration from the active living ExecPlan, first stabilizing the bounded Database Reports milestone and then beginning the durable jobs/outbox/artifact foundation required by later migration waves.

## Repository state

- Active child branch: `htmx-extraction-improvement` (tracks `origin/htmx-extraction-improvement`; **up to date** as of 2026-07-20 daily sync). Canonical migration line remains `feat/htmx-jinja-migration`; merge the child branch back before cutover/PR to production.
- Production branch: `main`
- Production Streamlit deployment remains unchanged.
- Migration work stays off `main`. Do not merge or push unfinished migration work to `main` or repoint production deployment.
- Active execution records: `docs/execplans/htmx_jinja_migration.md`, `docs/execplans/streamlit_visual_parity_2026-07.md` (complete), `docs/execplans/process_policies_ux_overhaul.md` (complete), `docs/execplans/ux_local_testing_remediation_2026-07-17.md` (committed via `70cb851`)

## Completed before this session resumed

The migration branch already contained:

- FastAPI application shell, middleware, authentication, sessions, local HTMX, errors, and runtime composition.
- Dashboard, Audit Log, Telemetry, policy search/detail, filtering, sorting, and pagination.
- Conflict-safe policy scalar, vehicle, driver, coverage, and additional-interest editing.
- Policy history and guarded deletion.
- Read-only customer directory/detail with detached DTOs and HTMX/full-page parity.
- Most of the bounded Expiring Policies report implementation, although the living ExecPlan had not yet been reconciled with the working tree.

## Work completed in this session

### 1. Closed the bounded synchronous Reports milestone

Verified and stabilized the Expiring Policies report workflow:

- Validated 30/60/90-day report requests.
- CSV and XLSX generation.
- Row, source-byte, and generated-byte bounds.
- Formula-neutralized spreadsheet output.
- `Capability.DATABASE_EXPORT` checks.
- Correct attachment MIME type, deterministic filename, and `private, no-store` response headers.
- Successful-download audit behavior.
- No success audit for estimates, invalid input, oversized work, or renderer failure.

Added an injected renderer-failure regression in `tests/test_web_database.py`.

Fixed legacy SQLite bootstrap in `core/database.py`: the compatibility path creates `ix_policies_expiration_date` only when the historical table actually has `expiration_date`. Alembic remains authoritative for normal schema evolution.

Added/verified migration:

- `alembic/versions/i5d6e7f8g9h0_index_policy_expiration_date.py`

### 2. Began Milestone 3: durable operations foundation

Added generic persistent models in `core/database.py`:

- `Job`
- `JobOutbox`
- `Artifact`

Added additive migration:

- `alembic/versions/j6e7f8g9h0i1_add_jobs_outbox_artifacts.py`

Added framework-neutral application modules:

- `core/application/job_operations.py`
  - Actor-scoped idempotent creation.
  - Job and UUID-only outbox creation in one caller-owned UoW.
  - Atomic queued/stale-running claim.
  - Lease owner, token, expiry, and attempt count.
  - Lease-fenced success/failure transitions.
  - Artifact metadata creation.
  - Detached job/artifact DTO conversion.
- `core/application/report_jobs.py`
  - First supported job type: `database.expiring_policies`.
  - Canonical request fingerprinting.
  - Report job creation/read service.
  - Report executor using short UoWs around preparation and completion.
  - Explicit inline outbox drainer consuming a committed UUID-only envelope.
- `core/application/artifact_storage.py`
  - `ArtifactStore` protocol.
  - Immutable stored-object metadata.
  - Stable storage exceptions.
  - Thread-safe `InMemoryArtifactStore` with integrity metadata and failure injection.

Extended:

- `core/application/dto/operations.py`
  - Additional safe lifecycle fields.
  - Artifact purpose.
  - Outbox envelope, job claim, `CreatedJob`, and report-job detail DTOs.
- `core/platform/runtime.py`
  - Shared artifact store and factories for job operations, report jobs, executor, and inline drainer.

### 3. Added explicit development HTMX report-job flow

New routes in `web/routes/database.py`:

- `POST /database/reports/expiring-policies/{format}/jobs`
- `GET /database/report-jobs/{job_uuid}`
- `GET /database/report-jobs/{job_uuid}/status`
- `GET /database/report-jobs/{job_uuid}/artifact`

Behavior:

- Existing bounded synchronous downloads remain the default.
- Oversized reports expose an explicit background-generation action only when the development adapter is enabled.
- Background submission is authenticated, CSRF protected, capability checked, and idempotent.
- Inline execution happens only after the enqueue transaction commits.
- Status is read from the database and survives page refreshes.
- HTMX polls only while queued/running and stops in terminal states.
- Artifact downloads re-check actor visibility and `DATABASE_EXPORT`.
- Download verifies expiry, byte count, and SHA-256.
- Storage keys are not exposed to the browser.
- Download returns `private, no-store` and `nosniff` headers and records a sanitized audit event.

New templates:

- `web/templates/pages/database_report_job.html`
- `web/templates/fragments/database_report_job_status.html`

Updated:

- `web/templates/fragments/database_report_estimate.html`
- `web/settings.py`
- `.env.example`

Development activation:

```powershell
$env:WEB_REPORT_JOBS_INLINE = "true"
```

This setting is forced off when `APP_ENV=production`.

### 4. Added tests and documentation

New tests:

- `tests/test_report_jobs.py`
- `tests/test_job_artifact_migration.py`

Extended `tests/test_web_database.py` with the report-job submission, status, and private-download flow.

Updated:

- `docs/execplans/htmx_jinja_migration.md`
- `docs/DATABASE.md`
- `docs/RUNBOOK_WEB.md`
- `.env.example`

## Verification evidence

### Bounded report stabilization

- Focused report migration set: **56 passed** before failure coverage.
- Reports/customer/policy/migration regression set: **87 passed**.
- Legacy SQLite bootstrap and expiration-index migration: **4 passed**.
- Deterministic suite after bounded Reports milestone: **695 passed, 3 skipped**.

### Durable operations increment

Focused command covering operations, migration, HTTP, runtime, and architecture tests:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_report_jobs.py tests/test_job_artifact_migration.py tests/test_application_foundation.py tests/test_web_database.py tests/test_architecture_boundaries.py tests/test_platform_runtime.py -q
```

Result: **60 passed**.

Final targeted report-job/migration/web check after download-audit wiring:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_report_jobs.py tests/test_job_artifact_migration.py tests/test_web_database.py -q
```

Result: **30 passed**.

Full deterministic gate:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py
```

Result: **699 passed, 3 skipped**.

`git diff --check` reported no whitespace errors; only Windows LF/CRLF notices.

## Important limitations and open verification

This is a partial Milestone 3 implementation, not production asynchronous infrastructure.

The current inline/memory adapters are intentionally development/test only:

- Artifact bytes are lost on process restart.
- Artifact bytes are unavailable to another process or host.
- There is no Celery worker.
- There is no Redis broker publishing.
- There is no S3/MinIO adapter.
- There is no production outbox publisher daemon.
- There is no production reconciliation or cleanup scheduler.
- There is no worker heartbeat/readiness implementation.

PostgreSQL concurrency tests for claims, concurrent idempotent creation, outbox claims, and lease fencing were designed but not added/executed in this session. SQLite tests validate state behavior but are not proof of distributed concurrency.

Browser pixel/accessibility verification remains open because the permitted browser handle was unavailable. HTTP/TestClient evidence must not be represented as browser or WCAG evidence.

## Known implementation cautions

1. `web/routes/database.py` is now very large. Before adding more Database behavior, strongly consider splitting report-job transport code into a narrowly scoped route module while preserving canonical URLs.
2. `JobOperationsService.create_with_outbox()` catches an idempotency uniqueness race by rolling back the current SQLAlchemy transaction. This is acceptable for the current isolated creation UoW, but PostgreSQL concurrency tests should confirm the final pattern before other writes share that transaction.
3. The inline drainer marks its outbox row failed when execution fails. The next distributed implementation needs explicit retry availability/backoff and stale-dispatch recovery rather than treating every execution failure as final delivery failure.
4. The executor uses `storage_backend="memory"`; production code must never reinterpret these metadata rows as durable artifacts after restart.
5. Current datetime handling follows existing repository conventions with naive `datetime.utcnow()`, producing deprecation warnings under Python 3.14. Do not change timestamp semantics incidentally without a coordinated database-wide migration.
6. The working tree also contains local/non-product artifacts such as `cc-transcript-1784061480482.txt`, `.claude/settings.local.json`, and `.claude/skills/`. Review them explicitly before staging; do not commit transcripts, credentials, browser profiles, or local harness artifacts.
7. `git status` prints permission warnings for pre-existing temporary test directories. They were not modified or removed in this session.

## Recommended immediate next step

Complete the second Milestone 3 increment: real distributed delivery and private artifact storage.

Recommended order:

1. Add opt-in PostgreSQL concurrency tests first:
   - two workers claim one job, exactly one winner;
   - concurrent same actor/key/request creates one job and one outbox row;
   - two publishers cannot claim the same outbox message;
   - an expired lease can be reassigned and the old lease token cannot complete;
   - duplicate execution produces one artifact metadata result.
2. Refine claim/outbox SQL based on PostgreSQL results, preferably using atomic conditional updates or explicit row locking with tested semantics.
3. Add an S3-compatible `ArtifactStore` adapter and MinIO integration profile/tests:
   - private bucket;
   - generated opaque keys;
   - put/stat/get/range/delete;
   - checksum and size verification;
   - no local-disk fallback;
   - storage outage and orphan cleanup behavior.
4. Add Celery/Kombu and the UUID-only task adapter:
   - outbox publisher sends only job UUID;
   - worker reloads PostgreSQL truth through `AppRuntime`;
   - duplicate delivery remains harmless;
   - worker loss and stale leases are reconciled.
5. Add worker/MinIO services and health checks to `deploy/docker-compose.yml`.
6. Add reconciliation and artifact-expiry cleanup tasks plus operational metrics.
7. Exercise restart, duplicate broker delivery, broker outage, storage outage, and cleanup recovery before allowing any production asynchronous report workflow.
8. Only after those gates pass should oversized reports be enabled outside explicit local development mode.

## Later migration sequence

After durable delivery/storage infrastructure is verified:

1. ~~Tracked report job types for unbounded exports~~ — done 2026-07-15 when report jobs are enabled (customer-directory, full policy database, all-search-results). Live MinIO/Postgres soak and production async enablement remain open.
2. ~~Wave 2 customer identity + Bitrix web~~ — done 2026-07-15 (`customers.version` + IdentityService forms; Bitrix Inc 1–2 sync/preview/export/apply). Durable Bitrix preview ids / large-preview pagination remain deferred; Streamlit identity still ORM-in-view.
3. **Wave 3 remaining** — relationships/endorsement/manual entry, multi-file batch, richer matching/diff UI (Inc 1–7 already landed upload/job/review/save/drafts; UX remediation committed `70cb851`; 2026-07-20 Process Policies UX overhaul + PDF-left review workbench landed on `htmx-extraction-improvement`). Corresponds to parity-plan Phases D–F (Phase E workbench partially complete).
4. ~~Wave 4 remaining~~ — code-complete 2026-07-16 (`91cc349`): coverage/vehicle/operations editors, editable insured/holders, live preview + optional PDF.js, Custom GL, and Gmail single/bulk prepare-confirm-reconcile all landed. Cutover evidence (flags, browser/accessibility, operator parity, rollback) remains open.
5. Implement Wave 5 backup/restore, administration, retention, integration operations, cutover evidence, and eventual Streamlit retirement.

## Resume checklist

```powershell
cd <repo-root>
git branch --show-current
git status --short
.\.venv\Scripts\python.exe -m pytest tests/test_report_jobs.py tests/test_job_artifact_migration.py tests/test_web_database.py -q
```

Then read, in order:

1. `CLAUDE.md`
2. `docs/execplans/htmx_jinja_migration.md`
3. `docs/WEB_ARCHITECTURE.md` job/artifact sections
4. `docs/SECURITY.md` job, idempotency, and artifact sections
5. `docs/RUNBOOK_WEB.md`
6. `core/application/job_operations.py`
7. `core/application/report_jobs.py`
8. `core/application/artifact_storage.py`
9. `tests/test_report_jobs.py`

Keep `Progress`, `Surprises & Discoveries`, `Decision Log`, and verification evidence in the living ExecPlan current at every stopping point.

---

## 2026-07-14 — daily sync (heavy)

**Branch:** `feat/htmx-jinja-migration` — 22 commits ahead of `origin/main`, no remote tracking branch (all unpushed)
**Mode:** heavy — triggered by: 13 commits today (gate ≥ 8), 80+ distinct files changed (gate ≥ 25), 5+ blast-radius domains (gate ≥ 3)

**Grouped changes:**

- **Schema** — Added `Job`, `JobOutbox`, `Artifact` tables and `ix_policies_expiration_date` index in `core/database.py`; two new Alembic migrations (`i5d6e7f8g9h0`, `j6e7f8g9h0i1`). Legacy SQLite bootstrap conditionally creates the expiration-date index.
- **Application services** — New `job_operations.py`, `report_jobs.py`, `artifact_storage.py` for durable operations; new DTOs in `dto/customers.py`, `dto/operations.py`, `dto/reports.py`; extended `policy_query.py` (+255 lines for customer/history queries), `portfolio.py`, `database_reports.py`, `telemetry_queries.py`, `policy_persistence.py`, `runtime.py`.
- **Web routes/presenters/templates** — Gmail OAuth, database CRUD, audit log, telemetry, dashboard, customer directory, report estimates/downloads, report-job lifecycle. Vendored HTMX 2.0.9. All routes support full-page and HTMX fragment responses.
- **Tests** — 12+ new test files covering web routes, customer queries, report jobs, migrations, optimistic concurrency, dashboard, audit, telemetry, Gmail. Extended `test_web_database.py` substantially.
- **Documentation** — New ExecPlan (`htmx_jinja_migration.md`), this handoff doc, `DATABASE.md` jobs section, `RUNBOOK_WEB.md` additions, `.env.example` update.

**Blast-radius coverage:**

| Domain | Docs updated | Docs deferred |
|--------|-------------|---------------|
| Schema (database.py, alembic) | `DATABASE.md` ✓, `AGENTS.md`/`CLAUDE.md` blast-radius ✓ | — |
| Application services | `AGENTS.md`/`CLAUDE.md` module entry points + blast-radius ✓ | — |
| Web presentation | `AGENTS.md`/`CLAUDE.md` module entry points + blast-radius ✓ | `FRONTEND_STRATEGY.md` status date (minor) |
| TODO phase tracking | `TODO.md` §8 Wave 0–2 items marked ✓ | — |
| ExecPlan | `htmx_jinja_migration.md` current ✓ | — |
| Handoff | This doc current ✓ | — |

**Risk flags:**

- Two Alembic migrations added — neither touches production data; both are additive schema only.
- `web/routes/database.py` is very large; splitting into sub-modules is recommended before more Database behavior.
- Durable operations use development-only `InMemoryArtifactStore` and inline outbox drainer. Production Celery/Redis/S3 adapters not yet implemented.
- Branch has no remote tracking — all 22 commits are local only.

**Docs updated (pass 1):** `AGENTS.md` (doc index, module entry points, blast-radius), `CLAUDE.md` (same), `docs/TODO.md` §8 (Wave 0–2 items), `docs/HANDOFF_HTMX_JINJA_MIGRATION_2026-07-14.md` (removed local plan path, added daily sync section).

**Docs updated (pass 2 — subagent-driven):** `.gitignore` (added `.claude/`, `cc-transcript*.txt`), `DATABASE.md` (documented `policies.version`, `web_sessions`, `web_auth_attempts`, 4 additional Alembic revisions, stamp script `ENTERPRISE_TABLES` note), `AGENTS.md`/`CLAUDE.md` (added Wave 0 auth module entry points + 4 new blast-radius rows for auth/session/middleware/DTO modules, added `auth`/`health` routes and `dto/common.py`/`dto/errors.py`), ExecPlan (removed hardcoded Windows paths and local `.claude/` reference), handoff (fixed stale working tree description, `CreatedJob` DTO name, resume checklist path).

**Verification:** `.\.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py` — exit 0 — 699 passed, 3 skipped.

**In progress (uncommitted):** `.claude/settings.local.json` (local settings), `.claude/skills/` (local harness), `cc-transcript-1784061480482.txt` (transcript — do not commit).

---

## Open next steps

1. ~~**Push branch**~~ — done; active child branch `htmx-extraction-improvement` tracks `origin/htmx-extraction-improvement` (up to date as of 2026-07-20). Canonical migration line remains `feat/htmx-jinja-migration`.
1b. ~~**Pre-merge: bump stamp script**~~ — done 2026-07-15; head now `k7f8g9h0i1j2` (jobs/outbox/artifacts/web sessions + `customers.version`).
2. ~~**Split `web/routes/database.py`**~~ — done 2026-07-15 (`database.py`, `database_customers.py`, `database_reports.py`).
3. **Milestone 3 production gates** — live MinIO/Postgres soak via `scripts/soak_job_infra.py` (blocked without Docker); production async enablement remains flag-gated.
4. ~~**Milestone 4 customer identity**~~ — design + `customers.version` + IdentityService commands + conflict-safe web forms done 2026-07-15; Streamlit still ORM-in-view.
5. ~~**Bitrix web**~~ — Increments 1–2 (sync, preview, export, confirm-apply) done 2026-07-15; durable preview ids / large-preview pagination deferred.
6. **Wave 3 remaining** — relationships/endorsement/manual entry; multi-file batch; richer matching/diff UI and confidence badges. **Done:** UX remediation (`70cb851`); Process Policies upload/queue/status/review workbench overhaul (`4adffd5`, `f0bfc9d`); same-origin PDF iframe CSP (`frame-ancestors 'self'` on PDF responses). Security follow-up still open: login throttle, OIDC fail-closed, HTTP IDOR, disposition race.
7. ~~**Wave 4 composition**~~ — code-complete; 2026-07-20 Streamlit visual parity + Create COI composition/post-generation on `/coi/create` (`445c0aa`–`62dde57`). Cutover evidence (flags, a11y, operator parity, rollback) still gated.
8. ~~**Browser/accessibility verification blocked**~~ — unblocked; Playwright E2E + `scripts/capture_frontend_parity.py` available per `docs/TESTING.md`.
9. ~~**Commit + push UX remediation**~~ — done (`70cb851`+); child branch pushed and up to date with origin.
10. ~~**Push `91cc349`**~~ — obsolete; current child branch is fully pushed.
11. **CSP cleanup residual** — PDF same-origin iframe path is documented; still reconcile any remaining inline `PDFJS_WORKER_SRC` / `object-src` leftovers with `docs/SECURITY.md` if browser evidence shows violations.
12. **Wave 5** — Administration, backup/restore, retention, production cutover.
13. **Hygiene** — Gemini-key-shaped path-pointer file from `4adffd5` is staged for deletion (contents were a local path, not a live key) with `.gitignore` `AIzaSy*`; commit that hygiene with the doc sync. Merge `htmx-extraction-improvement` → `feat/htmx-jinja-migration` when ready.

---

## 2026-07-15 — Milestone 3 increment 2

**Branch:** `feat/htmx-jinja-migration` (tracks `origin/feat/htmx-jinja-migration`)

### Completed

1. Pushed the previously local branch and confirmed the deterministic baseline (699 passed, 3 skipped).
2. Split Database HTTP adapters:
   - `web/routes/database.py` — policies only
   - `web/routes/database_customers.py` — customer directory/detail
   - `web/routes/database_reports.py` — sync reports + report jobs
   - `web/app.py` registers all three routers; canonical URLs unchanged.
3. Added `core/application/artifact_storage_fs.py` (`FileSystemArtifactStore`) with atomic rename writes, nested safe keys, SHA-256 sidecar metadata, `WEB_ARTIFACT_DIR` settings/runtime wiring, and restart-survival tests.
4. Hardened `JobOperationsService.complete_with_artifact` to clear the lease with an atomic UPDATE before inserting artifact metadata.
5. Added `tests/test_job_concurrency.py` (claim race, idempotent create, lease reassignment, duplicate completion) and registered `pytest.mark.concurrency`.

### Verification

Full deterministic gate: **707 passed, 3 skipped**.

### Still deferred

- S3/MinIO adapter and integration profile
- Celery/Redis UUID-only dispatch and outbox publisher daemon
- PostgreSQL-specific concurrency proof (SQLite contention tests exist; they are not distributed locking proof)
- Enabling asynchronous reports outside development mode

### Resume next

1. Add opt-in PostgreSQL concurrency profile tests against the same scenarios in `tests/test_job_concurrency.py`.
2. Implement S3-compatible `ArtifactStore` + MinIO compose profile.
3. Add Celery/Kombu UUID-only worker adapter and reconciliation/cleanup tasks.

---

## 2026-07-15 — Milestone 3 increment 3

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Shared job-contention helpers plus opt-in `tests/test_job_concurrency_postgres.py` (auto-skip without `DATABASE_URL`).
2. Atomic `claim_outbox` / `mark_outbox_dispatched` with lease fencing; inline and Celery dispatchers use it.
3. `S3ArtifactStore` (`core/application/artifact_storage_s3.py`) with fake-client unit tests; MinIO + bucket init added to `deploy/docker-compose.yml`.
4. Celery worker package (`worker/celery_app.py`, `worker/tasks.py`) and `CeleryJobDispatcher` publishing UUID-only tasks; gated by `WEB_REPORT_JOBS_CELERY`.
5. Dependencies: `celery`, `boto3` in `requirements.txt`.

### Still deferred

- Live MinIO/Postgres recovery soak in CI
- Outbox publisher daemon / beat reconciliation / artifact expiry cleanup
- Enabling async reports outside explicit development flags

### Resume next

1. Run Postgres contention suite against local compose (`pytest -m "postgres and concurrency"`).
2. Add reconciliation/cleanup Celery beat tasks and operational metrics.
3. Exercise MinIO restart/orphan cleanup before production async enablement.

---

## 2026-07-15 — Milestone 3 increment 4

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Extended `JobOperationsService` with claimable-outbox listing, stuck dispatched-outbox reset, stale-lease requeue/exhaustion failure, and artifact expire/delete helpers.
2. Added `core/application/job_maintenance.py` (`JobMaintenanceService.reconcile` / `cleanup_expired_artifacts`) returning `MaintenanceCounters`; wired `AppRuntime.job_maintenance()`.
3. Celery beat schedule in `worker/celery_app.py` with `jobs.reconcile` and `jobs.cleanup_artifacts` tasks; intervals via `WEB_JOB_RECONCILE_INTERVAL_SECONDS` / `WEB_JOB_CLEANUP_INTERVAL_SECONDS` / `WEB_JOB_REPUBLISH_AFTER_SECONDS`.
4. Unit coverage in `tests/test_job_maintenance.py` (pending publish, republish, lease reclaim/fail, store delete, orphan missing-object, store failure, eager beat tasks).
5. Stamp script head bumped to `j6e7f8g9h0i1` with `web_sessions`, `web_auth_attempts`, `jobs`, `job_outbox`, `artifacts` in `ENTERPRISE_TABLES`.
6. Fixed clock skew in `tests/job_concurrency_support.py` expired-lease scenario (`create_job` now accepts injected `now`).

### Verification

Full deterministic gate: **721 passed, 8 skipped**.

### Ops soak

- Docker CLI unavailable in this environment (`docker` not on PATH). Postgres contention suite and live MinIO restart/orphan drill were **not** executed against compose; unit orphan-delete tolerance is covered in `test_cleanup_tolerates_missing_store_object`.

### Still deferred

- Live MinIO/Postgres recovery soak when Docker/compose is available
- Enabling async reports outside explicit development flags
- ~~Cancel/retry HTTP APIs~~ — done in Increment 5

### Resume next

1. Bring up `deploy/docker-compose.yml` and run `pytest -m "postgres and concurrency"` with `DATABASE_URL`.
2. Exercise MinIO restart + orphan cleanup against real S3 endpoints.
3. Only then consider production-async enablement gates (still flag-gated).

---

## 2026-07-15 — Milestone 3 increment 5

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Cooperative cancel: queued → `cancelled`; running → `cancelling` + `cancellation_requested`; `ReportJobExecutor` honors the flag and lease-fences `cancelled` without writing artifacts.
2. Authorized retry: `ReportJobService.retry_failed_job` creates a new job (fresh idempotency key) from `failed`/`cancelled`; refuses `ambiguous`.
3. HTTP: `POST /database/report-jobs/{uuid}/cancel` and `/retry` with CSRF + `DATABASE_EXPORT`; status fragment Cancel/Retry buttons and cancelling/cancelled copy.
4. Maintenance finalizes stale `cancelling` rows after lease expiry.
5. Soak harness: `scripts/soak_job_infra.py` (`--check`, `--postgres-tests`, `--minio-orphan`, `--all`).

### Ops soak

- `scripts/soak_job_infra.py --check` confirmed Docker still not on PATH; live Postgres contention and MinIO orphan drill against compose were **not** executed.

### Verification

Full deterministic gate: **728 passed, 8 skipped**.

### Still deferred

- Live MinIO/Postgres recovery soak when Docker/compose is available
- Enabling async reports outside explicit development flags
- Unbounded report job types

### Resume next

1. `docker compose -f deploy/docker-compose.yml up -d` then `python scripts/soak_job_infra.py --all` with Postgres `DATABASE_URL` and MinIO `WEB_S3_*` env.
2. Only then consider production-async enablement gates (still flag-gated).
3. Unbounded reports → tracked jobs, or Wave 2 identity design.

---

## 2026-07-15 — Milestone 3 increment 6

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Application: `estimate_customer_directory_report` / `prepare_customer_directory_report` / `render_customer_directory_file`; job type `database.customer_directory`; `create_customer_directory_job`; executor branch; shared detail/cancel/retry visibility with Expiring Policies.
2. HTTP: estimate on reports page; `POST /database/reports/customer-directory/{csv|xlsx}/jobs`; status page uses `JOB_TYPE_LABELS`.
3. UI: Customer directory promoted off the deferred grid into actionable background generate; Full policy database and All matching search results remain deferred.
4. Tests: unit + web coverage for create/execute/artifact, cancel/retry, and wrong-actor isolation.

### Verification

Full deterministic gate: **733 passed, 8 skipped**.

### Still deferred

- Live MinIO/Postgres recovery soak when Docker/compose is available
- Enabling async reports outside explicit development flags
- Full policy database and all-search-results job types
- Wave 2 customer identity writes / Bitrix

### Resume next

1. `docker compose -f deploy/docker-compose.yml up -d` then `python scripts/soak_job_infra.py --all` with Postgres `DATABASE_URL` and MinIO `WEB_S3_*` env.
2. Only then consider production-async enablement gates (still flag-gated).
3. Remaining deferred report types, or Wave 2 identity design.

---

## 2026-07-15 — Milestone 3 increment 7

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Application: `estimate_full_policy_database_report` / `prepare_full_policy_database_report` / `render_full_policy_database_file` (xlsx + CSV zip); job type `database.full_policy_database`; `create_full_policy_database_job`; executor/retry branches.
2. HTTP: estimate on reports page; `POST /database/reports/full-policy-database/{csv|xlsx}/jobs`.
3. UI: Full policy database promoted off the deferred grid; All matching search results remain deferred.
4. Tests: unit + web coverage for create/execute/artifact (xlsx + zip), cancel/retry, and wrong-actor isolation.

### Verification

Full deterministic gate: **738 passed, 8 skipped**.

### Still deferred

- Live MinIO/Postgres recovery soak when Docker/compose is available
- Enabling async reports outside explicit development flags
- All matching search-results job type
- Wave 2 customer identity writes / Bitrix

### Resume next

1. `docker compose -f deploy/docker-compose.yml up -d` then `python scripts/soak_job_infra.py --all` with Postgres `DATABASE_URL` and MinIO `WEB_S3_*` env.
2. Only then consider production-async enablement gates (still flag-gated).
3. All-search-results jobs, or Wave 2 identity design.

---

## 2026-07-15 — Milestone 3 increment 8

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Application: `estimate_search_results_report` / `prepare_search_results_report` / `render_search_results_file` (xlsx + CSV zip); job type `database.search_results_all`; `create_search_results_job` with required `search_term`; executor/retry branches; blank term rejected.
2. HTTP: `GET /database/reports?q=` estimate; `POST /database/reports/search-results/{csv|xlsx}/jobs`.
3. UI: All matching search results promoted; deferred grid removed.
4. Tests: unit + web coverage for create/execute/artifact, cancel/retry preserving term, blank-term guard, wrong-actor isolation.

### Verification

Full deterministic gate: **743 passed, 8 skipped**.

### Still deferred

- Live MinIO/Postgres recovery soak when Docker/compose is available
- Enabling async reports outside explicit development flags
- Wave 2 customer identity writes / Bitrix

### Resume next

1. `docker compose -f deploy/docker-compose.yml up -d` then `python scripts/soak_job_infra.py --all` with Postgres `DATABASE_URL` and MinIO `WEB_S3_*` env.
2. Only then consider production-async enablement gates (still flag-gated).
3. Wave 2 identity design.

---

## 2026-07-15 — Milestone 4 increment 1 (identity design)

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Living ExecPlan [`docs/execplans/customer_identity_web_writes.md`](execplans/customer_identity_web_writes.md): Streamlit mutation inventory, sync rules, locked Decision Log (`Customer` aggregate root, `customers.version` like Policy, IdentityService-only Party/Account, audited commands `repair_customer_personal_name` / `add_customer_alternate_entity`).
2. Cross-doc pointers: HTMX migration Progress/Milestone 4, FRONTEND_STRATEGY Wave 2, PC-04 note, AGENTS/CLAUDE index.

### Explicitly not shipped

- Alembic / ORM `customers.version`
- Application command implementation or web POST forms
- Bitrix web UI
- Docker soak / production-async enablement
- Committing Milestone 3 Increments 5–8 (ask separately)

### Verification

Docs-only; no code behavior change. Deterministic suite not re-run for this increment.

### Resume next

1. Implement `customers.version` + application commands + unit/contention tests per the identity ExecPlan.
2. Wire read-only customer detail → conflict-safe edit forms (CSRF, expected_version, 409/422).
3. Bitrix web only after identity commands exist; Docker soak when available for Milestone 3 production-async gates.

---

## 2026-07-15 — Milestone 4 increment 2 (identity commands)

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Schema: Alembic `k7f8g9h0i1j2`, `Customer.version` + `version_id_col`, SQLite `init_db` guard, stamp head bump.
2. Commands: `IdentityService.repair_customer_personal_name` / `add_customer_alternate_entity` with `StaleVersionError`, validation, audits `customer.personal_name_repaired` / `customer.alternate_entity_added` (`commit=False`).
3. DTO: `CustomerDetail.version` populated from query.
4. Tests: identity happy/stale/invalid/missing + customer detail version assertion + stamp head.

### Explicitly not shipped

- Web POST/HTMX identity forms
- Streamlit refactor off ORM-in-view commits
- Bitrix web / Docker soak / M3 Inc 5–8 commit

### Verification

`pytest tests/test_identity_service.py tests/test_stamp_alembic_head.py tests/test_customer_query.py -q` — 18 passed.

### Resume next

1. Wire customer detail → conflict-safe edit forms (CSRF, capability, expected_version, 409/422).
2. Bitrix web only after forms use these commands.
3. Docker soak when available for Milestone 3 production-async gates; commit M3 Inc 5–8 when asked.

---

## 2026-07-15 — Milestone 4 increment 3 (identity web forms)

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Presenter: `CustomerDetailView.version`, repair visibility, identity notices/errors, form action URLs.
2. Fragment `customer_identity.html` + customer detail page (read-only note removed).
3. Routes: `POST /database/customers/{id}/personal-name` and `/entities` with `POLICY_WRITE`, CSRF, HTMX/full-page, 409/422.
4. Web tests for happy paths, stale version, validation, missing customer, anonymous 401.

### Explicitly not shipped

- Bitrix web UI
- Streamlit refactor off ORM-in-view commits
- Docker soak / M3 Inc 5–8 commit

### Verification

`pytest tests/test_web_database.py tests/test_identity_service.py -q` — 42 passed.

### Resume next

1. Bitrix web preview/apply/sync surfaces.
2. Docker soak when available for Milestone 3 production-async gates; commit M3 Inc 5–8 when asked.

---

## 2026-07-15 — Bitrix Increment 1 (sync status + Sync now)

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Presenter `web/presenters/bitrix.py`: `BitrixSyncStatusView` from settings + `SyncRunSummary` (webhook configured boolean only).
2. Routes `web/routes/bitrix.py`: `GET /admin/bitrix-premiums`, `POST /admin/bitrix-premiums/sync` (`BITRIX_MANAGE`, CSRF, HTMX/full-page, active-run 409).
3. Templates: `pages/bitrix_premiums.html`, `fragments/bitrix_sync_status.html`; shell placeholder removed.
4. Tests: `tests/test_web_bitrix.py` (auth, CSRF, secret leak, missing webhook, HTMX success, active-run guard).

### Explicitly not shipped

- Bitrix preview fetch, CSV export, confirm-apply
- Session webhook paste on web
- Milestone 3 Inc 5–8 commit / Docker soak

### Verification

`pytest tests/test_web_bitrix.py tests/test_web_shell.py -q` — 13 passed.

### Resume next

1. Wave 3 Process Policies extraction/upload/review/save.
2. Docker soak when available for Milestone 3 production-async gates.

---

## 2026-07-15 — Bitrix Increment 2 (preview / export / confirm-apply)

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Shared `integrations/bitrix/preview_support.py`; Streamlit support module re-exports.
2. Process-local `BitrixPreviewStore` (session key, UUID token, 30-minute TTL).
3. Routes: `POST /preview`, `GET /export.csv`, `POST /apply` plus expanded page presenters/templates.
4. Tests for fetch/filter/export/apply/stale token/authz; Inc 1 sync cases retained.

### Explicitly not shipped

- Session webhook paste on web
- Durable preview snapshot / pagination
- ~~Milestone 3 Inc 5–8 commit~~ (landed separately; see section below)
- Docker soak / production-async enablement

### Verification

`pytest tests/test_web_bitrix.py -q` — 13 passed.

### Resume next

1. Wave 3 Process Policies extraction/upload/review/save.
2. Docker soak when available for Milestone 3 production-async gates.

---

## 2026-07-15 — Milestone 3 Increments 5–8 committed

**Branch:** `feat/htmx-jinja-migration`

### Completed (landed in git)

1. Cooperative cancel + authorized retry for report jobs; stale-cancelling finalization.
2. Flag-gated job types: `database.customer_directory`, `database.full_policy_database`, `database.search_results_all` with estimate/create/status/download UX.
3. `scripts/soak_job_infra.py` and RUNBOOK notes for compose Postgres/MinIO drills.

### Verification

`pytest tests/test_report_jobs.py tests/test_database_reports.py tests/test_web_database.py -q` — 64 passed.

### Still deferred

- Live MinIO/Postgres recovery soak when Docker/compose is available
- Enabling async reports outside explicit development flags

### Soak probe (2026-07-15)

`python scripts/soak_job_infra.py --check` exited 1: Docker not on PATH; no postgres `DATABASE_URL`; `WEB_S3_*` unset. Compose soak remains blocked on this machine.

### Resume next

1. Wave 3 Process Policies extraction/upload/review/save.
2. `docker compose -f deploy/docker-compose.yml up -d` then `python scripts/soak_job_infra.py --all` when Docker is available.

## 2026-07-15 — Wave 3 Increment 1 (ExtractionRun history)

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Detached `ExtractionRunSummary` / `ExtractionRunDetail` DTOs plus `ExtractionRunService.list_runs` / `get_run`.
2. `/policies/process` list and `/policies/process/runs/{id}` detail (`POLICY_WRITE`), replacing the shell placeholder; Streamlit remains upload/review/save.
3. Presenter + page/fragment templates; no PDF bytes, raw model text, or quality-flag payloads in HTML.

### Verification

`pytest tests/test_web_process_policies.py tests/test_web_shell.py -q` — 11 passed.

### Still deferred

- Multipart upload, quarantine, durable extraction jobs, review/save, PDF.js
- PC-03 remains Approved (history progressed; full contract not Implemented)

### Resume next

1. Wave 3 Increment 2: secure upload / durable extraction job.
2. Compose soak when Docker is available.

## 2026-07-15 — Wave 3 Increment 2 (secure upload + durable extraction job)

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. `pdf_upload` quarantine helpers, `malware_scan` port (AllowAll in development/test; fail-closed in production), and `ExtractionJobService` / `ExtractionJobExecutor` for job type `extraction.process_pdf`.
2. `POST /policies/process/uploads` (one PDF, `POLICY_WRITE`, CSRF via `X-CSRF-Token`, idempotency) and `GET /policies/process/jobs/{job_uuid}` (+ HTMX status); success links to existing ExtractionRun detail. No Gemini on the HTTP path.
3. Independent flags `WEB_EXTRACTION_JOBS_INLINE` / `WEB_EXTRACTION_JOBS_CELERY`; worker routes via `RoutedJobExecutor`. Review/save and PDF.js stay Streamlit.

### Verification

`pytest tests/test_extraction_jobs.py tests/test_web_process_policies.py tests/test_report_jobs.py -q` — 33 passed.

### Still deferred

- Review workspace / draft persistence, duplicate/relationship, save/skip/manual entry, PDF.js, multi-file batch
- Real ClamAV/cloud malware product; production async enablement / Docker soak
- PC-03 / FC-03 remain Approved (upload+job progressed; full contract not Implemented)

### Resume next

1. Wave 3 Increment 3: review workspace / draft persistence (read path without save), or cancel/retry for extraction jobs if review is too large.
2. Compose soak when Docker is available.

## 2026-07-15 — Wave 3 Increment 3 (review read path)

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. On `extraction.process_pdf` success, persist assembled extraction `data` as private `extraction_result` JSON artifact (`result_slot=result`, purpose=processing); summary includes `result_artifact_uuid`.
2. `GET /policies/process/jobs/{job_uuid}/review` read-only workspace (`POLICY_WRITE`, actor-scoped): classification, policy scalars, coverages/vehicles/drivers/interests, evidence summaries, `PolicyReviewService.preview` duplicate/diff summary. No save/skip mutations; no PDF.js.
3. Job status links to review when a result snapshot exists; pre-Inc-3 jobs show re-upload guidance.

### Verification

`pytest tests/test_extraction_jobs.py tests/test_web_process_policies.py tests/test_report_jobs.py -q` — 35 passed.

### Still deferred

- Editable dirty drafts, save/skip/manual entry, duplicate/relationship mutations, PDF.js, multi-file batch, cancel/retry
- PC-03 / FC-03 remain Approved (review read progressed; full contract not Implemented)

### Resume next

1. Wave 3 Increment 4: save/skip via `PolicyReviewService` (or cancel/retry for extraction jobs if save is too large).
2. Compose soak when Docker is available.

## 2026-07-15 — Wave 3 Increment 4 (as-extracted save / skip)

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. `ExtractionJobService.save_review_for_job` / `skip_review_for_job`: load durable result artifact, call `PolicyReviewService.save_reviewed(payload, original_extraction_result=payload)` for as-extracted save (noop short-circuit intact), or stamp `review_disposition=discarded` for Discard without PolicyReview.
2. Inject `_extraction_run_id` / `_source_document_sha256` from job summary/source when missing; persist disposition + idempotency key + `policy_id` + `saved_at` on `result_summary_json`.
3. `POST /policies/process/jobs/{uuid}/save` and `/skip` (`POLICY_WRITE`, CSRF, required `idempotency_key`); 303 to review notice or list; non-extractable save rejected; replay same key OK, conflicting disposition/key → 409.
4. Review UI sticky Confirm & Save + Discard; success notice + policy detail link when known.

### Verification

`pytest tests/test_extraction_jobs.py tests/test_web_process_policies.py tests/test_report_jobs.py -q` — 43 passed.

### Still deferred

- Editable dirty drafts / field edits, relationship / endorsement / manual entry, PDF.js, multi-file batch, cancel/retry
- PC-03 / FC-03 remain Approved (as-extracted save/skip progressed; full editable review not Implemented)

### Resume next

1. Wave 3 Increment 5: editable review draft fields + dirty-leave (still no PDF.js by default).
2. Compose soak when Docker is available.

## 2026-07-15 — Wave 3 Increment 5 (editable scalars + dirty-leave)

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Overview policy scalars editable on `/policies/process/jobs/{uuid}/review` (insured/business/policy/carrier/underwriter/NAIC/dates/premium/address).
2. `save_review_for_job(..., policy_overrides=)` merges form onto artifact copy; `original_extraction_result` stays the durable artifact for human-correction provenance; empty/identical overrides keep Inc 4 as-extracted/noop behavior.
3. Narrow dirty-leave in `web/static/js/app.js` (`data-dirty-leave` / Discard guard); form-bound only — refresh loses unsaved edits.
4. Unknown override keys rejected; collections/relationships/PDF.js still Streamlit.

### Verification

`pytest tests/test_extraction_jobs.py tests/test_web_process_policies.py tests/test_report_jobs.py -q` — 47 passed.

### Still deferred

- Inventory collection editors, durable owner-scoped review drafts, relationships/endorsement/manual entry, PDF.js, multi-file, cancel/retry
- PC-03 / FC-03 remain Approved (scalar edit progressed; full FC-03 not Implemented)

### Resume next

1. Wave 3 Increment 6: collection editors (vehicles/drivers/coverages/interests) **or** durable server draft if refresh survival is prioritized first.
2. Compose soak when Docker is available.

## 2026-07-15 — Wave 3 Increment 6 (harden boundaries + collection editors)

**Branch:** `feat/htmx-jinja-migration`

### Completed

1. Extracted vehicle/driver/coverage/interest parse+validate from `web/routes/database.py` into `core/application/policy_collection_edits.py`; Database routes/presenters call application helpers only.
2. Audit hardening: Bitrix POST handlers no longer embed `{exc}` in HTML; review `extraction_result` TTL aligned to 24h with source PDF; audit CSV export sets `Cache-Control: private, no-store`; middleware reads `_csrf` from multipart bodies.
3. Minimal-JS allowlist amended (add/remove row cloning + multipart upload error handling without navigating to POST-only URLs).
4. Job review inventory editors (vehicles/drivers/interests always when `can_save`; coverages when ontology codes present) merge through `save_review_for_job(..., collection_overrides=)`; durable artifact stays original for provenance.

### Verification

`pytest tests/test_policy_collection_edits.py tests/test_extraction_jobs.py tests/test_web_process_policies.py tests/test_web_bitrix.py tests/test_web_audit.py tests/test_web_database.py -q` — 93 passed.

### Still deferred

- Durable owner-scoped review drafts, relationships/endorsement/manual entry, PDF.js, multi-file, cancel/retry
- Security follow-up: login throttle, OIDC fail-closed, HTTP IDOR route test, disposition race fencing
- Cutover gates: Docker/MinIO soak, shared Postgres dual-stack soak, Playwright/a11y evidence, feature-flag rollback pack
- PC-03 / FC-03 remain Approved (collection edit progressed; full FC-03 not Implemented)

### Resume next

1. Durable review drafts **or** Wave 4 Create COI (customer-identity write pattern — do not put insurance rules in routes).

## 2026-07-15 — Wave 3 Increment 7 (durable review drafts)

### Done
- Owner-scoped review drafts stored as job Artifact `result_slot=review_draft` (`kind=extraction_review_draft`); pointers on `result_summary_json` (`review_draft_version`, `review_draft_updated_at`, `review_draft_artifact_uuid`)
- `upsert_review_draft` / `discard_review_draft` / GET hydrate; optimistic `expected_draft_version` → **409** with preserved values; TTL matches 24h result artifacts
- Confirm & Save / Discard clear draft; save merges **server draft ∪ form** (form wins); `extraction_result` artifact remains original for provenance
- Routes `POST .../review/draft` and `.../review/draft/discard`; HTMX autosave + dirty-leave baseline after draft swap in `app.js`
- Focused tests: `tests/test_extraction_jobs.py`, `tests/test_web_process_policies.py` (36 passed)

### Still deferred
- Relationships / endorsement / manual entry, PDF.js, multi-file, cancel/retry
- Login throttle / OIDC fail-closed / HTTP IDOR / disposition race (security follow-up)
- Docker/MinIO/Postgres soak

### Contract status
- PC-03 / FC-03 remain Approved (durable drafts progressed; relationships/PDF.js keep full FC-03 not Implemented)

### Next
1. Wave 4 Create COI (customer-identity write pattern — do not put insurance rules in routes), **or** security follow-up pack, **or** remaining Wave 3 polish (PDF.js / relationships).
2. Compose soak when Docker is available.
3. Security follow-up items above before multi-worker cutover.

## 2026-07-15 — Wave 4 Increment 1 (Create COI policy + holder shell)

### Done
- `/coi/create` moved off migration placeholder into `web/routes/coi.py` (`Capability.COI_COMPOSE`)
- `CoiQueryService` + DTOs: policy search, `policy_id` deep-link context via `build_generation_payload`, holder library list/select, single/bulk mode as URL state
- Presenter/templates: search HTMX fragment, policy context, holders; CSRF on select POSTs
- Tests: `tests/test_web_coi.py`; shell placeholder expectation updated (settings remains placeholder)

### Still deferred
- PDF generate/preview/download/ZIP, coverage/vehicle/operations editors, Gmail drafts, durable composition drafts/jobs
- Wave 3 relationships/PDF.js; security follow-up pack; Docker/Postgres soak

### Contract status
- PC-05 / FC-04 remain Approved (selection shell progressed; generate/delivery not Implemented)

### Next
1. Wave 4 Increment 2: validate + generate PDF preview/download (authorized artifacts), **or** security follow-up pack.
2. Compose soak when Docker is available.

## 2026-07-15 — Wave 4 Increment 2 (Create COI validate + single PDF artifacts)

### Done
- `CoiCompositionService` validates via `validate_generation`, generates with `generate_pdf_from_payload`, stores short-lived private Job artifacts (`job_type=coi.generate_pdf`)
- Routes: `POST /coi/create/generate` (CSRF + idempotency), `GET /coi/create/jobs/{uuid}` preview page, `/artifact` download + `/preview` inline; owner-scoped
- Audit: `coi.generated` / `coi.downloaded` through `COIDeliveryService`; no storage keys or PDF bytes in HTML
- Tests: `tests/test_web_coi.py` generate/preview/download, validation errors, IDOR 404 (12 passed with shell)

### Still deferred
- Bulk ZIP / multi-holder generate, coverage/vehicle/operations editors, Gmail drafts, PDF.js viewer polish, durable composition form drafts
- Wave 3 relationships/PDF.js; security follow-up pack; Docker/Postgres soak

### Contract status
- PC-05 / FC-04 remain Approved (single validate→generate→download progressed; full parity / Gmail / bulk not Implemented)

### Next
1. Wave 4 Increment 3: coverage/vehicle editors **or** bulk ZIP **or** Gmail prepare/confirm — pick by staff priority; **or** security follow-up pack.
2. Compose soak when Docker is available.

---

## 2026-07-15 — daily sync (heavy)

**Branch:** `feat/htmx-jinja-migration` — up to date with `origin/feat/htmx-jinja-migration` (~39 commits ahead of `origin/main`)
**Mode:** heavy — triggered by: 16 commits today (gate ≥ 8), 127 distinct files (gate ≥ 25), 6+ blast-radius domains (gate ≥ 3)

**Grouped changes:**

- **Jobs / artifacts / workers (M3)** — Route split; FS + S3 artifact stores; Celery UUID dispatch; beat reconcile/cleanup; cancel/retry; unbounded report job types (`customer_directory`, `full_policy_database`, `search_results_all`); soak harness (Docker still blocked).
- **Customer identity (M4)** — Alembic `k7f8g9h0i1j2` (`customers.version`); IdentityService audited commands; conflict-safe web forms.
- **Bitrix web** — Sync status + Sync now; preview/export/confirm-apply (session-scoped preview store).
- **Process Policies Wave 3** — History, secure upload, durable extraction jobs, review editors, Confirm & Save / Discard, durable `review_draft` artifacts (Inc 1–7).
- **Create COI Wave 4** — Policy/holder shell; validate + single-PDF Job artifacts with preview/download; bulk ZIP Job artifacts (Inc 1–3).
- **Tests / agent docs** — Broad web + job coverage; AGENTS/CLAUDE blast-radius kept current in-session.

**Blast-radius coverage:**

| Domain | Docs updated | Docs deferred |
|--------|-------------|---------------|
| Jobs/artifacts/workers | ExecPlan Progress, RUNBOOK (prior), handoff Open next steps ✓ | WEB_ARCHITECTURE topology prose (still target-state; accurate enough) |
| Customer identity + Alembic | `DATABASE.md`, identity ExecPlan, TODO §8, handoff ✓ | Postgres contention soak note remains open |
| Bitrix web | FRONTEND_STRATEGY / page contracts (prior), TODO §8, handoff ✓ | Bitrix scheduled-sync ExecPlan (Streamlit scheduler; no change required) |
| Process Policies / Create COI | ExecPlan Progress, page contracts (prior), TODO §8, FRONTEND_STRATEGY (prior), handoff ✓ | EXTRACTION.md (no pipeline/cache change) |
| Agent index | AGENTS/CLAUDE already updated in commits ✓ | — |

**Risk flags:**

- Alembic `k7f8g9h0i1j2` additive only; stamp head is `k7f8g9h0i1j2`.
- No `modules/extraction/*` / cache_version / golden obligation today.
- Live MinIO/Postgres soak still blocked without Docker; production async remains flag-gated.
- Wave 3/4 page contracts remain **Approved** (not Implemented) — relationships/PDF.js/bulk/Gmail still Streamlit.
- Streamlit customer identity still ORM-in-view (no expected_version).

**Docs updated this sync:** handoff Repository state + Open next steps + this section; `docs/DATABASE.md` (web forms landed wording); `docs/TODO.md` §8 Wave 2–4 progress; `docs/execplans/customer_identity_web_writes.md` Progress/Surprises; `docs/execplans/htmx_jinja_migration.md` Surprises resolved notes.

**Verification:** `.\.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py` — exit 0 — 810 passed, 8 skipped. Targeted domain suite: 131 passed.

**In progress (uncommitted):** `.claude/settings.local.json` only (local; do not commit).

### Confirmation pass (second)

Two read-only explore subagents re-checked docs vs code and handoff freshness after the first sync.

- **Code spot-checks:** Wave 3 `review_draft`, Wave 4 `coi.generate_pdf`, identity forms, Bitrix routes — all OK; no Wave-complete overclaims.
- **Fixes applied from confirmation:** handoff Later migration sequence; page-contracts README Wave 2 + PC-04 Bitrix wording; identity ExecPlan Outcomes / Plan milestones / Purpose status; HTMX ExecPlan unchecked Wave 3/4 “remaining” wording.
- **Deferred:** historical Progress chronology noise inside already-checked bullets; 2026-07-14 archive “no remote tracking” section.

## 2026-07-16 — Wave 4 Increment 3 (Create COI bulk ZIP)

### Done
- Bulk mode: multi-holder Add/Remove toggle via URL `holder` params; generate uses `CoiCompositionService.generate_bulk`
- Job type `coi.generate_bulk_zip` with private ZIP artifact; job page download-only (no ZIP preview); audits via `record_bulk_generation_outcome` / `coi.downloaded`
- Bound `MAX_BULK_HOLDERS = 25`; partial holder validation failures become warnings when at least one PDF succeeds
- Tests: `tests/test_web_coi.py` (7 passed with shell/dashboard: 16 passed)

### Still deferred
- Coverage/vehicle/operations editors, Gmail prepare/confirm/reconcile, PDF.js viewer polish
- Wave 3 relationships/PDF.js; security follow-up pack; Docker/Postgres soak

### Contract status
- PC-05 / FC-04 remain Approved (single + bulk ZIP progressed; coverage editors / Gmail not Implemented)

### Next
1. Wave 4 Increment 4: coverage/vehicle editors **or** Gmail prepare/confirm — pick by staff priority; **or** security follow-up pack.
2. Compose soak when Docker is available.

## 2026-07-16 — Wave 4 Increment 4 (Create COI coverage + operations)

### Done
- Coverage toggles, GL $1M/$2M presets, and operations description on `/coi/create`
- Shared `core/application/coi_coverage_overrides.py` applied via `CoiCompositionService` before validate/generate
- Web limited to $1M/$2M presets (no Custom GL on web)
- Tests: `tests/test_coi_coverage_overrides.py`, `tests/test_web_coi.py` coverage generate path

### Still deferred
- Lienholder vehicle multiselect, Custom GL, Gmail prepare/confirm/reconcile, PDF.js viewer polish
- Wave 3 relationships/PDF.js; security follow-up pack; Docker/Postgres soak

### Contract status
- PC-05 / FC-04 remain Approved (coverage/ops editors progressed; Lienholder vehicles / Gmail not Implemented)

### Next
1. Wave 4 Increment 5: Lienholder vehicle multiselect **or** Gmail prepare/confirm — pick by staff priority; **or** security follow-up pack.
2. Compose soak when Docker is available.

## 2026-07-16 — Wave 4 Increment 5 (Create COI Lienholder vehicles)

### Done
- Policy-owned vehicle multiselect on `/coi/create` generate form (`vehicle_id` checkboxes when policy has vehicles)
- `CoiCompositionService` resolves IDs against the selected policy, feeds validate + Loss Payee `default_description`, fingerprints `vehicle_ids` in job `request_json`
- Lienholder with zero vehicles → 422; foreign `vehicle_id` rejected; ≥1 owned vehicle → PDF (and bulk path wired)
- Tests: `tests/test_web_coi.py` Lienholder empty/success/foreign; `tests/test_coi_vehicle_description.py` option labels

### Still deferred
- Custom GL, Gmail prepare/confirm/reconcile, PDF.js viewer polish
- Wave 3 relationships/PDF.js; security follow-up pack; Docker/Postgres soak

### Contract status
- PC-05 / FC-04 remain Approved (Lienholder vehicles progressed; Custom GL / Gmail not Implemented)

### Next
1. Wave 4 Increment 6: Custom GL **or** Gmail prepare/confirm — pick by staff priority; **or** security follow-up pack.
2. Compose soak when Docker is available.

## 2026-07-16 — Wave 4 Increment 6 (Create COI Custom GL)

### Done
- GL Limits select includes Custom; six ACORD fields always visible with caption “Used when GL Limits is Custom”
- `WEB_GL_LIMITS_OPTIONS = GL_LIMITS_OPTIONS`; `default_gl_custom_values`; fingerprint all six GL keys
- Route parses six fields into `gl_custom_values`; existing `resolve_gl_limits` / workflow validation apply
- Tests: `tests/test_coi_coverage_overrides.py` Custom apply/fingerprint; `tests/test_web_coi.py` Custom success + incomplete validation

### Still deferred
- Gmail prepare/confirm/reconcile, PDF.js viewer polish
- Wave 3 relationships/PDF.js; security follow-up pack; Docker/Postgres soak

### Contract status
- PC-05 / FC-04 remain Approved (Custom GL progressed; Gmail not Implemented)

### Next
1. Wave 4 Increment 7: Gmail prepare/confirm (single PDF first) — or security follow-up pack.
2. Compose soak when Docker is available.

---

## 2026-07-16 — daily sync (heavy)

**Branch:** `feat/htmx-jinja-migration` — 1 commit ahead of origin (`91cc349` unpushed)
**Mode:** heavy — triggered by: 131 distinct files in `91cc349` (gate ≥ 25), 6+ blast-radius domains (gate ≥ 3); user-forced heavy

**Commits today:**

- `1a06b6d` — Soft-elevate web shell and auth panels for Streamlit-open styling (`shell.css`, `auth.css` only).
- `91cc349` — Complete COI workflows and PolicyParse styling (+14,701/−1,048 across 131 files).

**Grouped changes:**

- **COI web (parity-plan Phases A–C complete)** — Streamlit form parity on `/coi/create`: editable insured/holder fields, holder library quick-fill/add, Comp/Coll deductibles, reactive `coi_type` defaults, coverage "not extracted" warnings; debounced live PDF preview with sticky deliver panel; Gmail single/bulk prepare-confirm-reconcile (`core/application/coi_gmail_drafts.py`, reusing `COIEmailOperation` idempotency). Customer-first search and COI History deliberately dropped for Streamlit parity.
- **Extraction review/jobs** — extended `extraction_jobs.py`, `extraction_review.py`, new `dto/extraction_review.py`; process-policies review fragment reworked; manual-entry page added. No pipeline, canonicalization, cache-version, or `modules/extraction/` changes.
- **Web platform** — `web/pdfjs.py` + optional locally vendored PDF.js (progressive enhancement; `<object>` fallback baseline); `web/middleware/security.py` CSRF/origin handling; `web/settings.py`; ~275 new lines in `app.js` (PDF.js bootstrap, page-jump, upload helpers).
- **Tests** — new Playwright E2E scaffold `tests/e2e/` (auth, shell/nav, dashboard, database, COI, process policies, admin, accessibility via `axe-playwright-python`); new `test_web_coi_gmail.py`, `test_coi_coverage_overrides.py`, `test_coi_vehicle_description.py`, `test_documentation_contracts.py`; large extensions to `test_web_coi.py` (+938) and `test_web_process_policies.py` (+356); `requirements-dev.txt` added.
- **Docs (in-commit)** — AGENTS/CLAUDE slimmed and restructured (now enforced aligned by `test_documentation_contracts.py`); new `docs/CHANGE_IMPACT.md` and `docs/TESTING.md`; two new ExecPlans (`streamlit_parity_web_workflows_2026-07.md`, agent-guide IA); page contracts touched.
- **PolicyParse prototype** — `assets/PolicyParse/**` standalone React/Babel design reference plus screenshots; no runtime references from `core/` or `web/`. `core/application/palette.txt` is an unreferenced color scratch file (candidate for relocation/removal).
- **Schema/scripts** — none. No Alembic, backfill, or `scripts/` changes; no deploy-order update required.

**Blast-radius coverage:**

| Domain | Docs updated | Docs deferred |
|--------|-------------|---------------|
| COI web / Gmail | `TODO.md` §8 Wave 4 `[x]` (code-complete), `FRONTEND_STRATEGY.md` Wave 4, PC-05 progress note, parity ExecPlan Outcomes + superseded-phase annotations, handoff ✓ | PC-05 stays Approved (not Implemented) pending cutover evidence |
| Tests/tooling | `TESTING.md` FastAPI-COI row + dev-extras prerequisite, `CHANGE_IMPACT.md` COI/template rows ✓ | — |
| PDF.js / security | `RUNBOOK_WEB.md` vendoring/verification subsection ✓ | `SECURITY.md` final CSP/PDF design — blocked on resolving the CSP contradiction (open next step 10) |
| Extraction review | — (no pipeline/cache change; ExecPlan already current) | `EXTRACTION.md` untouched by design |
| Agent guides | AGENTS/CLAUDE already restructured in-commit; verified aligned + branch correct ✓ | — |

**Risk flags:**

- CSP contradiction: `object-src 'none'` blocks the documented `<object>` PDF fallback, and the inline `PDFJS_WORKER_SRC` script violates the no-`unsafe-inline` policy — needs browser verification and reconciliation (open next step 10).
- `91cc349` is unpushed; push state must be refreshed after push.
- No extraction `cache_version` / golden obligations today.
- PolicyParse assets and `palette.txt` must stay out of the runtime path.

**Docs updated this sync:** `docs/TODO.md` (Wave 4 code-complete), `docs/FRONTEND_STRATEGY.md` (Wave 4 status), `docs/page-contracts/pages/05-create-coi.md` (progress note), `docs/execplans/streamlit_parity_web_workflows_2026-07.md` (phase A–C completion markers, Outcomes & Retrospective, superseded prose annotations), `docs/TESTING.md`, `docs/CHANGE_IMPACT.md`, `docs/RUNBOOK_WEB.md` (PDF.js vendoring), this handoff (repository state, later-migration sequence, open next steps, this section).

**Verification:** `.\.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py --ignore=tests/e2e` — exit 0 — 861 passed, 8 skipped. Documentation contracts: `tests/test_documentation_contracts.py` — exit 0 — 4 passed. Browser E2E (`tests/e2e/`) not run this sync.

**In progress (uncommitted) as of that sync:** Jul 16 doc-sync edits were still uncommitted. By 2026-07-19 those edits remain mixed with a large UX-remediation working tree — see the 2026-07-19 daily sync section below (do not treat “settings.local only” as current).

> **Superseded 2026-07-20:** UX remediation committed (`70cb851`); `91cc349` push/unpushed claims and “UX tree uncommitted” are historical only. Current state is in Repository state + the 2026-07-20 daily sync section.

---

## 2026-07-19 — daily sync (heavy, late-mode)

> **Superseded 2026-07-20:** Branch/push state and “uncommitted UX tree” below are frozen historical notes. See Repository state and 2026-07-20 daily sync for current truth.

**Branch:** `feat/htmx-jinja-migration` — 1 commit ahead of origin (`91cc349` unpushed)
**Mode:** heavy — triggered by: ≥25 distinct files in recent+uncommitted union (164), ≥3 blast-radius domains; late-mode scope = most recent commits + uncommitted tree (no Jul 19 commits)
**Agents:** four parallel explore/shell helpers for COI, Process Policies, UX/reports, and grouped inventory

**Grouped changes (uncommitted since 2026-07-16 sync):**

- **Process Policies / extraction jobs** — failed-job status hierarchy; replay-safe retry `idempotency_key`; constrained policy-type selector; terminal `extraction_api_key_missing`; FastAPI `WebSettings`→`RuntimeSettings` Gemini key bridge (`web/app.py`, `web/settings.py`); audit `error_code` allowlist.
- **Create COI UX** — selected-policy rail inset; bounded 10-result HTMX holder search (`search_holders`, `create_coi_holder_results.html`); authoritative `DriverSummary` list/empty state.
- **Database presentation** — Bitrix premium-only history compaction; Additional Interests hidden from default policy detail (direct edit route preserved).
- **Tests** — focused unit/web/E2E expansions for the above; rate-limiter hardening for Py 3.14 + Playwright.
- **Docs already in tree** — UX report + remediation ExecPlan (untracked); PC-03/04/05 notes; RUNBOOK provider-key section; ExecPlan README index row.

**Blast-radius coverage:**

| Domain | Docs updated | Docs deferred |
|--------|-------------|---------------|
| Process Policies retry / key bridge | handoff, TODO §8 Wave 3, FRONTEND_STRATEGY Wave 3, `htmx_jinja_migration.md` Progress, CHANGE_IMPACT, TESTING, RUNBOOK (prior) ✓ | EXTRACTION.md (no pipeline/cache change) |
| Create COI holder/drivers/layout | handoff, TODO §8 Wave 4, FRONTEND_STRATEGY Wave 4, PC-05 (prior), CHANGE_IMPACT ✓ | PC-05 stays Approved pending cutover |
| Bitrix history / interests hide | PC-04 (prior), CHANGE_IMPACT policy-query row ✓ | DATABASE.md `display_kind` prose |
| UX ExecPlan / report | Progress checkbox fixed; README already indexed ✓ | Move ExecPlan to `completed/` after commit |
| Point-in-time audits | — | `docs/Reports/*` left untracked unless intentionally retained |

**Risk flags:**

- Entire UX remediation tree is still **uncommitted**; Jul 16 doc-sync edits are mixed in the same dirty tree.
- `91cc349` still unpushed.
- CSP vs PDF `<object>` / inline worker-src contradiction still open.
- No Alembic/backfill; no extraction `cache_version` / golden obligation.
- Celery workers still need their own `GEMINI_API_KEY` (documented in RUNBOOK).

**Docs updated this sync:** handoff (repository state, later-migration Wave 3, Open next steps, this section); `docs/TODO.md`; `docs/FRONTEND_STRATEGY.md`; `docs/CHANGE_IMPACT.md`; `docs/TESTING.md`; `docs/execplans/htmx_jinja_migration.md`; `docs/execplans/ux_local_testing_remediation_2026-07-17.md` Progress checkbox.

**Verification:** `.\.venv\Scripts\python.exe -m pytest tests/test_documentation_contracts.py tests/test_web_app.py tests/test_extraction_jobs.py tests/test_audit.py tests/test_policy_history_query.py tests/test_web_coi.py tests/test_coi_holders.py tests/test_web_process_policies.py -q --disable-warnings` — exit 0 — 119 passed. Full deterministic suite last recorded in UX ExecPlan as 903 passed / 8 skipped (2026-07-17); re-run before commit if the tree drifts further.

**In progress (uncommitted):** UX remediation code/tests/docs (~46 modified + UX report/ExecPlan + holder-results template). Local-only: `.claude/settings.local.json`. Optional scratch: `docs/Reports/Extraction Audit.md`, `docs/Reports/Migration Audit.md` — do not treat as living policy.

---

## 2026-07-20 — daily sync (heavy)

**Branch:** `htmx-extraction-improvement` — up to date with origin
**Mode:** heavy — triggered by: ≥25 distinct files (73), ≥3 blast-radius domains; user override to spawn multiple explore agents
**Agents (pass 1):** four parallel explore helpers (extraction, web/UI, AGENTS/TODO/handoff, security/scripts/testing)
**Agents (pass 2):** shell phrase-audit + two explore helpers (deferred gaps; EXTRACTION/TESTING residual)

**Grouped changes:**

- **Extraction / accuracy** — expanded `core/extraction_compare.py`, review date normalization + `confirm_existing_update` gate, accuracy harness/manifest v2, `scripts/run_extraction_evaluation.py` tiers (`4adffd5`).
- **Process Policies UX** — upload/queue/job-status/review workbench restructure; completion fragment; PDF-left review (`4adffd5`, `f0bfc9d`); PDF CSP `frame-ancestors 'self'`.
- **Create COI / visual parity** — Streamlit composition hierarchy, post-generation download/auto-download/Gmail banner on `/coi/create` (`4f2fd76`); tokens/shell/macros TNI-blue parity (`445c0aa`); capture tooling + closed parity ExecPlan (`62dde57`).
- **Tests** — web/E2E/compare/eval harness expansions across the above.
- **Docs already committed today** — EXTRACTION/TESTING/SECURITY/RUNBOOK light touches; FC-03; PC-05 visual note; process_policies + streamlit_visual_parity execplans.

**Blast-radius coverage:**

| Domain | Docs updated | Docs deferred |
|--------|-------------|---------------|
| Branch / agent guides | AGENTS/CLAUDE child-branch policy; handoff Repository state; docs/README child-branch pointer ✓ | Doc-contract test still keys Active line to `feat/htmx-jinja-migration` (intentional) |
| Process Policies UX | PC-03, FC-03 `confirm_existing_update`, page-contracts index, TODO §8 Wave 3, FRONTEND_STRATEGY Wave 3, handoff later-sequence + Open next steps, parity Phase E partial ✓ | relationships/multi-file still open |
| Create COI post-generation | PC-05, FC-04, page-contracts index Wave 4, TODO Wave 4, FRONTEND_STRATEGY Wave 4, migration ExecPlan Outcomes + historical Inc notes ✓ | Cutover evidence still open |
| Extraction compare/review/eval | EXTRACTION.md review-save module cites + ACCURACY_TIER; TESTING.md env surface; CHANGE_IMPACT review-save + tokens/macros rows ✓ | `docs/Reports/Extraction_audit.md` point-in-time; enterprise hardening ExecPlan smoke dates |
| Visual tokens / capture | FRONTEND_STRATEGY visual-system; TESTING/RUNBOOK capture; execplan README Complete tags; visual-parity Surprises ✓ | Move completed ExecPlans into `completed/` archive (optional) |
| Security hygiene | SECURITY.md committed-artifact playbook; staged key-file deletion + `.gitignore` `AIzaSy*` ✓ | Git history purge of key-shaped filename if merge-exposed |

**Risk flags:**

- Gemini-key-shaped path-pointer from `4adffd5` is staged for deletion (path pointer, not live key); commit with this doc sync.
- No Alembic / no `cache_version` change; golden compare_mode metadata only on two COI fixtures.
- Child branch not yet merged into `feat/htmx-jinja-migration`.

**Docs updated this sync (pass 1 + pass 2):** handoff (state, Open next steps, later-sequence, Jul 16/19 superseded banners, this section); `AGENTS.md` / `CLAUDE.md`; `docs/TODO.md`; `docs/README.md`; `docs/FRONTEND_STRATEGY.md`; `docs/WEB_ARCHITECTURE.md`; `docs/EXTRACTION.md`; `docs/TESTING.md`; `docs/SECURITY.md`; `docs/CHANGE_IMPACT.md`; `docs/RUNBOOK_WEB.md`; page-contracts README + PC-03/PC-05/FC-03/FC-04; `docs/execplans/htmx_jinja_migration.md`, `streamlit_visual_parity_2026-07.md`, `streamlit_parity_web_workflows_2026-07.md`, `execplans/README.md`.

**Verification:** Pass 1 — focused 86 passed; full deterministic 901 passed, 8 skipped (`test_accuracy.py` not run). Pass 2 — `tests/test_documentation_contracts.py` — exit 0 — 4 passed. Living-surface stale-phrase check clean.

**In progress (uncommitted):** this daily-sync doc pass (pass 1 + pass 2) + staged deletion of Gemini-key-shaped path-pointer file + `.gitignore` `AIzaSy*` pattern.

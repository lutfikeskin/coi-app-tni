# HTMX/Jinja migration handoff — 2026-07-14

## Session objective

Continue the FastAPI/Jinja/HTMX migration from the active living ExecPlan, first stabilizing the bounded Database Reports milestone and then beginning the durable jobs/outbox/artifact foundation required by later migration waves.

## Repository state

- Branch: `feat/htmx-jinja-migration`
- Production branch: `main`
- Production Streamlit deployment remains unchanged.
- The working tree is intentionally large and uncommitted. It includes the earlier policy/customer Database workspace, bounded reports, and the new durable-operations increment.
- Do not merge or push this migration work to `main` or repoint production deployment.
- Active execution record: `docs/execplans/htmx_jinja_migration.md`
- Approved implementation plan for the durable-operations slice: `C:\Users\Lutfy\.claude\plans\we-were-working-on-dynamic-pumpkin.md`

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
  - Outbox envelope, job claim, creation result, and report-job detail DTOs.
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

1. Move unbounded full-database, all-search-results, and customer-directory reports to tracked jobs.
2. Implement remaining Wave 2 customer identity mutations only after aggregate versioning and canonical Customer/Party/Account ownership are designed.
3. Implement Wave 3 extraction upload/review/save using durable uploads/jobs/artifacts without weakening extraction integrity plans or accuracy gates.
4. Implement Wave 4 COI preview/download and Gmail delivery using private artifacts, durable operations, idempotency, and ambiguity reconciliation.
5. Implement Wave 5 backup/restore, administration, retention, integration operations, cutover evidence, and eventual Streamlit retirement.

## Resume checklist

```powershell
cd C:\Users\Lutfy\Projects\coi-app-tni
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

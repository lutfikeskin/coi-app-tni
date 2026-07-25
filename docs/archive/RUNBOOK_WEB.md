# Web deployment and operations runbook

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

## Purpose

This runbook describes how to develop, stage, promote, observe, roll back, and recover the FastAPI/Jinja/HTMX application without disrupting the production Streamlit deployment on `main`.

It is a target runbook. Commands that depend on files not yet implemented are marked by context and become executable as their milestone lands. Keep this document current with actual Railway service names, regions, URLs, alert destinations, retention periods, and recovery evidence before production use.

## Branch and environment policy

- `main` is the production Streamlit branch.
- `feat/htmx-jinja-migration` is the approved migration branch.
- Do not push migration commits directly to `main`.
- Do not repoint the production service to the migration branch.
- A hosted migration preview uses a separate staging service and hostname.
- Staging uses isolated PostgreSQL, Redis, object storage, secrets, OAuth callbacks, and provider test configuration.
- Production data may enter staging only through an explicitly approved sanitized copy process.
- Integrate production fixes from `main` into the migration branch regularly and rerun the deterministic suite.

## Target production topology

The default deployment target is Railway Pro before real users or customer data depend on the web application.

Services:

1. **web** — FastAPI/Uvicorn application.
2. **worker** — one or more Celery workers.
3. **scheduler** — exactly one Celery Beat/scheduler instance.
4. **PostgreSQL** — managed durable database and source of application/job truth.
5. **Redis** — Celery broker, rate-limit storage, and ephemeral coordination; not business truth.
6. **object storage** — private S3-compatible bucket for quarantined uploads and authorized generated artifacts.
7. **malware scanner** — private service used before uploaded artifacts are previewed or processed.
8. **observability** — Railway logs plus an approved OpenTelemetry endpoint and alert destination.
9. **legacy Streamlit** — separate service/hostname during migration.

Do not rely on service-local disk for durable PDFs, COIs, ZIPs, backups, uploads, review state, or job status.

## Required production configuration

Production startup fails closed when mandatory configuration is missing or unsafe.

Required categories:

- application environment and public origin;
- trusted hosts and trusted proxy ranges/hops;
- PostgreSQL URL;
- Redis URL;
- object-storage endpoint, region, private bucket, access credentials, and encryption policy;
- malware-scanner endpoint and required/fail-closed flag;
- Google OIDC client ID, client secret, exact callback URI, issuer, and allowed domains/admin accounts;
- Gmail OAuth configuration and token encryption key;
- Gemini API key or encrypted application-secret configuration;
- Bitrix/provider endpoint and exact host allowlist;
- session lifetime, idle timeout, recent-auth window, and cryptographic settings;
- upload and bulk-operation limits;
- artifact retention by kind;
- OpenTelemetry endpoint and service identity;
- feature flags for each migrated workflow;
- maintenance-mode control.

Never put production secret values in this document, commits, container images, build arguments, logs, or portable exports.

## Local development

From the repository root:

```powershell
cd C:\Users\Lutfy\Projects\coi-app-tni
git branch --show-current
```

Expect `feat/htmx-jinja-migration` for migration work.

Start the Milestone 1 local PostgreSQL profile:

```powershell
docker compose -f deploy/docker-compose.yml up -d postgres
$env:DATABASE_URL = "postgresql+psycopg2://coi_app:coi_app_dev@localhost:5432/coi_app"
```

Milestone 3 extends this compose profile with Redis, S3-compatible storage, and malware scanning before jobs or uploads depend on them.

The first Milestone 3 development slice can exercise the persisted job/outbox/lease/HTMX contract in one process by setting:

```powershell
$env:WEB_REPORT_JOBS_INLINE = "true"
```

This mode uses `InMemoryArtifactStore`. It is nondurable, loses bytes on restart, cannot serve multiple processes, and is forced off when `APP_ENV=production`. It is only for local verification and tests; it is not a substitute for the worker and private object-storage services below.

### Extraction provider key loading

The FastAPI process resolves the Gemini key through `WebSettings.from_env()`: `GEMINI_API_KEY` from the process environment first, then (outside production) the local `.streamlit/secrets.toml` development fallback. `web.app._build_runtime()` bridges that resolved value into the shared `RuntimeSettings` used by every `AppRuntime` branch (default, inline, and Celery dispatch), so inline extraction executors receive the key without copying it into `os.environ` or job payloads. Separate Celery worker processes do not inherit this bridge; they must receive `GEMINI_API_KEY` through their own service environment.

If an extraction job reaches a correctly validated PDF but no key is configured, the executor fails the job terminally with the safe error code `extraction_api_key_missing` before any provider call — no `ExtractionRun` or usage rows are created, and the promoted source artifact stays ready so Retry works after configuration is corrected. Generic unexpected executor failures keep the `extraction_failed` code; both codes are preserved in sanitized audit metadata for diagnosis.

When Celery beat is running, maintenance tasks execute on a schedule (defaults: reconcile every 30s, artifact cleanup every 5m):

| Env | Default | Role |
|-----|---------|------|
| `WEB_JOB_RECONCILE_INTERVAL_SECONDS` | `30` | Reset stuck dispatched outbox for still-queued jobs, requeue or fail exhausted stale leases, publish claimable outbox via `JobDispatcher` |
| `WEB_JOB_CLEANUP_INTERVAL_SECONDS` | `300` | Expire overdue artifact metadata and delete store bytes idempotently |
| `WEB_JOB_REPUBLISH_AFTER_SECONDS` | `300` | Age before a dispatched-but-still-queued outbox row is reset to pending |

Do not enable unflagged production async reports until Postgres contention soak and MinIO restart/orphan cleanup drills pass.

Apply migrations:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

Start the web application:

```powershell
.\.venv\Scripts\python.exe -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080
```

### Local browser E2E (Playwright)

Install dev extras and a browser once:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m playwright install msedge
```

On machines without Edge, use bundled Chromium:

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
$env:PLAYWRIGHT_BROWSER_CHANNEL = "none"
```

Run the suite (starts its own ephemeral uvicorn server; do not point at a manual server). On Windows the default channel is system Edge:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/e2e -m e2e -v --browser chromium --browser-channel msedge
```

Keep the fast HTTP gate separate from browser tests:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e
```

E2E uses `WEB_EXTRACTION_JOBS_INLINE=1` and a filesystem artifact dir; it does not call Gemini. Local password login grants the configured local admin; operator-capability cases inject a session cookie for a seeded non-admin user. For sanitized Streamlit-vs-web visual captures (non-gating), see `scripts/capture_frontend_parity.py` and [`TESTING.md`](TESTING.md). When PDF iframe embedding fails, confirm authorized PDF responses use `frame-ancestors 'self'` per [`SECURITY.md`](SECURITY.md).

### Optional PDF.js vendoring

PDF.js is an optional progressive enhancement for zoom/page navigation on COI and Process Policies PDF surfaces; every surface keeps a same-origin `<iframe>` fallback without it. `web/pdfjs.py` (`pdfjs_available()`) enables the enhancement only when both `pdf.min.js` and `pdf.worker.min.js` exist under `web/static/vendor/pdfjs/`. Vendor a pinned build manually per `web/static/vendor/pdfjs/README.md` and record the version/license in `web/static/vendor/pdfjs/NOTES.md`. To verify after vendoring: load a COI preview or review page, confirm the zoom/page controls render, and confirm the worker loads from `/static/vendor/pdfjs/pdf.worker.min.js` with no CSP violations in the browser console.

Start a worker and scheduler in separate terminals:

```powershell
.\.venv\Scripts\python.exe -m celery -A worker.celery_app worker --loglevel=INFO
.\.venv\Scripts\python.exe -m celery -A worker.celery_app beat --loglevel=INFO
```

Expected health behavior:

```text
GET /health/live  -> 200 when the web process can serve requests
GET /health/ready -> 200 only when migrations and required dependencies/config are ready
```

The live endpoint must not call every dependency. The ready endpoint uses bounded timeouts and must not reveal credentials or internal URLs.

## Service build requirements

Use service-specific multi-stage images or one parameterized image with explicit web/worker/scheduler commands.

Images must:

- install pinned runtime dependencies without development tools;
- run as a non-root user;
- use a read-only root filesystem where the platform permits;
- use bounded writable temporary storage;
- contain no `.env`, local database, cache, log, upload, generated document, backup, OAuth material, or protected fixture;
- expose no secret through build arguments or image history;
- start Uvicorn or Celery directly rather than Streamlit/Gunicorn comments that do not match the command;
- use the same supported Python version as CI.

Run migrations as a release/pre-deploy step, not independently from every replica. Do not use `Base.metadata.create_all()` as the production migration mechanism.

## CI promotion pipeline

A migration-branch change is eligible for staging only after:

1. Ruff passes.
2. Mypy passes for new typed packages.
3. Deterministic pytest passes.
4. PostgreSQL integration tests pass.
5. Redis/job/outbox/artifact integration tests pass where affected.
6. Playwright and automated accessibility tests pass for affected pages.
7. Alembic upgrades succeed on an empty database and the current supported baseline.
8. `pip-audit` and Bandit pass or have approved documented exceptions.
9. Trivy passes the container severity gate.
10. Documentation and page-contract traceability are updated.

Staging deployment then runs:

- migration application;
- `/health/live` and `/health/ready` checks;
- login/access-state smoke;
- one affected workflow smoke;
- authorization/CSRF negative smoke;
- worker heartbeat and a safe test job;
- object-store write/read/delete smoke using non-sensitive data.

Production promotion is never automatic from the migration branch. Each workflow follows its contract cutover process and explicit owner approval.

## Database cutover sequence

The first production web write cannot occur while Streamlit remains on SQLite.

Required sequence:

1. Freeze schema-changing releases for the cutover window.
2. Produce and verify a fresh SQLite backup.
3. Apply all expected SQLite compatibility/backfill steps.
4. Provision managed PostgreSQL in the approved region.
5. Apply Alembic to PostgreSQL.
6. Migrate SQLite data with `scripts/migrate_sqlite_to_postgres.py`.
7. Reconcile counts and defined invariants with `scripts/reconcile_sqlite_postgres.py --json`.
8. Run PostgreSQL integration tests against the target profile.
9. Configure Streamlit to use PostgreSQL.
10. Run deterministic tests and manual Streamlit smoke flows: login, upload/review, Database, COI generation, Gmail status, Telemetry, Audit, backup preparation.
11. Soak Streamlit on PostgreSQL for at least one business week.
12. Confirm managed snapshot/PITR and object-storage recovery behavior.
13. Only then enable the first web mutation feature flag.

Before either presentation writes new production data to PostgreSQL, a verified failure may roll back to SQLite. After a new PostgreSQL production write, the old SQLite file is stale and must not be used as a rollback target.

## Workflow cutover procedure

For each page or shared-flow contract:

1. Confirm status is `Approved`.
2. Confirm backend DTO, capability, transaction, conflict, idempotency, and error behavior.
3. Confirm full-page and HTMX implementations use the same canonical routes.
4. Run unit, integration, browser, accessibility, authorization, CSRF, IDOR, conflict, and rollback tests.
5. Verify dashboards, logs, alerts, job visibility, and safe error correlation.
6. Complete an operator parity walkthrough against Streamlit and record discrepancies.
7. Test the workflow feature flag in staging.
8. Deploy web behavior disabled in production.
9. Enable for the approved user group or percentage.
10. Observe the defined soak period.
11. Make the equivalent Streamlit mutation read-only or unavailable.
12. Mark the contract `Implemented` with evidence.

Read-only pages may coexist longer. Mutation paths must not remain independently active in both UIs without a documented concurrency and conflict policy.

## Workflow rollback

If a migrated workflow has a production defect:

1. Disable its web feature flag.
2. Route users to the Streamlit workflow.
3. Re-enable the Streamlit mutation if it was disabled.
4. Keep PostgreSQL, job records, artifact metadata, audit, and telemetry intact.
5. Stop or quarantine only affected queued jobs if needed.
6. Reconcile ambiguous provider operations before permitting retries.
7. Record the incident and correlation/job IDs without sensitive content.
8. Fix and retest on the migration branch/staging before re-enabling.

UI rollback does not mean database rollback. Both presentations continue to use PostgreSQL after production writes begin.

## Migration rollback

Alembic changes follow expand-and-contract sequencing:

- add new tables and nullable columns first;
- deploy code that can tolerate both old and new shapes;
- backfill in restartable bounded batches;
- verify counts and invariants;
- switch reads/writes;
- remove legacy structures only in a later release after Streamlit retirement.

Existing migration files are immutable. If a migration fails before commit, repair the cause and rerun when the migration is designed to be idempotent. If it partially changes external state, follow the migration-specific recovery notes and do not stamp the revision as complete without verification.

Do not use schema downgrade as the default response to a production incident if newer data depends on the expanded schema. Prefer feature rollback and forward repair.

## Job operations

Operational dashboards must expose queue depth, oldest queued age, running duration, retries, stale leases, failed/ambiguous outcomes, and worker heartbeat.

### Operator cancel / retry (tracked report jobs)

Applies to Expiring Policies (`database.expiring_policies`), Customer directory (`database.customer_directory`), Full policy database (`database.full_policy_database`), and All matching search results (`database.search_results_all`) when report jobs are enabled.

Authorized actors with `DATABASE_EXPORT` may:

- `POST /database/report-jobs/{job_uuid}/cancel` — queued jobs become `cancelled` immediately; running jobs become `cancelling` until the worker observes `cancellation_requested` and lease-fences `cancelled` (no artifact).
- `POST /database/report-jobs/{job_uuid}/retry` — allowed for `failed` or `cancelled` jobs without a ready artifact; creates a **new** job with a fresh idempotency key and dispatches it. Ambiguous jobs must not be retried from the UI until reconciled.

Customer directory create: `POST /database/reports/customer-directory/{csv|xlsx}/jobs` (CSRF + `DATABASE_EXPORT` + report-jobs flag). Web customer-directory export is job-only; there is no synchronous download route.

Full policy database create: `POST /database/reports/full-policy-database/{csv|xlsx}/jobs`. CSV downloads are a zip of summary/vehicles/coverages/drivers CSVs (`insurance_database_full.zip`). Web full-DB export is job-only; there is no synchronous download route.

Search results create: `POST /database/reports/search-results/{csv|xlsx}/jobs` with form `search_term` (required, non-empty). The job payload stores the cleaned server-owned term. Estimate via `GET /database/reports?q=...`. Web search-results export is job-only.

Cancel/retry routes require CSRF. Prefer the job status page buttons over manual Celery publishes.

A normal retry:

1. verifies the current actor/system capability;
2. verifies the job type permits retry;
3. verifies no successful or ambiguous side effect would be duplicated;
4. creates a new idempotent job (fresh key) rather than mutating the failed row;
5. records the reason and correlation ID;
6. publishes through the outbox.

Do not manually requeue a database job by publishing arbitrary Celery messages. Workers accept job UUIDs and validate state from PostgreSQL.

On worker loss, the reconciler expires leases and moves jobs to the documented retryable or failed state; stale `cancelling` rows become `cancelled`. Provider ambiguity requires provider-specific reconciliation before retry.

### Operator retry (policy extraction jobs)

`POST /policies/process/jobs/{job_uuid}/retry` is available only to an authorized owner/admin for a failed or cancelled extraction job whose original source PDF is present, unexpired, not rejected, and readable from artifact storage. The job page and Recent uploads queue derive Retry visibility from those same application-service checks. When the source is unavailable, the UI directs the operator to upload the PDF again.

Each rendered Retry action carries a stable idempotency key. Replaying that form returns the same fresh retry job and does not dispatch duplicate work; a reused key with different normalized inputs is a conflict. The retry creates a new job and copied source artifact rather than mutating the failed row. Native requests redirect to the resulting status page; HTMX requests use a full-page redirect on success and render a non-empty status fragment for expected conflicts or unavailable-source errors.

Do not manually publish an extraction job UUID or alter a failed row to `queued`. Use the Retry action so ownership, artifact checks, idempotency, outbox, and audit behavior remain intact.

### Compose soak harness

```powershell
docker compose -f deploy/docker-compose.yml up -d
$env:DATABASE_URL = "postgresql+psycopg://coi_app:coi_app_dev@127.0.0.1:5432/coi_app"
$env:WEB_S3_BUCKET = "coi-artifacts"
$env:WEB_S3_ENDPOINT_URL = "http://127.0.0.1:9000"
$env:WEB_S3_ACCESS_KEY = "coi_minio"
$env:WEB_S3_SECRET_KEY = "coi_minio_dev"
.\.venv\Scripts\python.exe scripts/soak_job_infra.py --all
```

Do not enable unflagged production async reports until this soak passes.

## Artifact operations

Track object-store errors, upload rejection, quarantine age, malware scan duration, artifact expiry, stream failures, and cleanup backlog.

On object-store outage:

- readiness fails if the affected workflow requires storage;
- new upload/generation jobs fail safely or remain queued according to policy;
- existing metadata remains in PostgreSQL;
- do not fall back to untracked local disk;
- retry only after storage health returns.

On malware-scanner outage in production, new user uploads fail closed when scanning is mandatory. Do not bypass scanning through an operator toggle without a separately approved emergency procedure.

Artifact cleanup is idempotent. Missing storage content is recorded and the metadata moves to a safe terminal state; cleanup does not loop forever.

## Portable export and restore

The browser feature is a portable application export/import, not infrastructure disaster recovery.

Export preparation runs as a job and writes a sanitized expiring artifact. It excludes web sessions, OAuth tokens, Gmail credentials, encryption keys, provider secrets, and deployment configuration.

Restore procedure:

1. Require administrator capability and recent authentication.
2. Upload through quarantine and scanning.
3. Validate size, file count, archive paths, symlinks, compression ratio, checksums, schema version, mandatory entries, and supported content.
4. Produce a no-write preview and warnings.
5. Enter maintenance mode.
6. Block new write requests and jobs.
7. Drain or safely stop active write jobs.
8. Create and record an infrastructure snapshot.
9. Require a new short-lived confirmation bound to the preview hash.
10. Apply the controlled import transaction and file/object changes according to the restore design.
11. Reconcile database, object, and audit invariants.
12. Run readiness and smoke checks.
13. Leave maintenance mode only after success.
14. Produce a result report.

If restore fails, do not claim success or automatically leave maintenance mode. Roll back the transaction where supported, restore the infrastructure snapshot when required, reconcile, and obtain explicit operator confirmation before reopening writes.

## Infrastructure disaster recovery

Managed PostgreSQL snapshots/PITR and object-storage recovery are separate from portable export.

Before production:

- document snapshot frequency, PITR window, and restoration ownership;
- document bucket versioning/lifecycle and recovery capabilities;
- record recovery point objective and recovery time objective;
- run a restore into an isolated environment;
- apply migrations only when required by the recovered revision;
- verify row counts, critical invariants, object hashes, authentication, and representative workflows;
- record the exercise date, duration, gaps, and corrective work.

Never test destructive recovery against the live production database or bucket.

## Observability

Web logs are structured JSON with request/correlation ID, route, status, duration, job ID, and safe user ID. Worker logs include job type, lease/attempt, duration, terminal state, and correlation ID. Use the redaction rules in `docs/SECURITY.md`.

Required metrics include:

- request rate, latency, and error rate by route class;
- session issuance/revocation and auth failure trends;
- authorization, CSRF, and rate-limit denials;
- database pool saturation and query latency;
- queue depth, oldest job age, worker heartbeat, job duration, retry, stale lease, and terminal outcome;
- upload rejection and malware detection;
- object-store operation failures and cleanup backlog;
- extraction outcomes and provider latency/cost;
- Gmail ambiguous/failed results;
- Bitrix/provider failures and reconciliation age;
- backup/restore state;
- readiness failures and migration revision mismatch.

Alerts must route to a named operational destination. Define severity and response ownership before production beta.

## Health endpoints

`/health/live` confirms only that the process event loop can serve a response. It returns no dependency details.

`/health/ready` checks with bounded timeouts:

- mandatory production configuration;
- expected Alembic revision;
- PostgreSQL connectivity;
- Redis connectivity;
- object-storage configuration/connectivity;
- required malware-scanner availability;
- maintenance mode and other conditions that should remove the service from traffic.

Return a generic unhealthy result publicly. Put detailed component status only in protected operational telemetry/logs.

Workers publish heartbeat/readiness separately. The scheduler must be singleton; alert when zero or multiple active scheduler leases are detected.

## Security incident response

For suspected credential/session compromise:

1. disable affected feature/provider if needed;
2. revoke affected sessions;
3. rotate secrets through the approved secret store;
4. reconcile provider operations;
5. preserve sanitized logs, audit, job, and correlation evidence;
6. verify that portable exports and images did not contain the secret;
7. document impact and remediation.

For authorization bypass or sensitive-data disclosure, disable the affected workflow flag and route users to Streamlit. Do not delete evidence needed for investigation.

For malicious upload, keep it quarantined and inaccessible, record a safe security event, and follow the approved retention/destruction policy.

## Final Streamlit retirement

Retire Streamlit only after:

- all page and flow contracts are `Implemented`;
- no legacy-only production mutation remains;
- all users and operators have completed migration communication/training;
- final data and audit reconciliation passes;
- backup and recovery runbooks have been exercised by someone other than the implementer;
- the web service has completed the approved production soak;
- all severity-one and severity-two defects are resolved;
- a final owner decision authorizes retirement.

Remove Streamlit views, dependencies, compatibility transaction behavior, old feature flags, and legacy binary document storage in separate cleanup releases. Do not combine removal with the final workflow launch.

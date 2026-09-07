# Operations

Mandatory agent constraints: [`AGENTS.md`](../AGENTS.md). Local development and test selection: [`DEVELOPMENT.md`](DEVELOPMENT.md). Security policy: [`SECURITY.md`](SECURITY.md). Data invariants and promotion gates: [`DATABASE.md`](DATABASE.md). Current sequencing and open gates: [`ROADMAP.md`](ROADMAP.md).

This document owns verified deployment, worker, storage, configuration, observability, cutover, rollback, and recovery procedures for the FastAPI/Jinja/HTMX product on `main`. Railway hosts that product. Streamlit Cloud remains a frozen CCM deploy from `legacy/streamlit`.

## Branch and environment policy

- `main` is the production FastAPI / Jinja / HTMX branch. Railway `web`, `worker`, and `scheduler` deploy from it.
- `legacy/streamlit` is the frozen Streamlit Cloud CCM app. Hotfix only; do not add features.
- `feat/htmx-jinja-migration` is historical presentation baseline, not an integration branch.
- Open PRs to `main`. There is no `dev` or `staging` git branch.
- A future Railway staging environment is optional and would deploy a SHA or the same `main` history, not a second long-lived git branch.
- Production data may enter a non-production environment only through an explicitly approved sanitized copy process.

## Production topology

Railway hosts the FastAPI product on `main` with separate services. Daily business use still has open hardening gates (malware scanner, recorded restore drills) listed in [`ROADMAP.md`](ROADMAP.md).

| Service | Role |
|---------|------|
| **web** | FastAPI/Uvicorn (`web.app:create_app`) |
| **worker** | One or more Celery workers (`worker.celery_app`) |
| **scheduler** | Exactly one Celery Beat instance |
| **PostgreSQL** | Managed durable database and job truth |
| **Redis** | Celery broker, rate limits, ephemeral coordination |
| **object storage** | Private S3-compatible bucket for quarantined uploads and authorized artifacts |
| **malware scanner** | Deferred integration; uploads retain structural validation and currently use the allow-all scanner until a real private scan service is introduced |
| **observability** | Platform logs plus approved OpenTelemetry endpoint and alert destination |
| **legacy Streamlit** | Frozen CCM on `legacy/streamlit` / Streamlit Cloud; hotfix only |

Do not rely on service-local disk for durable PDFs, COIs, ZIPs, backups, uploads, review state, or job status.

Local rehearsal uses `deploy/docker-compose.yml` (PostgreSQL, Redis, MinIO, bucket init). It does not include a malware-scanner service; production scanning behavior is configuration-owned.

## Required production configuration

The following is the production handoff checklist, not a claim that every item
is enforced at startup. Code rejects some unsafe settings (for example HTTP
origins and local passwords in production); the operator must verify the full
service configuration. Malware scanning is currently allow-all in every
environment, and a scanner endpoint or fail-closed flag is not implemented.
Required categories to verify or complete:

The shared startup validator now rejects production without explicit
`SERVICE_ROLE` (`web`, `worker`, or `scheduler`), a PostgreSQL `DATABASE_URL`,
`REDIS_URL`, and `WEB_S3_BUCKET`. The web role also requires an explicit
`WEB_FORWARDED_ALLOW_IPS`. Custom production S3 endpoints must use HTTPS and
static access/secret keys must be supplied together; the AWS credential chain
is supported when both are omitted. Local SQLite and filesystem/memory stores
remain development/test options only. Validation performs no network calls and
does not prove bucket privacy, permissions, credentials, or encryption.

Run `python -m core.platform.production` inside each service environment before
deploying this change. Keep production values in the hosting secret store.
Set the proxy list to the verified ingress addresses; use `*` only when the
container is reachable exclusively through the trusted proxy. The old implicit
wildcard is no longer the default. The startup and predeploy scripts run this
validation before launching a server, worker, scheduler, or migration.
Both deployment scripts also require an explicit `APP_ENV`, even for a local
container. Direct local Uvicorn execution retains the development default.
Startup database connection timeouts remain driver/platform controlled; the
bounded `--timeout` described below applies to the operational checker only.

Deployment acceptance and recovery evidence: [Hosting acceptance](HOSTING_ACCEPTANCE.md).

- application environment and public origin;
- trusted hosts and trusted proxy ranges/hops;
- PostgreSQL URL;
- Redis URL;
- object-storage endpoint, region, private bucket, access credentials, and encryption policy;
- real malware-scanner integration and a verified failure policy (open work);
- Google OIDC client ID, client secret, exact callback URI, issuer, and allowed domains/admin accounts;
- Gmail OAuth configuration and token encryption key;
- Gemini API key or encrypted application-secret configuration;
- Bitrix/provider endpoint and exact host allowlist;
- session lifetime, idle timeout, recent-auth window, and cryptographic settings;
- upload and bulk-operation limits;
- artifact retention by kind;
- OpenTelemetry endpoint and service identity;
- maintenance-mode control.

Per-workflow production feature flags are not implemented. Job dispatch uses `WEB_EXTRACTION_JOBS_CELERY` / `WEB_REPORT_JOBS_CELERY`, not page-level flags.

Never put production secret values in this document, commits, container images, build arguments, logs, or portable exports.

## Local infrastructure rehearsal

Use these verified entry points when exercising cutover, worker, or storage behavior locally. Full developer workflow (Playwright, FastAPI smoke) lives in [`DEVELOPMENT.md`](DEVELOPMENT.md).

Start the checked-in compose profile:

```bash
docker compose -f deploy/docker-compose.yml up -d
export DATABASE_URL="postgresql+psycopg2://coi_app:coi_app_dev@127.0.0.1:5432/coi_app"
export WEB_S3_BUCKET="coi-artifacts"
export WEB_S3_ENDPOINT_URL="http://127.0.0.1:9000"
export WEB_S3_ACCESS_KEY="coi_minio"
export WEB_S3_SECRET_KEY="coi_minio_dev"
```

Apply migrations and run services:

```bash
python -m alembic upgrade head
python -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080
python -m celery -A worker.celery_app worker --loglevel=INFO
python -m celery -A worker.celery_app beat --loglevel=INFO
```

Stop containers without deleting volumes: `docker compose -f deploy/docker-compose.yml down`. Add `-v` only when intentionally deleting local data.

`WEB_REPORT_JOBS_INLINE=true` (development only) exercises job/outbox contracts in one process with nondurable storage; it is forced off when `APP_ENV=production`. Celery worker processes need their own `GEMINI_API_KEY` when running extraction jobs outside inline mode.

Milestone 3 soak (requires compose plus env above):

```bash
python scripts/soak_job_infra.py --all
```

Do not enable unflagged production async reports until PostgreSQL contention soak and object-storage recovery drills pass. See **Open gates** in [`ROADMAP.md`](ROADMAP.md).

## Service build requirements

Use service-specific multi-stage images or one parameterized image with explicit web/worker/scheduler commands.

Images must:

- install pinned runtime dependencies without development tools;
- run as a non-root user;
- use a read-only root filesystem where the platform permits;
- use bounded writable temporary storage;
- contain no `.env`, local database, cache, log, upload, generated document, backup, OAuth material, or protected fixture;
- expose no secret through build arguments or image history;
- start Uvicorn or Celery directly;
- use the same supported Python version as CI.

Run migrations as a release/pre-deploy step, not independently from every replica. Do not use `Base.metadata.create_all()` as the production migration mechanism.

## CI promotion pipeline

A migration-branch change is eligible for staging only after:

1. Ruff and Mypy (typed packages) pass.
2. Deterministic pytest passes.
3. PostgreSQL integration tests pass.
4. Redis/job/outbox/artifact integration tests pass where affected.
5. Playwright and automated accessibility tests pass for affected pages.
6. Alembic upgrades succeed on an empty database and the current supported baseline.
7. `pip-audit` and Bandit pass or have approved documented exceptions.
8. Trivy passes the container severity gate.
9. Documentation and page-contract traceability are updated.

Staging deployment then runs migration application, `/health/live` and `/health/ready` checks, login/access-state smoke, one affected workflow smoke, authorization/CSRF negative smoke, worker heartbeat with a safe test job, and object-store write/read/delete smoke using non-sensitive data.

Production promotion is never automatic from the migration branch. Each workflow follows its contract cutover process and explicit owner approval.

## PostgreSQL cutover and recovery

Production FastAPI already runs against Railway PostgreSQL. Remaining schema invariants and promotion gates: [`DATABASE.md`](DATABASE.md).

**Cutover sequence:**

1. Freeze schema-changing releases for the cutover window.
2. Produce and verify a fresh SQLite backup.
3. Apply all expected SQLite compatibility/backfill steps.
4. Provision managed PostgreSQL in the approved region.
5. Apply Alembic to an exactly empty target: `python -m alembic upgrade head`. The command applies the reviewed PostgreSQL baseline and later revisions; it refuses nonempty unversioned databases.
6. Inventory the copied unified backup and retain its printed SHA-256: `python scripts/migrate_sqlite_to_postgres.py inventory --bundle <backup.zip> --json-out <private-inventory.json>`.
7. Migrate only after reviewing the inventory: `python scripts/migrate_sqlite_to_postgres.py migrate --bundle <backup.zip> --target-url "$DATABASE_URL" --expected-sha256 <sha256> --require-empty --json-out <private-migration.json>`.
8. Reconcile: `python scripts/reconcile_sqlite_postgres.py --bundle <backup.zip> --target-url "$DATABASE_URL" --strict --json`.
9. Run PostgreSQL integration tests against the target profile.
10. Configure both presentations to use PostgreSQL; run deterministic tests and manual smoke (login, upload/review, Database, assignment queue, COI, Gmail status, Telemetry, Audit, backup preparation).
11. Soak PostgreSQL for at least one business week.
12. Confirm managed snapshot/PITR and object-storage recovery behavior.
13. Only then enable the first web mutation feature flag.

For SQLite already upgraded by `init_db()`, stamp rather than replay: `python scripts/stamp_alembic_head_if_current.py --db insurance_data.db`. This compatibility command accepts SQLite paths only and resolves the repository head dynamically. Never use it on PostgreSQL.

Local beta configuration may keep jobs inline and artifacts on ignored local disk. Set `COI_HOLDERS_PATH=.migration_work/runtime/coi_holders.json` so bundle holder data is not written into tracked application data. Gmail and Bitrix may remain unconfigured; Gemini requires `GEMINI_API_KEY` in the local process environment.

Before either presentation writes new production data to PostgreSQL, a verified failure may roll back to SQLite. After a new PostgreSQL production write, the old SQLite file is stale and must not be used as a rollback target. Recovery then uses managed snapshots or point-in-time recovery, not portable backup SQLite copies.

**Infrastructure disaster recovery (managed PostgreSQL and object storage):**

- Document snapshot frequency, PITR window, bucket versioning/lifecycle, RPO/RTO, and restoration ownership before production beta.
- Run a restore into an isolated environment; apply migrations only when required by the recovered revision.
- Verify row counts, critical invariants, object hashes, authentication, and representative workflows; record exercise date, duration, gaps, and corrective work.
- Never test destructive recovery against live production database or bucket.

Portable browser export/import is application data movement, not infrastructure DR. Restore requires administrator capability, quarantine upload, validation preview, maintenance mode, infrastructure snapshot, hash-bound confirmation, controlled import, invariant reconciliation, and readiness smoke before reopening writes. If restore fails, do not leave maintenance mode or claim success; roll back the transaction and restore infrastructure snapshot when required.

## Workflow cutover and rollback

For each page or shared-flow contract:

1. Confirm status is `Approved` and backend DTO, capability, transaction, conflict, idempotency, and error behavior match the contract.
2. Confirm full-page and HTMX implementations use the same canonical routes.
3. Run unit, integration, browser, accessibility, authorization, CSRF, IDOR, conflict, and rollback tests.
4. Verify dashboards, logs, alerts, job visibility, and safe error correlation.
5. Complete an operator walkthrough of the FastAPI workflow and record discrepancies.
6. Per-workflow feature flags are not built. Do not invent a flag to mark cutover complete.
7. After recorded evidence and an owner decision, keep Streamlit Cloud on `legacy/streamlit` hotfix-only and mark the contract `Implemented`.

Read-only and mutation paths must not remain independently active in duplicate UIs without a documented concurrency policy.

**Workflow rollback** (production defect on a migrated workflow):

1. Keep Railway FastAPI as the product. Streamlit Cloud on `legacy/streamlit` is a separate frozen app, not a flag-toggled rollback of Railway writes.
2. Keep PostgreSQL, job records, artifact metadata, audit, and telemetry intact.
3. Stop or quarantine only affected queued jobs if needed; reconcile ambiguous provider operations before retries.
4. Record incident and correlation/job IDs without sensitive content; fix and retest on staging before re-enabling.

UI rollback does not mean database rollback after production PostgreSQL writes begin.

## Schema migration rollback

Alembic changes follow expand-and-contract sequencing: add nullable structures first; deploy tolerant code; backfill in restartable batches; verify counts and invariants; switch reads/writes; remove legacy structures only after they have no remaining callers.

Existing migration files are immutable. If a migration fails before commit, repair the cause and rerun when idempotent; do not stamp complete without verification. Do not use schema downgrade as the default incident response when newer data depends on the expanded schema—prefer feature rollback and forward repair.

The Milestone 5 revision backfill (`scripts/backfill_policy_revisions.py`) is operator-invoked only. It requires an explicit `--db-url` target (ambient `DATABASE_URL` is never used as a fallback), runs in dry-run by default (`--apply` to write), prints aggregate counts only, reports every failure as fixed aggregate-safe text without exception details (driver errors can embed credentials or row data), is idempotent (an exact prior run is skipped; any conflicting revision state aborts with a nonzero exit code and no commit), and never modifies existing policy projection rows. Rollback after an applied backfill is restore-based: the backfill adds rows only to `policy_revisions` / `policy_revision_changes` inside one transaction.

## Job and worker operations

Operational dashboards must expose queue depth, oldest queued age, running duration, retries, stale leases, failed/ambiguous outcomes, and worker heartbeat.

Cancel, retry, lease fencing, outbox republication, and idempotency behavior are implemented in application services and web routes—verify against `core/application/job_operations.py`, route tests under `tests/test_report_jobs.py`, `tests/test_extraction_jobs.py`, and related web tests rather than duplicating HTTP recipes here.

Rules:

- Do not manually publish arbitrary Celery messages or mutate failed job rows; use authorized UI actions so ownership, artifact checks, outbox, and audit stay intact.
- Ambiguous provider outcomes require reconciliation before retry.
- On worker loss, the reconciler expires leases and moves jobs to documented retryable or failed states (maintenance intervals are configuration-owned).

Celery Beat maintenance tasks reconcile stuck outbox rows and expire artifact metadata on configured intervals when Beat is running.

## Artifact operations

Track object-store errors, upload rejection, quarantine age, malware scan duration, artifact expiry, stream failures, and cleanup backlog.

On object-store outage: the operational dependency check fails; HTTP readiness
does not test storage. New upload/generation jobs fail safely or remain queued
per policy; metadata stays in PostgreSQL; do not fall back to untracked local disk.

The current migration deployment has no malware-scanner integration. Uploads retain size, PDF-structure, MIME, hash, authorization, and quarantine checks, then use the allow-all scanner. Reintroduce fail-closed promotion only with a real scanner service and a tested rollout.

Extraction source PDFs, result snapshots, and review drafts are transient: they remain available while a job is pending or under review, then are deleted immediately when the operator saves or discards the intake. This does not apply to COI or report artifacts, whose download lifecycles remain unchanged.

Artifact cleanup is idempotent. Missing storage content is recorded and metadata moves to a safe terminal state.

## Observability

Web logs are structured JSON with request/correlation ID, route, status, duration, job ID, and safe user ID. Worker logs include job type, lease/attempt, duration, terminal state, and correlation ID. Redaction rules: [`SECURITY.md`](SECURITY.md).

Required metrics include request rate/latency/errors by route class; session and auth failure trends; authorization, CSRF, and rate-limit denials; database pool saturation; queue depth, oldest job age, worker heartbeat, job duration, retries, stale leases, and terminal outcomes; upload rejection and malware detection; object-store failures and cleanup backlog; extraction and provider latency/cost; Gmail and Bitrix ambiguous/failed results; backup/restore state; readiness failures and migration revision mismatch.

Alerts must route to a named operational destination with defined severity and response ownership before production beta.

## Health endpoints

`GET /health/live` confirms only that the process can serve a response. It returns no dependency details.

`GET /health/ready` runs a database `SELECT 1` and returns a generic result.
Production configuration is validated at startup, and PostgreSQL initialization
verifies the Alembic schema. Readiness is not a storage, scanner, or worker check.
Do not restart the web service solely because a separate worker is unavailable.

Use `python scripts/check_operational_dependencies.py` for read-only PostgreSQL,
Redis and bucket access checks. Add `--exercise` to explicitly write/read/delete
one synthetic UUID object and dispatch a no-argument worker smoke task. No policy
data or AI provider calls are involved. Default per-client timeouts are five
seconds (`--timeout` accepts 1–30). Exit codes: 0 all checks passed, 1 a check
failed, 2 exercise checks were intentionally skipped. Output contains safe
component statuses, not URLs, keys, task IDs or exception text.

For an isolated development rehearsal use `--allow-non-production`; explicit
PostgreSQL, Redis and S3 settings are still required. A read-only bucket check
requires `HeadBucket` permission; it does not prove that public access is blocked.
Run synthetic checks from the service environment on the operator's monitoring
schedule and route failures to the agreed alert destination. Alarm scheduling
and delivery are external setup, not implemented merely by adding this command.

The scheduler must be singleton. Verify the platform replica configuration and
maintenance task execution separately; the smoke task does not prove scheduler
uniqueness or introduce a scheduler lease/heartbeat system.

## Security incident response

Policy detail: [`SECURITY.md`](SECURITY.md). Operational steps:

**Suspected credential or session compromise:** disable affected feature/provider if needed; revoke affected sessions; rotate secrets through the approved secret store; reconcile provider operations; preserve sanitized logs, audit, job, and correlation evidence; verify portable exports and images did not contain the secret; document impact and remediation.

**Authorization bypass or sensitive-data disclosure:** disable the affected workflow flag; do not delete investigation evidence.

**Malicious upload:** keep quarantined and inaccessible; record a safe security event; follow approved retention/destruction policy.

## Streamlit retirement

Streamlit presentation is removed from `main`. The FastAPI / Jinja / HTMX app is the only product on this branch. The frozen CCM Streamlit Cloud app remains on `legacy/streamlit` (hotfix only).

Compatibility transaction helpers (`AppRuntime.session_scope`), old feature flags, and legacy binary document storage are still deferred cleanup and must not be combined with unrelated product work.

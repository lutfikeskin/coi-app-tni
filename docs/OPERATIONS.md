# Operations

This runbook covers the FastAPI, Jinja, and HTMX application in this
repository. The checked-in Railway configuration uses separate `web`,
`worker`, and `scheduler` processes. PostgreSQL stores application and job
state, Redis transports Celery work, and an S3-compatible private bucket stores
uploaded and generated artifacts in production.

The repository does not contain deployment credentials or a record of the
current hosting environment. Verify the target service environment before
running any command that connects to a database, broker, or bucket.

## Local development

Use Python 3.12 and run commands from the repository root. Copy `.env.example`
to `.env`, then set `APP_PASSWORD` for local login. Set `GEMINI_API_KEY` only
when a workflow will call Gemini.

Start the web application with local SQLite:

```powershell
.\.venv\Scripts\python.exe -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080 --env-file .env
```

Local login is available when `APP_PASSWORD` is set. Google OIDC is used when
its client settings are configured. The local password path is rejected when
`APP_ENV=production`.

For PostgreSQL, Redis, and MinIO, start the checked-in compose services:

```powershell
docker compose -f deploy/docker-compose.yml up -d
$env:DATABASE_URL = "postgresql+psycopg2://coi_app:coi_app_dev@127.0.0.1:5432/coi_app"
$env:REDIS_URL = "redis://127.0.0.1:6379/0"
$env:WEB_S3_BUCKET = "coi-artifacts"
$env:WEB_S3_ENDPOINT_URL = "http://127.0.0.1:9000"
$env:WEB_S3_ACCESS_KEY = "coi_minio"
$env:WEB_S3_SECRET_KEY = "coi_minio_dev"
```

Apply the schema and run optional local processes in separate terminals:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080
.\.venv\Scripts\python.exe -m celery -A worker.celery_app worker --loglevel=INFO
.\.venv\Scripts\python.exe -m celery -A worker.celery_app beat --loglevel=INFO
```

Stop containers with `docker compose -f deploy/docker-compose.yml down`.
Add `-v` only when intentionally deleting the local compose volumes.

Extraction and background report pages are enabled only when their respective
job mode is configured. For development, set
`WEB_EXTRACTION_JOBS_INLINE=true` and/or `WEB_REPORT_JOBS_INLINE=true` for
in-process execution. For a local Celery rehearsal, set
`WEB_EXTRACTION_JOBS_CELERY=true` and/or `WEB_REPORT_JOBS_CELERY=true`, and run
the worker and one scheduler. Inline modes are disabled in production.

## Production configuration

Every environment variable, its default, and the Google OAuth setup are
listed in [`CONFIGURATION.md`](CONFIGURATION.md).

Run the side-effect-free validator before starting each production process:

```powershell
.\.venv\Scripts\python.exe -m core.platform.production
```

With `APP_ENV=production`, validation requires:

- `SERVICE_ROLE` set to exactly `web`, `worker`, or `scheduler`;
- an explicit PostgreSQL `DATABASE_URL`;
- an explicit `REDIS_URL` using `redis://` or `rediss://`;
- `WEB_S3_BUCKET` for durable artifact storage; and
- `WEB_FORWARDED_ALLOW_IPS` for the web role.

`WEB_PUBLIC_ORIGIN` must be an absolute HTTPS origin in production, and
`APP_PASSWORD` must be empty. If `WEB_S3_ENDPOINT_URL` is set, it must be an
HTTPS URL without embedded credentials, query parameters, or fragments.
`WEB_S3_ACCESS_KEY` and `WEB_S3_SECRET_KEY` must be supplied together; leaving
both empty uses the AWS credential chain.

The validator checks configuration only. It does not connect to PostgreSQL,
Redis, or S3, and it does not establish bucket privacy, permissions,
encryption, backup, or restore behavior. Keep all secret values in the hosting
secret store. Relevant secret settings include Google OIDC credentials, the
Gmail token encryption key, the Gemini API key, Bitrix credentials, database,
Redis, and object-storage credentials.

## Railway process commands

`railway.toml` runs `scripts/railway-predeploy.sh` and uses `/health/ready` as
the health check. The predeploy script validates settings and runs
`python -m alembic upgrade head` for the `web` role. It skips migrations for
`worker` and `scheduler`.

`scripts/railway-start.sh` validates settings and starts:

```text
web       uvicorn web.app:app --host 0.0.0.0 --proxy-headers --log-config deploy/uvicorn-logging.json
worker    celery -A worker.celery_app worker
scheduler celery -A worker.celery_app beat
```

The web command defaults to two Uvicorn workers and uses
`WEB_FORWARDED_ALLOW_IPS` for trusted proxy forwarding. Run exactly one
scheduler process so periodic maintenance tasks are not duplicated.

All three roles write INFO and DEBUG logs to stdout and WARNING and above to
stderr, so hosts that label stderr as errors (Railway does) show severity
correctly. `core/platform/log_streams.py` implements the split for loguru,
Celery, and the Uvicorn log config. Command-line scripts (no `SERVICE_ROLE`)
keep every log line on stderr because several print JSON reports on stdout.

## Database and schema changes

Alembic owns the PostgreSQL schema. Apply reviewed migrations with
`python -m alembic upgrade head`; never use ORM `Base.metadata.create_all()` as
the production migration mechanism or edit an existing migration file.

For an existing SQLite database, `init_db()` creates or upgrades the local
schema for development and tests. `scripts/stamp_alembic_head_if_current.py`
may stamp a SQLite database only after its schema matches the repository head;
it must not be used on PostgreSQL.

Before a schema release, test the empty database upgrade and the supported
current database baseline. Keep provider calls outside open database
transactions and verify the invariants documented in [`DATABASE.md`](DATABASE.md).

### Legacy imports and revision backfill

The current Settings page exports backups but does not expose restore/import.
Backend backup-import services and the one-time SQLite-to-PostgreSQL converter
are separate operator workflows. For the converter, use an immutable source
copy outside the repository and an empty PostgreSQL target already upgraded to
the current Alembic head. Run `scripts/migrate_sqlite_to_postgres.py inventory`
with `--bundle` or `--sqlite`, review the aggregate inventory and SHA-256, then
use its `migrate` subcommand with the same source, an explicit `--target-url`,
`--expected-sha256`, and `--require-empty`. Run
`scripts/reconcile_sqlite_postgres.py` with the same source and target plus
`--strict --json`. Keep any reports in approved private storage. The converter
preserves source IDs and records lineage; it is not a name-based identity merge
or a way to overwrite a populated production target.

Baseline policy revisions use a separate, explicit command. With `$targetUrl`
set to the intended database URL, preview the aggregate changes first:

```powershell
.\.venv\Scripts\python.exe scripts/backfill_policy_revisions.py --db-url $targetUrl --json
```

The command does not use an ambient `DATABASE_URL`. Add `--apply` only for an
approved write after checking the dry-run and backup. Exact prior results are
skipped; conflicting revision state aborts without committing. The backfill
adds revisions and change metadata in one transaction, preserves the policy
projection, and reports aggregate counts. Recovery after a committed backfill
uses an approved backup restore, not manual deletion of revision rows.

## Jobs and workers

Job rows and outbox rows in PostgreSQL are the durable source of truth. Redis
and Celery provide at-least-once delivery; Celery messages contain a job UUID,
and the worker reloads the job from the database. Jobs use expiring leases,
attempt counts, cooperative cancellation, and idempotency keys.

The singleton scheduler publishes two periodic tasks:

- `jobs.reconcile` resets stale outbox deliveries, reclaims stale leases, and
  republishes claimable outbox rows. Its interval defaults to 120 seconds and
  is controlled by `WEB_JOB_RECONCILE_INTERVAL_SECONDS`.
- `jobs.cleanup_artifacts` expires artifact metadata and deletes the matching
  storage bytes. Its interval defaults to 300 seconds and is controlled by
  `WEB_JOB_CLEANUP_INTERVAL_SECONDS`.

Use the authorized web actions for cancellation and retry. Do not publish
arbitrary Celery messages or edit failed job rows directly. An ambiguous
provider outcome must be reconciled before retrying. Inspect queue depth,
oldest queued age, running duration, retries, stale leases, terminal status,
and worker heartbeat in the operational monitoring system.

## Artifact storage and retention

Production requires `WEB_S3_BUCKET` and uses the S3 adapter. Development and
tests may use the in-memory store or `WEB_ARTIFACT_DIR` for a private local
filesystem store. Do not depend on container-local disk for production data.

Artifact keys are relative safe segments. The S3 adapter rejects overwrites,
stores a SHA-256 checksum in object metadata, verifies it on reads, and never
returns credentials or presigned URLs. HTTP download routes authorize the
request before reading an artifact and return private, no-store responses.

Uploaded extraction PDFs and extraction result/review artifacts are transient.
They expire after 24 hours by default and are deleted after a successful
review save or discard. COI previews and generated COI artifacts expire after
10 minutes by default; report artifacts expire after one hour. Cleanup is
idempotent and records a deletion error when storage cannot be reached.

Uploads are size-limited, checked for PDF magic bytes and content type, hashed,
and stored as quarantined artifacts. The current scanner factory uses the
`allow_all` scanner in every environment. The `FailClosedMalwareScanner`
adapter exists for explicit injection and tests, but no external malware
scanner service is configured by this repository. Do not describe the current
upload path as malware scanned or fail-closed.

## Health and dependency checks

`GET /health/live` returns {"status":"ok"} when the process can serve a
request. `GET /health/ready` runs `SELECT 1` and returns HTTP 503 with a generic
unavailable status when the database check fails. Readiness does not check
Redis, object storage, the scheduler, or the malware scanner.

Run the operational checker from the intended service environment:

```powershell
.\.venv\Scripts\python.exe scripts/check_operational_dependencies.py
```

The default performs configuration validation plus read-only PostgreSQL,
Redis, and S3 bucket checks. It requires `APP_ENV=production`; pass
`--allow-non-production` only for an isolated rehearsal. Use `--timeout` from
1 through 30 seconds; the default is five seconds.

`--exercise` additionally writes, reads, and deletes one synthetic UUID object
and dispatches the no-argument `ops.operational_smoke` Celery task. It does not
send policy data or call an AI provider. The command prints only component
statuses and returns 0 when all checks pass, 1 when a check fails, and 2 when
checks were intentionally skipped.

## Backups, restore, and incidents

The administrator settings page can prepare, download, or discard a sanitized
application backup. It does not currently provide restore/import controls.
Web backup actions require `ADMIN_BACKUP`, authenticated session ownership,
CSRF on posts, and an audit record on download. Prepared files are stored under
`.cache/backups` with a process-local session registry. They expire after
30 minutes and are removed after download or discard. A token from another
session or process cannot retrieve the prepared backup.

Infrastructure backups, PostgreSQL point-in-time recovery, bucket versioning,
and restore ownership are managed by the hosting and storage operators. Test a
restore in an isolated environment and verify authentication, row counts,
invariants, object checksums, and representative workflows before reopening
writes. Never test destructive recovery against a live database or bucket.

For a suspected credential or session compromise, revoke affected sessions,
rotate the relevant secret in the approved secret store, disable affected
provider operations, reconcile ambiguous external operations, and preserve
sanitized audit, job, and correlation evidence. Keep malicious uploads
quarantined and inaccessible. For an authorization bypass or data disclosure,
disable the affected workflow while the issue is investigated. See
[`SECURITY.md`](SECURITY.md) for the control requirements.

# Operations

This runbook covers the FastAPI, Jinja, and HTMX application in this
repository. The checked-in Railway configuration uses separate `web`,
`worker`, and `scheduler` processes. PostgreSQL stores application and job
state, Redis transports Celery work, and an S3-compatible private bucket stores
uploaded and generated artifacts in production.

Railway is the current production host; the company plans to self-host on its
own private servers later, so these instructions stay host-neutral. The
repository does not contain deployment credentials or a record of the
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
- an explicit PostgreSQL `DATABASE_URL` with `sslmode=require`, `verify-ca`,
  or `verify-full`;
- an explicit `REDIS_URL` using `rediss://`;
- `WEB_S3_BUCKET` for durable artifact storage;
- `TELEMETRY_HASH_SALT` of at least 32 characters;
- `MALWARE_SCANNER_URL` (`tcp://host:3310`, clamd) or the explicit
  `MALWARE_SCAN_ACCEPT_ALLOW_ALL=1`; and
- `WEB_FORWARDED_ALLOW_IPS` for the web role.

Hosts whose name ends in `.internal` (Railway's private names end in
`.railway.internal`) are private-network transports and may use plaintext
`postgresql://`, `redis://`, and `http://` storage endpoints. For any other
host, `ALLOW_PLAINTEXT_PRIVATE_NETWORK=1` is the only way to skip the TLS
requirement; set it only when the transport is independently isolated.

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

## Process commands

`scripts/migrate.sh` validates settings and runs `python -m alembic upgrade head`
for the `web` role; it skips migrations for `worker` and `scheduler`. Run it
once per release before the new `web` image serves traffic. On Railway,
`railway.toml` runs it as the pre-deploy command and uses `/health/ready` as
the health check.

`scripts/start.sh` (the image's default command) validates settings and starts:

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

## Self-hosting on one server

`deploy/docker-compose.production.yml` runs the whole stack on a single Linux
host such as a Hetzner VM: Caddy (TLS termination), `web`, `worker`, one
`scheduler`, a one-shot `migrate` job, PostgreSQL, Redis, MinIO, and clamd. It
reads every application setting from `.env.production` in the repository root
(gitignored). Nothing except Caddy publishes a port.

First-time setup:

1. Install Docker Engine with the compose plugin on the host, point the DNS
   record at it, and open ports 80 and 443.
2. `cp deploy/env.production.example .env.production`, then replace every
   `CHANGE` value. The template also holds `POSTGRES_*` and `MINIO_ROOT_*`,
   which the compose file needs to create the database and bucket; the
   application's `DATABASE_URL` and `WEB_S3_*` values must agree with them.
3. Put the public hostname in `deploy/Caddyfile` and register both Google
   redirect URIs for it.
4. `docker compose --env-file .env.production -f deploy/docker-compose.production.yml up -d --build`.
   The first start waits for clamd to download its signatures (several
   minutes).
5. `docker compose -f deploy/docker-compose.production.yml exec web python scripts/check_operational_dependencies.py`
   must report every component as ok, then sign in with a Google account listed
   in `ADMIN_EMAILS`.

Points that differ from Railway:

- **Private network.** The compose file gives PostgreSQL, Redis, MinIO, and
  clamd the aliases `postgres.internal`, `redis.internal`, `minio.internal`,
  and `clamd.internal`. Use those names in `DATABASE_URL`, `REDIS_URL`,
  `WEB_S3_ENDPOINT_URL` (`http://minio.internal:9000`), and
  `MALWARE_SCANNER_URL` (`tcp://clamd.internal:3310`) so the production TLS
  rule is satisfied without `ALLOW_PLAINTEXT_PRIVATE_NETWORK`. Anything that
  leaves the host (a managed database, a remote bucket) must use TLS.
- **Trusted proxy.** The `web` port is not published, so only Caddy can reach
  it; the compose file therefore sets `WEB_FORWARDED_ALLOW_IPS=*`. If the
  application port is ever exposed on the host, replace `*` with Caddy's
  address.
- **Public origin.** Set `WEB_PUBLIC_ORIGIN`, the hostname in
  `deploy/Caddyfile`, and both Google redirect URIs to the new domain, and
  register the URIs in Google Cloud before cutover.
- **Asset version.** Set `WEB_ASSET_VERSION` to the release or commit id on
  every deploy; there is no platform variable to fall back on.
- **Migrations.** `migrate` runs `scripts/migrate.sh` and the application
  containers wait for it. Rebuild and restart with
  `docker compose --env-file .env.production -f deploy/docker-compose.production.yml up -d --build`.
- **Logs.** Docker keeps stdout and stderr per container (`docker compose logs
  web`); ship them to the company's log store or rotate them with the Docker
  `json-file` driver options.
- **Backups.** Schedule `pg_dump` of the `postgres` container (or run
  PostgreSQL on a managed instance with point-in-time recovery) and mirror the
  MinIO bucket off the host. Test a restore before the first cutover.
- **clamd.** The `clamav/clamav` image downloads its signature database on
  first start, which can take several minutes; `web` and `worker` wait for its
  health check. Keep the container running so signatures stay current.
- **Secrets.** `.env.production` holds every secret; restrict it to the
  deploying user (`chmod 600`) and keep it out of images and backups.

Moving from Railway: export the PostgreSQL database with `pg_dump` and restore
it into the new instance, copy the bucket (artifacts are short-lived, so an
empty bucket is acceptable), set the new environment file, run the stack, run
`python scripts/check_operational_dependencies.py` from inside the `web`
container, sign in with Google, then switch DNS. Keep the Railway services
until the new host has served real traffic.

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

The one-time SQLite-to-PostgreSQL migration was completed on Railway in
September 2026, and the converter and reconciliation scripts were removed
afterwards. The `data_migration_runs` and `data_migration_row_maps` tables keep
the lineage of that import. The web application has no backup restore or import.

The baseline revision backfill below is still current: run it for any
PostgreSQL dataset whose policy terms lack baseline revisions, because canonical
writes fail closed until it has run.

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

### Certificate holder library

Certificate-holder contacts live in the `coi_holders` table (tenant 1 in
production, imported from the former `data/coi_holders.json` seed on
2026-09-28; the file was then removed from the repository). Holders are
managed from Create COI. To load another holder file, for example for a new
tenant, use the idempotent import; it needs an explicit target, never reads
an ambient `DATABASE_URL`, and prints counts only:

```powershell
.\.venv\Scripts\python.exe scripts/import_coi_holders.py --db-url $targetUrl --path holders.json --tenant-id 2 --dry-run
.\.venv\Scripts\python.exe scripts/import_coi_holders.py --db-url $targetUrl --path holders.json --tenant-id 2
```

`COI_HOLDERS_PATH` may point at a private file library that is merged with
the table at runtime; it is empty by default.

## Jobs and workers

Job rows and outbox rows in PostgreSQL are the durable source of truth. Redis
and Celery provide at-least-once delivery; Celery messages contain a job UUID,
and the worker reloads the job from the database. Jobs use expiring leases,
attempt counts, cooperative cancellation, and idempotency keys.

The singleton scheduler publishes four periodic tasks:

- `jobs.reconcile` resets stale outbox deliveries, reclaims stale leases, and
  republishes claimable outbox rows. Its interval defaults to 120 seconds and
  is controlled by `WEB_JOB_RECONCILE_INTERVAL_SECONDS`.
- `jobs.cleanup_artifacts` expires artifact metadata and deletes the matching
  storage bytes. Its interval defaults to 300 seconds and is controlled by
  `WEB_JOB_CLEANUP_INTERVAL_SECONDS`.
- `bitrix.sync_changed` reads only the Bitrix deals changed since the last
  sync (10-minute overlap) and applies premiums and deal links, counting
  uniqueness from the `bitrix_deal_index` table. It notifies admins and the
  sales manager about deals newly in a canceled stage; it never cancels a
  policy. Deals a run could not apply (a failed write, or a policy edited
  mid-run) are read again by the next run; a run with more than 200 of them
  does not move the window forward. Every 60 minutes by default (`BITRIX_CHANGED_SYNC_MINUTES`); a
  policy save also queues one about a minute later. With no earlier sync that
  left the index current, it runs a full sync instead.
- `bitrix.sync_full` reads every eligible deal, as Sync now does, and rebuilds
  the deal index. Daily at minute 15 of `BITRIX_FULL_SYNC_HOUR` (US Eastern,
  default 3). If another sync is running it retries every 5 minutes, up to 3 times.

Both Bitrix tasks need `BITRIX_WEBHOOK_URL` on the worker and do nothing
without it. Only one Bitrix sync runs at a time; a run still marked running
after 30 minutes is closed as crashed.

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
and stored as quarantined artifacts. With `MALWARE_SCANNER_URL` set, the
extraction worker streams each upload to clamd (INSTREAM) before promotion: an
`OK` verdict promotes it, `FOUND` rejects it, and an unreachable, slow, or
ambiguous scanner fails closed (the job ends with `malware_scan_unavailable`
and the artifact is rejected). Without a scanner URL, production refuses to
start unless `MALWARE_SCAN_ACCEPT_ALLOW_ALL=1` records the decision to promote
uploads unscanned; development and test use the allow-all scanner. Run clamd
(for example the `clamav/clamav` image) as a private service and keep its
signatures updated; readiness does not check it.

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

The web application does not create or restore backups.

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

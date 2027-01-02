# Operations

This runbook covers the FastAPI, Jinja, and HTMX application in this
repository. Production runs separate `web`, `worker`, and `scheduler`
processes, plus an optional `bitrix-bot`. PostgreSQL stores application and job
state, Redis transports Celery work, and an S3-compatible private bucket stores
uploaded and generated artifacts in production.

Production runs on the company's Hetzner servers, deployed by the company IT team
from a GitLab mirror of this repository. Railway is the maintainer's test
environment, usually stopped. These instructions stay host-neutral. The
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

- `SERVICE_ROLE` set to exactly `web`, `worker`, `scheduler`, or `bitrix-bot`;
- an explicit PostgreSQL `DATABASE_URL` with `sslmode=require`, `verify-ca`,
  or `verify-full`;
- an explicit `REDIS_URL` using `rediss://`;
- `WEB_S3_BUCKET` for durable artifact storage;
- `TELEMETRY_HASH_SALT` of at least 32 characters;
- `MALWARE_SCANNER_URL` (`tcp://host:3310`, clamd) or the explicit
  `MALWARE_SCAN_ACCEPT_ALLOW_ALL=1`; and
- `WEB_FORWARDED_ALLOW_IPS` for the web role; and
- for `bitrix-bot`, the `BITRIX_BOT_*` settings and an HTTPS `WEB_PUBLIC_ORIGIN`,
  plus `AGENT_ENABLED=true` and the provider key while `BITRIX_BOT_ENABLED=true`.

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
for the `web` role; it skips migrations for the other roles. Run it
once per release before the new `web` image serves traffic: on Railway it is
the `web` service's pre-deploy command (see [Railway service
settings](#railway-service-settings)).

`scripts/start.sh` (the image's default command) validates settings and starts:

```text
web       uvicorn web.app:app --host 0.0.0.0 --proxy-headers --log-config deploy/uvicorn-logging.json
worker    celery -A worker.celery_app worker
scheduler celery -A worker.celery_app beat
bitrix-bot python -m worker.bitrix_bot
```

The web command defaults to two Uvicorn workers and uses
`WEB_FORWARDED_ALLOW_IPS` for trusted proxy forwarding. Run exactly one
scheduler process so periodic maintenance tasks are not duplicated, and at
most one `bitrix-bot`: it polls a single Bitrix event queue.

All roles write INFO and DEBUG logs to stdout and WARNING and above to
stderr, so hosts that label stderr as errors (Railway does) show severity
correctly. `core/platform/log_streams.py` implements the split for loguru,
Celery, and the Uvicorn log config. Command-line scripts (no `SERVICE_ROLE`)
keep every log line on stderr because several print JSON reports on stdout.

### Railway service settings

Railway is the maintainer's test environment (usually stopped); production runs
on the company's Hetzner servers, deployed by the company IT team from the
GitLab mirror of this repository. The repository keeps no Railway configuration
file. Railway stopped reading `railway.toml` and `railway.json` (Config as Code)
on 2026-12-01 and does not read its newer `.railway/` authoring files during a
deploy, so these test-environment settings live on each service (Settings in the
Railway dashboard, or `serviceInstanceUpdate` through `railway api`):

| Setting | `web` | `worker` | `scheduler` | `bitrix-bot` |
|---|---|---|---|---|
| Source | this repository, branch `main` (test environment; production deploys from the GitLab mirror) | same | same | same |
| Dockerfile path | `Dockerfile` | `Dockerfile` | `Dockerfile` | `Dockerfile` |
| Start command | none needed (the image runs `scripts/start.sh`) | same | same | same |
| Pre-deploy command | `sh scripts/migrate.sh` | none | none | none |
| Health check | `/health/ready`, 300 s timeout | none | none | none |
| Restart policy | on failure, 5 retries | same | same | same |
| Replicas | as needed | as needed | exactly 1 | at most 1 |
| Config file path | none | none | none | none |
| `SERVICE_ROLE` | `web` | `worker` | `scheduler` | `bitrix-bot` |

Railway builds a root `Dockerfile` on its own (the build log says "Using
detected Dockerfile!"); the path setting only makes that explicit. The image's
start script picks the process from `SERVICE_ROLE`. The background roles serve
no HTTP, so a health check there would fail every deploy. After a deploy,
the deployment's details show the settings it actually used; check that the
`web` deployment ran the pre-deploy command and that no config file was read.

### Bitrix chat bot on Railway

1. Register the bot once and note its id (`scripts/register_bitrix_bot.py --apply`).
2. Stop any other copy of the bot, for example one run locally with
   `scripts/run_bitrix_bot.py`; two copies would read the same queue.
3. Add a service from this repository with the `bitrix-bot` settings above
   (one replica, `SERVICE_ROLE=bitrix-bot`).
4. Give it the `web` service's variables (Railway variable references keep them
   in step) and the `BITRIX_BOT_*` variables from `CONFIGURATION.md`. Add
   `BITRIX_BOT_ID` to `web` too.
5. The bot's tables come from the normal migration that the `web` deploy runs;
   deploy `web` first. The bot needs no public port.

## Self-hosting on one server

`deploy/docker-compose.production.yml` runs the stack on a single Linux host:
Caddy (TLS termination), a one-shot `migrate` job, `web`, `worker`, one
`scheduler`, PostgreSQL 18, and Redis. Uploaded PDFs and generated files go to
a private S3-compatible bucket outside the compose file (`WEB_S3_*`). Every
application setting comes from `.env.production` in the repository root
(gitignored). Only Caddy publishes ports.

The commands below use this shorthand, run from the repository root:

```bash
alias dc='docker compose --env-file .env.production -f deploy/docker-compose.production.yml'
```

### Server

- Linux on x86-64 (`linux/amd64`, the architecture the image is built and
  tested for) with Docker Engine and the compose plugin.
- Memory and CPU: in September 2026 production used about 1.2 GB of memory on
  average and under 3 GB at peak across `web`, `worker`, `scheduler`,
  PostgreSQL, and Redis, with very little CPU. A server with 4 GB and 2 vCPUs
  fits; the database used 0.3 GB of disk.
- Inbound: 80 and 443 (Caddy), plus administrative SSH. Ports that Docker
  publishes bypass host firewalls such as `ufw`, so filter at the network
  firewall.
- Outbound: the Gemini API (`generativelanguage.googleapis.com`), Google
  sign-in and Gmail (`accounts.google.com`, `oauth2.googleapis.com`,
  `www.googleapis.com`, `gmail.googleapis.com`), the Bitrix24 portal, the
  bucket endpoint, `vpic.nhtsa.dot.gov` unless `VIN_DECODE_ENABLED=false`,
  Let's Encrypt for Caddy, and Docker Hub and PyPI while building.

### First installation

1. Point the DNS record at the server.
2. `cp deploy/env.production.example .env.production`, `chmod 600
   .env.production`, and replace every `CHANGE` value. Generate passwords with
   letters and digits only (`openssl rand -hex 32`): they go into URLs, and
   docker compose interpolates `$`. `grep -n CHANGE .env.production` prints
   nothing when the file is complete.
3. Create the bucket and a key limited to it (read, write, delete), and fill in
   `WEB_S3_*`.
4. Register `https://<host>/auth/callback` and `https://<host>/gmail/callback`
   in the Google OAuth client.
5. Start the stack:

   ```bash
   COI_IMAGE_TAG=$(git rev-parse --short HEAD) dc up -d --build
   ```

   `migrate` creates the schema in the empty database, the application
   containers start after it, and Caddy starts once `web` is healthy and
   obtains the certificate.
6. `dc exec web python scripts/check_operational_dependencies.py --exercise`
   prints one `PASS` line per check and exits 0. Without `--exercise` the
   object and task checks are `SKIP` and the exit code is 2.
7. Sign in with an account listed in `ADMIN_EMAILS`, process one sample PDF
   (Gemini, the worker, and the bucket), and connect Gmail if drafts are used.

`COI_IMAGE_TAG` names the image (`coi-app:<tag>`) and becomes
`WEB_ASSET_VERSION` on `web`, which cache-busts static files. Pass it on every
`up` that builds or recreates containers.

### Deploying a release

1. Back up the database (see Backups).
2. Check out the release (`git pull`).
3. Add the variables listed under "Variables to hand over" to
   `.env.production`. `git pull` does not change that file.
4. `COI_IMAGE_TAG=$(git rev-parse --short HEAD) dc up -d --build`. `migrate`
   applies new migrations before the application containers restart; the site
   is briefly unavailable while `web` restarts.
5. `dc ps` shows every service running and `web` healthy.

### Variables to hand over

Variables added since the GitLab version of 2026-11-05 (`f44ab4a`). The
maintainer sends the IT team an updated env file with the release, then empties
this list.

The IT team's own compose file (`.gitlab/coi-app-tni/files/docker-compose.yml` on
the mirror's `ci_master` branch) names every variable it passes on. A variable that
is only in Vault or the env file never reaches the containers: ask IT to add a line
for it under `x-app-environment` as well, for example
`EXTRACTION_INLINE_PDF: "${EXTRACTION_INLINE_PDF:-true}"`.

| Variable | Set to | Why |
| --- | --- | --- |
| `EXTRACTION_INLINE_PDF` | `true` (now the default) | Faster extraction: the median went from 8.1 s to 4.8 s on 28 documents with the same accuracy. Inline PDFs (up to 20 MB) are now on by default; leave unset or set to `true`. After the deploy, process one sample PDF; to opt out back to the Files API, set it to `false` and run `COI_IMAGE_TAG=$(git rev-parse --short HEAD) dc up -d --no-build web worker` (`restart` keeps the old environment). |
| `FMCSA_SOCRATA_APP_TOKEN` | a Socrata app token, or leave unset | Optional secret for the assistant's FMCSA carrier lookup, read by `web` and `bitrix-bot`. Without it the lookup works with stricter rate limits. |
| `EXTRACTION_DECISION_ROUTING` | leave unset | Optional and off by default. It saves little and uses a beta Google endpoint. |
| `AGENT_ENABLED`, `AGENT_PROVIDER`, `AGENT_MODEL` | `false` until enabled, `openai`, `gpt-6-luna` | Set provider and model together on web and bitrix-bot. Existing explicit values override the defaults. |
| `OPENAI_API_KEY` | secret, supplied separately | Required on web and bitrix-bot when enabled with OpenAI. Keep `GEMINI_API_KEY` for PDF extraction. |
| `AGENT_REASONING_EFFORT` | `low` | OpenAI reasoning level for interactive tool calls. Keep the same value on web and bitrix-bot. |
| `AGENT_OUTPUT_TOKENS` | leave unset (4096) | Per-request cap for reasoning and visible output, between 256 and 65,536. |
| `AGENT_DAILY_TOKENS`, `AGENT_USER_DAILY_TOKENS` | leave unset (2,000,000 and half for OpenAI or Gemini, twice those for Anthropic) | On every service, even when disabled, each budget must cover `AGENT_MAX_REQUESTS * (AGENT_INPUT_TOKENS + AGENT_OUTPUT_TOKENS)`. At default limits this is 224,768 tokens for OpenAI or Gemini and 416,768 for Anthropic. The user limit cannot exceed the deployment budget. |

### Rolling back

Earlier images stay available as `coi-app:<tag>` (`docker image ls coi-app`).
When the release added no migration, start the previous one:

```bash
COI_IMAGE_TAG=<previous tag> dc up -d --no-build
```

When it added a migration, the previous image cannot start against the newer
schema (`migrate` stops at the unknown revision): restore the backup taken
before the deploy as in Backups, ending with the previous tag. Remove old
images now and then with `docker image rm coi-app:<tag>`.

### Backups

PostgreSQL holds everything that must survive: policies, customers, revisions,
audit, users, Gmail draft PDFs, and the encrypted Gmail tokens. Bucket objects
expire within hours and Redis carries only queue messages (job state is in
PostgreSQL), so neither needs a backup.

Dump the database at least daily and before every deploy, then copy the file
off the server and keep several days:

```bash
dc exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > coi-$(date +%F).dump
```

To restore, stop everything that writes, replace the database with an empty
one, restore into it, and start the release that matches the dump:

```bash
dc stop web worker scheduler
dc exec -T postgres sh -c 'dropdb -U "$POSTGRES_USER" --force "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
dc exec -T postgres sh -c 'pg_restore --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < coi.dump
COI_IMAGE_TAG=<tag> dc up -d --no-build
```

On a new server, whose database is still empty, run only `dc up -d postgres`
and the `pg_restore` line, then start the stack.

A disk snapshot taken while PostgreSQL runs is not a reliable database backup.
Dumps contain Gmail tokens that only the same `GMAIL_TOKEN_ENCRYPTION_KEY` can
decrypt; keep the key with the other secrets. Test a restore on another machine
before relying on the backups.

### Moving an existing installation

1. Prepare `.env.production`, reusing the existing installation's
   `GMAIL_TOKEN_ENCRYPTION_KEY`, `TELEMETRY_HASH_SALT`, Google OAuth client,
   `GEMINI_API_KEY`, `BITRIX_WEBHOOK_URL`, `ADMIN_EMAILS`, and
   `AUTO_APPROVED_DOMAINS`. New values would break stored Gmail connections and
   telemetry hash correlation.
2. Stop the old `web`, `worker`, and `scheduler`, so nothing writes to the old
   database and only one scheduler (and one Bitrix sync) ever runs.
3. Dump the old database with a PostgreSQL 18 (or newer) `pg_dump`, for
   example `docker run --rm postgres:18-alpine pg_dump -Fc --no-owner
   --no-privileges "postgresql://<user>:<password>@<host>:<port>/<database>"
   > coi.dump`. A dump restores only into the same or a newer major version;
   the compose file uses 18.
4. Run `dc up -d postgres` and the `pg_restore` line from Backups **before**
   the first full start: otherwise `migrate` creates an empty schema first.
5. Start the stack as in First installation (step 5), which also applies any
   newer migrations, and run steps 6 and 7.
6. Switch DNS. The bucket needs no copy: its files expire within a day, so
   finish open extraction reviews before step 2.

Keep the old installation stopped, not deleted, until the new one has served
real traffic. Never run both at once.

### Upgrading from the PostgreSQL 16 layout

Installations started from an earlier version of this compose file keep
PostgreSQL 16 data in the `coi_postgres_data` volume. PostgreSQL 18 refuses to
start on it, so move the data with a dump before updating the checkout:

1. With the earlier checkout still in place, `dc stop web worker scheduler`
   and take a dump as in Backups; PostgreSQL 16 is still running and writes it.
2. `dc down`, then copy the volume aside and remove it. `docker volume ls`
   shows its full name, which ends in `_coi_postgres_data`:

   ```bash
   docker volume create coi_postgres16_copy
   docker run --rm -v <name>:/from -v coi_postgres16_copy:/to alpine cp -a /from/. /to/
   docker volume rm <name>
   ```

3. Update the checkout, run `dc up -d postgres` and the `pg_restore` line from
   Backups, then start with
   `COI_IMAGE_TAG=$(git rev-parse --short HEAD) dc up -d --build`.
4. Remove `coi_postgres16_copy` once the new installation has run for a while.

### Behind another reverse proxy

Caddy's defaults suit the application. A different proxy or load balancer in
front of `web` must:

- pass the original `Host` (the application accepts only the host of
  `WEB_PUBLIC_ORIGIN`) and `X-Forwarded-For` / `X-Forwarded-Proto`, and appear
  in `WEB_FORWARDED_ALLOW_IPS` (addresses or CIDR ranges; the compose file
  uses `*` because `web` is not published);
- accept request bodies of at least 256 MB (up to 10 PDFs of 25 MB per upload);
- allow read timeouts of several minutes (Bitrix **Sync now** runs a full sync
  within the request);
- not buffer responses under `/agent/`, where assistant replies stream;
- redirect any other host name to the public one (origin checks are exact).

### Running it

- **One scheduler.** Never scale `scheduler`; a second one would run the
  periodic tasks and Bitrix syncs twice.
- **Logs.** `dc logs -f web` (or `worker`, `scheduler`). The compose file
  rotates them at 10 MB, five files per container.
- **Health.** `https://<host>/health/ready` checks the database; watch it from
  an external monitor. It does not cover Redis, the bucket, or the worker: run
  the checker above after changes, and watch `dc ps` for restarts.
- **Retention.** Audit and telemetry records past their retention period are
  removed only when an admin runs the cleanup in **Settings > Retention**; run
  it periodically. Artifacts, draft PDFs, and assistant data are cleaned
  automatically by the scheduler.
- **Secrets.** `.env.production` holds every secret; keep it readable by the
  deploying user only. `.dockerignore` keeps it out of the image.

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
transactions.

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

After the scan the worker reads the PDF once, in a child process
(`policyextract/pdf/sandbox.py`, limits read in `core/platform/pdf_sandbox.py`)
started from the worker's own interpreter with
no application environment: a compressed or crafted PDF cannot hold the worker
past `PDF_SANDBOX_TIMEOUT_SECONDS` (default 60, also its CPU-time limit) or, on
Linux, grow past `PDF_SANDBOX_MAX_MEMORY_MB` (default 1024). A PDF that does is
killed, its job fails with `unsafe_pdf` and the message "This PDF could not be
read safely…", and the upload is rejected like any unreadable PDF. Size worker
memory for `CELERY_WORKER_CONCURRENCY` such children at that limit on top of
the worker processes. Inline development extraction uses the same sandbox.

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
and restore ownership are managed by the hosting and storage operators. The
single-server layout's dump and restore commands are in "Self-hosting on one
server". Test a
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

## Tenancy

The web application runs with a default tenant context as a single-tenant
deployment. Tenant columns and constraints exist in the domain, but they do not
yet establish complete multi-tenant isolation across every legacy path: don't
host a second agency on the same deployment.

## Turning on the in-app assistant

The admin-only assistant is off by default (`AGENT_ENABLED=false`).

1. Run `alembic upgrade head`.
2. Confirm the selected provider's data-processing terms cover customer data in
   chats. Both web and bot use the same assistant settings. For Luna, configure
   `AGENT_PROVIDER=openai`, `AGENT_MODEL=gpt-6-luna`, `AGENT_REASONING_EFFORT=low`
   and the secret `OPENAI_API_KEY`. Keep Gemini configured for extraction.
3. For an authorized paid evaluation, use a synthetic-only shell without
   `DATABASE_URL`, `BITRIX_WEBHOOK_URL`, `GMAIL_*`, `LEAD_FUNNEL_BIGQUERY_*`
   or `GOOGLE_APPLICATION_CREDENTIALS`. Set the assistant variables above,
   `AGENT_ENABLED=true` and `AGENT_EVAL_ALLOW_LIVE=1` for this run only.
   Run `python scripts/run_agent_evaluation.py --save-answers` and review the
   synthetic answers marked `judge`. Without live opt-in the script only
   validates the scenarios.
4. Enable `AGENT_ENABLED=true` on web and any active bot. Recreate the affected
   containers with the new environment. Set retention overrides on the cleanup
   worker too. Check that web replies stream through the proxy and that a linked
   test account receives replies in Bitrix. Start a new web chat after a model
   or history format change. Existing transcripts stay readable subject to access
   and retention. Bitrix automatically starts a fresh session on the next message.
5. To disable, turn off `BITRIX_BOT_ENABLED` on the bot and `AGENT_ENABLED` on
   both services, then restart them. Keep the tables. To switch back, restore
   the previous provider, model and matching key together.

The OpenAI client uses `api.openai.com/v1/responses` with `store=false` and
counts input via `/v1/responses/input_tokens` before each request. Allow both
paths. The application replays complete local turns. OpenAI cache reads and
writes are included in input tokens and count once towards quota. The run's
`manifest.usage` records both counts and Luna's estimated standard-tier USD cost
from reported usage. See [Luna pricing](https://developers.openai.com/api/docs/models/gpt-6-luna).
For authentication failures check the key and model access on the affected
service. Rate limits and transient outages get at most one retry before output
or tool activity starts.

### Bitrix confirmations and carrier lookup

Keep the bot and web service on the same schema. The bot tracks confirmation
cards in `bitrix_bot_cards` so it can remove obsolete buttons. Only the requester
can confirm a card in its original chat. If a Bitrix comment has an unknown
outcome, check the deal timeline before trying again. The client retries a
comment only when Bitrix explicitly rejects the attempt for a rate limit.

The assistant can query FMCSA public data by USDOT number, MC number or
company name. Check the source dates and any missing datasets before using
a result. A filing alone does not establish current coverage. The optional
`FMCSA_SOCRATA_APP_TOKEN` is described in [Configuration](CONFIGURATION.md).

### Local Bitrix bot

Use a separate hidden bot with its own webhook, token and bot ID. Two
processes using one bot ID compete for its events. Copy `.env.devbot.example`
to `.env.devbot` and follow its registration instructions. Keep
`BITRIX_BOT_SUMMARY_HOUR=-1` to disable morning posts. A live CRM webhook
allows real reads and confirmed writes even from the development bot.

Start the local web app and bot in separate terminals using the same local
database. Link the bot from the Bitrix chat page in a private conversation.

```bash
python -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080 --env-file .env.devbot
python scripts/run_bitrix_bot.py --env-file .env.devbot
```

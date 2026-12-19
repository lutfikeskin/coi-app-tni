# Configuration reference

This page lists the environment variables the application reads, what each
one controls, and which service processes need it. Process
topology, health checks, and backups are covered in
[`OPERATIONS.md`](OPERATIONS.md); security controls are in
[`SECURITY.md`](SECURITY.md).

Keep every value marked **secret** in the host's secret store, never in
source control, images, or logs.

## Service processes

The application runs as up to four process roles from the same code and image:

| Role | Command | Purpose |
|---|---|---|
| `web` | `uvicorn web.app:app --host 0.0.0.0 --port 8080 --workers 2 --proxy-headers --forwarded-allow-ips=<proxy IPs> --log-config deploy/uvicorn-logging.json` | HTTP application |
| `worker` | `celery -A worker.celery_app worker --loglevel=INFO --concurrency 2` | Background extraction and report jobs |
| `scheduler` | `celery -A worker.celery_app beat --loglevel=INFO` | Periodic maintenance; run **exactly one** |
| `bitrix-bot` | `python -m worker.bitrix_bot` | Optional Bitrix chat bot ([below](#bitrix-chat-bot)); run **exactly one** |

Before starting any role, run `python -m core.platform.production` to
validate configuration (no network calls). Before starting a new `web`
release, run `python -m alembic upgrade head` once against the database.

Unless a row says otherwise, give all roles the same environment.

## Required in production

| Variable | Roles | Description |
|---|---|---|
| `APP_ENV` | all | `production`, `development`, or `test`. `production` enables the strict checks below and disables development-only features. |
| `SERVICE_ROLE` | all | `web`, `worker`, `scheduler`, or `bitrix-bot`. Must match the process being started. |
| `DATABASE_URL` | all | **Secret.** PostgreSQL SQLAlchemy URL, e.g. `postgresql+psycopg2://user:pass@host:5432/coi_app?sslmode=require`. Production refuses SQLite and requires `sslmode=require`, `verify-ca`, or `verify-full` unless the host ends in `.internal` (a private-network name; Railway's end in `.railway.internal`) or `ALLOW_PLAINTEXT_PRIVATE_NETWORK=1` is set. |
| `REDIS_URL` | all | **Secret.** Celery broker and rate-limit store. Production requires `rediss://` (TLS, certificate verification on) with the same private-network exception as `DATABASE_URL`. |
| `ALLOW_PLAINTEXT_PRIVATE_NETWORK` | all | Optional, exactly `1`. Lets `DATABASE_URL`, `REDIS_URL`, and `WEB_S3_ENDPOINT_URL` skip the TLS requirement for hosts outside `*.internal`. Use only when the transport is independently isolated (one Docker network on one host, VPC peering, sidecar tunnel). Prefer `*.internal` aliases, which need no override. |
| `WEB_S3_BUCKET` | all | Private S3-compatible bucket for uploaded PDFs and generated artifacts (MinIO works). |
| `WEB_PUBLIC_ORIGIN` | web, bitrix-bot | Public HTTPS origin users open, e.g. `https://coi.example.com`. No path. Used for CSRF/origin checks, and by the bot to point people who are not linked yet to the Bitrix chat page. Bot answers never link into the app. |
| `WEB_FORWARDED_ALLOW_IPS` | web | Comma-separated IPs or CIDR ranges of the reverse proxy / load balancer in front of the app. Forwarded headers are trusted only from these. Use `*` only when the app is reachable exclusively through that proxy, for example when its port is not published outside a Docker network. |
| `GOOGLE_OAUTH_CLIENT_ID` | web | Google OAuth client ID. Production login is Google sign-in only. |
| `GOOGLE_OAUTH_CLIENT_SECRET` | web | **Secret.** Google OAuth client secret. |
| `GOOGLE_OAUTH_REDIRECT_URI` | web | `https://<public origin>/auth/callback`. Must be registered in Google Cloud. |
| `ADMIN_EMAILS` | web | Comma-separated Google account emails that become administrators on sign-in. |
| `GEMINI_API_KEY` | web, worker | **Secret.** Google Gemini API key used for PDF extraction. Workers need it because extraction runs there. |
| `ANTHROPIC_API_KEY` | web | **Secret.** Anthropic API key for the assistant when `AGENT_PROVIDER=anthropic`. Not used by extraction. |
| `TELEMETRY_HASH_SALT` | all | **Secret.** Random value of at least 32 characters used as the HMAC-SHA256 key for the pseudonymous policy-number, VIN, name, and address hashes in telemetry and audit metadata. Production startup fails when it is missing or shorter than 32 characters. Use the same value on every role so hashes correlate. |
| `MALWARE_SCANNER_URL` | web, worker | `tcp://host:3310` of a clamd service. Every uploaded PDF is streamed to it (INSTREAM) before it leaves quarantine; `FOUND` rejects the upload and an unreachable or ambiguous scanner fails closed. Required in production unless `MALWARE_SCAN_ACCEPT_ALLOW_ALL=1` (see [Upload malware scanning](#upload-malware-scanning)). |

`APP_PASSWORD` must be **empty** in production; local password login is
rejected there.

## Object storage

| Variable | Default | Description |
|---|---|---|
| `WEB_S3_ENDPOINT_URL` | AWS | Endpoint for non-AWS storage (MinIO, Ceph, etc.). Must be HTTPS in production, without credentials in the URL; HTTP is accepted only for a `*.internal` host or with `ALLOW_PLAINTEXT_PRIVATE_NETWORK=1`. |
| `WEB_S3_ACCESS_KEY` / `WEB_S3_SECRET_KEY` | empty | **Secret.** Set both or neither. Neither means the standard AWS credential chain (instance role, etc.). |
| `WEB_S3_REGION` | `us-east-1` | Bucket region. |
| `WEB_S3_PREFIX` | `artifacts` | Key prefix inside the bucket. |

The bucket must be private. Bucket encryption, versioning, and backup are the
host's responsibility.

## Upload malware scanning

| Variable | Default | Description |
|---|---|---|
| `MALWARE_SCANNER_URL` | empty | `tcp://host:3310` of a clamd service (see the required table). Development and test use the allow-all scanner when it is empty. |
| `MALWARE_SCANNER_TIMEOUT_SECONDS` | `30` | Connect and reply timeout per scan. A timeout fails closed: the job ends with `malware_scan_unavailable` and the upload is rejected. |
| `MALWARE_SCAN_ACCEPT_ALLOW_ALL` | empty | Exactly `1` records the explicit decision to run production **without** a scanner; uploads are then promoted unscanned. Production startup fails when neither this nor `MALWARE_SCANNER_URL` is set. |

## Gmail drafts (Create COI)

Optional. Without these, the Gmail connect and draft actions are unavailable
and everything else works.

| Variable | Roles | Description |
|---|---|---|
| `GMAIL_OAUTH_REDIRECT_URI` | web | `https://<public origin>/gmail/callback`. Must be registered in Google Cloud. Uses the same client ID/secret as login. |
| `GMAIL_TOKEN_ENCRYPTION_KEY` | web | **Secret.** Fernet key that encrypts stored Gmail refresh tokens. Generate once per environment (command below). Changing or losing it invalidates all stored Gmail connections; users must reconnect. |

Generate the Fernet key:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### Google Cloud setup

In the Google Cloud project that owns the OAuth client:

1. **Enable the Gmail API** (APIs & Services → Library → Gmail API). Adding
   the scope does not enable the API.
2. **Data access / scopes:** `openid`, `email`, `profile`, and
   `https://www.googleapis.com/auth/gmail.compose`.
3. **Audience:** choose *Internal* when all users are in the organization's
   Google Workspace; no Google verification is needed. With *External*,
   `gmail.compose` is a restricted scope: publishing requires Google
   verification, and in *Testing* mode only listed test users can connect and
   their refresh tokens expire after 7 days.
4. **Branding:** add the public domain under *Authorized domains*.
5. **Client:** type *Web application*. Add both redirect URIs exactly as
   configured above:
   - `https://<public origin>/auth/callback`
   - `https://<public origin>/gmail/callback`

## Web behavior (optional)

| Variable | Default | Description |
|---|---|---|
| `WEB_ALLOWED_HOSTS` | host of `WEB_PUBLIC_ORIGIN` | Comma-separated `Host` headers accepted. |
| `WEB_UVICORN_WORKERS` | `2` | Uvicorn worker processes (read by `scripts/start.sh`). |
| `PORT` | `8080` | Listen port (read by `scripts/start.sh`). |
| `WEB_SESSION_ABSOLUTE_HOURS` | `8` | Maximum session lifetime (max 168). |
| `WEB_SESSION_IDLE_MINUTES` | `60` | Idle timeout (max 1440). |
| `WEB_RECENT_AUTH_MINUTES` | `15` | How long a sign-in counts as recent (max 120). Settings actions that change user access, reset usage, or purge retained data send an older session through sign-in again. Enable "Session age claims" in Google Auth Platform so Google reports the real sign-in time; without it a signed-in Google account passes the step-up (see [`SECURITY.md`](SECURITY.md#authentication-and-sessions)). |
| `WEB_MUTATION_RATE_LIMIT` | `60` | Write requests allowed per user per minute. Shared across web workers only when `REDIS_URL` is set. |
| `WEB_AUTH_RATE_LIMIT` | `20` | Anonymous `GET /auth/login` and `/auth/callback` requests allowed per client address per minute. Each sign-in start writes a row, so this bounds that table alongside the scheduled purge. |
| `WEB_REQUIRE_GOOGLE_AUTH_TIME` | `false` | When `true`, a Google sign-in that does not report `auth_time` is never treated as recent: the session starts outside the recent-auth window, and a step-up re-sign-in without the claim is refused. Turn on after enabling "Session age claims" for the OAuth app. |
| `WEB_EXTRACTION_UPLOAD_MAX_BYTES` | 25 MiB | Maximum upload size per PDF (max 100 MiB). |
| `WEB_MAX_REQUEST_BYTES` | 1 MiB | Maximum body size for every other request (forms, JSON). Larger bodies are refused before they are read (max 100 MiB). |
| `WEB_REPORT_SYNC_ROW_LIMIT` | `500` | Reports larger than this run as background jobs. |
| `WEB_REPORT_SYNC_BYTE_LIMIT` | `5000000` | Same, by output size. |
| `WEB_ASSET_VERSION` | `dev` | Cache-busting token for static files; set to the release/commit ID on each deploy. Railway fills it from `RAILWAY_GIT_COMMIT_SHA` when unset; every other host must set it. |
| `WEB_NOTIFICATION_POLL_SECONDS` | `120` | How often an open, visible tab refreshes the notification bell (30 to 3600). |
| `AUTO_APPROVED_DOMAINS` | empty | Comma-separated email domains whose users are approved automatically on first sign-in. Others wait for admin approval. |
| `VIN_DECODE_ENABLED` | `true` | Look up vehicle model and body class through the public NHTSA vPIC API when extraction leaves them blank. This sends full VINs to NHTSA (see [`SECURITY.md`](SECURITY.md#jobs-and-external-providers)). Set to `false` to keep VINs in-house; missing models then stay blank. |

## Background jobs

| Variable | Default | Description |
|---|---|---|
| `WEB_EXTRACTION_JOBS_CELERY` | off | `true` sends PDF extraction to the worker. Required for extraction in production. |
| `WEB_REPORT_JOBS_CELERY` | off | `true` sends large reports to the worker. |
| `CELERY_WORKER_CONCURRENCY` | `2` | Worker concurrency (read by `scripts/start.sh`). |
| `CELERY_TASK_SOFT_TIME_LIMIT` | `600` | Worker: seconds before a running task is interrupted. |
| `CELERY_TASK_TIME_LIMIT` | `660` | Worker: seconds before a running task is killed; at least the soft limit plus 60. It must stay below the 900-second job lease, or the worker refuses to start. |
| `CELERY_MAX_TASKS_PER_CHILD` | `100` | Worker: tasks a worker process runs before it is replaced. |
| `WEB_JOB_RECONCILE_INTERVAL_SECONDS` | `120` | Scheduler: how often stale jobs are reclaimed. |
| `WEB_JOB_CLEANUP_INTERVAL_SECONDS` | `300` | Scheduler: how often expired artifacts are deleted. |
| `WEB_JOB_REPUBLISH_AFTER_SECONDS` | `300` | Age after which an undelivered job is republished. |
| `EXTRACTION_DAILY_BUDGET` | `2.5` | Daily Gemini spend limit (USD, estimated from recorded usage). Extraction stops for the day (US Eastern) once reached. |
| `GEMINI_REQUEST_TIMEOUT_SECONDS` | `120` | Deadline for one Gemini request (1 to 600). Keep it below `CELERY_TASK_SOFT_TIME_LIMIT`. Read by web and worker. |
| `EXTRACTION_INLINE_PDF` | `false` | Send PDFs up to 20 MB inside Gemini requests instead of uploading and deleting a remote file. Read by web and worker. |
| `EXTRACTION_DECISION_ROUTING` | `false` | Classify with the Decisions API (`gemini-decision-2`, `v1beta`) first; the routing model answers when it is unsure or fails. Read by web and worker. |
| `EXTRACTION_MAX_OUTSTANDING_JOBS_PER_USER` | `25` | Queued or running extraction jobs one user may have at once; further uploads are refused until some finish. |
| `PDF_SANDBOX_TIMEOUT_SECONDS` | `60` | Deadline (5 to 300) for reading one uploaded PDF (structure check, page text and sizes) in its own child process; also the child's CPU-time limit. A PDF that runs past it fails its job with `unsafe_pdf`. Keep it well below `CELERY_TASK_SOFT_TIME_LIMIT`. Read by the worker, and by web in inline development mode. |
| `PDF_SANDBOX_MAX_MEMORY_MB` | `1024` | Address-space limit (256 to 16384 MiB) for that child process. Enforced on Linux only (macOS ignores it, Windows has no such limit); the deadline applies everywhere. |
| `EXTRACTION_CACHE_TTL_HOURS` | `24` | How long a local extraction result stays reusable in `EXTRACTION_CACHE_DIR`. |
| `WEB_REPORT_JOBS_DISPATCH` | inline | Set to `celery` on the **worker** role. The web role derives it from the two flags above, but the periodic `jobs.reconcile` task, which the scheduler sends and a worker runs, reads this variable directly; without it, recovered jobs run inline inside that worker task instead of being published as separate tasks. The scheduler does not read it. |

`WEB_EXTRACTION_JOBS_INLINE` and `WEB_REPORT_JOBS_INLINE` are development-only
and ignored in production.

## Retention and logging

| Variable | Default | Description |
|---|---|---|
| `AUDIT_RETENTION_DAYS` | `365` | Audit log retention. Older events are deleted only when an admin runs the cleanup in Settings > Retention. |
| `EVENT_RETENTION_DAYS` | `90` | Telemetry event retention (`APP_EVENT_RETENTION_DAYS` is an older alias). Removed the same way, from Settings > Retention; nothing deletes them on a schedule. |
| `COI_DRAFT_PDF_RETENTION_DAYS` | `30` | Days a PDF attached to a Gmail draft operation is kept. The scheduler's `jobs.cleanup_artifacts` task clears expired PDFs every cleanup interval. |
| `COI_DRAFT_OPERATION_RETENTION_DAYS` | `365` | Days a Gmail draft operation record is kept before the same task deletes it. |
| `APP_LOG_DIR` | system temp | Directory for rotating `app.log` (10 MB, 10 days). When `SERVICE_ROLE` is set (web, worker, scheduler), console logs below WARNING go to stdout and WARNING and above to stderr. Scripts without `SERVICE_ROLE` log only to stderr so their stdout stays machine-readable. |
| `EXTRACTION_CACHE_DIR` | system temp | Disposable local extraction cache. |

## Database tuning

| Variable | Default | Description |
|---|---|---|
| `DB_POOL_SIZE` | `5` | SQLAlchemy connection pool size per process. |
| `DB_MAX_OVERFLOW` | `10` | Extra connections allowed above the pool. |

Size PostgreSQL `max_connections` for
`(pool + overflow) × processes` across all web workers and Celery workers.

## Integrations

| Variable | Default | Description |
|---|---|---|
| `BITRIX_WEBHOOK_URL` | empty | **Secret.** Bitrix24 inbound webhook URL. Empty disables Bitrix sync. The webhook needs the `crm` scope, plus `user_basic` (or `user`) to show sales manager and agent names. Web reads it for Sync now and the Bitrix pages; the worker needs it too, because it runs the scheduled syncs (without it they do nothing). |
| `BITRIX_CHANGED_SYNC_MINUTES` | `60` | Scheduler: how often the worker runs a changed-only Bitrix sync (deals changed in Bitrix since the last sync, plus policies saved here since then without a deal). A reviewed or manual policy save also queues one about a minute later. |
| `BITRIX_FULL_SYNC_HOUR` | `3` | Scheduler: the US Eastern hour (0 to 23; runs at minute 15) of the nightly full Bitrix sync, which also rebuilds the deal index. It replaced `BITRIX_FULL_SYNC_HOUR_UTC`; a production scheduler with that old variable set refuses to start, so the schedule cannot move unnoticed. |
| `BITRIX_SYNC_INTERVAL_HOURS` | `6` | Recorded on each sync run; no other effect. A run still marked running after 30 minutes is treated as crashed and closed. |
| `LEAD_FUNNEL_BIGQUERY_PROJECT` | empty | Google Cloud project holding the BigQuery copies of the intake and sales sheets (`lead-funnel-tni`). Empty: the daily summary shows Bitrix only and says the sheets are not connected. Read by `web` and `bitrix-bot`. |
| `LEAD_FUNNEL_BIGQUERY_DATASET` | `lead_funnel` | Dataset with the views `v_intakes_clean` and `v_sales_clean`. |
| `LEAD_FUNNEL_BIGQUERY_LOCATION` | `EU` | The dataset's location. |
| `LEAD_FUNNEL_BIGQUERY_CREDENTIALS_JSON` | empty | **Secret.** The whole JSON text of a service account key, or of a person's own Google login: the `application_default_credentials.json` that `gcloud auth application-default login` writes (on Windows in `%APPDATA%\gcloud`). The account needs BigQuery Data Viewer on the dataset and BigQuery Job User on the project, and no Google Drive access, because the summary reads the native copies, not the sheets. A person's login stops working when it is revoked (`gcloud auth application-default revoke`) or the account is suspended, and it carries that person's whole Google Cloud access, not only this dataset. Other kinds of credential file are refused. Empty: Google's application default credentials (local development after `gcloud auth application-default login`). |
| `COI_HOLDERS_PATH` | empty | Optional path to a private certificate-holder library file merged with the `coi_holders` table. Holders normally live in the table only. |
| `FMCSA_SOCRATA_APP_TOKEN` | empty | **Secret (optional).** Socrata app token for FMCSA open-data queries (`data.transportation.gov`, used by the assistant's `fmcsa_carrier` tool). Empty still works unauthenticated with stricter Socrata rate limits. Read by `web` and `bitrix-bot`. |

## In-app assistant

Off by default. Activation steps: [Turning on the in-app assistant](OPERATIONS.md#turning-on-the-in-app-assistant).

| Variable | Default | Description |
|---|---|---|
| `AGENT_ENABLED` | `false` | Turns the admin-only assistant on. Production startup then requires `AGENT_MODEL` and the provider's API key (`GEMINI_API_KEY` or `ANTHROPIC_API_KEY`) on the web service. Setting it back to `false` takes effect when the web service restarts (some hosts restart it on a variable change; with docker compose, run `up -d`); running replies then stop. |
| `AGENT_PROVIDER` | `gemini` | Model provider for the assistant: `gemini` or `anthropic`. |
| `AGENT_MODEL` | empty | Model name for the assistant, e.g. `gemini-3.1-flash-lite` (`AGENT_PROVIDER=gemini`) or `claude-haiku-5-5` (`AGENT_PROVIDER=anthropic`). Changing it starts new conversations. |
| `AGENT_MAX_REQUESTS`, `AGENT_MAX_TOOL_CALLS`, `AGENT_DEADLINE_SECONDS`, `AGENT_REQUEST_SECONDS`, `AGENT_INPUT_TOKENS`, `AGENT_OUTPUT_TOKENS` | 8, 12, 120, 30, 24000 (48000 with `anthropic`), 2048 | Per-reply limits. Values outside the validated bounds fail startup. |
| `AGENT_DAILY_TOKENS`, `AGENT_TENANT_CONCURRENCY`, `AGENT_TURNS_PER_MINUTE`, `AGENT_HISTORY_TURNS` | 2000000 (4000000 with `anthropic`), 4, 6, 12 | Deployment token budget, concurrent replies, per-user message rate and replayed turns. |
| `AGENT_USER_DAILY_TOKENS` | half of `AGENT_DAILY_TOKENS` | Tokens one user may use per US Eastern day (charged, plus the reservation of a running reply), so no single account can use up the deployment budget. Must be between one reply's reservation (`AGENT_MAX_REQUESTS` × (`AGENT_INPUT_TOKENS` + `AGENT_OUTPUT_TOKENS`), 208,384 by default and 400,384 with `anthropic`, whose default `AGENT_INPUT_TOKENS` is doubled; a value set for another provider can be too small after a switch) and `AGENT_DAILY_TOKENS`; the default is never below one reservation. |
| `AGENT_CONTENT_DAYS`, `AGENT_METADATA_DAYS` | 30, 180 | Retention for message text and for run metadata. |

## Deployment-only settings

These values configure the self-hosted Compose release and are not application
settings. Keep them in the host's root-owned `.env.production` or in protected
deployment configuration. The GitLab job supplies `COI_APP_IMAGE` itself.

| Variable | Default | Description |
|---|---|---|
| `COI_APP_IMAGE` | required by Compose | Full application image reference ending in `@sha256:<digest>`. Tags such as `latest` or `main` are deliberately rejected by the deployment helper. |
| `COI_PUBLIC_HOSTNAME` | required by Caddy | Hostname only, without scheme or path. It must match the host in `WEB_PUBLIC_ORIGIN`. |
| `COI_APP_ENV_FILE` | `../.env.production` | Absolute or Compose-relative path to the runtime environment file. The release helper sets the absolute production path. |
| `CADDY_IMAGE`, `POSTGRES_IMAGE`, `REDIS_IMAGE`, `MINIO_IMAGE`, `MINIO_MC_IMAGE`, `CLAMAV_IMAGE` | versions in the Compose file | Override with reviewed digest-pinned third-party images. Update these independently from the application release. |

The deploy job also reads `SSH_DNS_NAME` and the SSH key from Vault. Optional
protected variables `DEPLOY_USER`, `DEPLOY_ROOT`, and `DEPLOY_WAIT_SECONDS`
default to `root`, `/opt/coi-app-tni`, and `300` respectively.

## Bitrix chat bot

Optional. The `bitrix-bot` role answers staff in Bitrix24 chat with the
in-app assistant.
Give it the same environment as `web`, including the `AGENT_*` variables, the
provider's API key and `BITRIX_WEBHOOK_URL` (the CRM tools use it), plus the
variables below. Run exactly one instance.

The bot offers a Create report button only when `WEB_REPORT_JOBS_CELERY=true`
is set on it as on `web`, so a pressed report runs on the worker and never
inside the bot process. Without it, reports are confirmed in TNI Ops.

| Variable | Default | Description |
|---|---|---|
| `BITRIX_BOT_ENABLED` | `false` | `true` lets the bot process read and answer messages. With `false` it starts and waits without polling, so this is the off switch. When `true`, production startup also requires `AGENT_ENABLED=true` and the provider's API key. |
| `BITRIX_BOT_WEBHOOK_URL` | empty | **Secret.** The bot's own Bitrix inbound webhook, scope `imbot` only, created without an expiry date. Separate from `BITRIX_WEBHOOK_URL`. Must be HTTPS. Bot role only. |
| `BITRIX_BOT_TOKEN` | empty | **Secret.** At most 40 characters, chosen when the bot was registered (`scripts/register_bitrix_bot.py`). Bot role only. |
| `BITRIX_BOT_ID` | empty | The id printed at registration. Also set it on `web`: the Bitrix chat page offers account linking only when it is set. |
| `BITRIX_BOT_POLL_SECONDS` | `5` | Seconds between polls when the queue is empty (2 to 30). |
| `BITRIX_BOT_IDLE_HOURS` | `8` | A Bitrix chat starts a new assistant conversation after this many quiet hours (1 to 72). |
| `BITRIX_BOT_SUMMARY_HOUR` | `8` | The US Eastern hour (0 to 23) of the weekday morning daily summary, sent in private chats to the people an admin chose on the Bitrix chat page. `-1` turns the post off; `/summary` still works. Admins can also turn it off and on without a deploy, on the Bitrix chat page. Set it on `web` too, so the page shows the hour. Intakes and sales need the `LEAD_FUNNEL_BIGQUERY_*` settings on the bot. |

## Development only

Not used in production: `APP_PASSWORD`, `WEB_LOCAL_ADMIN_EMAIL`,
`SQLITE_DB_PATH`, `WEB_ARTIFACT_DIR`, `WEB_*_JOBS_INLINE`,
`EXTRACTION_PRIVATE_ACCURACY_ROOT`, and the `ACCURACY_*` evaluation
variables (`ACCURACY_MAX_CASE_COST_USD`, default `0.05`, is the per-case
reserve the live runner holds back so `ACCURACY_MAX_PROVIDER_COST_USD` is
never overspent by a case). `RAILWAY_GIT_COMMIT_SHA` is set automatically on
Railway only; use `WEB_ASSET_VERSION` elsewhere.

## Minimal production example

For the single-server compose layout, start from
[`deploy/env.production.example`](../deploy/env.production.example), which also
holds the `POSTGRES_*` values and the `COI_PUBLIC_HOST` the containers need. For any
other host, the application itself needs only the values below.

```dotenv
APP_ENV=production
SERVICE_ROLE=web            # worker / scheduler for the other processes
DATABASE_URL=postgresql+psycopg2://coi_app:***@db.example.net:5432/coi_app?sslmode=verify-full
REDIS_URL=rediss://default:***@redis.example.net:6380/0
# Hosts named *.internal may use plaintext postgresql://, redis:// and
# http:// storage endpoints without ALLOW_PLAINTEXT_PRIVATE_NETWORK.
WEB_S3_BUCKET=coi-artifacts
WEB_S3_ENDPOINT_URL=https://minio.internal
WEB_S3_ACCESS_KEY=***
WEB_S3_SECRET_KEY=***
WEB_PUBLIC_ORIGIN=https://coi.example.com
COI_PUBLIC_HOSTNAME=coi.example.com        # self-hosted Caddy only
WEB_FORWARDED_ALLOW_IPS=10.0.0.10
WEB_ASSET_VERSION=2026-09-23
WEB_EXTRACTION_JOBS_CELERY=true
WEB_REPORT_JOBS_CELERY=true
WEB_REPORT_JOBS_DISPATCH=celery   # worker role
GOOGLE_OAUTH_CLIENT_ID=***.apps.googleusercontent.com
GOOGLE_OAUTH_CLIENT_SECRET=***
GOOGLE_OAUTH_REDIRECT_URI=https://coi.example.com/auth/callback
GMAIL_OAUTH_REDIRECT_URI=https://coi.example.com/gmail/callback
GMAIL_TOKEN_ENCRYPTION_KEY=***
ADMIN_EMAILS=admin@example.com
GEMINI_API_KEY=***
TELEMETRY_HASH_SALT=***                 # 32+ random characters
MALWARE_SCANNER_URL=tcp://clamd.internal:3310
```

After configuration, verify from the target environment with
`python scripts/check_operational_dependencies.py` (read-only checks of
PostgreSQL, Redis, and the bucket).

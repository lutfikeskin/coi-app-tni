# Clean up dead code and fix features that do not do their job

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds. It is maintained in accordance with `docs/execplans/PLANS.md` (read that file first; it defines what an ExecPlan must contain).

## Purpose / Big Picture

The application (FastAPI + Jinja + HTMX on `main`, deployed on Railway) carries leftovers from the retired Streamlit prototype and from a one-time SQLite-to-PostgreSQL migration. It also has a few features that look like they work but do not in production. After this plan:

- An administrator no longer sees a Settings "Backup" button that fails on production.
- Bitrix premium preview → apply works every time. Today it fails intermittently with "This list is stale. Fetch again." because the web service runs two processes and the preview lives in only one of them.
- Sensitive admin actions ask for a fresh sign-in when the last sign-in is older than `WEB_RECENT_AUTH_MINUTES`, as the documentation already promises.
- COI PDFs stored for Gmail drafts are deleted after their recorded expiry instead of accumulating forever.
- PDF extraction stops creating a Gemini context cache it never reuses (one fewer API call and less storage cost per upload), and stops writing a broken "variant tracker" file.
- Railway logs show normal INFO lines as info rather than as errors.
- Roughly 30 dead modules, routes, scripts and tests are gone, and the docs no longer describe tooling that cannot run.

Each milestone ships as its own pull request into `main` and is independently verifiable.

## Progress

- [x] (2026-09-24) Audit completed and findings verified by tracing call sites, reading Railway logs (read-only) and checking CI/docs dependencies. See Surprises & Discoveries.
- [x] (2026-09-24) Milestone 0 decisions: owner approved backup removal and the telemetry salt.
- [x] (2026-09-25) Milestone 0 read-only checks, run by the owner on production PostgreSQL: `policy_history` has 2712 rows, so the legacy history read path in `core/application/policy_query.py` and `policy_history_mapping.py` STAYS. Policy terms without a revision: 0, so `scripts/backfill_policy_revisions.py` can be removed in Milestone 4 (keep the `policy_revision_backfill` module that tests use).
- [ ] Worker `CELERY_WORKER_CONCURRENCY` value still unconfirmed (low priority).
- [ ] Milestone 1 (completed: `TELEMETRY_HASH_SALT` set on Railway `web` 2026-09-24; remaining: the owner copies the same value to `worker`, because the agent's permission policy blocked writing a secret there).
- [x] (2026-09-24) Milestone 2 implemented on branch `fix/admin-features-in-production`: 2a Redis preview store, 2b backup removed, 2c recent sign-in on admin POSTs, 2d auto-sync flag removed, 2e draft PDF purge scheduled, 2f sign-in page icon. 1677 non-browser tests and 18 admin/auth/nav/a11y browser tests passed.
- [ ] Milestone 2 production check after merge: Bitrix preview → apply 10 times in a row; the cleanup payload shows `coi_draft_pdfs_cleared`.
- [x] (2026-09-24) Milestone 3 implemented on branch `chore/extraction-cache-and-logging`, PR #76: variant tracker removed, Gemini context caching removed (system instruction kept on every request), log streams split by level for loguru/Celery/Uvicorn. 1681 non-browser tests and 17 Process Policies browser tests passed; real uvicorn and Celery CLI runs confirmed the stream split.
- [x] (2026-09-25) Milestone 3 live accuracy check, owner-approved, private tier (the sanitized tier has 0 fixtures), 3 documents on main vs PR #76 in clean worktrees: identical accuracy (81/82 fields, 35/35 critical scalars, 0 critical errors); estimated cost $0.0369 -> $0.0275. It exposed a stdout regression in CLI scripts, fixed in `eec49cb` (split only when SERVICE_ROLE is set).
- [x] (2026-09-25) PR #76 merged; the owner waived the Railway log check.
- [x] (2026-09-25) Milestone 4 merged as PR #77 (`cf0f3cb`, about 5,100 lines removed). Codex's one finding, a DEVELOPMENT.md row pointing at a deleted test file, was fixed before merge. 1641 non-browser tests and all 86 browser tests passed; the PostgreSQL suites run in CI.
- [x] (2026-09-25) Milestone 5 merged as PR #79 (`ab04d5d`): `require_capability(None, ...)` now raises. The measure-first step was skipped after static proof (see Decision Log). 1646 non-browser tests and 5 admin/auth browser tests passed.
- [x] (2026-09-25) Milestone 6 folded into PR #77: pytest and pytest-mock moved to requirements-dev.txt, CI test jobs install it, and the lock has no version changes.

## Surprises & Discoveries

- Observation: the web service runs two uvicorn processes, so any state kept in process memory between two requests is unreliable.
  Evidence: Railway web deploy logs show `Started server process [4]` and `Started server process [5]` for each deployment. `scripts/railway-start.sh` defaults `WEB_UVICORN_WORKERS` to 2, and Railway does not set it. Two stores are affected: `core/application/bitrix_preview_store.py` ("Process-local") and `core/application/prepared_backup_store.py` ("Process-local"). The rate limiter is fine because it uses Redis (`web/security/rate_limit.py`).

- Observation: the Settings backup cannot work on PostgreSQL.
  Evidence: `core/backup_bundle.py:139` raises `Database file not found` unless a local SQLite file `insurance_data.db` exists. `core/application/backup_service.py:38` writes to `.cache/backups`, but the container user cannot create `.cache` under `/app` (see the next item).

- Observation: the container cannot write under `/app/.cache`.
  Evidence: worker logs repeat `VARIANT TRACKER: failed to initialize db file: [Errno 13] Permission denied: '.cache'`. The `Dockerfile` creates `/app` as root (`WORKDIR`) and only chowns `/app/logs` and the copied files.

- Observation: the variant tracker records nothing useful anywhere.
  Evidence: `modules/extraction/pipeline.py:939` reads `carrier_name` from the classification result, which never contains it, so every document is tagged `new_carrier / unknown`. A local `.cache/layout_variants.json` holds 78 candidates, all `unknown`. `promote_to_known` has no callers, so no variant can ever become "known". `variant_status` is read only by `scripts/list_variants.py`.

- Observation: the Gemini context cache is created but not reused.
  Evidence: on the common path, where the user selects the product type, there is one `generateContent` call per extraction. Logs show `User-selected policy type: commercial_auto; classifier skipped`, then a single `coi_summary` call. `_should_attempt_cache` (`modules/extraction/pipeline.py:950`) uses a 1200-character text threshold, which is unrelated to Gemini's 1024-token minimum; 1-page documents then fail with `Cached content is too small`. Reuse across runs is also dead: `save_cache_metadata` passes a `datetime` (`google.genai.types.CachedContent.expire_time` is `datetime | None`) into `json.dump`, and the resulting `TypeError` is swallowed at DEBUG level (`modules/extraction/extraction_local_cache.py:124`).

- Observation: all application logs go to stderr, so Railway labels every line as `error`.
  Evidence: `core/logger.py` adds its loguru sink on `sys.stderr`. Celery and uvicorn also log to stderr. Every Railway log entry, including `Application startup complete.`, carries `severity: error`.

- Observation: `TELEMETRY_HASH_SALT` is not set on Railway.
  Evidence: the web and worker variable lists do not contain it. Without it, `core/telemetry.py:66` `private_hash` stores 8-character unsalted SHA-256 prefixes of policy numbers, VINs, names and addresses, and guessable values like policy numbers can be recovered from those hashes by brute force.

- Observation: `WEB_RECENT_AUTH_MINUTES` is parsed and documented but never enforced.
  Evidence: `web/settings.py:150` parses it and `recent_authenticated_at` is stored in `RequestContext`, but no code compares it to the clock.

- Observation: Gmail draft PDFs never expire in practice.
  Evidence: `core/coi_draft_operations.py:500` `purge_expired` is reachable only through `COIWorkflowService.purge_expired_drafts`, which only tests call. `docs/CONFIGURATION.md` already admits the purge "is not scheduled yet".

- Observation: Bitrix auto-sync code exists but is never started.
  Evidence: nothing calls `start_bitrix_scheduler` (`core/platform/bitrix_scheduler.py:23`). Railway does not set `BITRIX_AUTO_SYNC`, so production correctly shows "Off". The tooltip still tells admins to set `BITRIX_AUTO_SYNC=1`, which would do nothing.

- Observation: service-level authorization is skipped when a caller passes no context.
  Evidence: `core/application/authorization.py:95`, where `require_capability(None, ...)` returns without checking, "to keep Streamlit adapters compatible". Every HTTP route except auth, health and `/database` (a redirect) already has `require_http_capability`, so this is a missing second layer of defence, not an open door. At least 37 service constructions in `web/routes` pass no context.

- Observation: several items that first looked dead are live and must stay.
  Evidence:
  - `core/extraction_compare.py` `compare_extraction` is used by `tests/test_accuracy.py` (the documented live accuracy suite) and by `modules/extraction/evaluation/live_runner.py`.
  - `modules/extraction/strategy.py` (the ONE_SHOT/TARGETED gate and preflight signals) is an intentional, documented gate. AGENTS.md says to introduce TARGETED only after evaluation shows a benefit.
  - `tests/test_postgres_lifecycle.py` runs in CI and also covers Alembic/schema lifecycle.
  - `core/application/policy_revision_backfill.py` is used by test fixtures (`tests/baseline_fixtures.py`) and by a CI PostgreSQL suite.
  - SQLite `init_db()` and `scripts/stamp_alembic_head_if_current.py` support the local dev loop.

## Decision Log

- Decision: skip the week of production logging planned for Milestone 5 and fail closed directly.
  Rationale: `AdminService` is the only service that calls `require_capability` (BackupService was removed in #75). All its production constructions pass the request context (`web/routes/settings.py`), and every other call site is a route that passes the request context. The "37 service constructions without context" counted during the audit belong to services that never check capabilities. A new architecture test guards `runtime.admin(...)` calls in web.
  Date/Author: 2026-09-25 / Claude.

- Decision: keep `scripts/backfill_policy_revisions.py` after all.
  Rationale: production has 0 terms without revisions, but OPERATIONS.md documents the script as the recovery step, a Codex review on PR #74 flagged the risk of dropping it, and it may matter when moving to self-hosting.
  Date/Author: 2026-09-25 / Claude.

- Decision: keep `GET /gmail/status`.
  Rationale: the UI never calls it, but several auth and Gmail tests use it to check connection state. Removing it would mean rewriting those tests against another page for little gain.
  Date/Author: 2026-09-25 / Claude.

- Decision: set the former cache's system instruction on every Gemini request.
  Rationale: found during Milestone 3. The context cache carried "You are an expert insurance underwriter and data extraction specialist." Most real documents were large enough to be cached, so the model saw that instruction; dropping the cache without it would change model input for the common case. Small documents now also get it.
  Date/Author: 2026-09-24 / Claude.

- Decision: keep `PdfProcessor.layout_fingerprint`.
  Rationale: `core/application/evaluation_corpus.py` and a `layout_fingerprint` column still refer to it, so removing it is not a clean cut.
  Date/Author: 2026-09-24 / Claude.

- Decision: Celery `worker_redirect_stdouts=False`.
  Rationale: with redirection on, Celery re-logged every loguru line at WARNING, which is why worker logs showed `WARNING/ForkPoolWorker ... | INFO |`.
  Date/Author: 2026-09-24 / Claude.

- Decision: keep `core/platform/bitrix_scheduler.py` and `BITRIX_SYNC_INTERVAL_HOURS`; remove only `start_bitrix_scheduler` and `BITRIX_AUTO_SYNC`.
  Rationale: found during implementation. The manual "Sync now" route imports `run_bitrix_sync_once` from that module, and `BitrixSyncService` uses the interval to close stale runs (a run still marked running after twice the interval).
  Date/Author: 2026-09-24 / Claude.

- Decision: leave `docs/OPERATIONS.md` line 128 and `docs/DATABASE.md` line 71, which still describe backup export and import services, for Milestone 4.
  Rationale: PR #74 edits the same section. Milestone 4 replaces the whole converter section anyway.
  Date/Author: 2026-09-24 / Claude.

- Decision: put the Gmail draft purge inside `jobs.cleanup_artifacts`, with its own error isolation, instead of adding a new beat task.
  Rationale: this avoids a new schedule entry. A purge failure is logged and reported as `coi_draft_purge_errors`, the artifact counts are still returned, and the next run (5 minutes later) retries.
  Date/Author: 2026-09-24 / Claude.

- Decision: treat Streamlit as fully retired and SQLite as local-dev only. Remove the SQLite-to-PostgreSQL converter, the SQLite backup/restore/merge code and the one-off backfill scripts.
  Rationale: stated by the repository owner on 2026-09-24. There is no remaining SQLite production data, and the Railway migration finished in September 2026. Production will later move to company-owned private servers, so nothing Railway-specific should be added either.
  Date/Author: 2026-09-24 / owner + Claude.

- Decision: remove the Settings "Backup" feature rather than rebuild it for PostgreSQL.
  Rationale: a zip built in a web request is the wrong layer for database backups. Railway's PostgreSQL backups today, and `pg_dump` plus bucket replication on company servers later, are the correct mechanism. ROADMAP.local P1 already tracks "demonstrate PostgreSQL and object-storage backup restoration". Owner confirmation was requested on 2026-09-24. If the owner prefers a rebuilt export, replace Milestone 2b with a `pg_dump`-based design in a separate plan.
  Date/Author: 2026-09-24 / Claude (pending owner confirmation).

- Decision: store Bitrix previews in Redis, not PostgreSQL.
  Rationale: Redis is already a production requirement (`REDIS_URL` is mandatory in production) and the preview is a short-lived, 30-minute, per-session cache. `serialize_match`/`deserialize_match` already exist. A PostgreSQL table would need an Alembic migration for throwaway data. The preview contains contact emails and names; Redis is private to the deployment, and the key expires after 30 minutes.
  Date/Author: 2026-09-24 / Claude.

- Decision: remove Bitrix auto-sync code and the `BITRIX_AUTO_SYNC` flag instead of wiring it up.
  Rationale: the thread-based scheduler was built for Streamlit. If scheduled sync is wanted later, it belongs in Celery beat (`worker/celery_app.py`), which works on any host.
  Date/Author: 2026-09-24 / Claude.

- Decision: enforce recent sign-in only on admin POST actions in `web/routes/settings.py` (user approval/role changes, usage reset, retention purges), not on every write.
  Rationale: these change access or delete data. Wider enforcement would interrupt daily COI work. The owner can widen the scope later.
  Date/Author: 2026-09-24 / Claude.

- Decision: keep `modules/extraction/strategy.py` (TARGETED gate, `mapping_pass_*` fields), `core/extraction_compare.py`, `core/application/policy_revision_backfill.py`, the legacy `PolicyHistory` read path, and the `data_migration_runs`/`data_migration_row_maps` tables.
  Rationale: see the last Surprises entry. The migration tables hold lineage for production data; dropping them needs its own Alembic migration and gains nothing now. The `PolicyHistory` read path stays unless Milestone 0 shows zero legacy rows.
  Date/Author: 2026-09-24 / Claude.

- Decision: for the None-context authorization bypass, measure first and then fail closed.
  Rationale: flipping it immediately could return 403 on working pages where a route legitimately builds a service without a context. Logging hits first finds every caller safely.
  Date/Author: 2026-09-24 / Claude.

## Outcomes & Retrospective

(2026-09-25) Every milestone is merged: #75 (admin features), #76 (extraction cache, variant tracker, log levels), #77 (retired code, about 5,100 lines), #79 (fail-closed authorization). Related work outside the plan: #74 (docs), #78 (Bitrix preview protected premiums).

Open follow-ups:
- A test that fails when a new route has no capability dependency. It is cheap and was proposed in chat.
- Enabling "Session age claims" in Google Auth Platform, so re-sign-in checks the real Google sign-in time.
- Confirming the worker's CELERY_WORKER_CONCURRENCY value.
- The Bitrix preview/apply production check.

Lessons:
- Verify every "dead" finding against docs, CI and production data before deleting. Several items that looked dead were live, for example compare_extraction, the TARGETED gate and the revision backfill.
- A live check on real documents caught a stdout regression that the unit tests missed.

## Context and Orientation

Repository root: `C:\Users\Lutfy\Projects\coi-app-tni` (Windows; commands below use PowerShell and the project venv at `.\.venv`). Key areas:

- `web/` is the FastAPI app. `web/app.py` builds the app and puts shared objects on `app.state`. `web/routes/*.py` hold HTTP handlers. `web/templates/` holds Jinja pages and fragments. `web/security/authorization.py` provides `require_http_capability`, the per-route permission check.
- `core/application/` holds services (business operations). `core/platform/runtime.py` (`AppRuntime`) constructs them, for example `runtime.bitrix_sync(...)` and `runtime.backup(...)`.
- `core/application/authorization.py` defines `Capability` (named permissions such as `admin.users`) and `require_capability`.
- `modules/extraction/` is the PDF extraction pipeline. `pipeline.py` orchestrates it, `gemini_transport.py` is the Gemini adapter, and `provider.py` is the provider interface (a Python `Protocol` the pipeline calls).
- `worker/` holds Celery (the background job runner). `worker/celery_app.py` defines the beat schedule (periodic tasks) and `worker/tasks.py` the tasks, including `jobs.cleanup_artifacts`, which runs every 5 minutes.
- Production runs on Railway as five services: `web`, `worker`, `scheduler` (Celery beat), `Postgres` and `Redis`. All start through `scripts/railway-start.sh` using `SERVICE_ROLE`.
- "Process-local" means held in one Python process's memory. With two web processes, a second request may land in the other process and not see it.
- Tests: `.\.venv\Scripts\python.exe -m pytest -m "not e2e and not e2e_slow"` runs everything except browser tests. The full closure suite is `pytest tests/ -v --ignore=tests/test_accuracy.py`. Browser tests (`-m e2e`) need Playwright. Lint with `.\.venv\Scripts\python.exe -m ruff check .` and `ruff format --check .`.

## Plan of Work

### Milestone 0: decisions and read-only checks

No code changes. Confirm with the owner that the backup feature can be removed (Decision Log) and that the salt can be set (Milestone 1). Then, with read-only access to the production PostgreSQL database, run two queries and record the counts under Surprises & Discoveries:

    SELECT count(*) FROM policy_history;
    SELECT count(*) FROM policy_terms t WHERE NOT EXISTS (SELECT 1 FROM policy_revisions r WHERE r.policy_term_id = t.id);

Adjust table and column names to `core/database.py` if they differ. If the first count is 0, legacy `PolicyHistory` reads can be removed in Milestone 4. If the second is 0, `scripts/backfill_policy_revisions.py` can be removed too (keep the `policy_revision_backfill` module, which tests use). Also read the Railway worker's `CELERY_WORKER_CONCURRENCY` value; logs show two pool processes where a July plan recorded one. Ask the owner whether 2 is intended, record the answer, and update `docs/CONFIGURATION.md` if needed.

### Milestone 1: telemetry salt (operator action)

On Railway, add `TELEMETRY_HASH_SALT` to the `web` and `worker` services with the same random value of 32 or more characters. Generate it locally, for example:

    .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"

Keep the value secret. Telemetry recorded before the change keeps its old hashes, so old and new events cannot be correlated by hash; that is acceptable. Redeploy both services. Acceptance: both services come back online, and the next extraction's telemetry `policy#…` tokens differ from ones previously logged for the same policy. Record in `docs/CONFIGURATION.md` that production must set it; the "Required in production" table currently omits it.

### Milestone 2: fix or remove misleading features (one PR)

2a. Bitrix preview in Redis. In `core/application/bitrix_preview_store.py`, keep `StoredBitrixPreview`, `serialize_match` and `deserialize_match`. Add a `RedisBitrixPreviewStore` with the same public methods as the current class (`put`, `get`, `clear`; read `web/routes/bitrix.py` lines around 102, 333, 365 and 417 for exact signatures and return shapes):

- Use the synchronous `redis` client, because the routes are sync `def` functions.
- Use the key `bitrix-preview:{web_session_id}`.
- Store a JSON value holding `preview_token`, `criteria`, `fetched_at` (ISO string) and `matches` (a list of `serialize_match`).
- Set a TTL of `PREVIEW_TTL` seconds with `SET ... EX`.

In `web/app.py`, build the Redis store when `web_settings.redis_url` is set, otherwise keep the in-memory store, which is allowed only outside production. Mirror `build_rate_limiter` in `web/security/rate_limit.py`, which raises if production has no Redis. Tests: `fakeredis` is not in `requirements.lock`, so add a tiny in-test fake client implementing `set(key, value, ex=...)`, `get` and `delete` over a shared dict, and pass it to the store (give the store an optional `client` argument for this). The test puts a preview through one store instance and reads it through a second instance on the same backend, which proves that cross-process access works.

2b. Remove the Settings backup:

- Delete the routes `/admin/settings/backup/prepare`, `/backup/discard` and `/backup/{token}/download` from `web/routes/settings.py`.
- Delete the `fragments/settings_backup.html` include, the `#backup` nav link and the words "and portable backups" in `web/templates/pages/settings.html`, then delete the fragment.
- Remove `prepared_backup` from `_load_settings`, `PreparedBackupStore` from `web/app.py`, and `core/application/prepared_backup_store.py`.
- In `core/application/backup_service.py`, remove `build_unified_backup`, `prepare_unified_backup_file`, `read_prepared_backup_bytes`, `cleanup_prepared_backup`, `record_backup_export` and the size-limit constants. If nothing else remains used, remove the whole service and `AppRuntime.backup`.
- Grep for any remaining use of `BackupBundleError` in `web/routes/settings.py`.
- Leave `core/backup_bundle.py` and `core/db_import.py` for Milestone 4, because the SQLite migration converter still imports `merge_telemetry_payload`.
- Remove `Capability.ADMIN_BACKUP` and `Capability.ADMIN_RESTORE` only after confirming the strings are not persisted: run `rg "admin.backup|admin.restore" alembic core` and check that no migration or table stores capability names. Otherwise leave the enums.
- Update tests: `tests/test_web_settings.py`, `tests/test_application_services.py`, `tests/test_service_authorization.py`, `tests/test_platform_runtime.py` and `tests/test_audit.py`. Delete `tests/test_backup_credentials.py` if it only covers the removed code.

2c. Enforce recent sign-in:

- Add a FastAPI dependency `require_recent_auth` in `web/security/authorization.py`. It reads `request.state.context.recent_authenticated_at`.
- If that is `None` or older than `request.app.state.web_settings.recent_auth_minutes`, it raises a new error that the existing error handling renders as HTTP 403 with the message "Please sign in again to continue". For HTMX requests, also send the header `HX-Redirect: /auth/login?next=/admin/settings`.
- Apply it to the three admin POST routes in `web/routes/settings.py` (`users/{user_id}/{action}`, `usage/reset` and `retention/{target}`).
- Verify that a fresh Google sign-in sets `recently_authenticated_at` to now: trace `web/routes/auth.py` `google_callback` → `core/application/web_sessions.py` `create`. Consider adding `max_age` or `prompt=login` to the Google authorize call so an existing Google session cannot silently satisfy re-authentication.
- Tests: a session whose `recently_authenticated_at` is 16 minutes old gets 403 on `POST /admin/settings/retention/telemetry`; a 1-minute-old session succeeds.

2d. Remove Bitrix auto-sync:

- Delete `core/platform/bitrix_scheduler.py` and `tests/test_bitrix_scheduler.py`, and remove `bitrix_auto_sync` from `core/platform/config.py`.
- Check `BitrixSyncService`'s use of `interval_hours` (called from `core/platform/runtime.py:393`). If it is only used for scheduling, remove `bitrix_sync_interval_hours` as well; otherwise keep it.
- In `web/templates/fragments/bitrix_sync_status.html` and `web/presenters/bitrix.py`, drop the On/Off chip and its tooltip.
- Remove both variables from `docs/CONFIGURATION.md`.

2e. Schedule the Gmail draft PDF purge. In `worker/tasks.py` `jobs.cleanup_artifacts`, after artifact cleanup, open a unit of work and call `COIDraftOperationService(session).purge_expired()` from `core/coi_draft_operations.py`. Add the purged counts to the task's returned payload (for example `coi_draft_pdfs_cleared` and `coi_draft_operations_deleted`) and log them. Update the `COI_DRAFT_PDF_RETENTION_DAYS` row in `docs/CONFIGURATION.md` to say the purge runs every cleanup interval. Test: seed an operation whose `attachment_expires_at` is in the past, run the task function, and assert that `attachment_pdf` is now `NULL`.

2f. Sign-in page icon. `web/templates/shell/base.html:16` already links `brand/logo.png` as the icon, but `web/templates/auth/base.html` has no icon link. Add the same `<link rel="icon" href="{{ url_for('static', path='/brand/logo.png') }}" type="image/png">` there. `web/static/favicon.svg` is unused; delete it in Milestone 4.

Acceptance for Milestone 2: the full suite passes. On a local dev server, Settings shows no Backup section; Bitrix preview then apply succeeds repeatedly with `WEB_UVICORN_WORKERS=2` and Redis running (`docker compose -f deploy/docker-compose.yml up -d`); admin retention prompts for sign-in after the recent-auth window.

### Milestone 3: extraction and logging cleanup (one PR)

3a. Remove the variant tracker:

- Delete `core/variant_tracker.py` and `scripts/list_variants.py`.
- In `modules/extraction/pipeline.py`, remove the import (line 10), `_track_variant` (around line 934) and its uses (around lines 351, 358 and 392).
- In `modules/extraction/extraction_outcomes.py`, remove the `track_variant_fn` parameter and the `variant_status` keys (lines around 62, 76, 98, 108, 121 and 209).
- In `modules/extraction/extraction_types.py:28`, remove `variant_status`.
- Update the tests that reference it: `test_pipeline_parse_error.py`, `test_extraction_strategy.py`, `test_extraction_validation_pipeline.py` and `test_targeted_verification.py`.
- Check whether `layout_fingerprint` in `modules/extraction/pdf_ops.py` has other callers; if not, remove it too. `filelock` stays, because `extraction_local_cache.py` uses it.

3b. Stop creating Gemini context caches. This is the behavior change, kept small. In `pipeline.py` `_prepare_provider_context`, always upload the document and return `active_cache = None`; remove the `get_reusable_cache`/`create_cache`/`save_cache_metadata` calls and `_should_attempt_cache`. All call sites already fall back to `document=uploaded_file` when `active_cache is None` (`document_routing.py:185`, `extraction_invoke.py:100`, `pipeline.py:663`), so the model receives the same document content. Run the unit tests.

3c. Remove the cache plumbing. This is the refactor, done after 3b passes:

- Remove `get_reusable_cache`, `create_cache` and `save_cache_metadata` from the provider protocol in `modules/extraction/provider.py` and from `gemini_transport.py`.
- Remove the `cache` field and `OpaqueCacheReference`/`CacheReference`/`CacheRef` if nothing else uses them.
- Remove the `active_cache` parameters threaded through `document_routing.py`, `extraction_invoke.py`, `pipeline.py` and `products/commercial_auto/verification.py`.
- Remove `get_gemini_cache_meta`, `save_gemini_cache_meta`, `mark_non_cacheable` and `is_marked_non_cacheable` from `extraction_local_cache.py`, keeping its result cache.
- Update `tests/test_gemini_transport.py` and the other tests listed in 3a.
- Keep the Gemini SDK types inside `gemini_transport.py`, as AGENTS.md requires.

3d. Log levels. In `core/logger.py`, send loguru records below WARNING to `sys.stdout` and WARNING+ to `sys.stderr`. In `worker/celery_app.py`, connect Celery's `after_setup_logger` and `after_setup_task_logger` signals so that stream handlers use `sys.stdout` for records below WARNING. For uvicorn, pass a `--log-config` dictConfig file (for example `deploy/uvicorn-logging.json`) from `scripts/railway-start.sh` that routes `uvicorn` and `uvicorn.error` INFO to stdout. Confirm locally that INFO lines print on stdout (`2>$null` hides stderr).

Acceptance for Milestone 3:

- The non-browser suite and the extraction tests pass.
- Worker logs on Railway after deploy show no `VARIANT TRACKER` lines, no `cachedContents` requests and no `Cached content is too small`, and INFO lines appear without `error` severity.
- One authorized live check is optional and needs the owner's explicit approval because it calls Gemini: `$env:ACCURACY_ALLOW_LIVE="1"; $env:ACCURACY_MAX_CASES="3"; .\.venv\Scripts\python.exe scripts/run_extraction_evaluation.py`. Compare critical-field results to `tests/accuracy_baseline.json`; they must not regress.

### Milestone 4: delete dead code and retired tooling (one PR)

Delete these; each was verified to have no production caller:

- Web: the GET routes `/database/policies/{id}/edit`, `/vehicles/edit`, `/drivers/edit`, `/coverages/edit` and `/interests/edit` in `web/routes/database.py` (the read fragments include the editors directly); `GET /gmail/status` in `web/routes/gmail.py`; and `web/templates/fragments/create_coi_context.html`. Update `tests/test_web_database.py`, `tests/test_web_gmail.py` and `tests/test_web_auth.py`: drop calls to the removed routes, and keep any assertions still valid through the remaining routes.
- Core modules: `core/policy_search.py`, `core/services.py`, `core/application/protocols.py`, `core/db_import.py` and `core/backup_bundle.py` (after Milestone 2b), plus `core/legacy_postgres_migration.py`. Also delete the restore/merge/holder-library methods left in `core/application/backup_service.py`, or the whole file if it is empty.
- Functions with no production caller: `core/app_auth.py` `can_access_app` and `is_admin_user`; `core/gmail_service.py` `clear_gmail_draft_session_state` and `invalidate_gmail_service_cache`; `core/application/auth_workflow.py` `invalidate_gmail_cache`; `core/audit.py` `current_audit_actor`; `core/telemetry.py` `log_timing`; `core/db_config.py` `build_postgres_url`; `web/settings.py` `durable_jobs_dispatch_enabled`. Re-grep each name across `core modules web worker integrations utils scripts tests` immediately before deleting it.
- Scripts:
  - `scripts/migrate_sqlite_to_postgres.py`, `reconcile_sqlite_postgres.py`, `_backfill_cli.py` and the `backfill_*.py` files. Keep `backfill_policy_revisions.py` only if Milestone 0 found terms without revisions. `premium_metadata.infer_backfill_premium_source` goes with `backfill_premium_source.py`.
  - `import_document_issuances.py`, `record_enterprise_baseline.py`, `normalize_vehicle_records.py`, `smoke_rebber_vehicle_editor.py`, `soak_job_infra.py`, `migrate_policy_limits_to_coverages.py` (targets dropped columns), `check_models.py` (imports the uninstalled `google.generativeai`), `show_carrier_profiles.py` (prints "retired") and `scripts/generate_golden.py` (older duplicate of `tests/generate_golden.py`).
- Tests covering only the removed code: `test_db_import.py`, `test_legacy_postgres_migration.py`, `test_backfill_scripts.py`, `test_policy_search_bounded.py`, and the restore/merge cases in `test_application_services.py` and `test_service_authorization.py`. In `test_postgres_lifecycle.py`, remove only the parts that import `legacy_postgres_migration` and keep the Alembic lifecycle checks, because CI runs this file.
- If Milestone 0 found zero `policy_history` rows: remove the legacy read fallback in `core/application/policy_query.py` (around lines 916, 1001, 1052 and 1119) and `core/application/policy_history_mapping.py`. Leave the ORM model and table; dropping a table needs its own Alembic migration.
- Streamlit wording in live code: `core/application/bitrix_sync.py:76`, `integrations/bitrix/preview_support.py:1`, `core/application/coi_gmail_drafts.py:5-6` (points at deleted `views/`), `core/application/coi_coverage_overrides.py` docstrings, `core/application/authorization.py:91` (rewritten by Milestone 5), and `utils/vehicle_utils.py:278`. Reword each to describe current behavior.
- `core/application/palette.txt` (tracked; a stray CSS colour dump) and `web/static/favicon.svg` (unreferenced): delete in the PR. The empty `core/agent/` and `integrations/agent/` directories are untracked and only contain `__pycache__`; delete them from disk.
- Docs: in `docs/OPERATIONS.md`, replace "Legacy imports and revision backfill" with a short note that the one-time migration is complete and the tooling was removed in this PR. In `docs/DATABASE.md` line 71, remove the converter paragraph and keep a sentence that the `data_migration_*` tables hold lineage from the September 2026 import.

Keep, even though they looked dead: `modules/extraction/strategy.py`, `core/extraction_compare.py`, `core/application/policy_revision_backfill.py`, SQLite `init_db()`, `scripts/stamp_alembic_head_if_current.py`, and the ongoing tools `check_operational_dependencies.py`, `promote_evaluation_fixture.py`, `run_extraction_evaluation.py`, `preview_bitrix_premiums.py`, `run_bitrix_sync.py`, `inspect_pdf.py`, `railway-*.sh` and `update-dependency-lock.ps1`.

Acceptance: the full closure suite passes, the CI PostgreSQL job passes, the app starts locally, and Database, Create COI, Process Policies and Settings pages render.

### Milestone 5: authorization hardening

Step 1 (measure):

- In `core/application/authorization.py` `require_capability`, when `context is None`, log once per call site at WARNING with the capability name and the caller's module/function (from `inspect.stack()[1]`). Do not log user data.
- Deploy and leave it running for about a week of normal use. Collect the distinct call sites from the web and worker logs.

Step 2 (fix callers): for each call site, pass the request's `RequestContext` (web routes already have `context` from `require_http_capability`). For worker tasks, pass a system context with the capabilities that job needs; check how `worker/tasks.py` builds services today.

Step 3 (fail closed): make `require_capability(None, ...)` raise `ForbiddenError` and update the docstring. Acceptance: the full suite plus e2e pass, and no production 403s appear in the week after deploy.

### Milestone 6: dependencies and docs

- Move `pytest` and `pytest-mock` from `requirements.txt` to `requirements-dev.txt`.
- In `.github/workflows/extraction-quality.yml`, the jobs that run pytest after installing `requirements.txt` (around lines 46 and 87) must install `requirements-dev.txt` instead. Leave the Dockerfile on `requirements.txt` so the production image drops pytest.
- Check whether `scripts/update-dependency-lock.ps1` needs rerunning; the lock already pins both.
- Update `docs/ROADMAP.md` (local) with the outcomes.

## Concrete Steps

Work from the repository root in PowerShell. For each milestone:

    git checkout main; git pull
    git checkout -b <branch-name-from-Progress>
    # make the edits described above
    .\.venv\Scripts\python.exe -m ruff check .
    .\.venv\Scripts\python.exe -m ruff format --check .
    .\.venv\Scripts\python.exe -m pytest -m "not e2e and not e2e_slow" -q
    .\.venv\Scripts\python.exe -m pytest tests/e2e -m e2e --browser chromium -q   # when templates or routes change

Expected result: every pytest run ends with `N passed` and no failures. Then open a PR into `main`. Commits and PRs carry no AI attribution trailer.

Before each deletion, prove the target is unused with a search across all code and tests, for example:

    rg -n "policy_search" core modules web worker integrations utils scripts tests

Only test files or the file itself should match.

## Validation and Acceptance

The plan is done when all of the following hold:

- Settings has no Backup section.
- Bitrix preview → apply succeeds 10 times in a row on production.
- An admin whose sign-in is older than 15 minutes is asked to sign in again before a retention purge.
- The scheduler's cleanup payload in worker logs shows `coi_draft_pdfs_cleared`.
- Extraction worker logs contain no cache-creation or variant-tracker lines.
- Railway logs show INFO as info.
- The removed files are gone.
- The full closure suite and CI pass.

## Idempotence and Recovery

Every milestone is a normal PR and can be reverted with `git revert`. Milestone 1 is reversible by deleting the variable; only hash continuity is affected. Milestone 2e deletes data on purpose: PDFs past their `attachment_expires_at` (30 days by default) and operation rows older than 365 days. That matches the documented retention, but announce it to the owner before the first deploy. No milestone changes the database schema, and none removes an Alembic migration.

## Artifacts and Notes

Railway evidence (2026-09-24, read-only):

    web:    INFO: Started server process [4] / Started server process [5]
    worker: VARIANT TRACKER: failed to initialize db file: [Errno 13] Permission denied: '.cache'
    worker: Failed to create cache: 400 INVALID_ARGUMENT ... Cached content is too small. total_token_count=574, min_total_token_count=1024
    worker: Task jobs.execute[...] succeeded   (extraction runs on Celery)

## Interfaces and Dependencies

- `core/application/bitrix_preview_store.py` exposes `BitrixPreviewStore` (in-memory, dev) and `RedisBitrixPreviewStore(redis_url: str, ttl: timedelta = PREVIEW_TTL)`. Both have the same `put(web_session_id: int, ...) -> StoredBitrixPreview`, `get(web_session_id: int, *, token: str | None = None) -> StoredBitrixPreview | None` and `clear(web_session_id: int) -> None`. Match the current method signatures exactly.
- `web/security/authorization.py` exposes `require_recent_auth(request: Request) -> RequestContext`.
- Use the existing `redis` package (already in `requirements.txt`). No new runtime dependencies.

---

Revision note (2026-09-24): initial version, written from a verified audit after the owner confirmed that Streamlit is retired and SQLite is local-only.

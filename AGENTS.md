# Insurance Document Platform — Agent Guide

Agent context for Codex, Cursor, and other coding agents. **Production branch:** `main`. **Active frontend-migration branch:** `feat/htmx-jinja-migration`.

This file contains the rules that must be visible before making changes. Detailed architecture, change-impact guidance, and commands live under [`docs/`](docs/README.md).

## Repository and branch safety

- `main` is the canonical production line and continues to deploy the Streamlit + SQLite application.
- Build FastAPI/Jinja/HTMX on `feat/htmx-jinja-migration` (canonical migration line). Reviewed child branches (for example `htmx-extraction-improvement`) may land focused work and must merge back into that line; do not push unfinished migration work to `main`, repoint production, or merge retired branches `feat/htmx-parity`, `codex/htmx-ui-polish`, or `coi-app-tni-htmx`.
- Hosted migration previews require a separate staging service and hostname. Cut over one approved workflow at a time per [`docs/FRONTEND_STRATEGY.md`](docs/FRONTEND_STRATEGY.md).
- Never commit credential-shaped filenames or path-pointer files at the repo root (including Gemini-key-named artifacts); use env vars or ignored `.streamlit/secrets.toml` only.
- Production-safe fixes for this internal COI app land here. Larger product work starts in the main `InsuranceProject` repository and is ported selectively.
- Sample policy PDFs are not committed. Use local PDFs or golden fixtures under `tests/`; `assets/` is for static application files.

## Read before changing

| If touching | Read |
|---|---|
| Repository navigation or active plans | [`docs/README.md`](docs/README.md) |
| Likely downstream files and focused tests | [`docs/CHANGE_IMPACT.md`](docs/CHANGE_IMPACT.md) |
| Test selection and runtime smoke checks | [`docs/TESTING.md`](docs/TESTING.md) |
| Extraction, prompts, canonicalization, cache, accuracy | [`docs/EXTRACTION.md`](docs/EXTRACTION.md) |
| ORM, persistence, audit, provenance, backfills | [`docs/DATABASE.md`](docs/DATABASE.md), [`docs/POSTGRES.md`](docs/POSTGRES.md) |
| FastAPI/Jinja/HTMX presentation | [`docs/WEB_ARCHITECTURE.md`](docs/WEB_ARCHITECTURE.md), [`docs/FRONTEND_STRATEGY.md`](docs/FRONTEND_STRATEGY.md) |
| Authentication, authorization, CSRF, secrets | [`docs/SECURITY.md`](docs/SECURITY.md) |
| Workers, artifacts, deployment, rollback | [`docs/RUNBOOK_WEB.md`](docs/RUNBOOK_WEB.md) |
| Complex features or significant refactors | [`.agent/PLANS.md`](.agent/PLANS.md), [`docs/execplans/README.md`](docs/execplans/README.md) |

## Non-negotiable rules

### Data, migrations, and runtime safety

- Extract only what the source document contains. Missing values stay null/empty; never invent data.
- Never commit `.streamlit/secrets.toml`, credentials, OAuth tokens, API keys, local databases, logs, extraction caches, generated COI PDFs, or other runtime/customer artifacts. Gmail credentials remain excluded from downloadable backups.
- Existing Alembic migration files are immutable. Add a new migration for schema changes.
- Finish and verify the documented legacy coverage/vehicle/NAIC backfill gate before production PostgreSQL/schema promotion.
- Keep token and context use efficient. Prefer focused reads/searches and reuse existing services and contracts.

### Extraction truth and canonical limits

- Preserve the one-shot `GeminiExtractionPipeline` architecture. Routing/extraction model selection is owned by `core/extraction_contract.py`; do not duplicate model or cache-fingerprint logic.
- When `coverages[]` is non-empty, integer coverage rows and `limit_structure` are authoritative. Flat `policy.*` limits are derived views; do not compare or golden raw LLM limit strings independently.
- Do not change coverage-ontology validation unless the task explicitly requires an ontology change; update its tests and extraction documentation when doing so.
- Exact duplicate re-extraction links the existing `ExtractionRun` only—no new `PolicyHistory`, `Document`, or `ExtractedField` rows.
- Human correction deltas establish extraction quality. Model confidence and unchanged saves are not verified ground truth.

### Application and presentation boundaries

- Keep business logic in `core/application/` and shared domain services. Streamlit and FastAPI adapters use `AppRuntime` factories; do not regrow monolithic `core/services.py`.
- `views/` and `app.py` must not construct migrated backend services directly or call `log_event()`; architecture tests enforce the current boundary.
- `web/routes/`, `web/presenters/`, templates, and browser code must not own insurance rules, authorization truth, transactions, provider calls, artifact paths, or secrets. Jinja presenters format DTOs only.
- Full-page and HTMX requests use the same canonical route and backend service.
- Keep first-party JavaScript as progressive enhancement for the narrowly documented behaviors. Do not add a client state/validation authority or duplicate backend validation; vendor HTMX and PDF.js locally.

### Web mutations and integrations

- Every mutation requires server-side authorization, CSRF, typed validation, safe errors, and idempotency where applicable.
- UUID secrecy is not authorization. Jobs, artifacts, provider operations, and admin actions require actor/resource checks.
- Add Bitrix/EZLynx/IVANS-style work through adapters, durable idempotent records, audit events, and review screens. Provider logic does not belong in views, routes, presenters, or templates.

### Lifecycle semantics

- Application-sourced policies remain pending until explicit bound-evidence promotion through `PolicyReviewService.promote_application_to_active`.
- Personal name is the customer anchor, document type is classified before policy type, customer resolution remains confirmed/suggested/none, and confidence remains per-field.

## Verification

Before merging or closing work:

1. Run the deterministic suite: `pytest tests/ -v --ignore=tests/test_accuracy.py`.
2. Run focused tests for every affected subsystem using [`docs/TESTING.md`](docs/TESTING.md) and [`docs/CHANGE_IMPACT.md`](docs/CHANGE_IMPACT.md).
3. Exercise the relevant Streamlit or FastAPI/HTMX workflow when presentation, wiring, or runtime behavior changes.
4. If extraction behavior changes, run `pytest tests/test_accuracy.py -v` with `GEMINI_API_KEY` and record the pass count; use `ACCURACY_FORCE_REFRESH=1` only when deliberately re-baselining.
5. Update authoritative documentation when behavior, schemas, operations, or durable contracts change.
6. Report skipped checks and failing output accurately; do not call work complete while required verification is failing.

## ExecPlans

Use an ExecPlan for complex features, migrations, cross-subsystem changes, and significant refactors. Follow [`.agent/PLANS.md`](.agent/PLANS.md) and keep `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` current at every stopping point.

## Cursor Cloud specific instructions

Cloud agents work the **FastAPI + Jinja + HTMX** app on the migration line (`feat/htmx-jinja-migration` / `htmx-extraction-improvement`). Streamlit on `main` is the production parity reference only — do not treat it as the primary app under development.

### Services

| Service | Required for local smoke? | Notes |
|---------|---------------------------|-------|
| FastAPI web (`uvicorn web.app:create_app --factory`) | **Yes** | Primary app. Default `http://127.0.0.1:8080`. |
| SQLite (`insurance_data.db`) | **Yes** (default) | Used when `DATABASE_URL` is unset. Fine for login, dashboard, Create COI, and most deterministic tests. |
| Postgres via `deploy/docker-compose.yml` | Optional | Preferred for job/outbox/concurrency work; see [`docs/RUNBOOK_WEB.md`](docs/RUNBOOK_WEB.md) and [`docs/POSTGRES.md`](docs/POSTGRES.md). |
| Redis / MinIO / Celery worker+beat | Optional | Needed for durable async jobs. For single-process local smoke, set `WEB_REPORT_JOBS_INLINE=true` and `WEB_EXTRACTION_JOBS_INLINE=true` (and optionally `WEB_ARTIFACT_DIR`). |
| Gemini (`GEMINI_API_KEY`) | Optional for app boot | Required for live extraction; Process Policies without a key fails jobs with `extraction_api_key_missing`. |
| Gmail / Bitrix / Google OIDC | Optional | Local password login works without them. |

### Startup gotchas

- Activate the project venv and use it for all commands: `.venv/bin/python` / `.venv/bin/pytest`.
- Local auth: `APP_PASSWORD` (or `.streamlit/secrets.toml`). Password login grants local admin (`WEB_LOCAL_ADMIN_EMAIL`, default `local-admin@localhost`).
- Set `WEB_PUBLIC_ORIGIN` to the exact origin you browse (e.g. `http://127.0.0.1:8080`) so CSRF/origin checks accept browser POSTs.
- Health: `GET /health/live` and `GET /health/ready` — both should be 200 when the web process is up.
- Standard commands (install, uvicorn, compose, celery, pytest, Playwright E2E) are in [`docs/RUNBOOK_WEB.md`](docs/RUNBOOK_WEB.md) and [`docs/TESTING.md`](docs/TESTING.md). Prefer those over inventing new flows.
- Deterministic suite for this branch: `pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e` (E2E starts its own ephemeral server; do not point it at a manual uvicorn).
- There is no repo Ruff/Mypy config yet; compile smoke (`python -m compileall`) plus the deterministic pytest gate is the practical local check.

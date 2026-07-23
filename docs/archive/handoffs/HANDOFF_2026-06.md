# Handoff — June 2026 (COI app platform & strategy)

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

> **Superseded:** This June 2026 handoff does not define the current frontend. The active strategy, approved on 2026-07-13, is a fresh FastAPI + Jinja + HTMX implementation on `feat/htmx-jinja-migration` while production remains on Streamlit `main`. See [`docs/FRONTEND_STRATEGY.md`](FRONTEND_STRATEGY.md). The `webapp/` code, branch instructions, commands, and architecture below are historical only and must not be merged or treated as the current design.

Summary of planning and implementation from the June 2026 Cursor sessions. Use only for historical Postgres/platform context; do **not** use it for current UI migration implementation.

**Current dev branch:** `feat/reefer-breakdown-coi` (Reefer Breakdown + Kimpho memo repairs; merge to `main` when ready)  
**Production Gmail/COI branch:** `codex/google-oauth-gmail-drafts-latest`  
**Platform scaffold branch (Postgres/deploy only; HTMX portions retired):** `feat/pre-api-platform-roadmap` (`0d5abbd`)

### Thermo remediation (2026-07-02)

- Unified `_finalize_new_policy()` for extraction and manual saves (enterprise dual-write parity).
- Re-extraction updates use `PolicyTransactionService.record_re_extraction_update` (no self-link `PolicyRelationship`).
- `views/process_policies.py` decomposed: `process_policies_review.py`, `process_policies_endorsement.py` (main page 174 lines).
- COI/Gmail views route correlation IDs and cache invalidation through `COIDeliveryService` / `AuthWorkflowService`.
- Canonical helpers: `premium_values_differ` in Bitrix import; `utils/policy_number_utils.py` for matching vs master-key normalization.
- Tests: 483 passed (`--ignore=tests/test_accuracy.py`); see [`docs/execplans/completed/thermo_remediation_2026-07-02.md`](execplans/completed/thermo_remediation_2026-07-02.md).

---

## Current production reality (unchanged for CCMs)

| Item | Status |
|------|--------|
| **CCM daily use** | Streamlit on **Streamlit Cloud** (free tier) |
| **Database (production)** | **SQLite** (`insurance_data.db`) on Streamlit Cloud |
| **Scale** | ~282 policies, ~1,275 COIs (metrics shared with leadership) |
| **Gmail COI drafts** | On `codex/google-oauth-gmail-drafts-latest` — connect prompt at top, sidebar disconnect, draft matching fix, tests in `tests/test_create_coi_gmail_ui.py` |

**Do not disrupt Streamlit Cloud** while building the replacement UI.

---

## Agreed focus (historical — HTMX superseded 2026-07-12)

**Was planned (no longer active):**

1. ~~**HTMX + Flask** (`webapp/`)~~ — **retired**; see [`docs/FRONTEND_STRATEGY.md`](FRONTEND_STRATEGY.md)
2. **PostgreSQL** — dev/staging first; import periodic backups from Streamlit for realistic data

**Still defer:**

- Production hosting / real domain cutover (IT handoff later)
- Migrating Streamlit Cloud to Postgres before the React app is ready
- EZLynx API sync (after hosted Postgres + schema 3a/3b stable)
- Full AMS-style schema rewrite

**Current one-line strategy:** *CCMs stay on Streamlit Cloud; build React + API in parallel; cut over workflows when parity exists.*

---

## Backend service-boundary continuation (2026-06-29)

The backend-first decoupling is committed through `a6cf68d` on `main` (boundary cleanup `1ab9b84`, polish `4ac1b40`, Phase 1 backfill + database reports `a6cf68d`). Policy query/persistence, policy review, portfolio/dashboard/database, admin/backup/audit, telemetry query, Create COI (`views/coi/*` + `CreateCOPageContext`), COI delivery audit/telemetry, auth/Gmail OAuth shell, and extraction run recording route through `core.application.*` services and `AppRuntime` factories. See `docs/execplans/completed/backend_domain_boundary_cleanup_2026-07-01.md`.

Committed Create COI boundary (`627bb70`):

- `page_create_coi(app_runtime)` receives the runtime from `app.py`.
- `views/create_coi.py` uses `AppRuntime.policy_queries(session)` for policy selection and `AppRuntime.coi_workflow(session, actor=...)` for payload building, default Operations Description, single preview PDF generation, bulk PDF preparation, and daily draft-retention cleanup.
- `views/coi/policy_picker.py` accepts `PolicyQueryPort` instead of the concrete legacy `PolicyService`.
- Gmail OAuth/connect/disconnect, persisted draft matching and processing, holder-library mutations, PDF viewer rendering, ZIP/session state, widgets, and reruns intentionally remain in Streamlit for later smaller seams.

Focused validation for this continuation:

```bash
pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py -q
# 32 passed
pytest tests/test_policy_search_ui.py tests/test_coi_gmail_actions.py tests/test_create_coi_gmail_ui.py tests/test_bulk_logic.py -q
# 44 passed
pytest tests/ -v --ignore=tests/test_accuracy.py
# 365 passed, 1 skipped
```

Streamlit startup smoke returned HTTP 200 on `http://127.0.0.1:8616`; the temporary process was stopped.

Do not start Postgres, HTMX screens, Gmail draft decomposition, extraction prompt/schema changes, Alembic changes, or coverage ontology changes as part of this Create COI boundary pass.

---

## Pre-API platform roadmap (implemented on `feat/pre-api-platform-roadmap`)

Phases 1–5 scaffold is in the repo. **Not all are deployed** — code + docs for when hosting is ready.

| Phase | Deliverables |
|-------|----------------|
| **1 — Hosting ops** | `docs/DEPLOYMENT.md`, `deploy/docker-compose.yml`, `deploy/Dockerfile`, `scripts/run_backup.py`, `scripts/backup_nightly.ps1` |
| **2 — Postgres** | `core/db_config.py`, `core/db_export.py`, `docs/POSTGRES.md`, `scripts/migrate_sqlite_to_postgres.py`, `alembic/env.py` uses `DATABASE_URL` |
| **3a — Source / external IDs** | `core/policy_source.py`, `core/external_policy.py`, migration `b3c4d5e6f7a8`, models `ExternalPolicyLink` / `ExternalSyncRun` |
| **3b — Coverages dual-write** | `core/coverage_projection.py`, wired in `core/services.py` save + `COIService.build_generation_payload` |
| **4 — HTMX** | `webapp/` audit log preview, `webapp/PARITY_CHECKLIST.md`, `scripts/run_webapp.py` |
| **5 — EZLynx** | `integrations/ezlynx/` scaffold (client stub; enable after API access) |

**Merge recommendation:** `git merge feat/pre-api-platform-roadmap` into `codex/google-oauth-gmail-drafts-latest` before HTMX/Postgres sprint.

---

## HTMX migration order (`webapp/PARITY_CHECKLIST.md`)

1. Audit log — **done** (preview)
2. Telemetry (read-only)
3. Dashboard
4. Database browse/search
5. Process policies / extraction review
6. Settings backup (high risk)
7. **Create COI last** — Gmail OAuth, bulk batches, draft resumability

Rule: templates call `core/` services only; no forked COI or save logic.

---

## PostgreSQL while Streamlit stays on SQLite

```text
Streamlit Cloud  →  SQLite          ← CCMs (production UI)
Local / staging  →  PostgreSQL      ← HTMX development
```

- Run Postgres via Docker locally or a small managed instance for **dev only**.
- Weekly (or before big features): export backup from Streamlit → import into local Postgres (`scripts/migrate_sqlite_to_postgres.py` or Settings merge).
- **Do not** cut over Streamlit to Postgres until HTMX production host exists.

Local dev:

```bash
# Postgres (example)
export DATABASE_URL=postgresql+psycopg2://coi_app:password@localhost:5432/coi_app
alembic upgrade head

# HTMX preview
export ADMIN_EMAILS=you@agency.com
export FLASK_SECRET_KEY=change-me
export WEBAPP_ENABLED=true
python scripts/run_webapp.py
```

---

## Hosting research — truckersnational.com (for future IT handoff)

Public reconnaissance (June 2026); IT has authoritative access.

| Signal | Finding |
|--------|---------|
| **IP** | `66.228.47.105` |
| **Host** | **Linode** (Akamai) — `*.ip.linodeusercontent.com` |
| **Stack** | **Caddy** → **Apache 2.4** (Debian) → **PHP 8.3** |
| **CMS** | **WordPress** ~6.9, custom theme `truckersnational` |
| **Plugins (visible)** | Contact Form 7, Polylang (multilingual), Google Reviews widget |
| **Analytics** | Google Tag Manager `GTM-W2PCKSJ` |
| **Email** | Google Workspace MX; SendPulse in SPF |
| **DNS** | `registrar-servers.com` (likely Namecheap) |

**Implication:** Marketing site is WordPress on Linode — **not** where the COI app should live in-process. Future production: subdomain e.g. `coi.truckersnational.com` → separate **Python/Postgres** service behind Caddy (same pattern IT already uses).

**Hosting cost ballpark (HTMX app only):** ~$25–45/mo VPS all-in, or ~$30–50/mo Render/Railway if IT prefers PaaS.

---

## IT handoff checklist (when ready — not now)

Deliver to IT:

- [ ] Docker Compose (`deploy/docker-compose.yml`) — Gunicorn + Postgres (replace Streamlit CMD when HTMX is prod-ready)
- [ ] Env template: `GEMINI_API_KEY`, `FLASK_SECRET_KEY`, `DATABASE_URL`, Google + Gmail OAuth URLs, `GMAIL_TOKEN_ENCRYPTION_KEY`, `ADMIN_EMAILS`
- [ ] DNS: `coi.truckersnational.com` A record
- [ ] OAuth redirect URIs updated in Google Cloud Console
- [ ] Nightly `scripts/run_backup.py` + monthly restore drill
- [ ] Explicit note: **separate from WordPress** — do not install inside WP

Developer workflow after go-live: you keep coding in git locally; IT (or CI) deploys staging → production; secrets on server only.

---

## EZLynx / Rocky direction (context only)

- Rocky: pursue **EZLynx API first** for policy sync; IVANS fallback.
- **Cover Whale** and **Ten Four** stay **manual PDF** path (`MANUAL_ONLY_CARRIERS`).
- Sync code is scaffolded in `integrations/ezlynx/` — implement `EzLynxClient.fetch_changed_policies` after API discovery.
- Do not enable sync until: hosted Postgres + 3a/3b schema stable.

---

## Verification before merging platform branch or large HTMX PRs

```bash
pytest tests/ -v --ignore=tests/test_accuracy.py
```

Manual: Streamlit login → COI → Gmail draft; after HTMX pages, same flows on local Flask.

---

## Key files quick reference

| Area | Path |
|------|------|
| Streamlit entry | `app.py` |
| HTMX entry | `webapp/app.py`, `scripts/run_webapp.py` |
| Policy / COI logic | `core/services.py`, `core/application/policy_services.py`, `core/application/policy_review.py`, `core/application/portfolio.py`, `core/application/backup_service.py`, `core/application/coi_workflow.py` |
| Extraction entry (UI) | `core/extraction_service.py` — see `docs/EXTRACTION.md` |
| Postgres URL | `core/db_config.py` |
| Coverage dual-write | `core/coverage_projection.py` |
| Gmail UI | `views/create_coi.py`, `views/coi/gmail_draft_ui.py` |
| Deployment docs | `docs/DEPLOYMENT.md`, `docs/POSTGRES.md` |
| EZLynx stub | `integrations/ezlynx/` |

---

## 2026-06-25 — daily sync (coverage, search, SQLite init)

Shipped on `codex/google-oauth-gmail-drafts-latest`:

- Coverage persistence consolidation (`core/coverage_persistence.py`, `core/coi_payload.py`, integer limits, K/M display)
- Shared bounded policy search (`core/policy_search.py`, `views/policy_search_ui.py`, `views/coi/policy_picker.py`)
- COI holders dataset (`data/coi_holders.json`)
- Cached DB engine + serialized `init_db()` for concurrent Streamlit workers
- Database page delete-section `NameError` fix (merged PR #2)

Docs aligned: `AGENTS.md`, `docs/DATABASE.md`, `docs/TODO.md` (§2 limits complete).

---

## 2026-06-26 — daily sync (VIN + NAIC data contracts)

**Branch:** `codex/google-oauth-gmail-drafts-latest` — **up to date with origin** (HEAD `261f957`).

| Commit | What shipped |
|--------|----------------|
| `c3e9ea1` | NAIC helpers moved to `utils/naic_utils.py` (`normalize_policy_naic_fields`, `resolve_review_naic`); expanded unit tests |
| `53a0930` | AGENTS blast radius + feature history; TODO §4 completion note |
| `355a7ba` | TODO §1 backfill sub-checklist; handoff next steps reprioritized |
| `aa33c26` | Thermo-nuclear code quality review anchored at `355a7ba` (`docs/CODE_QUALITY_REVIEW_2026-06-26.md`) |
| `261f957` | EOD handoff refresh — machine continuation steps, reprioritized §1 backfill next steps |

**Also on branch (2026-06-25, already pushed):** `b0c15be` VIN/NHTSA cache, `4d54a8e` VIN storage contract, `74e1eee` NAIC resolution.

**User-visible behavior:** Policies get canonical 5-digit NAIC on save (registry fallback when extraction is invalid); review UI warns before COI when NAIC is missing or replaced; invalid VINs no longer trigger NHTSA calls.

**Docs aligned:** `AGENTS.md`, `docs/DATABASE.md` (Policy NAIC section), `docs/TODO.md`, `docs/CODE_QUALITY_REVIEW_2026-06-26.md`, this handoff.

**Verification (2026-06-26 EOD):** 270 passed, 2 skipped — `.venv/bin/python -m pytest tests/ -v --ignore=tests/test_accuracy.py`

**Working tree:** clean except `logs/app.log` (runtime noise — do not commit)

---

## Continue on another machine

1. `git clone` or `git pull` on branch `main` (HEAD `f74aa83` on origin) or `codex/google-oauth-gmail-drafts-latest` for Gmail-only archival reference.
2. Python 3.10+ venv: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
3. Env: `GEMINI_API_KEY` (shell or `.streamlit/secrets.toml`); Gmail OAuth secrets if testing COI drafts — see `README.md`.
4. Run: `streamlit run app.py` · Tests: `.venv/bin/python -m pytest tests/ -v --ignore=tests/test_accuracy.py`
5. Read before coding: `AGENTS.md`, `docs/TODO.md` §1 backfill checklist, `docs/CODE_QUALITY_REVIEW_2026-06-26.md` (structural debt notes on `create_coi.py` / `PolicyService`).
6. **Do not** start Phase 2 (Postgres) or HTMX until §1 legacy backfill is dry-run on a Streamlit backup copy.

Local DB (`insurance_data.db`) and `.streamlit/secrets.toml` are **not** in git — copy manually or re-export backup from Streamlit Cloud on the new machine.

---

## 2026-06-27 — daily sync (extraction pipeline refactor + accuracy run)

**Branch:** `codex/google-oauth-gmail-drafts-latest` — extraction work later moved to `wip/extraction-pipeline-decompose` and pushed (`4d294bf` on origin).

| Commit | What shipped |
|--------|----------------|
| `4d294bf` | Decompose extraction pipeline; add `core/extraction_service.py`, `document_routing`, `extraction_invoke`, `extraction_postprocess`, `extraction_outcomes`, `extraction_hints`; `pipeline.py` ~280 lines; `docs/EXTRACTION.md`; routing/invoke/PDF/parse-error unit tests; AGENTS blast radius + feature history |

**User-visible behavior:** Unchanged extraction contracts (prompts/schemas untouched). Streamlit upload/review calls `ExtractionService` with injected session. Parse-error telemetry path fixed. Local disk cache + Gemini context cache behavior preserved.

**Docs updated:** `AGENTS.md`, `docs/EXTRACTION.md`, `docs/TODO.md` (§6 `ExtractionService` note), this handoff.

**Verification:**

- Unit: `python -m pytest tests/ -v --ignore=tests/test_accuracy.py` — **301 passed**, 1 skipped (`test_gmail_integration`)
- Live accuracy (`GEMINI_API_KEY`): `pytest tests/test_accuracy.py` — **6 passed, 2 failed** (Progressive `commercial_auto_standard` + `variant_a`; COI goldens pass). See `docs/EXTRACTION.md` accuracy note.

**In progress (uncommitted):** Handoff + `EXTRACTION.md` accuracy note from this sync (doc-only). `logs/` runtime noise — do not commit.

**Security:** API key was pasted in a Cursor chat during accuracy testing — rotate in Google AI Studio; use shell env or Streamlit secrets only.

---

## 2026-06-29 — daily sync (backend decoupling + thermos remediation + canonical limits)

**Branch:** `wip/extraction-pipeline-decompose` — **up to date with origin** (HEAD `af52c1f`)

| Commit | What shipped |
|--------|----------------|
| `3b14f23` | ExecPlan guide (`.agent/PLANS.md`); `AGENTS.md` slim-down; README/doc cross-links |
| `9cd87d9` | Backend decoupling scaffold: `core/application/*`, `core/platform/runtime.py`, `AppRuntime`, architecture boundary tests |
| `cb2e443` | Remove accidental `node-v24.18.0-x64.msi` from repo |
| `4be1302` | Further service extraction from `core/services.py`; telemetry queries; `streamlit_adapter` |
| `663399d` | `PolicyReviewService`; thinner `process_policies.py` |
| `22f6f8c` | `PortfolioService` for dashboard/database |
| `af19e1c` | `BackupService` + `AdminService` operational boundary; backup export audit path |
| `af52c1f` | Thermos remediation complete (M1–M10); policy service split (`policy_query`, `policy_persistence`, `policy_factory`, `usage_service`); **canonical limits** (`extraction_canonical.py`, `extraction_compare.py`, assembly derive flat display); Progressive golden `_meta`; cache version hashes assembly modules |

**User-visible behavior:**

- Streamlit flows preserved; backup export now records audit inside `session_scope()` (fixes silent audit miss).
- Extraction review JSON: flat `policy.*` limit strings derived from `coverages[]` when present (aligns UI/COI with integer ontology).
- Dashboard/database/review/COI call shared `AppRuntime` services instead of monolithic `core/services.py` paths.

**Docs updated:** `AGENTS.md`, `docs/DATABASE.md`, `docs/EXTRACTION.md` (canonical limits + accuracy compare modes), `docs/HANDOFF_2026-06.md`, `docs/execplans/completed/thermos_remediation_2026-06-29.md`, `docs/execplans/completed/backend_domain_platform.md`, `docs/TODO.md` §6 implementation note.

**Verification:**

- Unit: `.venv/Scripts/python -m pytest tests/ -v --ignore=tests/test_accuracy.py` — **339 passed**, 1 skipped
- Live accuracy (`GEMINI_API_KEY`): **8 passed, 2 failed** — Progressive `commercial_auto_standard` + `variant_a` still fail on missing `AUTO_LIAB_PD`/`UM_CSL`/`UIM_CSL`, `RENTAL.per_occurrence`, and comparator `"null"` string identity on COMP/COLL (see handoff notes below). `liability_limit` CSL drift **fixed** by canonical derive.

**In progress (uncommitted):** `.gitignore` — ignore review diff temp files + `logs/app.log`. `logs/app.log` local churn only.

**Security:** Gemini API key pasted in Cursor chat during accuracy runs — rotate in Google AI Studio.

**Progressive accuracy triage (for Codex/next session):**

1. **P0 comparator** — normalize `"null"` identity strings; dedupe `required_coverages` duplicate errors; clean golden JSON nulls.
2. **P1 prompts** — UM/UIM/statutory PD/rental limit recall on full-policy extract; `ACCURACY_FORCE_REFRESH=1` re-run.
3. **P2 fixtures** — replace/add PDFs under `tests/data/progressive/declarations_page/` with clearer dec layouts.

---

## 2026-06-29 — daily sync (heavy)

**Branch:** `wip/extraction-pipeline-decompose` — up to date with origin (0 commits ahead)
**Mode:** heavy — triggered by: 12 commits today, 91 distinct files, ≥3 blast-radius domains
**Grouped changes:**

- **Backend platform** — `AppRuntime` + `core/application/*` decoupling across policy query/persistence, review, portfolio, admin/backup/audit, telemetry, COI workflow; `core/services.py` thinned to facade; architecture boundary tests added.
- **Extraction + canonical** — pipeline decomposition (`4be1302`); thermos remediation + canonical limits derive (`af52c1f`); coverage vocabulary, comparator hardening, signal-audit helpers, progressive golden updates (`14f95cd`); `cache_version` bumped.
- **COI + views** — Create COI routes policy picker + workflow through `AppRuntime` (`627bb70`); Gmail OAuth/draft UI intentionally remains in Streamlit.
- **Docs + hygiene** — ExecPlan guide, AGENTS slim-down, handoff/execplan sync, `.gitignore` for review temps and logs; accidental MSI removed from tree (still in git history).

**Blast-radius coverage:**

| Domain | Docs updated | Deferred |
|--------|--------------|----------|
| Backend platform | `backend_domain_platform.md`, `HANDOFF` | — |
| Extraction | `EXTRACTION.md`, execplans | Live accuracy re-run after `14f95cd` |
| Schema / Alembic | — (no migration today) | — |
| Backfill scripts | — (untouched) | `TODO.md` §1 prod backfill still open |
| COI workflow | `HANDOFF`, `backend_domain_platform.md` | Gmail draft decomposition |

**Risk flags:** No Alembic edits today; legacy production backfill not run; `node-v24.18.0-x64.msi` in git history; extraction `cache_version` bumped — golden refresh recommended before merge.

**Docs updated:** `docs/HANDOFF_2026-06.md` (this section; HEAD + Create COI status)

**Verification:** `.venv/Scripts/python -m pytest tests/ -v --ignore=tests/test_accuracy.py` — exit 0 — 365 passed, 1 skipped

**In progress (uncommitted):** `docs/HANDOFF_2026-06.md` — EOD daily sync section + HEAD/Create COI status fixes (doc-only).

---

## 2026-06-29 - backend/domain platform decoupling pass

**Branch:** `wip/extraction-pipeline-decompose`

**User-visible behavior:** intended unchanged. Streamlit + SQLite remains the active app path; no HTMX/Postgres cutover, billing, payment, prompt, schema, or migration changes.

**What changed:**

- Added living ExecPlan: `docs/execplans/completed/backend_domain_platform.md`
- Thermos remediation (2026-06-29): `docs/execplans/completed/thermos_remediation_2026-06-29.md` — policy service split, export-audit fix, portfolio boundary, shared normalization/COI constants
- Added framework-neutral runtime and service boundary: `core/platform/config.py`, `core/platform/runtime.py`
- Added application service modules: `core/application/context.py`, `policy_services.py`, `coi_workflow.py`, `admin_service.py`, `telemetry_queries.py`
- Added tests and backend import guardrails: `tests/test_platform_runtime.py`, `tests/test_application_services.py`, `tests/test_architecture_boundaries.py`
- Narrowly routed COI filename/signature/validation helpers in `views/create_coi.py` through `core.application.coi_workflow`

**Verification so far:**

- `python -m pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py tests/test_bulk_logic.py tests/test_coi_gmail_actions.py tests/test_create_coi_gmail_ui.py -v` - 49 passed
- `python -m pytest tests/ -v --ignore=tests/test_accuracy.py` - 312 passed, 1 skipped
- `streamlit run app.py` smoke on `http://127.0.0.1:8599` - HTTP 200, process stopped
- Playwright CLI smoke on `http://127.0.0.1:8605` with `--browser msedge` - rendered Sign in screen, saved `output/playwright/streamlit-sign-in.png`, console check reported 0 warnings/errors

**Playwright note:** The `.sh` wrapper cannot run in this Windows shell because `bash` is unavailable, so the smoke used `npx --yes --package @playwright/cli playwright-cli` directly. System Chrome was unavailable; Microsoft Edge worked.

**Second-stage backend/domain update:**

- `core.services.PolicyService` is now a compatibility facade; policy query and persistence implementation lives in `core.application.policy_services`.
- `views/telemetry.py` renders data from `TelemetryQueryService`; the remaining private helper names are backend aliases for existing tests.
- Admin reset and retention controls in `app.py` call `AdminService` through `AppRuntime`, with `core.platform.streamlit_adapter` translating Streamlit secrets/session values into `RuntimeSettings`.
- `views/create_coi.py` now uses `COIWorkflowService` for COI email helpers, single PDF payload generation, and bulk holder PDF preparation while keeping Streamlit cache/ZIP/table rendering in the view.

**Second-stage verification:**

- `python -m pytest tests/ -v --ignore=tests/test_accuracy.py` - 317 passed, 1 skipped
- Streamlit smoke on `http://127.0.0.1:8611` - HTTP 200, process stopped
- Playwright CLI smoke on `http://127.0.0.1:8612` with `--browser msedge` - rendered Sign in screen, console check reported 0 warnings/errors

**Policy review boundary continuation:**

- Added `core.application.policy_review.PolicyReviewService` and `AppRuntime.policy_review()`.
- `views/process_policies.py` now routes bulk extracted-policy save, manual policy save, endorsement save, related-policy save, duplicate preview, and reviewed save through `PolicyReviewService`.
- The Streamlit page still owns widgets, PDF preview, toasts, review queue state, and reruns; no HTMX/Postgres cutover, Alembic migration, extraction prompt/schema, or coverage ontology change.
- Focused verification: `pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py -q` - 20 passed; `pytest tests/test_policy_search.py tests/test_policy_update_diff.py tests/test_duplicate_detection.py -q` - 26 passed.
- Full continuation verification: `pytest tests/ -v --ignore=tests/test_accuracy.py` - 321 passed, 1 skipped; Streamlit smoke on `http://127.0.0.1:8613` returned HTTP 200 and the temporary process was stopped.

**Portfolio/database boundary continuation:**

- Added `core.application.portfolio.PortfolioService` and `AppRuntime.portfolio()`.
- `views/dashboard.py` now receives `app_runtime` and uses `PortfolioService.dashboard()` for totals, daily usage spend, expiration buckets, carrier distribution, expiration timeline, and recent policies.
- `views/database_page.py` now receives `app_runtime` and routes policy/customer search and count, policy update/delete, related-policy display, and completeness scoring through `PortfolioService`.
- `views/edit_dialog.py` accepts the portfolio service without importing the legacy `PolicyService` type. Streamlit still owns AgGrid/table rendering, tabs, dialogs, customer pagination state, exports, delete confirmation, session cleanup, and reruns.
- Focused verification: `pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py -q` - 23 passed; `pytest tests/test_customer_database.py tests/test_policy_search.py tests/test_policy_search_bounded.py -q` - 30 passed.
- Final portfolio verification: `pytest tests/ -v --ignore=tests/test_accuracy.py` - 324 passed, 1 skipped; Streamlit smoke on `http://127.0.0.1:8614` returned HTTP 200 and the temporary process was stopped.

**Operational admin/backup boundary continuation:**

- Added `core.application.backup_service.BackupService` and `AppRuntime.backup()`.
- `views/settings_backup.py` now routes unified backup import/export, database import preview/merge, holder import/export, and holder reload telemetry through `BackupService`.
- `views/admin_users.py` now routes pending-user overview, approve, and deny actions through `AdminService`; API-key update audit recording also moved to `AdminService`.
- `views/audit_log.py` now receives `app_runtime` and routes filter option loading, paged queries, sanitized export, and export audit recording through `AuditService`.
- Streamlit still owns settings modal rendering, upload/download widgets, button clicks, pagination state, session-state holder refresh, success/error display, and reruns.
- Focused verification: `pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py -q` - 28 passed; `pytest tests/test_app_auth.py tests/test_audit.py tests/test_db_import.py tests/test_backup_credentials.py tests/test_coi_holders.py -q` - 29 passed.
- Final operational verification: `pytest tests/ -v --ignore=tests/test_accuracy.py` - 329 passed, 1 skipped; Streamlit smoke on `http://127.0.0.1:8615` returned HTTP 200 and the temporary process was stopped.

---

## 2026-07-01 — daily sync (heavy)

**Branch:** `wip/extraction-pipeline-decompose` — **1 commit ahead** of `origin/wip/extraction-pipeline-decompose`  
**Mode:** heavy — triggered by: ≥25 files changed in session commit (`1ab9b84`, 30 files)

**Grouped changes:**

- **Application services** — `COIDeliveryService`, `AuthWorkflowService`, `ExtractionRunService`; `PortfolioService.record_database_export()`; `PolicyReviewService` endorsement parent lookup; `scope` added to audit metadata allowlist (`core/audit.py`).
- **UI** — `views/create_coi.py` decomposed into `views/coi/{page_context,form_state,holder_ui,preview_ui,bulk_ui,gmail_draft_ui}.py`; `CreateCOPageContext` bundles runtime services per render.
- **App shell** — `app.py` auth/Gmail OAuth via `AuthWorkflowService`; telemetry page runtime-injected.
- **Tests** — AST guardrails ban direct `AuditService`/`TelemetryService`/`log_event` in views; behavior tests for delivery, extraction runs, portfolio export audit.
- **Docs** — `backend_domain_boundary_cleanup_2026-07-01.md`, gap-fill and thermo remediation execplans; `backend_domain_platform.md` and `AGENTS.md` synced.

**Blast-radius coverage:**

| Domain | Docs updated | Deferred |
|--------|--------------|----------|
| Application services / AppRuntime | `backend_domain_platform.md`, `AGENTS.md`, boundary cleanup execplan | — |
| COI + Gmail views | `HANDOFF_2026-06.md`, `AGENTS.md` | `README.md` (structure note only) |
| Audit metadata | `boundary cleanup execplan` | `DATABASE.md` (no schema change) |
| Auth shell | execplans | — |
| Extraction pipeline | — | unchanged this commit |

**Risk flags:** None — no schema, Alembic, extraction prompt, or cache-version changes.

**Docs updated:** `AGENTS.md`, `docs/execplans/completed/backend_domain_platform.md`, new execplans under `docs/execplans/completed/`, this handoff section.

**Verification:** `.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py` — exit `0` — **398 passed**, 1 skipped.

**In progress (uncommitted):** `docs/.~lock.Ayaz May Invoice 2026.xlsx#` only (Office lock file; ignore).

---

## 2026-07-02 — daily sync (heavy)

**Branch:** `main` — **up to date** with `origin/main` (HEAD `f74aa83`)  
**Mode:** heavy — triggered by: 15 commits today, ≥25 distinct files, ≥3 blast-radius domains, schema + integration combo

**Grouped changes:**

- **Backend platform (morning)** — Boundary cleanup (`1ab9b84`): COI view split, `COIDeliveryService`, `AuthWorkflowService`, `ExtractionRunService`, AST guardrails. Polish (`4ac1b40`): `views/process_policies_extraction.py`. Phase 1 backfill + database reports (`a6cf68d`): `DatabaseReportService`, `scripts/backfill_policy_naic.py`, ExecPlan archive.
- **Enterprise schema** — Identity, lifecycle, provenance, transactions (`cb7d106`); six Alembic revisions; `IdentityService`, `PolicyLifecycleService`, `DocumentProvenanceService`, `PolicyTransactionService`; Postgres migrate/reconcile scripts; enterprise backfill trio.
- **Bitrix premium sync** — Scheduled auto-sync (`950d956`), external premium snapshots + always-on CRM cache (`1372c62`, `c6c268e` idempotent migration), `SyncRunSummary` DTO panel (`8a2ef72`, `652bd9a`); `BITRIX_AUTO_SYNC` scheduler; `scripts/backfill_premium_source.py`.
- **Thermo + integrity** — Unified `_finalize_new_policy()` (`5027dce`); enterprise integrity + maintainability remediation (`cf76e8e`): import FK nulling, `policy_collection_sync`, `coi_summary_save`, review UI split (`process_policies_review_*`), `coi_draft_flow`, backfill CLI, Alembic stamp helper.
- **Process Policies UX** — Policy update diff display module (`f74aa83`): readable duplicate/update preview on review screen.
- **Extraction pipeline** — unchanged (no `cache_version` bump, no prompt/schema edits).

**Blast-radius coverage:**

| Domain | Docs updated | Deferred |
|--------|--------------|----------|
| Backend platform / AppRuntime | `AGENTS.md`, execplans, `HANDOFF` | — |
| Enterprise schema + backfill | `DATABASE.md` §deploy order 7–9, `enterprise_database_evolution.md`, `POSTGRES.md`, `TODO.md` §5/§6 | Prod enterprise backfill dry-run on Streamlit copy |
| Bitrix sync + external premium | `bitrix_scheduled_premium_sync.md`, `DATABASE.md` §Bitrix dual storage, `README.md`, `TODO.md` §9 | Ranked multi-signal matching |
| Thermo / integrity | Completed execplans, `HANDOFF` thermo note | `process_policies_review_form.py` ~669 lines (future split) |
| Process Policies review UI | `HANDOFF`, thermo execplans | — |
| Extraction pipeline | — | `EXTRACTION.md` unchanged |

**Risk flags:** Six new Alembic revisions — use `stamp_alembic_head_if_current.py` on init_db-only SQLite before `alembic upgrade head`. `c6c268e` rewrote `b6c7d8e9f0a1` for SQLite idempotency (exception to immutable-migration rule). Enterprise + Bitrix backfills required after backup import (see `DATABASE.md` deploy order steps 7–9). No extraction golden refresh needed.

**User-visible behavior:** Process Policies review shows clearer policy-update diffs; Bitrix auto-sync applies matched premiums on schedule (6h default) while protecting extraction/manual premiums; enterprise tables dual-write on save; Database Reports unchanged from morning pass.

**Docs updated:** `AGENTS.md`, `docs/DATABASE.md` (deploy order 7–9, Alembic note), `docs/TODO.md`, `docs/HANDOFF_2026-06.md`, execplans under `docs/execplans/completed/` and `bitrix_scheduled_premium_sync.md`.

**Verification:** `.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py` — exit `0` — **483 passed**, 3 skipped.

**In progress (uncommitted):** `scripts/backfill_commercial_customer_cleanup.py` (commercial org entity-type cleanup — not yet committed); `data/coi_holders.json` (operational holder edits); `logs/app.log` (runtime noise — do not commit).

---

## 2026-07-08 — daily sync (heavy)

**Branch:** `main` — **2 commits ahead** of `origin/main` (`0c787c0`, `b7a9bfd`)
**Mode:** heavy — triggered by: ≥25 distinct files, ≥3 blast-radius domains (extraction, vehicle contract, policy diff UI)

**Grouped changes:**

- **Roadmap / enterprise DB planning** — `c49a84a`: comprehensive PostgreSQL/multi-tenant design spec in `docs/database report.md`; commercial customer cleanup backfill script; COI holders data; roadmap simplification draft in `.todo-branch.txt` (not yet merged into `docs/TODO.md`).
- **Vehicle VIN/GVW contract** — `1654239`, `fc97328`: `parse_gvw_pounds`, `parse_vehicle_year`, `sanitize_vehicle_editor_rows`; extraction assembly + review/editor sanitization; `normalize_vehicle_records.py --overflow-gvw-only`; smoke script for Rebber vehicle editor; `CACHE_VERSION` bump via `vehicle_utils.py` hash.
- **GL extraction / memorandum** — `0c787c0`, `b7a9bfd`: consolidated `apply_gl_flat_repairs()` in `gl_flat_limits.py`; `derive_legacy_gl_flat_fields` and limit diff helpers in `core/policy_limits.py`; COI summary GL routing with ambiguous multi-policy skip; execplan `gl_extraction_remediation_2026-07.md`.
- **Policy update diff / review UI** — `b7a9bfd` + uncommitted WIP: GL limit changes visible in update-diff preview for memo re-extracts; `core/collection_compare.py` extracts shared driver/collection signatures from `history_service` (not yet committed).
- **Agent guide** — uncommitted `AGENTS.md` blast-radius row for `collection_compare.py`.

**Blast-radius coverage:**

| Domain | Docs updated | Deferred |
|--------|--------------|----------|
| Enterprise DB planning | `AGENTS.md` index → `docs/database report.md` | Merge `.todo-branch.txt` roadmap into `docs/TODO.md`; remove `.todo-branch.txt` / `.todo-diff.txt` from repo if accidental |
| Vehicle GVW/year | `docs/TODO.md` §3, `docs/DATABASE.md` deploy step 3 (`--overflow-gvw-only`) | Prod dry-run `--overflow-gvw-only` on backup copy |
| GL extraction / limits | `docs/EXTRACTION.md`, `gl_extraction_remediation_2026-07.md` (committed earlier today) | `test_accuracy.py` rebaseline not required (no prompt/schema change) |
| Collection compare / driver diff | `AGENTS.md` (uncommitted) | Commit WIP module + tests |
| Commercial customer cleanup | — | `scripts/backfill_commercial_customer_cleanup.py` deploy note in `DATABASE.md` |

**Risk flags:** Two unpushed commits on `main`. `vehicle_utils.py` and `gl_flat_limits.py` changes auto-bump extraction cache — expect cache misses on re-extract. No Alembic edits. Legacy overflow GVW rows need targeted `--overflow-gvw-only` backfill on production copies. **Test regression:** `test_normalize_policy_data_overlays_coi_summary_limits_before_reconcile` fails on committed HEAD — fix before push.

**Docs updated:** `docs/DATABASE.md`, `docs/TODO.md` §3, `AGENTS.md` (index + uncommitted blast-radius row), this handoff section.

**Verification:** `.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py` — exit `1` — **526 passed**, 3 skipped, **1 failed** (`test_policy_normalization.py::test_normalize_policy_data_overlays_coi_summary_limits_before_reconcile` — `normalize_policy_data` uses stale `policy_data` ref after `overlay_coi_summary_limits_into_policy` replaces `extraction_result["policy"]`; regression from unpushed GL work). Targeted domain tests: **75 passed**.

**In progress (uncommitted):** `core/collection_compare.py`, `tests/test_collection_compare.py`, driver-diff wiring in `history_service.py`, `policy_factory.py`, `policy_query.py`, review/diff views, `AGENTS.md` blast-radius row.

---

## 2026-07-09 — daily sync (heavy)

**Branch:** `feat/reefer-breakdown-coi` — **up to date** with `origin/feat/reefer-breakdown-coi`; **4 commits ahead** of `origin/main` (`90d17ab` … `2acc60a`; `6f7d719` already on `main`)
**Mode:** heavy — triggered by: 5 commits today, ≥75 distinct files, ≥3 blast-radius domains, schema + extraction combo in `2acc60a`

**Grouped changes:**

- **Collection compare / policy update diff** — `6f7d719` (on `main`): shared driver/collection signatures in `core/collection_compare.py`; wired through `history_service`, `policy_factory`, `policy_query`, review/diff views; docs sync.
- **Reefer Breakdown + memo deterministic repairs** — `90d17ab`: ontology `CARGO_REEFER`; separate `reefer_*` / `has_reefer` slots; COI nested UI + split PDF; `memo_cargo_reefer.py`, `memo_physical_damage.py`, collapsed-text fix in `gl_flat_limits.py`; coi_summary schema/prompt/save/backfill; Process Policies Reefer + VIN Comp/Coll review; `CACHE_VERSION` hashes new memo modules.
- **Kimpho accuracy golden** — `84e7280`: live PDF/JSON pair under `tests/data/geico/memorandum/`; expanded geico critical fields in `tests/accuracy_config.py`; COI golden null flats for new criticals.
- **Memo review / assembly integrity** — `35ab950`: Coverage Type labels, single-policy coverage synthesize, review/save fallbacks in `process_policies_review_form.py`; Kimpho golden refresh; ExecPlan `review_screen_memo_coverage_integrity.md`.
- **Extraction enterprise hardening + noop re-extraction** — `2acc60a`: `ExtractionRun` persistence + Alembic `c9f0a1b2d3e4` / `d0e1f2a3b4c5`; durable run provenance, correction deltas, noop re-extraction diff integrity; evaluation manifest/CI scaffold; expanded `collection_compare` ORM rehydration; ExecPlans `extraction_enterprise_hardening.md`, `re_extraction_diff_integrity.md`.

**Blast-radius coverage:**

| Domain | Docs updated | Deferred |
|--------|--------------|----------|
| Collection compare / update diff | `AGENTS.md`, `docs/HANDOFF_2026-06.md`, `docs/TODO.md` (in `6f7d719`) | — |
| Reefer / cargo limits + COI | `docs/EXTRACTION.md`, `docs/DATABASE.md`, Kimpho ExecPlan | Optional GL premises/med-exp review fields |
| Memo extraction + review UI | `review_screen_memo_coverage_integrity.md`, `docs/EXTRACTION.md` | Progressive commercial-auto accuracy failures |
| Accuracy goldens | `docs/EXTRACTION.md`, `docs/TODO.md` out-of-scope note | Full accuracy matrix until more PDFs supplied |
| Extraction audit / noop re-extraction | `docs/DATABASE.md`, `docs/EXTRACTION.md`, execplans; `AGENTS.md` index (EOD sync) | Populate 40-fixture release corpus per enterprise hardening ExecPlan |
| Agent guide | Active branch, new execplan index links | Archive Kimpho/review execplans under `completed/` after merge |

**Risk flags:** Prompt/schema + `cache_version` changed — expect extraction cache misses on re-extract. Two new Alembic revisions — run `scripts/stamp_alembic_head_if_current.py` on SQLite before `alembic upgrade head`. Extraction-run migration handles pre-created `init_db()` tables. No legacy `scripts/backfill_*` deploy-order change for reefer (save-time synthesis only). `.github/workflows/extraction-quality.yml` added — needs `GEMINI_API_KEY` secret for CI accuracy gate.

**Docs updated:** `AGENTS.md` (execplan index), `docs/DATABASE.md` (Alembic 2026-07-09 note), this handoff section.

**Verification:** `.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py` — exit `0` — **571 passed**, 3 skipped. Targeted domain tests (`test_extraction_runs`, `test_collection_compare`, `test_policy_update_diff*`, `test_memo_coverage_repairs`, `test_gl_flat_limits`, `test_policy_limits`, `test_extraction_assembly`, `test_process_policies_review_form`, `test_application_services`) — **97 passed**. Live `test_accuracy.py` not re-run this sync (`GEMINI_API_KEY` required).

**In progress (uncommitted):** `views/process_policies_review_form.py` (large refactor), `views/process_policies_review.py`, `assets/style.css`, `data/coi_holders.json` (operational holder edits — handoff only).

---

## Open next steps

1. **[P0] Manual smoke** — Process Policies: Kimpho memo extract → review (Coverage Type labels, Has GL/Auto/Cargo/Reefer, synthesized coverages, VIN Comp/Coll) → save → re-upload (noop diff + `extraction.noop_matched` audit); Create COI: Cargo + nested Reefer Breakdown PDF split.
2. **[P0] Finish/commit review-form WIP** — uncommitted `process_policies_review_form.py` / `process_policies_review.py` refactor; run targeted review-form tests before commit.
3. **[P1] PR / merge to `main`** — open PR for 4 commits ahead of `main`; run `alembic upgrade head` (or stamp helper) on Streamlit Cloud after merge; reset `AGENTS.md` Active branch to `main` on merge.
4. **[P1] Enterprise backfill on production copy** — Dry-run then `--apply`: `backfill_party_account_from_customers`, `backfill_policy_master_term`, `backfill_policy_transactions`, `backfill_premium_source` per `docs/DATABASE.md` steps 7–9.
5. **[P1] GVW overflow backfill** — Dry-run `scripts/normalize_vehicle_records.py --overflow-gvw-only --db insurance_data.db` on backup copy; apply if counts look correct.
6. **[P2] Live accuracy** — `pytest tests/test_accuracy.py` with `GEMINI_API_KEY`; Kimpho + COI goldens expected green; Progressive `commercial_auto_*` may still fail (see §2026-06-29).
7. **[P2] Extraction quality CI** — configure `GEMINI_API_KEY` GitHub secret for `.github/workflows/extraction-quality.yml`; populate release corpus per `extraction_enterprise_hardening.md`.
8. **[P2] Optional Kimpho follow-ups** — GL premises/med-exp flat fields on review; archive Kimpho/review execplans under `docs/execplans/completed/` after merge.
9. **[P2] Commercial customer cleanup** — Dry-run `scripts/backfill_commercial_customer_cleanup.py` on backup copy.
10. **[P2] Roadmap cleanup** — Merge `.todo-branch.txt` simplification into `docs/TODO.md` or delete draft artifacts from repo.
11. **[P3] Re-run all backfill scripts** after any Settings backup import (enterprise FKs nulled on import).

---

*Generated from Cursor session handoff request. Do not edit the plan file `pre-api_platform_roadmap_d7501874.plan.md` — use this doc for team onboarding instead.*

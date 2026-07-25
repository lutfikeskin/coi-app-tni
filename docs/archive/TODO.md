# TODO - Insurance Document Platform

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

Tracked work items for the broader InsuranceProject roadmap. This deployment copy (`TNI COI App`) stays Streamlit-focused until replacement workflows are production-ready. Larger product work should land in the main repository first, then be ported here only when it is stable enough for the internal app.

**Status key:** `[ ]` not started, `[~]` in progress, `[x]` done

---

## Current stage snapshot

The app is still a working Streamlit + SQLite deployment. The strongest completed foundation work is the data-contract cleanup:

- [x] Coverage limits now persist as normalized integer-backed coverage rows.
- [x] VIN validation, NHTSA lookup, vehicle normalization, and vehicle display rules are implemented.
- [x] NAIC normalization is centralized and active for new saves and review flows.
- [x] SQLite startup is serialized across workers to avoid concurrent `init_db()` races.
- [x] Legacy production rows backfilled before the next database/platform phase — **Phase 1 §1 complete 2026-07-02** (backup copy + production import verified).
- [ ] PostgreSQL, Railway deployment, the FastAPI/Jinja/HTMX frontend, and provider APIs (EZLynx/IVANS) are future phases.
- [x] Bitrix premium import + scheduled auto-sync (2026-07-02) — see `docs/TODO.md` §9.

The practical next milestone is not "rewrite the app." It is: finish production-data backfill, stabilize service boundaries, then migrate or integrate one workflow at a time.

---

## How to read this doc

Sections are ordered by recommended execution sequence, not by topic importance. Each phase should leave the current app usable.

### One-line summary

```text
Data backfill -> Postgres/service layer -> Ops/Railway -> HTMX/Jinja web UI -> Integrations
     (1-4)              (5-6)              (7)               (8)           (9-11)
```

### Phased roadmap

| Phase | Sections | Goal |
|-------|----------|------|
| 1 - Data contracts | 1 -> 2 -> 3 -> 4 | Finish canonical vehicles, coverages, limits, and NAIC before schema or UI migration |
| 2 - Platform foundation | 5 -> 6 | Move toward Postgres and shared services while keeping Streamlit functional |
| 3 - Ops and deployment | 7 | Prepare Railway, secrets, workers, storage, backup, and CI/CD |
| 4 - UI migration | 8 | Build FastAPI + Jinja + HTMX in this repo on the migration branch; Streamlit stays production on `main` until each workflow cuts over |
| 5 - Integrations | 9 -> 10 -> 11 | Add Bitrix first, then EZLynx/IVANS-style provider adapters |

### What can run in parallel

- Sections 2 and 3 can overlap once Section 1's vehicle and coverage field list is fixed.
- Section 4 can run in parallel with Section 3 after the policy/insurer model is defined.
- Section 6 can start while Postgres is being designed, as long as service extraction does not change behavior.
- Bitrix premium-import design can start after the service boundary is clear; writes should wait for audit and data-model decisions.

### Main mistake to avoid

Do not treat this as a single rewrite. Keep Streamlit working for CCMs while adding the FastAPI/Jinja/HTMX presentation one vertical slice at a time. Both presentations call the same application services; templates and routes do not duplicate domain behavior. See [`docs/FRONTEND_STRATEGY.md`](FRONTEND_STRATEGY.md).

Target migration shape:

```text
Streamlit UI (production)     FastAPI + Jinja + HTMX (migration)
            |                              |
            +---------- AppRuntime + application services --------+
                                      |
                               SQLAlchemy models
                                      |
                      SQLite now, shared Postgres before web writes
```

### Agentic coding guardrails

Use small, scoped coding tasks. Avoid broad prompts like "migrate the whole app to HTMX" or "integrate Bitrix."

Each coding task should define:

- Goal: one workflow or one module only.
- Allowed files: specific paths.
- Not allowed: unrelated schema changes, extraction behavior changes, broad UI rewrites, or provider logic inside views.
- Verification: exact tests or manual flow to run.

Good examples:

- "Extract policy update logic from `views/...` into `PolicyService` with tests."
- "Add a read-only `/api/policies/:id` route using existing `PolicyQueryService` with tests."
- "Create a Bitrix premium import matcher with mocked API responses."
- "Add a review screen for applying matched Bitrix premiums."

---

## Dependency diagram

```mermaid
flowchart TD
    subgraph phase1 [Phase 1 - Data contracts]
        S1[1 Coverage + vehicle normalization]
        S2[2 Coverage limits integers]
        S3[3 VIN + NHTSA]
        S4[4 NAIC global]
        S1 --> S2
        S1 --> S3
        S1 --> S4
    end

    subgraph phase2 [Phase 2 - Platform foundation]
        S5[5 PostgreSQL production schema]
        S6[6 Shared service layer]
    end

    subgraph phase3 [Phase 3 - Ops]
        S7[7 Railway production prep]
    end

    subgraph phase4 [Phase 4 - UI]
        S8[8 FastAPI + Jinja + HTMX]
    end

    subgraph phase5 [Phase 5 - Integrations]
        S9[9 Bitrix premium import]
        S10[10 Bitrix memorandum automation]
        S11[11 EZLynx + IVANS adapters]
    end

    phase1 --> S5
    S5 --> S6
    S6 --> S7
    S7 --> S8
    S6 --> S9
    S9 --> S10
    S6 --> S11
```

---

## Phase 1 - Data contracts

Define canonical data shapes before schema freeze, Postgres migration, integrations, or UI rewrite.

### 1. Coverage and vehicle info normalization

- [~] Standardize vehicle fields end-to-end: `year`, `make`, `model`, `vin`, `type`, `chassis`, `body`, `gvw` - VIN/NHTSA storage, lookup, and display contract is complete; legacy backfill/export audit remains
- [~] Normalize coverage ontology codes and families consistently across extraction, DB, COI output, and exports - canonical coverage rows and integer limits are enforced; remaining work is broader ontology/export audit
- [x] Single canonical shape in extraction schemas -> services save -> UI display -> COI PDF - coverage limits, VIN normalization, and NAIC resolution are complete; **legacy backfill verified 2026-07-02** on backup copy + production import
- [x] Backfill / migrate existing records with inconsistent or legacy string values (**blocks Phase 2**) — backup copy + production import done 2026-07-02; re-run after pre-migration backup imports only

New saves already normalize; ~324 policies on local copy backfilled 2026-07-02. Run on a backup copy first; see `docs/DATABASE.md` deploy order and `docs/execplans/completed/phase1_legacy_backfill_2026-07.md`.

- [ ] Export production SQLite backup from Settings (fresh export before any future import rollback)
- [x] Dry-run + apply `scripts/migrate_policy_limits_to_coverages.py` on backup copy (2026-07-02: 254 migrated, 67 ok_existing, 3 skipped, 0 manual_review)
- [x] Dry-run + apply `scripts/normalize_vehicle_records.py` on backup copy (`--skip-nhtsa`; 2026-07-02: 1 vehicle changed; VIN persistence fixed in script)
- [x] Add + run policy NAIC backfill script — [`scripts/backfill_policy_naic.py`](../scripts/backfill_policy_naic.py) (2026-07-02: 248 resolved on backup copy, 0 missing NAIC after apply)
- [x] Re-normalize stored `vehicles.vin` under the 2026-06 VIN contract (included in `normalize_vehicle_records.py` apply after VIN persist fix)
- [x] `alembic upgrade head` after coverage migration on **production** (2026-07-02: prod schema already at head via `init_db`; legacy limit columns absent; `alembic_version` stamped `b0c1d2e3f4a5` on migrated export)
- [ ] Re-run scripts after Settings backup imports that restore pre-migration strings

**Simple explanation:** New data is cleaner now, but old production rows still need to be brought forward. This step prevents the Postgres migration, Bitrix matching, and future UI from inheriting old string formats and inconsistent vehicle values.

**Touchpoints:** `scripts/migrate_policy_limits_to_coverages.py`, `scripts/normalize_vehicle_records.py`, `scripts/backfill_policy_naic.py`, `utils/naic_utils.py`, `utils/vehicle_utils.py`, `core/database.py` (`Vehicle`, `Coverage`, `Policy`), `utils/exporter.py`, `tests/test_backfill_scripts.py`, `docs/DATABASE.md`, `docs/execplans/completed/phase1_legacy_backfill_2026-07.md`

---

### 2. Coverage limits - normalized storage, formatted display

- [x] Store all limit amounts as integers in whole dollars (`core/coverage_persistence.py`, `coerce_limit_int`)
- [x] DB columns use `Integer` (`per_person`, `per_accident`, `combined_single_limit`, `aggregate`, etc.) - enforced on ingest via save helpers
- [x] Coerce string limits from extraction (`"$1,000,000"`, `"1M"`, `"500K"`) and legacy policy columns at save/migration time
- [x] Display layer formats for humans: `$1M` / `$500K` shorthand and full amounts in `core/display_format.py`
- [x] COI PDF field population uses formatted strings via `core/coi_payload` + `core/policy_limits`; database stores integers
- [x] Golden tests and accuracy fixtures assert normalized values, not display strings

**Simple explanation:** The database stores clean numbers. Streamlit, future Jinja templates, exports, and COI PDFs format those numbers for people at the display boundary.

**Touchpoints:** `core/database.py` (`Coverage`), `core/services.py`, `views/create_coi.py`, `modules/extraction/schemas.py`

---

### 3. VIN + NHTSA - vehicle make, model, and type

- [x] Harden VIN validation (17-char, excluded letters) before NHTSA lookup
- [x] Fix/enhance NHTSA vPIC decode path (`utils/vehicle_utils.py` -> `decode_vin_nhtsa`)
- [x] When extraction omits make/model, backfill from NHTSA decode and persist to DB
- [x] Unify vehicle `type` classification: NHTSA body class + GVWR + keyword fallback (`refine_vehicle_type`)
- [x] Cache NHTSA responses to reduce API calls and handle rate limits / offline gracefully
- [x] COI vehicle descriptions should use normalized make/model from DB or NHTSA, not raw extraction strings
- [x] Parse and sanitize `gvw` and `year` on extraction, review editors, and save (`parse_gvw_pounds`, `parse_vehicle_year`, `sanitize_vehicle_editor_rows`; 2026-07-08)

**Simple explanation:** When the memo has a VIN but weak vehicle text, the app can now fill missing details from NHTSA and store the cleaned result. GVW and model year are coerced at ingest so overflow values and junk year strings do not persist.

**Touchpoints:** `utils/vehicle_utils.py`, `utils/vehicle_display.py`, `views/create_coi.py`, `views/edit_dialog.py`, `views/process_policies_review_form.py`, `tests/test_coi_vehicle_description.py`, `tests/test_vehicle_utils.py`

**Completion note:** Section 3 is complete across the existing implementation plus the 2026-06 VIN contract cleanup and 2026-07-08 GVW/year hardening: strict `normalize_vin()` gates NHTSA and coverage identity keys; `_vin_for_storage` preserves invalid visible text for operator review; `refine_vehicle_type()` owns the persisted `vin` output; `normalize_vehicle_records.py --overflow-gvw-only` clears legacy overflow GVW rows on production copies.

---

### 4. NAIC - global carrier identifier

- [x] Treat NAIC as a first-class, globally consistent field (not ad hoc per workflow)
- [x] Centralize carrier -> NAIC resolution (today: `utils/naic_utils.py` mapping + `Policy.naic_number`)
- [x] Ensure NAIC flows through: extraction -> database -> COI PDF (`data/pdf_fields.txt` insurer fields) -> exports
- [~] Expand carrier registry beyond Progressive/GEICO hardcoded map; resolver supports deterministic local registry, broader carrier data additions remain
- [x] Validate NAIC format (5-digit) on save; surface missing NAIC in review UI before COI issuance
- [~] Align COI insurer letter codes (A-F) with resolved NAIC per carrier slot - current single-policy slot A is aligned; multi-insurer A-F expansion remains out of scope for this pass

**Simple explanation:** NAIC should be resolved once through `utils/naic_utils.py`, then reused everywhere. Future Bitrix/EZLynx/IVANS imports should feed carrier data into the same resolver instead of adding new carrier-matching logic.

**Touchpoints:** `utils/naic_utils.py`, `core/database.py`, `views/create_coi.py`, `modules/coi/`

**Completion note:** Section 4 resolver logic is fully centralized in `utils/naic_utils.py` (`normalize_naic`, `resolve_naic_number`, `normalize_policy_naic_fields`, `resolve_review_naic`); `PolicyService` and review UI no longer duplicate NAIC normalization.

---

## Phase 2 - Platform foundation

Persist the contracts in a production-grade database and isolate business logic so Streamlit, FastAPI/Jinja routes, workers, and integrations can share it.

### 5. Database - PostgreSQL production schema

- [ ] Move from SQLite (`insurance_data.db`) to PostgreSQL for production
- [ ] Design enterprise-ready schema: constraints, indexes, FK integrity, audit columns, soft-delete where appropriate
- [x] Serialize SQLite `init_db` across workers (`get_db_engine()` cache + exclusive bootstrap lock - see `docs/DATABASE.md`)
- [ ] Replace SQLite-only `init_db` column-patching with proper Alembic migrations only
- [ ] Connection/config via environment (not hardcoded local file path)
- [ ] Data migration path from existing SQLite deployments
- [ ] Update `core/services.py` save flows, exporters, and backup/import (`core/backup_bundle.py`, `core/db_import.py`) for Postgres
- [ ] Add premium fields needed for Bitrix backfill:
  - [x] `premium_amount`
  - [x] `premium_currency`
  - [x] `premium_source`
  - [x] `premium_synced_at`
  - [x] `premium_match_status`
  - [x] `bitrix_deal_id` on `policies` (reusable integration mapping table deferred)

**Simple explanation:** SQLite is acceptable for the current internal deployment, but production hosting with workers, webhooks, object storage, and provider sync should use Postgres. Do the legacy backfill first so the Postgres schema starts from normalized data.

**Touchpoints:** `core/database.py`, `alembic/`, `core/services.py`, `core/backup_bundle.py`, `core/db_import.py`, `docs/DATABASE.md`

---

### 6. Shared service layer and migration safety

- [ ] Move remaining business logic out of Streamlit views into shared service modules
- [ ] Keep Streamlit pages and future API route handlers thin: load input, call service, render/serialize result
- [ ] Preserve existing behavior while extracting services; add tests before changing workflows
- [ ] Make Streamlit, FastAPI route handlers, workers, and Jinja presenters call the same policy/customer/extraction/COI services during the transition
- [ ] Add or tighten service boundaries:
  - [ ] `PolicyService`
  - [ ] `CustomerService`
  - [x] `ExtractionService` — thin UI wrapper over `modules.extraction.process_pdf` with session injection; pipeline decomposed per `docs/EXTRACTION.md` (2026-06)
  - [ ] `COIService`
  - [ ] `AuditService`
  - [ ] `TelemetryService`
  - [ ] `IntegrationJobService`
  - [ ] `BitrixService`
- [ ] Keep external API calls out of templates, Streamlit pages, and API route handlers
- [ ] Add idempotent job records for long-running extraction, Gmail, Bitrix, and provider work

**Simple explanation:** This is the control point for the whole migration. If business logic lives in shared services, Streamlit can keep working for CCMs while FastAPI routes, Jinja pages, workers, and integrations are added around the same tested behavior.

**Implementation note (2026-06-29):** `docs/execplans/completed/backend_domain_platform.md` is the living ExecPlan for the backend-first decoupling pass. `core.platform.runtime.AppRuntime` now creates framework-neutral services; `core/application` owns policy query/persistence, COI workflow, admin, and telemetry query behavior; `tests/test_architecture_boundaries.py` prevents Streamlit imports under backend packages. Thermos remediation completed in `docs/execplans/completed/thermos_remediation_2026-06-29.md` (`af52c1f`): policy service split, backup export audit fix, canonical extraction limits (`core/extraction_canonical.py`, `core/extraction_compare.py`).

**Implementation note (2026-07-01):** Backend boundary cleanup completed in `docs/execplans/completed/backend_domain_boundary_cleanup_2026-07-01.md` (`1ab9b84`): `COIDeliveryService`, `AuthWorkflowService`, `ExtractionRunService`, `CreateCOPageContext`, Create COI view decomposition (`views/coi/*`), AST guardrails for audit/telemetry in views, portfolio database-export audit. Thermo remediation (`backend_domain_thermo_remediation_2026-07-01.md`) superseded by this pass. Full non-accuracy suite: 398 passed, 1 skipped.

**Implementation note (2026-07-02):** Thermo maintainability remediation complete — `policy_collection_sync`, `coi_summary_save`, review UI split, `coi_draft_flow`, backfill CLI/tests, audit telemetry support, document dedup, Bitrix first-run sync; see `docs/execplans/completed/thermo_maintainability_remediation_2026-07-02.md`. Full non-accuracy suite: 469 passed, 3 skipped.

**Implementation note (2026-07-02):** Enterprise integrity hardening complete — import nulls enterprise FKs, PolicyLink wiring, manual-edit dual-write, unified policy-number normalization, Bitrix stale-run reconcile, Alembic stamp helper; see `docs/execplans/completed/enterprise_integrity_hardening_2026-07-02.md`. Full non-accuracy suite: 456 passed, 3 skipped.

**Implementation note (2026-07-02):** Backend polish (`4ac1b40`): extraction review UI extracted to `views/process_policies_extraction.py`; `AppRuntime.extraction_runs()`. Database reports menu (`a6cf68d`): `DatabaseReportService`, `views/database_reports_ui.py`, exporter extensions — see `docs/execplans/completed/database_report_menu_2026-07.md`. Phase 1 legacy backfill complete — backup copy + production import verified; see `docs/execplans/completed/phase1_legacy_backfill_2026-07.md`. Full non-accuracy suite: 415 passed, 1 skipped.

---

## Phase 3 - Ops and deployment

Make the stack deployable and operable before relying on it for production workflows.

### 7. Railway production prep

- [ ] Use Railway Hobby for migration demos, staging, and early internal testing
- [ ] Move to Railway Pro before production beta or daily business use
- [ ] Use Railway Postgres as the production database
- [ ] Use object storage for PDFs, generated COIs, uploaded memorandums, and backup bundles
- [ ] Add a worker service for long-running extraction, Gmail, Bitrix, and provider jobs
- [ ] Add Redis or another queue backend if using RQ/Celery-style jobs
- [ ] Add cron/scheduled jobs for retention cleanup, Bitrix reconciliation, provider reconciliation, and missed webhook recovery
- [ ] Authentication and role-based access (admin vs operator)
- [ ] Environment-based secrets and config (no committed `.streamlit/secrets.toml`)
- [ ] Store deployment secrets outside source control:
  - [ ] `GEMINI_API_KEY`
  - [ ] Google OAuth credentials
  - [ ] `GMAIL_TOKEN_ENCRYPTION_KEY`
  - [ ] Bitrix webhook/OAuth secrets
  - [ ] EZLynx/IVANS/provider credentials
- [ ] Observability: structured logging, retention policies, job status, failed-job retry visibility
- [ ] Backup/restore runbook for Postgres plus object storage
- [ ] CI/CD pipeline: pytest gate, migration apply, deploy to staging, then production
- [ ] HTTP, job, artifact, and machine API boundaries needed by the HTMX/Jinja frontend and future integrations
- [ ] Complete related documentation updates (`docs/PROMPTS.md`, `docs/DATABASE.md`, roadmaps)

**Simple explanation:** Railway is a reasonable target after the FastAPI/Jinja/HTMX web layer is stable if the app uses Postgres, workers, scheduled jobs, secrets, and object storage correctly. Do not use local disk as the source of truth for production PDFs or backups.

**Tier guidance:** Hobby is enough while building and staging. Pro is the right default once real users or customer data depend on the hosted app. Enterprise only makes sense if procurement or compliance requires SSO, RBAC, HIPAA BAA, dedicated infrastructure, longer audit retention, or support commitments.

---

## Phase 4 - UI migration

Rebuild presentation on stable backend contracts and shared services, one approved workflow at a time.

### 8. FastAPI + Jinja + HTMX frontend (same repository, isolated branch)

**Supersedes:** the retired React + TypeScript + Vite roadmap and the older abandoned HTMX branches. Canonical strategy: [`docs/FRONTEND_STRATEGY.md`](FRONTEND_STRATEGY.md).

- [x] Create `feat/htmx-jinja-migration` from production `main`; keep production deployment tracking `main`
- [x] Preserve and approve `docs/page-contracts/` as the behavioral baseline
- [x] Add the FastAPI application under `web/`, wired through `AppRuntime` / `core/application/*`
- [x] Add secure PostgreSQL-backed sessions, CSRF, capability authorization, rate limiting, security headers, and typed request/error contracts — **2026-07-13** (on `feat/htmx-jinja-migration`)
- [~] Add workers, Redis dispatch, PostgreSQL job/outbox records, object-backed artifacts, secure uploads, and scheduled reconciliation — **Job/JobOutbox/Artifact + FS/S3 stores + Celery UUID dispatch + beat reconcile/cleanup + cancel/retry scaffolded 2026-07-15**; live MinIO/Postgres soak and production async enablement remain open
- [ ] Keep Streamlit on `main` as production for CCM teams until workflow parity exists
- [x] Implement Wave 0 authentication, shell, navigation, Gmail boundary, and shared feedback — **2026-07-13–14** (Google OIDC, local password, app shell, navigation, Gmail OAuth boundary)
- [x] Implement Wave 1 read-only pages — **2026-07-14**:
  - [x] dashboard
  - [x] customer/policy database
  - [x] policy detail and coverage tables
  - [x] audit and telemetry
- [x] Implement Wave 2 controlled writes (policies) — **2026-07-14**:
  - [x] edit policy fields and collections
  - [x] edit coverages
  - [x] history, conflicts, deletion impact, and confirmation
  - [x] customer identity repair/add-entity web forms (`customers.version` + IdentityService) — **2026-07-15**
  - [x] Bitrix preview, apply, and sync (Increments 1–2 on `/admin/bitrix-premiums`; durable preview ids deferred)
- [~] Implement Wave 3 extraction editable save/skip, duplicate/relationship decisions — **Increments 1–7 (2026-07-15):** history, upload/`extraction.process_pdf` jobs, review editors, Confirm & Save / Discard, durable `review_draft` artifacts; **UX remediation committed `70cb851` (2026-07-17):** failed-job recovery, replay-safe retry, constrained policy-type selector, `WebSettings`→runtime Gemini key bridge / `extraction_api_key_missing`; **2026-07-20 Process Policies UX overhaul** (`process_policies_ux_overhaul`, `f0bfc9d`/`4adffd5`): focused upload, actionable/settled queue, completion fragment, PDF-left review workbench, expanded compare/eval harness. Relationships/endorsement, multi-file batch remain open
- [x] Implement Wave 4 COI single/bulk composition, PDF/ZIP artifacts, and Gmail preparation/reconciliation — **code-complete 2026-07-16:** policy/holder shell + single-PDF + bulk ZIP + coverage/ops + Lienholder vehicles + Custom GL, plus Streamlit form parity (editable insured/holders, Comp/Coll, reactive defaults, coverage warnings), live PDF preview with optional PDF.js, and Gmail single/bulk prepare-confirm-reconcile. **UX remediation committed `70cb851`:** selected-policy rail inset, bounded 10-result holder HTMX search, authoritative driver list/empty state. **2026-07-20 Streamlit visual parity** (`streamlit_visual_parity_2026-07.md`, `445c0aa`–`62dde57`): tokens/shell macros, Create COI composition hierarchy, post-generation download/auto-download/Gmail banner on `/coi/create`, `capture_frontend_parity.py`. Cutover evidence (feature flags, browser/accessibility, operator parity, rollback) remains gated below
- [ ] Implement Wave 5 users, write-only secrets, usage, retention, portable export, and restore
- [ ] Add per-workflow feature flags, browser/accessibility/security tests, operator parity evidence, and rollback before cutover
- [ ] Keep large lists paginated and filtered on the server instead of rendering thousands of rows at once
- [ ] Retire Streamlit only after all page and flow contracts are implemented and final data/audit reconciliation passes

**Simple explanation:** The replacement frontend lives in this repository but develops on an isolated branch and deploys separately during migration. FastAPI handles HTTP, Jinja renders complete pages, and HTMX replaces selected regions. Both Streamlit and the new frontend call the same backend services until each workflow explicitly cuts over.

Example target interaction:

```text
User opens /policies/123
-> FastAPI validates session and policy.read capability
-> route calls PolicyQueryService through AppRuntime
-> Jinja renders the full policy page
-> later filters or sections request the same route with HX-Request and receive a fragment
```

**Why this stack:** The application is form-heavy and server-owned, and its strongest reusable layer is already Python. Server-rendered HTML keeps domain behavior, validation, authorization, and durable workflow state on the backend while using only narrowly scoped JavaScript.

---

## Phase 5 - Integrations

Add external systems through explicit adapters, jobs, audit events, and review screens. The local app should remain the operational source of truth unless a specific integration is intentionally promoted to source-of-truth status.

### 9. Bitrix premium import

- [x] Confirm where Bitrix stores `Premium Price` (MVP: Deal custom field `ufCrm_1676991837071`)
- [~] Use Bitrix API field discovery before hardcoding field names (`deal_fields()` available; UF names validated in MVP)
- [x] Build a read-only Bitrix client first
- [x] Pull candidate Bitrix records with:
  - [x] Bitrix record ID
  - [ ] customer/contact/company (deferred)
  - [x] policy number
  - [x] premium price
  - [x] expiration date (when present on deal)
  - [x] carrier (enum lookup when present)
- [x] Match Bitrix records to local policies by ranked confidence:
  - [x] exact normalized policy number (MVP only)
  - [ ] customer personal name (deferred — not safe alone)
  - [ ] carrier (deferred)
  - [ ] effective/expiration dates (deferred)
  - [ ] vehicle/VIN when available (deferred)
- [x] Split results into `auto_match`, `needs_review`, and `no_match`
- [x] Build review page before applying premiums (`views/bitrix_premiums.py`)
- [x] Apply only premium-related fields, not the full policy record
- [x] Log audit event for each premium update
- [x] Add scheduled reconciliation later after manual review flow is trusted (2026-07-02: `BITRIX_AUTO_SYNC` + `core/platform/bitrix_scheduler.py`)
- [x] Add lightweight `integration_sync_runs` records (`core/application/bitrix_sync.py`; full `IntegrationJobService` still deferred)

**MVP landed 2026-06-30** per [`docs/execplans/completed/uncommitted_work_remediation_2026-06-30.md`](execplans/completed/uncommitted_work_remediation_2026-06-30.md). **Scheduled auto-sync landed 2026-07-02** per [`docs/execplans/bitrix_scheduled_premium_sync.md`](execplans/bitrix_scheduled_premium_sync.md). Ranked multi-signal matching remains future work.

**Simple explanation:** The first Bitrix integration should backfill missing premiums for the existing policy database. It should fetch Bitrix data, match it locally, show a review table, and only then write premium fields. Matching by customer name alone is not safe enough.

**First useful milestone:** Fetch from Bitrix -> match locally -> show review table -> apply approved premiums.

---

### 10. Bitrix memorandum upload automation

- [ ] Add Bitrix CRM custom fields:
  - [ ] `Memorandum PDF`
  - [ ] `Processing Status`
  - [ ] `Processed At`
  - [ ] `Matched Policy ID`
  - [ ] `Processing Error`
- [ ] Add app webhook endpoint: `/integrations/bitrix/webhook`
- [ ] Webhook should record the event and return quickly
- [ ] Background job should:
  - [ ] fetch Bitrix record details
  - [ ] download the attached memorandum PDF
  - [ ] process with the existing extraction pipeline
  - [ ] match or create/update local policy
  - [ ] update Bitrix processing status
  - [ ] log audit and telemetry events
- [ ] Add idempotency so the same Bitrix event cannot create duplicate policies
- [ ] Add scheduled reconciliation for records with uploaded PDFs but no completed processing
- [ ] Keep manual upload in our app for testing, fallback, and reprocessing

**Simple explanation:** Staff can keep uploading memorandum PDFs inside Bitrix. Bitrix tells our app a record changed, and our app processes the slow PDF/Gemini work in a background job.

---

### 11. EZLynx and IVANS provider adapters

- [ ] Treat EZLynx access as contract-gated until API credentials/docs are confirmed
- [ ] Treat IVANS as a data exchange/import workflow, not a simple CRUD API
- [ ] Do not mix provider-specific logic into policy services or UI routes
- [ ] Create adapter boundaries:
  - [ ] `integrations/ezlynx/`
  - [ ] `integrations/ivans/`
  - [ ] shared normalized import/result models
- [ ] Store external IDs and sync state in a common integration mapping table
- [ ] Add job history, retries, and error reporting for provider syncs
- [ ] Add review screens for conflicts before overwriting local policy data

**Simple explanation:** Bitrix, EZLynx, and IVANS should plug into the app through adapters. The core policy database should stay stable even if one provider changes its API or data format.

---

## Audit and telemetry follow-up

This can run alongside database, ops, and integration work.

- [~] Standardize audit event taxonomy across extraction, premium import, Bitrix upload processing, batch upload, COI, Gmail, backup, and admin actions — extraction runs now retain correlation, bounded pipeline steps, and policy/document links; remaining integration categories are future work.
- [ ] Extend `AppEvent.category` beyond current loose values (`admin`, `coi`, `batch`, `test`) with a defined enum/registry
- [ ] Categorize extraction audit payloads (`extraction_audit`, `audits.premium`, rejected coverages) consistently
- [ ] Make integration jobs log structured events with correlation IDs
- [ ] Add dashboard filters for category, integration status, failed jobs, and retryable errors
- [ ] Document category definitions and when each fires

**Simple explanation:** Once external systems are involved, support depends on knowing who changed what, which job ran, what failed, and whether retrying is safe.

**Touchpoints:** `core/audit.py`, `core/telemetry.py`, `views/telemetry.py`, `views/process_policies.py`, `utils/premium_audit.py`, future FastAPI admin routes and Jinja pages

---

## Quick reference - old section numbers

If comparing to an earlier version of this doc:

| Old # | Topic | New # |
|-------|-------|-------|
| 3 | Coverage + vehicle normalization | 1 |
| 6 | Coverage limits integers | 2 |
| 5 | VIN + NHTSA | 3 |
| 4 | NAIC global | 4 |
| 2 | PostgreSQL schema | 5 |
| 7 | Audit categorization | Audit and telemetry follow-up |
| 8 | Production prep | 7 |
| 1 | FastAPI/Jinja/HTMX frontend migration | 8 |
| New | Shared service layer and migration safety | 6 |
| New | Bitrix premium import | 9 |
| New | Bitrix memorandum automation | 10 |
| New | EZLynx/IVANS adapters | 11 |

---

## Out of scope for this file

- Day-to-day production hotfixes in the Streamlit deployment copy (see `README.md` maintenance policy)
- Accuracy golden updates unless a TODO item changes extraction schemas or prompts (2026-07-09: Kimpho memorandum golden added under `tests/data/geico/memorandum/` after schema/prompt + memo repair work on `feat/reefer-breakdown-coi`)
- Full provider implementation details before credentials, docs, and API access are confirmed

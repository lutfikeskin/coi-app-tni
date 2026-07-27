# Roadmap

Decision-oriented view of current direction for the TNI COI deployment copy. Verify status in code, tests, and living ExecPlans before treating any item as complete. This repository stays Streamlit-focused on `main` until replacement workflows are production-ready; larger product work lands in the main InsuranceProject repository first and ports here selectively.

## Current state

**Production** runs Streamlit on `main` against SQLite. CCM operators use it for policy management, extraction review, COI creation, Bitrix premium sync, and related daily workflows.

**Data contracts (Phase 1)** are largely settled: coverage limits persist as integer-backed rows, VIN/NHTSA normalization and vehicle display rules are active, NAIC resolution is centralized, and legacy production rows were backfilled on a verified backup copy before the next platform phase. Re-run backfill scripts only after Settings backup imports that restore pre-migration strings.

**Migration branch** (`feat/htmx-jinja-migration`; child branches such as `htmx-extraction-improvement` merge back) builds FastAPI/Jinja/HTMX presentation wired through `AppRuntime` and shared application services. Waves 0–2 (auth, shell, read-only pages, policy/customer writes, Bitrix admin) are substantially implemented on that line. Wave 3 (extraction upload, jobs, review, save) is partial. Wave 4 (COI composition, generation, Gmail) has substantial implementation but lacks production cutover evidence. Wave 5, PostgreSQL production readiness, async worker enablement outside development, and Streamlit retirement remain open. Wave numbers follow page-contract numbering (0–5); [`ARCHITECTURE.md`](ARCHITECTURE.md) lists the same cutover sequence as items 1–6.

**React integration branch** (`feat/react-migration`) now replaces Jinja/HTMX as the forward frontend target without replacing the shared Python runtime. React is introduced under `/app/*` through a typed `/api/v1` adapter, one reviewed page or workflow branch at a time. Existing Jinja/HTMX routes remain the staging reference and rollback adapter until the same page-contract, platform, and cutover gates pass.

**Bitrix premium import** MVP is operational in Streamlit: read-only fetch, policy-number matching, review screen, apply with audit, and scheduled auto-sync. Ranked multi-signal matching and memorandum upload automation remain future work.

## Near-term outcomes

- Close remaining Process Policies parity on the migration branch: multi-file upload and queue, relationship/matching comparison UI, and operator-validated review workbench behavior. Active detail: [`execplans/streamlit_parity_web_workflows_2026-07.md`](execplans/streamlit_parity_web_workflows_2026-07.md).
- Collect Wave 4 COI cutover evidence (feature flags, browser/accessibility checks, operator parity, rollback) before retiring Streamlit COI workflows.
- Complete Milestone 3 production gates for durable jobs: live object-storage recovery exercises and PostgreSQL soak before enabling asynchronous reports outside development mode. See [`execplans/htmx_jinja_migration.md`](execplans/htmx_jinja_migration.md).
- Finish shared service extraction so Streamlit, web routes, and workers call the same policy, customer, extraction, and COI services without behavior drift.
- Build the extraction evaluation corpus required for protected accuracy baselines. See [`execplans/extraction_enterprise_hardening.md`](execplans/extraction_enterprise_hardening.md).

## Open gates

These block production PostgreSQL promotion, web write cutover, or Streamlit workflow retirement until resolved:

- **Legacy data:** Re-run Phase 1 backfill scripts after any Settings import that restores pre-migration limit strings or vehicle values.
- **Extraction evaluation:** 40 approved sanitized fixtures, 25 protected holdouts, and two live baselines for accuracy governance.
- **Platform readiness:** PostgreSQL migration rehearsal, shared-database soak, backup and object-storage recovery drills, and production async worker enablement before the first web write cutover.
- **Wave 3–4 cutover:** Operator parity validation for Process Policies and Create COI, plus per-workflow feature flags and tested rollback.
- **Schema follow-up:** Deferred `policy_term_id` foreign keys on vehicle, driver, and coverage rows when production PostgreSQL migration is scheduled; PostgreSQL contention coverage for customer identity writes.
- **Known verification gap:** Pre-existing Create COI browser-preview verification failure remains open before closing the documentation information-architecture plan.

Cutover requirements and observable contracts are defined in [`page-contracts/README.md`](page-contracts/README.md). Promotion gates and data invariants live in [`DATABASE.md`](DATABASE.md); executable deploy, backfill, cutover, and recovery procedures live in [`OPERATIONS.md`](OPERATIONS.md).

## Deferred decisions

Explicitly not committed until prerequisites or credentials exist:

- **Wave 5 administration:** Users, write-only secrets, usage, retention, portable export, restore, and full Streamlit retirement.
- **PostgreSQL production:** Enterprise schema promotion, Alembic-only migrations, environment-based connection config, and SQLite-to-Postgres data migration path. Hobby-tier hosting for demos; Pro-tier before daily business dependence.
- **Provider integrations:** EZLynx and IVANS adapters behind contract-gated credentials; shared integration mapping table and conflict review screens.
- **Bitrix memorandum automation:** Webhook-driven PDF fetch, background extraction, status fields on CRM records, and idempotent reconciliation.
- **Data model extensions:** Multi-insurer NAIC letter slots (A–F), expanded carrier registry beyond current deterministic local map, durable COI certificate registry, DB-backed certificate holders.
- **Audit taxonomy:** Formal enum/registry for `AppEvent.category` and integration job structured events.

Completed phase ledgers and historical evidence live in [`execplans/completed/README.md`](execplans/completed/README.md)—not in this roadmap.

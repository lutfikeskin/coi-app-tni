# Roadmap

Decision-oriented view of current direction for the TNI COI deployment copy. Verify status in code, tests, and living ExecPlans before treating any item as complete. This repository stays Streamlit-focused on `main` until replacement workflows are production-ready; larger product work lands in the main InsuranceProject repository first and ports here selectively.

## Current state

**Production** runs Streamlit on `main` against SQLite. CCM operators use it for policy management, extraction review, COI creation, Bitrix premium sync, and related daily workflows.

**Data contracts (Phase 1)** are largely settled: coverage limits persist as integer-backed rows, VIN/NHTSA normalization and vehicle display rules are active, NAIC resolution is centralized, and legacy production rows were backfilled on a verified backup copy before the next platform phase. Re-run backfill scripts only after Settings backup imports that restore pre-migration strings.

**Architecture migration** (`pipeline-migration`) is the active architecture work. Milestone 0 recorded the accepted baseline SHA and reconciled documentation around one future architecture; Milestone 1 captured the sanitized extraction baseline; Milestone 2 landed the canonical policy contract in `core/canonical_policy.py`; Milestone 3 added the immutable `policy_revisions` table (Alembic `o0p1q2r3s4t5`) plus a minimal tenant-scoped create/read/no-op revision service — production write authority is unchanged and no cutover occurred. Later milestones (next: revision provenance) require explicit authorization. Living detail: [`execplans/pipeline-migration-execplan.md`](execplans/pipeline-migration-execplan.md).

**Migration branch** (`feat/htmx-jinja-migration`; reviewed child branches merge back) builds FastAPI/Jinja/HTMX presentation wired through `AppRuntime` and shared application services. Frontend production-readiness and page-contract cutover remain separate unresolved work. Waves 0–2 (auth, shell, read-only pages, policy/customer writes, Bitrix admin) are substantially implemented. Wave 3 now includes bounded multi-file upload, durable queue/cancel/retry, PDF review, evidence navigation, confidence and restore controls, manual entry, endorsement handling, customer/duplicate matching, full update diff, explicit update-versus-create, relationships, and save/skip. Wave 4 (COI composition, preview, single/bulk generation, coverage/operations editing, and Gmail delivery) is also substantially implemented. The PostgreSQL local-beta path now has Alembic-only empty bootstrap, revision-checked runtime startup, strict authoritative-bundle conversion/reconciliation, PostgreSQL contention coverage, complete SQLite/PostgreSQL browser profiles, ID-only real-data inspection, and a live Gemini save/duplicate rehearsal. Waves 3–4 still lack production cutover evidence; Wave 5, production infrastructure, and Streamlit retirement remain open.

**Bitrix premium import** MVP is operational in Streamlit: read-only fetch, policy-number matching, review screen, apply with audit, and scheduled auto-sync. Ranked multi-signal matching and memorandum upload automation remain future work.

## Near-term outcomes

The active architecture work has completed Milestones 0–3 on `pipeline-migration`: accepted baseline, sanitized extraction baseline, canonical policy contract, and the `policy_revisions` core (table + minimal create/read/no-op service). Production write authority remains the mutable `Policy` persistence until an authorized cutover milestone. Later pipeline-migration milestones require explicit authorization.

Frontend production-readiness and page-contract cutover remain separate unresolved work. The next logical presentation step is production-readiness evidence, not another presentation rewrite. Existing execution detail remains in [`execplans/htmx_jinja_migration.md`](execplans/htmx_jinja_migration.md).

- Close Process Policies hardening: add focused HTTP/E2E coverage for manual entry, endorsement save, evidence/restore behavior, and matching decisions; perform and record operator parity against Streamlit. Active detail: [`execplans/streamlit_parity_web_workflows_2026-07.md`](execplans/streamlit_parity_web_workflows_2026-07.md). Happy-path upload-to-save friction is being cut on the migration branch without changing save rules: [`execplans/process_policies_happy_path_simplification.md`](execplans/process_policies_happy_path_simplification.md).
- Promote the completed PostgreSQL local-beta evidence into a managed-staging plan with recovery, rollback, object storage, workers, malware scanning, and soak gates. Completed local detail: [`execplans/postgres_htmx_local_beta.md`](execplans/postgres_htmx_local_beta.md).
- Complete the remaining Milestone 3 production gates for durable jobs: shared-database operation, live MinIO/S3 recovery exercises, and the PostgreSQL soak before enabling asynchronous reports or extraction outside development mode.
- Add per-workflow production feature flags, test rollback to Streamlit, and record telemetry, browser/accessibility, and operator evidence for Process Policies and Create COI.
- Finish shared service extraction so Streamlit, web routes, and workers call the same policy, customer, extraction, and COI services without behavior drift.
- Build the extraction evaluation corpus required for protected accuracy baselines. See [`execplans/extraction_enterprise_hardening.md`](execplans/extraction_enterprise_hardening.md).
- Start Wave 5 administration only after the first workflow passes the platform and cutover gates.

## Open gates

These block production PostgreSQL promotion, web write cutover, or Streamlit workflow retirement until resolved:

- **Legacy data:** Re-run Phase 1 backfill scripts after any Settings import that restores pre-migration limit strings or vehicle values.
- **Extraction evaluation:** 40 approved sanitized fixtures, 25 protected holdouts, and two live baselines for accuracy governance.
- **Platform readiness:** shared-database soak, backup and object-storage recovery drills, malware scanning, hosted rollback evidence, and production async worker enablement before the first web write cutover. The newest-bundle local PostgreSQL rehearsal and sample review are complete.
- **Wave 3–4 cutover:** Operator parity validation for Process Policies and Create COI, plus per-workflow feature flags and tested rollback.
- **Schema follow-up:** Deferred `policy_term_id` foreign keys on vehicle, driver, and coverage rows when production PostgreSQL migration is scheduled; PostgreSQL contention coverage for customer identity writes.
- **Browser and operator evidence:** The full Chromium E2E suite passed on 2026-07-28 (35 tests), including the previously failing Create COI auto-preview check. Production cutover still requires recorded operator parity, supported-browser/accessibility evidence in staging, per-workflow flags, and tested rollback.

Cutover requirements and observable contracts are defined in [`page-contracts/README.md`](page-contracts/README.md). Promotion gates and data invariants live in [`DATABASE.md`](DATABASE.md); executable deploy, backfill, cutover, and recovery procedures live in [`OPERATIONS.md`](OPERATIONS.md).

## Deferred decisions

Explicitly not committed until prerequisites or credentials exist:

- **Wave 5 administration:** Users, write-only secrets, usage, retention, portable export, restore, and full Streamlit retirement.
- **PostgreSQL production:** The local Alembic and SQLite-to-Postgres path is implemented; managed staging, recovery, soak, and explicit production promotion remain deferred. Hobby-tier hosting is for demos; Pro-tier is required before daily business dependence.
- **Provider integrations:** EZLynx and IVANS adapters behind contract-gated credentials; shared integration mapping table and conflict review screens.
- **Bitrix memorandum automation:** Webhook-driven PDF fetch, background extraction, status fields on CRM records, and idempotent reconciliation.
- **Data model extensions:** Multi-insurer NAIC letter slots (A–F), expanded carrier registry beyond current deterministic local map, durable COI certificate registry, DB-backed certificate holders.
- **Audit taxonomy:** Formal enum/registry for `AppEvent.category` and integration job structured events.

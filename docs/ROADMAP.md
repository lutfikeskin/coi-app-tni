# Roadmap

Decision-oriented view of current direction for the TNI COI deployment copy. Verify status in code, tests, and living ExecPlans before treating any item as complete. The production product is FastAPI / Jinja / HTMX on `main` (Railway). Streamlit remains a frozen CCM deploy on `legacy/streamlit`. Larger product work still lands in the main InsuranceProject repository first and ports here selectively.

## Current state

**Production** runs FastAPI / Jinja / HTMX on `main` against PostgreSQL on Railway. CCM operators still have the frozen Streamlit Cloud app on `legacy/streamlit` for the SQLite-era daily tool; do not add features there.

**Data contracts (Phase 1)** are largely settled: coverage limits persist as integer-backed rows, VIN/NHTSA normalization and vehicle display rules are active, NAIC resolution is centralized, and legacy production rows were backfilled on a verified backup copy before the next platform phase. Re-run backfill scripts only after Settings backup imports that restore pre-migration strings.

**Architecture migration** (now on `main`; historically `pipeline-migration`) has implemented the M0–M15 architecture, with explicit gates still open. M5 backfill tooling is complete but production backfill is pending. M11’s bounded single verifier pass is implemented but its measurable-value gate is pending. M12 keeps `ONE_SHOT` as the active authority; `TARGETED` implementation and its value gate are deferred. Canonical v1 content changes now flow through `CanonicalPolicyDraft` and `CanonicalPolicyWriter` into immutable `PolicyRevision` history plus the current operational `Policy` projection. Terms with revisions read history only from `PolicyRevision` / `PolicyRevisionChange`; legacy `PolicyHistory` remains a bounded fallback for zero-revision terms and is not silently used when revision data is corrupt. M16 still requires separate authorization and selection of one product. Living detail: [`execplans/pipeline-migration-execplan.md`](execplans/pipeline-migration-execplan.md).

**Migration branch** (`feat/htmx-jinja-migration`; reviewed child branches merge back) builds FastAPI/Jinja/HTMX presentation wired through `AppRuntime` and shared application services. Frontend production-readiness and page-contract cutover remain separate unresolved work. Waves 0–2 (auth, shell, read-only pages, policy/customer writes, Bitrix admin) are substantially implemented. Wave 3 now includes bounded multi-file upload, durable queue/cancel/retry, PDF review, evidence navigation, confidence and restore controls, manual entry, endorsement handling, customer/duplicate matching, full update diff, explicit update-versus-create, relationships, and save/skip. Wave 4 (COI composition, preview, single/bulk generation, coverage/operations editing, and Gmail delivery) is also substantially implemented. The PostgreSQL local-beta path now has Alembic-only empty bootstrap, revision-checked runtime startup, strict authoritative-bundle conversion/reconciliation, PostgreSQL contention coverage, complete SQLite/PostgreSQL browser profiles, ID-only real-data inspection, and a live Gemini save/duplicate rehearsal. Waves 3–4 still lack production cutover evidence; Wave 5, production infrastructure, and Streamlit retirement remain open.

**Bitrix premium import** MVP is operational in Streamlit: read-only fetch, policy-number matching, review screen, apply with audit, and scheduled auto-sync. Ranked multi-signal matching and memorandum upload automation remain future work.

## Near-term outcomes

The M0–M15 implementation is present on `main`, subject to the open M5, M11, and M12 gates above. Pre-M16 Cleanup is limited to repository-local, provider-free readiness reconciliation: align documentation contracts, run deterministic closure and local browser E2E, and record PostgreSQL verification honestly when an isolated test DSN is unavailable. It does not add a product, activate `TARGETED`, call a live provider, run the M5 production backfill, change schema/Alembic, or reopen M15 history authority. M16 Product Expansion follows only after this cleanup and a separately authorized single-product decision.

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

- **Revision baseline:** Run the explicitly gated M5 revision backfill against production terms before permitting canonical updates there; Pre-M16 Cleanup does not run it.
- **M15 database evidence:** Run the M15 PostgreSQL integration suite against an isolated Alembic-current test database before production promotion; absence of a test DSN must be reported rather than bypassed.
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

# Roadmap

Decision-oriented view of current direction for the TNI COI deployment copy. Verify status in code, tests, and living ExecPlans before treating any item as complete. The production product is FastAPI / Jinja / HTMX on `main` (Railway). Streamlit remains a frozen CCM deploy on `legacy/streamlit`. Larger product work still lands in the main InsuranceProject repository first and ports here selectively.

## Current state

**Production** runs FastAPI / Jinja / HTMX on `main` against PostgreSQL on Railway. CCM operators still have the frozen Streamlit Cloud app on `legacy/streamlit` for the SQLite-era daily tool; do not add features there.

**Data contracts (Phase 1)** are largely settled: coverage limits persist as integer-backed rows, VIN/NHTSA normalization and vehicle display rules are active, NAIC resolution is centralized, and legacy production rows were backfilled on a verified backup copy before the next platform phase. Re-run backfill scripts only after Settings backup imports that restore pre-migration strings.

**Architecture migration** (now on `main`; historically `pipeline-migration`) has implemented the M0–M15 architecture. Railway PostgreSQL received the M5 revision backfill (551 `policy_revisions` on the Sep 2 converted corpus). M11’s bounded single verifier pass is implemented but its measurable-value gate is pending. M12 keeps `ONE_SHOT` as the active authority; `TARGETED` remains inactive. Canonical v1 content changes flow through `CanonicalPolicyDraft` and `CanonicalPolicyWriter` into immutable `PolicyRevision` history plus the current operational `Policy` projection. Terms with revisions read history only from `PolicyRevision` / `PolicyRevisionChange`; legacy `PolicyHistory` is a bounded fallback for zero-revision terms. M16 still requires separate authorization and selection of one product. Living detail: [`execplans/pipeline-migration-execplan.md`](execplans/pipeline-migration-execplan.md).

**Presentation** on `main` is FastAPI/Jinja/HTMX through `AppRuntime`. Waves 0–5 are implemented in code (auth, shell, database, Bitrix admin, Process Policies, Create COI, admin settings). Page-contract status is still `Approved`, not `Implemented`: recorded operator parity, supported-browser/accessibility evidence, and Streamlit retirement remain open. Per-workflow production feature flags do not exist.

**Identity after cutover:** commercial policies may have `account_id` and null `customer_id`. That is expected (no invented servicing person), not a failed backfill. The Database assignment queue is optional contact work.

**Bitrix premium import** MVP is operational in FastAPI (`/admin/bitrix-premiums`) and in the frozen Streamlit app: read-only fetch, policy-number matching, review, apply with audit, and scheduled auto-sync. Ranked multi-signal matching and memorandum upload automation remain future work.

## Near-term outcomes

The M0–M15 implementation is present on `main`. Open extraction gates are M11 value, M12 `TARGETED`, and M16 product choice. Pre-M16 Cleanup is documentation and verification only: it does not add a product, activate `TARGETED`, call a live provider, change schema/Alembic, or reopen M15 history authority.

The next presentation step is recorded operator evidence, not another UI rewrite. Detail: [`execplans/htmx_jinja_migration.md`](execplans/htmx_jinja_migration.md).

- Record operator parity for Process Policies and Create COI against the frozen Streamlit app. Active detail: [`execplans/streamlit_parity_web_workflows_2026-07.md`](execplans/streamlit_parity_web_workflows_2026-07.md).
- Rehearse Railway backup/restore, object-storage recovery, and soak. Malware scanning is still allow-all.
- Confirm Railway Celery vs inline job dispatch from actual service env (`WEB_EXTRACTION_JOBS_CELERY` / `WEB_REPORT_JOBS_CELERY`); do not assume from local defaults.
- Build the extraction evaluation corpus required for protected accuracy baselines. See [`execplans/extraction_enterprise_hardening.md`](execplans/extraction_enterprise_hardening.md).
- Treat commercial `customer_id IS NULL` with `account_id` set as optional contact work, not missing policies.

## Open gates

These remain open. They do not mean FastAPI/Railway is unimplemented.

- **M5 on Railway:** Applied to the converted Sep 2 corpus (551 revisions). Do not rerun against a populated target without an explicit recovery decision. Frozen Streamlit SQLite is out of scope.
- **M15 database evidence:** Run the M15 PostgreSQL integration suite against an isolated Alembic-current test database; absence of a test DSN must be reported rather than bypassed.
- **Legacy data:** Re-run Phase 1 backfill scripts after any Settings import that restores pre-migration limit strings or vehicle values.
- **Extraction evaluation:** 40 approved sanitized fixtures, 25 protected holdouts, and two live baselines for accuracy governance.
- **Platform hardening:** backup/object-storage recovery drills, malware scanning (currently allow-all), and confirmation of production Celery dispatch. Railway already hosts PostgreSQL, Redis, workers, and object storage.
- **Wave 3–4 evidence:** Operator parity for Process Policies and Create COI. Per-workflow feature flags are not built.
- **Schema follow-up:** Deferred `policy_term_id` foreign keys on vehicle, driver, and coverage rows; PostgreSQL contention coverage for customer identity writes.
- **Browser and operator evidence:** Chromium E2E exists in-repo; recorded operator parity and supported-browser/accessibility evidence are still required before Streamlit retirement.

Cutover requirements and observable contracts are defined in [`page-contracts/README.md`](page-contracts/README.md). Promotion gates and data invariants live in [`DATABASE.md`](DATABASE.md); executable deploy, backfill, cutover, and recovery procedures live in [`OPERATIONS.md`](OPERATIONS.md).

## Deferred decisions

Explicitly not committed until prerequisites or credentials exist:

- **Streamlit retirement:** FastAPI admin settings (users, usage, retention, backup/restore) exist on `main`. Full Streamlit Cloud retirement still needs recorded cutover evidence and an owner decision.
- **Railway DR / soak:** Hosted PostgreSQL is already the FastAPI production datastore. Managed restore drills, soak records, and malware-scanner cutover remain deferred. Hobby-tier hosting is for demos; Pro-tier is required before daily business dependence.
- **Provider integrations:** EZLynx and IVANS adapters behind contract-gated credentials; shared integration mapping table and conflict review screens.
- **Bitrix memorandum automation:** Webhook-driven PDF fetch, background extraction, status fields on CRM records, and idempotent reconciliation.
- **Data model extensions:** Multi-insurer NAIC letter slots (A–F), expanded carrier registry beyond current deterministic local map, durable COI certificate registry, DB-backed certificate holders.
- **Audit taxonomy:** Formal enum/registry for `AppEvent.category` and integration job structured events.

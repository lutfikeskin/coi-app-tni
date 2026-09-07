> Historical record, archived 2026-09-07. This is not an active implementation instruction. Paths, branch names, and status statements below describe the original work and may no longer exist. Current behavior and open gates are documented in [Architecture](../ARCHITECTURE.md), [Roadmap](../ROADMAP.md), and [Operations](../OPERATIONS.md).

# Complete the FastAPI, Jinja, and HTMX migration one production-safe workflow at a time

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept current as work proceeds. Maintain this document in accordance with `.agent/PLANS.md`.

**Historical:** Streamlit presentation has been removed from `main`. FastAPI / Jinja / HTMX is the only product on this branch. The frozen CCM app remains on `legacy/streamlit`. Treat the original “Streamlit is production” framing below as archive context, not current runtime.

## Purpose / Big Picture

This plan governed replacing the Streamlit interface with FastAPI, Jinja2, and HTMX. The goal was not a visual rewrite in isolation: each workflow must use the existing application services and database truth, and become independently observable, testable, accessible, authorized, auditable, and reversible.

After the migration, an approved operator can use the web application for the same policy, customer, report, extraction, COI, integration, telemetry, audit, and administration workflows currently provided by Streamlit. Production cutover remains workflow-by-workflow. A route or template existing does not mean its contract is implemented or production-ready; the relevant page and flow contracts become `Implemented` only after all cutover evidence is recorded.

## Progress

- [x] (2026-07-14) Established the FastAPI application foundation, validated settings, security middleware, authenticated sessions, Google/local authentication, shell navigation, application errors, local HTMX assets, and runtime composition.
- [x] (2026-07-14) Implemented read-only Dashboard, Audit Log, Telemetry, policy search, policy detail, and URL-backed pagination/filtering.
- [x] (2026-07-14) Implemented conflict-safe policy scalar editing, policy history, vehicles, drivers, coverages, and additional interests through the application/UoW boundary.
- [x] (2026-07-14) Implemented guarded policy deletion with impact review, exact confirmation, optimistic concurrency, dependency blocking, atomic cleanup/audit/telemetry, native-form recovery, and success feedback.
- [x] (2026-07-14) Implemented the read-only customer directory and detail workflow with detached DTOs, active/all/orphan filters, literal identity search, deterministic pagination, HTMX/full-page parity, and shared Database navigation.
- [x] (2026-07-14) Ran the deterministic suite after the customer/deletion slice: 689 passed and 3 skipped. Exercised the running customer workflow through authenticated HTTP requests. Browser-pixel verification remains blocked because the connected Playwright browser requires unavailable Chrome and the fallback Edge debugging endpoint was not authorized.
- [x] (2026-07-14) Added explicit repository guidance requiring this ExecPlan’s `Progress`, `Surprises & Discoveries`, and `Decision Log` to remain current.
- [x] (2026-07-14) Stabilized the policy deletion/customer workspace with focused and full deterministic verification; local harness artifacts remain outside product scope.
- [x] (2026-07-14) Implemented and verified the bounded synchronous Expiring Policies report with 30/60/90-day estimates, CSV/XLSX downloads, row/source/generated-byte guards, explicit export capability, formula neutralization, no-store responses, and success-only audit persistence.
- [x] (2026-07-14) Added injected renderer-failure coverage proving report-generation failures return a safe error and do not create a successful export audit event. Final deterministic result: 695 passed and 3 skipped.
- [x] (2026-07-14) Began Milestone 3 with a generic persisted Job/JobOutbox/Artifact schema, UUID-only transactional delivery envelope, lease-fenced report executor, explicit HTMX report-job status/download flow, and development/test-only inline plus in-memory adapters. Production asynchronous reports remain disabled pending Celery/Redis and private S3-compatible adapters.
- [x] (2026-07-15) Split the oversized Database HTTP adapter into `web/routes/database.py` (policies), `web/routes/database_customers.py`, and `web/routes/database_reports.py` while preserving canonical URLs and registering all three routers in `web/app.py`.
- [x] (2026-07-15) Added `FileSystemArtifactStore` with atomic rename writes, nested safe keys, SHA-256 metadata, `WEB_ARTIFACT_DIR` settings/runtime wiring, and restart-survival tests. In-memory remains the default when the directory is unset.
- [x] (2026-07-15) Hardened `JobOperationsService.complete_with_artifact` to lease-fence with an atomic UPDATE before inserting artifact metadata, and added SQLite contention coverage for claim races, idempotent creation, lease expiry, and duplicate completion under `pytest.mark.concurrency`.
- [x] (2026-07-15) Added opt-in PostgreSQL contention tests mirroring the SQLite scenarios, atomic outbox claim/dispatch fencing, `S3ArtifactStore` with MinIO compose profile, and a Celery UUID-only worker/dispatcher path (`WEB_REPORT_JOBS_CELERY`). Reconciliation/cleanup schedulers and production async enablement remain deferred.
- [x] (2026-07-15) Added `JobMaintenanceService` with outbox republish, stale-lease reclaim/exhaustion, and artifact expiry cleanup; wired Celery beat tasks (`jobs.reconcile`, `jobs.cleanup_artifacts`) with env-tunable intervals; bumped stamp script head to `j6e7f8g9h0i1`. Live MinIO/Postgres soak and production async enablement remain deferred.
- [x] (2026-07-15) Added cooperative cancel and authorized retry for expiring-policies report jobs (application + CSRF/HTMX routes + status UI), `scripts/soak_job_infra.py` for compose Postgres/MinIO drills, and stale-cancelling finalization in maintenance. Live compose soak still blocked without Docker; production async remains flag-gated.
- [x] (2026-07-15) Migrated Customer directory exports onto the flag-gated durable report-job path (`database.customer_directory`): estimate/prepare/render, create-job route, shared cancel/retry/status/download UX with Expiring Policies. Full policy database and all-search-results remain deferred; no unbounded sync customer-directory download on web.
- [x] (2026-07-15) Migrated Full policy database exports onto the flag-gated durable report-job path (`database.full_policy_database`): estimate/prepare/render (xlsx + CSV zip), create-job route, shared cancel/retry/status/download. All matching search results remain deferred; no unbounded sync full-DB download on web.
- [x] (2026-07-15) Migrated All matching search results exports onto the flag-gated durable report-job path (`database.search_results_all`): search term in job payload, estimate/prepare/render (xlsx + CSV zip), create-job route, shared cancel/retry/status/download. Blank terms rejected; no unbounded sync search-results download on web.
- [x] (2026-07-15) Committed Milestone 3 Increments 5–8 to `feat/htmx-jinja-migration` (cancel/retry + three unbounded report job types + soak harness). Live MinIO/Postgres soak and production-async enablement remain deferred.
- [x] (2026-07-15) Started Milestone 4 with living ExecPlan [`customer_identity_web_writes.md`](completed/customer_identity_web_writes.md): locked Customer aggregate root, `customers.version` pattern matching Policy, IdentityService-only Party/Account sync, and audited command shapes. Schema, commands, and web forms remain unchecked.
- [x] (2026-07-15) Milestone 4 Increment 2: `customers.version` (Alembic `k7f8g9h0i1j2`), IdentityService `repair_customer_personal_name` / `add_customer_alternate_entity` with audit and stale-version checks, `CustomerDetail.version`, unit tests. Web forms and Bitrix remain open; Streamlit identity edits still ORM-in-view.
- [x] (2026-07-15) Milestone 4 Increment 3: conflict-safe customer identity web forms on customer detail (`POLICY_WRITE`, CSRF, expected_version, 409/422, HTMX/full-page). Bitrix web remains open.
- [x] (2026-07-15) Bitrix Increment 1: `/admin/bitrix-premiums` sync status + Sync now (`BITRIX_MANAGE`, CSRF, HTMX/full-page, active-run 409). Webhook secrets never rendered. Preview/export/confirm-apply remain Streamlit until the next Bitrix increment.
- [x] (2026-07-15) Bitrix Increment 2: preview fetch, filtered results, CSV export, and confirm-gated apply on `/admin/bitrix-premiums` (`BITRIX_MANAGE`, CSRF, session-scoped preview store, HTMX/full-page). Pagination and durable preview ids remain deferred.
- [x] (2026-07-15) Wave 3 Increment 1: read-only Process Policies ExtractionRun history on `/policies/process` and `/policies/process/runs/{id}` (`POLICY_WRITE`, detached DTOs, HTMX/full-page). Upload, durable extraction jobs, review, and save remain Streamlit / later increments.
- [x] (2026-07-15) Wave 3 Increment 2: secure one-PDF upload → quarantined artifact → durable `extraction.process_pdf` job (`POLICY_WRITE`, CSRF, idempotency); Gemini only on worker/inline executor; job status poll links to ExtractionRun detail. Review/save, PDF.js, and multi-file batch remain Streamlit / later increments.
- [x] (2026-07-15) Wave 3 Increment 3: durable extraction result JSON artifact on job success + read-only review workspace at `/policies/process/jobs/{uuid}/review` (`POLICY_WRITE`, `PolicyReviewService.preview` only). Save/skip, editable drafts, PDF.js, and multi-file batch remain Streamlit / later increments.
- [x] (2026-07-15) Wave 3 Increment 4: as-extracted Confirm & Save and Discard/Skip on the job review page via `PolicyReviewService.save_reviewed` (noop short-circuit preserved), CSRF + idempotency, disposition stamped on `result_summary_json`. Editable drafts, relationships, PDF.js, and multi-file remain Streamlit / later increments.
- [x] (2026-07-15) Wave 3 Increment 5: editable overview policy scalars on job review + narrow dirty-leave in `app.js`; form-bound edits merge through `save_review_for_job` (artifact=original). Collections, durable server drafts, PDF.js remain deferred.
- [x] (2026-07-15) Wave 3 Increment 6: audit-aligned hardening then inventory editors — extract collection parse/validate to `policy_collection_edits`, Bitrix safe errors, 24h review result TTL, multipart CSRF body parse, minimal-JS policy amend; review vehicles/drivers/coverages/interests editors reuse shared validators (coverages blocked when ontology codes missing). Durable drafts, relationships, PDF.js remain deferred.
- [x] (2026-07-15) Wave 3 Increment 7: owner-scoped durable review drafts as `result_slot=review_draft` artifacts (versioned upsert/discard, 409 on stale `expected_draft_version`, hydrate on GET, save/skip clears draft; `extraction_result` stays immutable for provenance). HTMX autosave + dirty-leave baseline vs last server draft. Relationships, PDF.js, Wave 4 Create COI remain deferred.
- [x] (2026-07-15) Wave 4 Increment 1: Create COI shell on `/coi/create` — policy search/`policy_id` deep link, policy COI context via `CoiQueryService` + `build_generation_payload`, holder library select, single/bulk mode URL state; PDF/Gmail/coverage editors remain Streamlit / later increments.
- [x] (2026-07-15) Wave 4 Increment 2: validate + single-PDF generate on `/coi/create` into short-lived `coi.generate_pdf` Job + private artifact; job page with inline preview + authorized download (`Capability.COI_COMPOSE`, CSRF, idempotency). *(As of this increment: bulk ZIP / coverage editors / Gmail / PDF.js still deferred; later Wave 4 increments and 2026-07-20 work supersede.)*
- [x] (2026-07-16) Wave 4 Increment 3: bulk multi-holder selection + `coi.generate_bulk_zip` Job/ZIP artifact on `/coi/create` (toggle Add/Remove holders, max 25, CSRF + idempotency, download-only job page, no ZIP preview). *(As of this increment: coverage editors / Gmail / PDF.js still deferred; later increments supersede.)*
- [x] (2026-07-16) Wave 4 Increment 4: coverage toggles + GL $1M/$2M presets + operations description on `/coi/create`, applied via `coi_coverage_overrides` / `CoiCompositionService` before validate/generate. *(As of this increment: Lienholder vehicle multiselect, Custom GL, and Gmail still deferred; later increments supersede.)*
- [x] (2026-07-16) Wave 4 Increment 5: Lienholder vehicle multiselect on `/coi/create` — policy-owned `vehicle_id` checkboxes, ownership resolve in `CoiCompositionService`, Loss Payee description + validate/generate. *(As of this increment: Custom GL and Gmail still deferred; later increments supersede.)*
- [x] (2026-07-16) Wave 4 Increment 6: Custom GL on `/coi/create` — Limits select includes Custom, six ACORD fields always visible (caption when Custom), `gl_custom_values` via `coi_coverage_overrides`. *(As of this increment: Gmail still deferred; Wave 4 Gmail increment supersedes.)*
- [x] (2026-07-16) Wave 4 Gmail: single + bulk prepare/confirm/reconcile/retry on the generated job page (`coi_gmail_drafts`, authorized artifact attachment).
- [x] (2026-07-16) Create COI Streamlit-parity restyle: section layout + form CSS matching Streamlit; removed customer-first search and COI History nav; artifact TTL cut to 10 minutes (preview + final PDF/ZIP); default COI type Additional Insured; radio pills + font-size slider.
- [x] (2026-07-16) Applied the approved PolicyParse visual-system foundation across the shared shell/authentication and existing Dashboard, Database, Process Policies, Create COI, report, Audit, Telemetry, and Bitrix selectors: same-origin tokens, component/page layers, cool document surfaces, compact data density, system typography, reduced-motion/forced-colors support, and the policy-blue selection spine. Routes, HTMX roots, presenters, and application behavior are unchanged; no dependency, external font, CDN, React/Babel, or build step was added. Focused HTTP/documentation tests passed (122 tests); the non-browser deterministic suite passed (861 tests, 8 skipped). Browser coverage initially passed 16/17 checks; the previously failing COI auto-preview check passed during the full Chromium run on 2026-07-28.
- [x] (2026-07-20, reconciled 2026-07-28) Completed the Wave 3 presentation baseline: bounded multi-file upload; durable queue/cancel/retry; PDF review with evidence, confidence, and restore controls; flat-limit editing; manual and endorsement paths; customer/duplicate matching; full update diff; explicit update-versus-create; relationship actions; and save/skip continuation.
- [x] (2026-07-28) Re-ran focused architecture/web/job verification (115 passed) and the full Chromium E2E suite (35 passed), including Process Policies and Create COI auto-preview.
- [x] Added deterministic Process Policies HTTP coverage for manual policy entry validation/persistence and endorsement review-save parent linkage/transaction persistence (24 focused Process Policies tests passed).
- [x] Added HTTP rendering assertions and Chromium E2E coverage for evidence page-jump plus restore-extracted/autosave persistence and recovered-autosave status (24 focused HTTP and 8 Process Policies Chromium E2E tests passed). Hardened autosave against HTMX internal form keys and duplicate stale draft writes while preserving stale-write rejection.
- [ ] Complete Wave 3 hardening evidence: focused E2E scenarios for manual entry and endorsement save; focused HTTP/E2E scenarios for matching decisions; operator parity; long-document/performance checks; staging telemetry; per-workflow feature flags; and tested rollback.
- [ ] Complete the remaining Milestone 3 production gates: live MinIO/S3 recovery exercises, PostgreSQL migration/shared-database rehearsal, and PostgreSQL soak before enabling asynchronous reports or extraction outside development mode.
- [~] (2026-07-29) PostgreSQL local-beta slice: added an immutable m9 schema baseline, Alembic-only empty bootstrap, runtime head verification, migration lineage, strict ID-only SQLite/bundle conversion and reconciliation, configurable holder storage, and real PostgreSQL contention execution. The authoritative newest-bundle rehearsal, PostgreSQL Chromium run, recovery, and soak remain open; detailed evidence is maintained in `docs/execplans/postgres_htmx_local_beta.md`.
- [ ] Complete Wave 5 administration, backup/restore, retention, job/artifact operations, production cutover evidence, and eventual Streamlit retirement.

## Next logical step

Existing migration plans already define future work; no replacement planning document is needed. Execute production readiness in this order:

1. Close Wave 3 scenario coverage and record operator parity for Process Policies and Create COI.
2. Add per-workflow production feature flags and exercise rollback to Streamlit in isolated staging.
3. Rehearse the SQLite-to-PostgreSQL migration, run both presentations against the shared managed database, and complete contention/soak checks.
4. Run MinIO/S3 backup, expiry, and recovery drills; then enable Celery-backed reports/extraction in staging and observe queue/worker telemetry.
5. Cut over one approved workflow only after its page/flow contract evidence is complete. Begin Wave 5 administration after the first stable cutover, not in parallel with unresolved platform gates.

## Surprises & Discoveries

- Observation: The migration had strategy, architecture, page contracts, and many completed commits but no living migration ExecPlan under `docs/execplans/`.
  Evidence: `docs/execplans/README.md` reserves the directory for active plans; the active files govern database, extraction, Bitrix, and hardening work rather than the HTMX migration.

- Observation: The existing Streamlit customer identity writes directly mutate ORM state and commit without aggregate versioning or identity-change audit events.
  Evidence: `views/database_page.py` performs real-name repair and alternate-entity insertion directly. **Resolved 2026-07-15 for web:** `customers.version` (Alembic `k7f8g9h0i1j2`) + IdentityService commands + conflict-safe customer detail forms; Streamlit still ORM-in-view without version checks.

- Observation: The complete Reports page contract assumes durable jobs and private expiring artifacts, but early migration work had only DTO contracts.
  Evidence: **Resolved 2026-07-14–15 for development path:** `Job`/`JobOutbox`/`Artifact`, FS/S3 stores, Celery UUID dispatch, beat reconcile/cleanup, and flag-gated report jobs. Live MinIO/Postgres soak and production async enablement remain open.

- Observation: Policy deletion previously hid transaction, concurrency, progressive-enhancement, and operational-record edge cases.
  Evidence: Review found raw `StaleDataError`, bare fragments for non-HTMX failures, discarded cleanup results, inaccurate operational-record wording, and partial Streamlit bulk deletion. The corrected focused and full suites pass.

- Observation: Earlier Windows browser automation was blocked, but the current development environment can run the repository E2E suite with Playwright Chromium.
  Evidence: on 2026-07-28, `PLAYWRIGHT_BROWSER_CHANNEL=none .venv/bin/python -m pytest -q -m e2e --browser chromium tests/e2e` passed 35 tests. This is automated local evidence, not a substitute for staging operator parity or rollback evidence.

- Observation: The Expiring Policies implementation was already substantially present in the uncommitted migration workspace when this milestone resumed, while the living plan still described it as future work.
  Evidence: the request/estimate/file DTOs, application preparation/rendering APIs, report routes, templates, configuration bounds, and positive/oversized tests were present. The remaining acceptance gap was explicit injected renderer-failure coverage and fresh milestone verification.

- Observation: Adding the SQLite compatibility index unconditionally broke bootstrap of a deliberately minimal legacy `policies` table that has no `expiration_date` column.
  Evidence: the full deterministic suite failed in `tests/test_policy_recency_schema.py` with `no such column: expiration_date`. Compatibility bootstrap now creates the index only when that legacy column exists; Alembic remains authoritative for normal schema evolution.

- Observation: Concurrent duplicate `complete_with_artifact` callers could both pass the lease-token SELECT and race into a unique `(job_id, result_slot)` IntegrityError instead of a clean lease-loss failure.
  Evidence: `tests/test_job_concurrency.py::test_duplicate_completion_produces_one_artifact` failed with `UNIQUE constraint failed: artifacts.job_id, artifacts.result_slot` until completion used an atomic UPDATE that clears the lease before inserting artifact metadata.

- Observation: Existing report job storage keys already use nested paths such as `jobs/{uuid}/result/{uuid}`, so a filesystem adapter cannot remain flat-key-only without changing the executor contract.
  Evidence: `ReportJobExecutor.execute` builds nested keys; `FileSystemArtifactStore` therefore accepts slash-separated safe segments while rejecting traversal and absolute paths.

- Observation: The expired-lease concurrency helper created jobs with wall-clock `utcnow` while claiming with a fixed noon clock, so the first claim failed whenever UTC was past 12:00.
  Evidence: `test_expired_lease_can_be_reassigned_and_old_token_cannot_complete` asserted `first is not None` and failed; `create_job` now accepts an injected `now`.

- Observation: The PolicyParse design prototype uses React/Babel, Google-hosted Geist fonts, and desktop-only mock layouts, while production is CSP-constrained Jinja/HTMX with real workflow states and responsive accessibility requirements.
  Evidence: `assets/PolicyParse/index.html` loads unpkg/Google Fonts and `styles.css` has no media queries; the implementation uses local plain CSS layers and the current system font stack instead.

- Observation: The previously recorded COI auto-preview browser failure did not reproduce during fresh verification.
  Evidence: `tests/e2e/test_coi_create.py::test_preview_generates_after_policy_and_holder_selected` passed both in a focused run and in the 35-test Chromium suite on 2026-07-28. Keep ordinary regression coverage; no open blocker remains for this specific test.

## Decision Log

- Decision: Use the existing migration ExecPlan for the next production-readiness step rather than creating another overlapping plan.
  Rationale: This plan already owns PostgreSQL/object-storage soak, feature flags, rollback, operator evidence, Wave 5, and workflow-by-workflow cutover. A new plan would split status authority.
  Date/Author: 2026-07-28 / coding agent.


- Decision: Treat `docs/ARCHITECTURE.md`, `docs/ARCHITECTURE.md`, current page/flow contracts, active ExecPlans, and this plan as a single governance chain.
  Rationale: Strategy defines ordering, architecture defines boundaries, page contracts define behavior, active domain ExecPlans protect cross-cutting invariants, and this plan records actual execution and deviations.
  Date/Author: 2026-07-14 / Claude and project owner.

- Decision: Do not copy or merge retired June `webapp/` implementations or deprecated HTMX branches.
  Rationale: Current migration documents explicitly require a fresh implementation against current `AppRuntime`, application services, database models, and page contracts.
  Date/Author: 2026-07-14 / repository architecture decision.

- Decision: Keep customer web behavior read-only until a customer aggregate version, audited application commands, duplicate semantics, and legacy Customer/CustomerEntity versus Party/PartyAlias ownership are designed.
  Rationale: Adding web writes now would reproduce unaudited last-write-wins behavior and violate the approved conflict-safe mutation contract.
  Date/Author: 2026-07-14 / Claude.

- Decision: Implement Reports incrementally, starting with a bounded synchronous Expiring Policies vertical slice.
  Rationale: This report exercises parameter validation, estimate/warning behavior, CSV/XLSX responses, authorization, audit-on-download, and user-visible limits while avoiding false claims that durable jobs/artifacts already exist.
  Date/Author: 2026-07-14 / Claude.

- Decision: Defer unbounded full-database, all-search-results, and customer-directory web downloads until durable job and artifact infrastructure exists, unless an explicit safe row/byte bound is demonstrated and documented.
  Rationale: Generated binary truth must not live in browser storage, signed cookies, process memory across requests, or server session state. The target architecture requires tracked jobs and private expiring artifacts for unsafe synchronous work.
  Date/Author: 2026-07-14 / Claude.

- Decision: Continue using `Capability.POLICY_READ` for the read-only Database workspace and require the dedicated `Capability.DATABASE_EXPORT` capability for report downloads rather than adding route-local role checks.
  Rationale: Authorization truth belongs in the application capability model; estimates remain ordinary Database reads while generated exports receive an explicit cross-cutting capability check.
  Date/Author: 2026-07-14 / Claude.

- Decision: Treat renderer exceptions as failed downloads and persist the export audit only after preparation, rendering, and all byte-bound checks succeed.
  Rationale: A success audit must describe a delivered result, not an attempted generation. Injected failure coverage protects this ordering.
  Date/Author: 2026-07-14 / Claude.

- Decision: Preserve minimal legacy SQLite bootstrap compatibility by conditionally creating the expiration-date index when the column exists.
  Rationale: Production schema evolution remains Alembic-owned, but `init_db` intentionally supports older SQLite fixtures and must not fail solely because a historical table predates that column.
  Date/Author: 2026-07-14 / Claude.

- Decision: Prove the generic durable database contract before adding distributed adapters; inline development execution must still consume a committed UUID-only outbox record and atomically claim a lease.
  Rationale: This validates idempotency, fencing, authorization, and HTTP state without pretending process-local execution is Celery or that memory bytes are private object storage.
  Date/Author: 2026-07-14 / Claude.

- Decision: Keep bounded synchronous downloads as the default and require an explicit background-generation action when the development adapter is enabled.
  Rationale: Durable work must reflect explicit operator intent, and production asynchronous submission remains unavailable until broker and object-storage integrations pass their recovery gates.
  Date/Author: 2026-07-14 / Claude.

- Decision: Split Database HTTP adapters by workflow into policy, customer, and report modules before adding more Milestone 3 transport code.
  Rationale: `web/routes/database.py` had grown past 1,600 lines; isolating reports and customers reduces merge risk while preserving identical canonical URLs.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Add a filesystem ArtifactStore adapter before S3/MinIO, selected only when `WEB_ARTIFACT_DIR` is set.
  Rationale: Local durable bytes prove the storage port, restart survival, and nested-key contract without requiring a broker or object-storage profile yet. Memory remains the safe default for tests and unset environments.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Make job completion lease-fenced with an atomic UPDATE before artifact insert.
  Rationale: Duplicate workers must fail with `JobLeaseLostError` rather than racing into artifact uniqueness errors; SQLite contention tests now encode that acceptance criterion.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Add opt-in PostgreSQL contention tests that share scenario helpers with the SQLite suite, and skip automatically when `DATABASE_URL` is unset.
  Rationale: Postgres locking is the production gate; keeping the scenarios identical avoids drift while remaining CI-safe without a live database.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Implement `S3ArtifactStore` plus MinIO compose before a full outbox publisher daemon, and gate Celery dispatch behind `WEB_REPORT_JOBS_CELERY`.
  Rationale: Object storage and UUID-only worker execution are independently testable; production async remains off until reconciliation and recovery exercises exist.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Implement the outbox publisher daemon as Celery beat reconcile tasks that reset stuck dispatched rows, reclaim stale leases, and call `JobDispatcher`, rather than a separate long-lived process.
  Rationale: Beat already exists in the target topology; UUID-only dispatch plus lease fencing keep recovery idempotent without a second delivery path.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Artifact cleanup marks metadata expired, deletes store bytes idempotently (missing object counts as success), then marks deleted; store failures stay expired with `delete_error_code`.
  Rationale: Operators can see cleanup backlog without losing the metadata row or pretending a failed delete succeeded.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Implement cooperative cancel (queued → cancelled; running → cancelling + flag) and retry as a new job with a fresh idempotency key; refuse ambiguous retries.
  Rationale: Matches WEB_ARCHITECTURE cancel/retry requirements without mutating failed rows or duplicating ambiguous provider outcomes.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Promote Customer directory to a job-only web export (`database.customer_directory`) when `WEB_REPORT_JOBS_*` is enabled; keep full-database and all-search-results deferred; do not add a synchronous customer-directory download route.
  Rationale: Directory size is unbounded relative to sync guards, but the Increment 3–5 job/outbox/artifact/cancel/retry stack is now shared enough to reuse without inventing a second UX. Remaining deferred reports still depend on search-state or larger portfolio semantics.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Promote Full policy database to a job-only web export (`database.full_policy_database`) when report jobs are enabled; CSV artifacts are the multi-file zip bundle (`insurance_database_full.zip`); keep all-search-results deferred; do not add a synchronous full-DB download route.
  Rationale: Portfolio export already exists in `DatabaseReportService`; reusing prepare/render plus the shared job stack completes the next deferred card without inventing search-state serialization yet.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Promote All matching search results to a job-only web export (`database.search_results_all`) with a required non-empty search term stored in the job payload; CSV artifacts use `insurance_search_results.zip`; do not add a synchronous search-results download route.
  Rationale: Matches Streamlit’s term-gated `search_results_all` behavior and keeps export scope server-owned rather than tied to the visible page.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Start Milestone 4 with a dedicated living ExecPlan for customer identity writes before any schema or HTTP mutation work; Bitrix web remains blocked until those commands exist.
  Rationale: Streamlit identity edits lack aggregate versioning; locking Customer-as-root, `customers.version`, and IdentityService sync rules prevents copying ORM-in-view commits into FastAPI routes.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Ship Milestone 4 Increment 2 as schema plus IdentityService commands and unit tests without web forms; leave Streamlit ORM-in-view identity commits unchanged until HTMX forms call the new commands.
  Rationale: Proves concurrency and audit before HTTP adapters; avoids a risky Streamlit refactor in the same slice as Alembic.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Authorize customer identity POSTs with `POLICY_WRITE` (same Database write capability as policy edits); do not invent a separate customer-write capability.
  Rationale: Keeps Wave 2 controlled writes under one operator capability already granted to approved operators/admins.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Ship Bitrix Increment 1 as sync status + Sync now only; omit Streamlit-style session webhook paste on web and require `BITRIX_WEBHOOK_URL` from secrets/env.
  Rationale: PC-06 forbids returning provider secrets; a paste-override UI increases leak risk without improving production ops. Preview/export/apply stay Streamlit until the next increment.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Ship Bitrix Increment 2 with a process-local `BitrixPreviewStore` keyed by web session id (30-minute TTL, opaque preview token) rather than durable preview jobs.
  Rationale: Matches Streamlit session preview for admin single-worker use without inventing PC-06 durable snapshot infrastructure in the same slice; stale/mismatched tokens force re-fetch.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Start Wave 3 with a read-only ExtractionRun history shell before upload/review/save.
  Rationale: Full PC-03/FC-03 in one PR would risk extraction integrity; history list/detail reuses durable `ExtractionRun` rows without touching Gemini, goldens, or noop semantics. Streamlit stays the mutation path until Increment 2+.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Wave 3 Increment 2 uses a dedicated `ExtractionJobService` / `ExtractionJobExecutor` (not overloaded report jobs), one PDF per POST, malware fail-closed in production with AllowAll only in development/test, and independent `WEB_EXTRACTION_JOBS_*` flags sharing the UUID outbox/Celery envelope.
  Rationale: Keeps Gemini off the HTTP path, reuses durable job infrastructure without coupling extraction to report artifact downloads, and matches SECURITY/WEB_ARCHITECTURE upload limits (25 MiB, `%PDF`, ≤500 pages, reject encrypted).
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Wave 3 Increment 3 stores the assembled extraction `data` dict as a private `extraction_result` processing artifact (`result_slot=result`) and exposes a read-only review page; do not put payloads in `ExtractionRun` or reuse report `complete_with_artifact`.
  Rationale: Streamlit review needs the full post-`process_pdf` dict; a private artifact preserves actor-scoped access and refresh resilience without inventing a ReviewDraft table or weakening ExtractionRun’s ops-only contract. Save mutations stay Streamlit until Inc 4.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Wave 3 Increment 4 ships as-extracted Confirm & Save / Discard before editable review drafts.
  Rationale: Closes the mutation loop against the durable result artifact with `save_reviewed(payload, original_extraction_result=payload)` so unedited saves create no human-correction deltas; exact noop integrity stays in `PolicyReviewService`. Editable fields and dirty-leave are a later increment.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Wave 3 Increment 5 ships form-bound overview scalar edits + dirty-leave before durable review drafts or collection editors.
  Rationale: Unlocks human corrections for tracked policy scalars without inventing a ReviewDraft store; artifact remains original for provenance. Refresh loses unsaved edits (documented); owner-scoped versioned drafts and inventory editors follow.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Wave 3 Increment 6 hardens web boundaries before expanding review inventory editors; collection parse/validate moves to `core/application/policy_collection_edits.py` and review save reuses it.
  Rationale: Audit H1 showed insurance rules in `web/routes/database.py`; adding Process Policies collection editors without extraction would lock in drift. Also closes Bitrix exception leakage, aligns review result TTL with 24h source PDF, and parses multipart `_csrf` so native upload works without JS. Durable ReviewDraft and PDF.js stay deferred; Docker/Postgres soak remain cutover gates.
  Date/Author: 2026-07-15 / Cursor agent.
- Decision: Wave 3 Increment 7 stores owner-scoped review drafts as a mutable job Artifact (`result_slot=review_draft`) with optimistic `expected_draft_version`, not a new Alembic `ReviewDraft` table.
  Rationale: FRONTEND_STRATEGY requires server drafts for refresh survival; reusing Artifact + `result_summary_json` pointers avoids schema churn, keeps `extraction_result` immutable for provenance, and matches existing job/artifact TTL cleanup. Form wins over draft on Confirm & Save; disposition clears the draft.
  Date/Author: 2026-07-15 / Cursor agent.
- Decision: Wave 4 starts with a Create COI policy + holder selection shell before PDF/Gmail mutations.
  Rationale: Mirror Wave 3 Inc 1 (read/selection before generate). `/coi/create` was already nav-linked with dashboard `policy_id` deep links but still a placeholder; reuse `portfolio` search, `COIWorkflowService.build_generation_payload` for display context, and `load_coi_holders` without putting coverage/GL rules in routes.
  Date/Author: 2026-07-15 / Cursor agent.
- Decision: Wave 4 Increment 2 generates single COI PDFs synchronously into a Job + private artifact (`job_type=coi.generate_pdf`) rather than returning PDF bytes from the POST or requiring Celery.
  Rationale: Matches “authorized artifacts” wording (actor-scoped job, integrity-checked download, no storage keys in HTML) while keeping single-PDF latency acceptable; reuses `JobOperationsService` + `ArtifactStore` like reports. Coverage editors, bulk ZIP, Gmail, and PDF.js stay deferred.
  Date/Author: 2026-07-15 / Cursor agent.
- Decision: Wave 4 Increment 3 stores bulk certificates as one `coi.generate_bulk_zip` Job with a private ZIP artifact (not N PDF jobs), reuses `prepare_bulk_pdf`, bounds holders at 25, and skips inline preview for ZIP.
  Rationale: Matches Streamlit bulk ZIP download semantics and existing job/artifact download path; multi-holder URL state uses repeated `holder` query params with Add/Remove toggle; coverage editors and Gmail stay deferred.
  Date/Author: 2026-07-16 / Cursor agent.
- Decision: Wave 4 Increment 4 applies coverage toggles, GL $1M/$2M presets, and operations description through a shared `coi_coverage_overrides` module before validate/generate in `CoiCompositionService`.
  Rationale: Keep insurance rules out of routes/presenters; web form limited to $1M/$2M presets (Custom GL stays Streamlit). Lienholder vehicle multiselect deferred to a later increment with Gmail.
  Date/Author: 2026-07-16 / Cursor agent.
- Decision: Wave 4 Increment 5 resolves Lienholder `vehicle_id` selections against the selected policy only in `CoiCompositionService`, always showing vehicle checkboxes when the policy has vehicles (caption: required for Lienholder) so native forms work without JS type switching.
  Rationale: Routes only parse IDs; ownership + validate + Loss Payee `default_description` stay in application services. Custom GL and Gmail remain deferred.
  Date/Author: 2026-07-16 / Cursor agent.
- Decision: Wave 4 Increment 6 exposes Custom GL via full `WEB_GL_LIMITS_OPTIONS = GL_LIMITS_OPTIONS`, always-visible six ACORD inputs (caption: used when Limits is Custom), and `default_gl_custom_values` / fingerprint of all six keys.
  Rationale: Backend `resolve_gl_limits` + workflow validation already existed; web only needed form/parse/present. No JS type-switching. Gmail remains deferred.
  Date/Author: 2026-07-16 / Cursor agent.
- Decision: Translate PolicyParse through semantic, same-origin CSS layers and the current system font stack rather than porting its React/Babel prototype or adding external typography/icon/chart dependencies.
  Rationale: The visual reference is useful, but production must preserve canonical server-rendered and HTMX workflow behavior, CSP, mobile accessibility, and a low-maintenance deployment model. Existing tokens/selectors are aliased for incremental adoption while the policy-blue selection spine gives the system a product-specific signature.
  Date/Author: 2026-07-16 / Claude and project owner.

## Outcomes & Retrospective

The migration now has a truthful execution record. The implemented web line demonstrates the intended dependency direction: routes parse and authorize HTTP concerns, `AppRuntime` creates UoWs and application services, application queries return detached DTOs, presenters format display data, and Jinja fragments support both canonical HTML and HTMX enhancement. A same-origin PolicyParse visual-system layer covers shared chrome and product surfaces without changing that boundary or introducing an external frontend dependency.

The Database workspace is substantially implemented for policies, customers (including conflict-safe identity writes), the bounded synchronous Expiring Policies report, and flag-gated tracked jobs for Expiring Policies, Customer directory, Full policy database, and All matching search results. Durable infrastructure includes filesystem and S3 artifact adapters, Celery UUID dispatch, beat reconcile/cleanup tasks, and SQLite plus opt-in PostgreSQL contention tests. Identity commands and web forms are live; Bitrix sync, preview/export, and confirm-gated apply are present without exposing provider secrets.

Wave 3 now covers ExtractionRun history, bounded multi-file upload, queue/cancel/retry, secure extraction jobs, durable review/source artifacts, PDF review, evidence navigation, confidence/restore controls, scalar/collection/flat-limit editors, manual and endorsement paths, customer/duplicate decisions, full update diff, explicit update-versus-create, relationships, durable drafts, and save/skip continuation. Wave 4 covers policy/holder selection, coverage/operations editors, live preview, single-PDF and bulk-ZIP artifacts, Gmail prepare/confirm/reconcile, and post-generation actions. Fresh verification passed 115 focused tests and 35 Chromium E2E tests.

Remaining work is production readiness: missing focused scenarios and operator parity, per-workflow flags and rollback, PostgreSQL migration/shared-database soak, object-storage recovery, production async enablement, extraction release corpus, and Wave 5 administration. No production mutation cutover occurs until Streamlit and web share managed PostgreSQL and the applicable page/flow evidence is recorded.

## Context and Orientation

`app.py` and `views/` are the production Streamlit presentation. `web/` is the migration presentation. Both depend on `core/platform/runtime.py`, whose `AppRuntime` creates application services and units of work. `core/application/` owns transport-neutral use cases, authorization, DTOs, queries, persistence, audit, telemetry, reporting, extraction, and integration behavior. `core/database.py` owns SQLAlchemy models and SQLite compatibility initialization. Alembic revisions own schema evolution.

The authoritative migration strategy is `docs/ARCHITECTURE.md`. The target request, transaction, job, artifact, security, and cutover architecture is `docs/ARCHITECTURE.md`. Page and flow behavior is under `docs/page-contracts/`. Mandatory policy remains in `AGENTS.md`; detailed downstream checks are in `docs/DEVELOPMENT.md`, and test selection is in `docs/DEVELOPMENT.md`. Active domain plans under `docs/execplans/` continue to constrain this work, especially `customer_identity_web_writes.md`, `enterprise_database_evolution.md`, `extraction_enterprise_hardening.md`, `re_extraction_diff_integrity.md`, and the memo/extraction integrity plans.

The Database report service is `core/application/database_reports.py`. It already builds policy, portfolio, expiring-policy, search-result, and customer-directory reports for Streamlit. `views/database_reports_ui.py` is the parity reference for selection, estimates, warnings, generation, and downloads, but its use of Streamlit session state for report bytes must not be copied into the web application. `web/routes/audit.py` is the closest HTTP reference for an authorized audited download response.

## Plan of Work

### Milestone 1: Stabilize the current Database policy/customer slice

Preserve the current application, route, presenter, template, and test changes for guarded deletion and read-only customers. Confirm no local transcript, browser profile, disposable database, or settings-only artifact is accidentally treated as product code. Keep the deterministic suite green. Record browser verification as incomplete until a permitted browser harness can capture actual HTMX history, focus, responsive layout, downloads, and accessibility behavior.

This milestone is complete when a fresh contributor can run the focused policy/customer tests and the full deterministic gate, start the FastAPI application, sign in locally, search policies and customers, inspect details, edit supported policy fields and collections, review history, and delete a policy through exact confirmation without violating transaction or concurrency rules.

### Milestone 2: Deliver a bounded synchronous Expiring Policies report

Add a report request/estimate contract to `core/application/dto/` and extend `DatabaseReportService` only where needed so CSV and XLSX generation can be requested independently. Preserve its current canonical status resolution and report-audit metadata.

Add a safe synchronous threshold in application/web configuration. The threshold must be expressed as rows and, if practical, a payload-byte guard after generation. The initial default must be conservative and testable. Estimation is read-only and does not create audit events. Requests above the threshold render a clear unavailable/deferred state rather than performing unbounded work.

Add `GET /database/reports` as the canonical report page and HTMX estimate route. It accepts only the Expiring Policies report in this milestone and validates 30, 60, or 90 days. Enable the Reports Database tab. The page displays the estimate, selected window, configured synchronous limit, and format-specific download links only when the estimate is within the limit.

Add authenticated, capability-checked CSV and XLSX download routes. Generate bytes entirely inside the request through `AppRuntime.database_reports(...)`; do not place them in browser storage, cookies, web-session rows, globals, or cross-request process memory. Return explicit MIME type, sanitized deterministic filename, `Content-Disposition: attachment`, and `Cache-Control: private, no-store`. Record exactly one successful `database.exported` result during a successful download request. Page views, estimates, invalid parameters, oversized requests, and failed generation must not record a success export.

Follow the full-page/fragment pattern already used by Database policies and customers. All controls and links must remain functional without HTMX. Add explicit estimate, within-limit, oversized, empty, and failure states. Do not label the report as queued, ready, expired, or retryable because no durable job/artifact exists yet.

### Milestone 3: Build durable job and artifact infrastructure before unbounded reports

Implement the architecture’s durable Job record, outbox/dispatch boundary, worker execution, artifact repository, private object-storage adapter, authorized artifact metadata/content routes, expiry, cleanup, retry, and cancellation semantics. This milestone must follow the deployment and infrastructure sequencing in `docs/OPERATIONS.md` and must have Redis/object-storage integration tests before report workflows depend on it.

Once durable infrastructure exists and report job types are complete, the UI exposes preparing, ready, expired, failed, retry, and cancel states truthfully for tracked exports. Customer directory, full policy database, and all matching search results are job-backed on the web when report jobs are enabled. Downloads must be authorization- and purpose-checked and audited exactly once according to the finalized download semantics.

### Milestone 4: Complete remaining Wave 2 workflows

Customer identity write design is locked in [`customer_identity_web_writes.md`](completed/customer_identity_web_writes.md): `Customer` is the optimistic-concurrency root; add integer `customers.version` matching Policy; Party/Account stay synchronized only through `IdentityService`; first commands are `repair_customer_personal_name` and `add_customer_alternate_entity` with `expected_version`. Schema, commands, and conflict-safe web forms are implemented.

Bitrix Increments 1–2 land sync status, Sync now, preview fetch/export, and confirm-gated apply on `/admin/bitrix-premiums` against `AppRuntime.bitrix_sync()` / `bitrix_premium_import()` / `run_bitrix_sync_once`. Do not place provider tokens or synchronization truth in browser storage. Preview rows live in a short-lived process-local store keyed by web session until durable PC-06 preview ids exist. Preserve premium-source priority and canonical transaction/audit behavior from the active Bitrix/database plans.

### Milestone 5: Complete extraction, COI, administration, and cutover

Implement Process Policies and extraction review using durable uploads/jobs/artifacts and the existing extraction lifecycle, correction, provenance, diff, memo, and quality services. Do not regenerate protected accuracy goldens incidentally. Complete the approved release corpus before claiming extraction cutover readiness.

Implement Create COI and Gmail delivery through canonical policy/holder selection, server-owned drafts, generated private artifacts, and durable idempotent delivery operations. Complete administration, backup/restore, retention, job operations, integration health, feature flags, rollback, operator parity, accessibility evidence, telemetry, and production soak.

Streamlit retirement is a final owner decision after every relevant page/flow contract is `Implemented`, data/audit reconciliation passes, recovery is exercised, and the web workflows complete their production soak.

## Concrete Steps

Work from the repository root on `feat/htmx-jinja-migration`.

Before each milestone, inspect this plan and update `Progress`. Read the applicable page and flow contracts, `docs/DEVELOPMENT.md`, `docs/DEVELOPMENT.md`, and active domain ExecPlans. After discoveries or deviations, update `Surprises & Discoveries` and `Decision Log` before continuing.

For deterministic verification, run:

    ./.venv/Scripts/python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py

For the FastAPI application, run:

    ./.venv/Scripts/python.exe -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8080

Use an isolated database and development local password for runtime verification. If a browser handle is unavailable, record the blocker rather than substituting HTTP evidence for pixel/accessibility evidence.

For Reports development, begin with focused application and HTTP tests for the expiring-policy estimate and download routes. Run existing `tests/test_database_reports.py`, `tests/test_web_database.py`, audit tests, authorization tests, architecture tests, and the full deterministic gate. PostgreSQL-specific coverage must be added before report or write cutover when the query/transaction behavior differs from SQLite.

## Validation and Acceptance

The current Database milestone is accepted for development when policy/customer focused tests and the deterministic suite pass, and a running authenticated application demonstrates policy/customer search, detail, supported edits, history, guarded deletion, and customer list/detail behavior. This does not mark PC-04 `Implemented` because Reports and cutover evidence remain open.

The bounded Reports milestone is accepted when an authenticated authorized operator can open `/database/reports`, select 30, 60, or 90 days, see a server-derived estimate and limit, and download either CSV or XLSX only when within the synchronous bound. The response must have the correct MIME type, filename, attachment disposition, and no-store cache header. Exactly one export audit event must exist after each successful download, while estimates, invalid requests, oversized requests, and injected failures create no successful export event. A non-HTMX browser must be able to use the same flow.

No workflow becomes production-ready until the applicable service, HTTP, PostgreSQL, browser, accessibility, operator-parity, telemetry, feature-flag, and rollback gates in `docs/ARCHITECTURE.md` and `docs/ARCHITECTURE.md` are complete and recorded.

## Idempotence and Recovery

All development verification uses disposable databases or existing test fixtures. Re-running estimates and page views is read-only. Re-running report download requests creates another download and therefore another explicit export audit event; tests must assert one event per request, not global uniqueness.

If report generation fails, return a safe error without caching partial bytes or recording success. If generated payload size exceeds the post-generation byte guard, discard it and return the oversized/deferred state. Do not leave report bytes in session state or temporary source-controlled paths.

The migration remains parallel to Streamlit. If a web workflow is disabled or rolled back, Streamlit continues as the production path. Never remove the Streamlit workflow in the same change that introduces its web replacement.

## Artifacts and Notes

Current verification evidence recorded on 2026-07-14:

    Focused customer/query and web tests: 32 passed.
    Architecture/application/customer regressions: 54 passed.
    Reports/customer/policy/migration regression set after failure coverage: 87 passed.
    Legacy SQLite bootstrap plus expiration-index migration: 4 passed.
    Full deterministic suite after the Reports milestone: 695 passed, 3 skipped.
    Durable operations focused regression set: 60 passed.
    Full deterministic suite after the first Milestone 3 increment: 699 passed, 3 skipped.
    Authenticated HTTP runtime walkthrough: customer tabs, filters, identity search, pagination, detail/back state, literal wildcard behavior, missing and invalid states passed.
    Browser pixel/accessibility walkthrough: blocked by unavailable permitted browser handle.

Verification evidence recorded on 2026-07-15:

    Route-split focused set (`test_web_database`, `test_report_jobs`, `test_customer_query`, `test_web_app`): 47 passed.
    Filesystem artifact, report-job, and concurrency focused set: 10 passed after lease-fenced completion fix.
    Full deterministic suite after Milestone 3 increment 2: 707 passed, 3 skipped.
    Full deterministic suite after Milestone 3 increment 3: 714 passed, 8 skipped (5 Postgres contention tests skipped without DATABASE_URL).
    Full deterministic suite after Milestone 3 increment 6 (customer-directory jobs): 733 passed, 8 skipped.
    Full deterministic suite after Milestone 3 increment 7 (full-policy-database jobs): 738 passed, 8 skipped.
    Full deterministic suite after Milestone 3 increment 8 (search-results jobs): 743 passed, 8 skipped.

Revision note (2026-07-15 increment 3): Added Postgres contention profile, atomic outbox claim, S3ArtifactStore + MinIO compose, and Celery UUID-only dispatch behind explicit flags.

## Interfaces and Dependencies

Continue to use `AppRuntime.unit_of_work()` for web requests and commit once at the route/use-case boundary. Presentation code must receive detached DTOs. Application code must not import FastAPI, Starlette, Jinja, HTMX, Celery, or Streamlit.

The Reports milestone should expose a validated request/estimate DTO and format-specific report generation through `core/application/database_reports.py` and `AppRuntime.database_reports(...)`. Web routes own query/form parsing, capabilities, response headers, full-page/fragment selection, and download responses. `AuditService` and the existing report/export audit helpers own sanitized audit persistence.

Do not introduce a job queue or object-store dependency only inside a route. Durable jobs and artifacts require application contracts, repositories, schema/migrations, runtime factories, worker adapters, operations routes, tests, deployment configuration, and recovery behavior as one separately verifiable milestone.

Revision note (2026-07-14): Created this living migration ExecPlan after discovering that strategy, architecture, and page contracts existed without a milestone-by-milestone execution record. Reconstructed completed progress from branch history and the current working tree, recorded customer/deletion deviations, and selected a bounded synchronous Expiring Policies report as the next honest production-grade slice before durable job/artifact infrastructure.

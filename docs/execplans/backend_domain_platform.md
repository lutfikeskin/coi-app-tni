# Backend/Domain Platform Decoupling

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document follows `.agent/PLANS.md` from the repository root. It is self-contained so a future contributor can continue from only this file and the current working tree.

## Purpose / Big Picture

The current application is a working Streamlit and SQLite system for insurance document extraction, policy review, certificates of insurance, Gmail drafts, audit, telemetry, and backup operations. The user-visible goal is to keep that app working while creating backend boundaries that future Streamlit, HTMX, API, worker, and integration callers can share.

After this change, developers can instantiate backend services through `core.platform.runtime.AppRuntime` and `core.application.*` modules without importing Streamlit. The current Streamlit pages remain the production-compatible UI, but new code has a clean service entry point for policy queries, policy persistence, policy review, portfolio/dashboard/database browsing, COI workflow behavior, admin actions, backup/import operations, telemetry queries, audit, and extraction.

This phase intentionally does not add payment, billing, Stripe, product pricing, Postgres cutover, HTMX screens, or Gemini prompt/schema changes.

## Progress

- [x] (2026-06-29 00:00Z) Read `.agent/PLANS.md`, repository guide, research report, and current Streamlit/service modules.
- [x] (2026-06-29 00:00Z) Confirmed scope: backend/domain decoupling first, Streamlit and SQLite remain usable, no billing/payment work.
- [x] (2026-06-29 00:00Z) Added this living ExecPlan and the first additive platform/application service modules.
- [x] (2026-06-29 00:00Z) Added tests for runtime config/session behavior, service factory wiring, COI workflow helpers, admin services, telemetry query services, and architecture guardrails.
- [x] (2026-06-29 00:00Z) Ran full non-accuracy regression suite: `python -m pytest tests/ -v --ignore=tests/test_accuracy.py` passed with 312 passed and 1 skipped.
- [x] (2026-06-29 00:00Z) Ran Streamlit startup smoke on `http://127.0.0.1:8599`; app responded with HTTP 200 and the temporary process was stopped.
- [x] (2026-06-29 00:00Z) Ran Playwright CLI smoke with Microsoft Edge on temporary Streamlit port `8605`; rendered Sign in screen, saved `output/playwright/streamlit-sign-in.png`, and console check reported 0 warnings/errors.
- [x] (2026-06-29 00:00Z) Moved policy query/persistence implementation into `core.application.policy_services`; `core.services.PolicyService` is now a compatibility facade.
- [x] (2026-06-29 00:00Z) Migrated telemetry page data access and admin retention/reset controls to application services and `AppRuntime`.
- [x] (2026-06-29 00:00Z) Routed COI email helpers, single PDF payload generation, and bulk row PDF preparation through `COIWorkflowService`.
- [x] (2026-06-29 00:00Z) Ran final validation after the second-stage migration: full non-accuracy pytest passed with 317 passed and 1 skipped; Streamlit returned HTTP 200 on `http://127.0.0.1:8611`; Playwright/Edge rendered the Sign in screen on `http://127.0.0.1:8612` with 0 console warnings/errors.
- [x] (2026-06-29 16:00Z) Added `core.application.policy_review.PolicyReviewService` and `AppRuntime.policy_review()` for extraction review save orchestration.
- [x] (2026-06-29 16:00Z) Migrated `views/process_policies.py` bulk save, manual save, endorsement save, related-policy save, duplicate preview, and reviewed save calls away from `core.services.PolicyService`.
- [x] (2026-06-29 16:00Z) Added focused review-service and runtime factory tests. `pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py -q` passed with 20 passed; `pytest tests/test_policy_search.py tests/test_policy_update_diff.py tests/test_duplicate_detection.py -q` passed with 26 passed.
- [x] (2026-06-29 16:00Z) Ran full continuation validation: `pytest tests/ -v --ignore=tests/test_accuracy.py` passed with 321 passed and 1 skipped; Streamlit returned HTTP 200 on `http://127.0.0.1:8613` and the temporary process was stopped.
- [x] (2026-06-29 17:00Z) Added `core.application.portfolio.PortfolioService` and `AppRuntime.portfolio()` for dashboard and database-page orchestration.
- [x] (2026-06-29 17:00Z) Migrated `views/dashboard.py` and `views/database_page.py` away from direct `PolicyService` construction. Streamlit still owns widgets, AgGrid/table rendering, tabs, dialog launching, customer pagination state, export buttons, delete confirmation, and session cleanup.
- [x] (2026-06-29 17:00Z) Loosened `views/edit_dialog.py` to accept the portfolio service without depending on the legacy `PolicyService` type.
- [x] (2026-06-29 17:00Z) Added focused portfolio-service and runtime factory tests. `pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py -q` passed with 23 passed; `pytest tests/test_customer_database.py tests/test_policy_search.py tests/test_policy_search_bounded.py -q` passed with 30 passed.
- [x] (2026-06-29 17:00Z) Ran full portfolio continuation validation: `pytest tests/ -v --ignore=tests/test_accuracy.py` passed with 324 passed and 1 skipped; Streamlit returned HTTP 200 on `http://127.0.0.1:8614` and the temporary process was stopped.
- [x] (2026-06-29 18:00Z) Added `core.application.backup_service.BackupService` and `AppRuntime.backup()` for backup/import/holder-library operations.
- [x] (2026-06-29 18:00Z) Extended `AdminService` with user approval/denial and API-key audit recording, and extended `AuditService` with filter options and export audit recording.
- [x] (2026-06-29 18:00Z) Migrated `views/settings_backup.py`, `views/admin_users.py`, and `views/audit_log.py` away from direct backend orchestration. Streamlit still owns modals, widgets, upload/download controls, pagination state, success/error rendering, and reruns.
- [x] (2026-06-29 18:00Z) Added focused operational-service and runtime factory tests. `pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py -q` passed with 28 passed; `pytest tests/test_app_auth.py tests/test_audit.py tests/test_db_import.py tests/test_backup_credentials.py tests/test_coi_holders.py -q` passed with 29 passed.
- [x] (2026-06-29 18:00Z) Ran full operational continuation validation: `pytest tests/ -v --ignore=tests/test_accuracy.py` passed with 329 passed and 1 skipped; Streamlit returned HTTP 200 on `http://127.0.0.1:8615` and the temporary process was stopped.
- [x] (2026-06-29 19:00Z) Routed Create COI policy selection, generation payload building, default Operations Description, single preview PDF generation, bulk PDF preparation, and daily draft-retention cleanup through `AppRuntime` services.
- [x] (2026-06-29 19:00Z) Loosened `views/coi/policy_picker.py` from the concrete legacy `PolicyService` type to `PolicyQueryPort`, and changed `page_create_coi(app_runtime)` so Streamlit still owns forms, holder widgets, PDF display, Gmail buttons, session state, and reruns.
- [x] (2026-06-29 19:00Z) Added focused COI workflow tests for mode-specific default descriptions and draft-retention cleanup. `pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py -q` passed with 32 passed; `pytest tests/test_policy_search_ui.py tests/test_coi_gmail_actions.py tests/test_create_coi_gmail_ui.py tests/test_bulk_logic.py -q` passed with 44 passed.
- [x] (2026-06-29 19:00Z) Ran full Create COI continuation validation: `pytest tests/ -v --ignore=tests/test_accuracy.py` passed with 365 passed and 1 skipped; Streamlit returned HTTP 200 on `http://127.0.0.1:8616` and the temporary process was stopped.
- [x] (2026-07-01) Gap audit: confirmed direct backend calls remaining in `views/`, `app.py`, and incomplete method parity versus this ExecPlan. Created `docs/execplans/backend_domain_gap_fill_2026-07-01.md`.
- [x] (2026-07-01) Fill promised `PolicyReviewService` method gaps and migrate matching Process Policies backend calls.
- [x] (2026-07-01) Fill promised `PortfolioService` database-page method gaps and migrate Dashboard/Database views to the portfolio boundary.
- [x] (2026-07-01) Runtime-inject telemetry dashboard queries so `views/telemetry.py` does not instantiate `TelemetryQueryService` directly.
- [x] (2026-07-01) Extract remaining Create COI Gmail/draft and holder-library backend orchestration from Streamlit view code.
- [x] (2026-07-01) Extract remaining Process Policies audit/telemetry helpers and app-shell auth/Gmail callback persistence/audit logic into application services where non-UI.
- [x] (2026-07-01) Boundary cleanup: added `COIDeliveryService`, `CreateCOPageContext`, Create COI view decomposition, AST guardrails for audit/telemetry in views, endorsement lookup via `PolicyReviewService`, and `PortfolioService.record_database_export`. Tracked in `docs/execplans/backend_domain_boundary_cleanup_2026-07-01.md`.

## Surprises & Discoveries

- Observation: The repository already contains `feat/pre-api-platform-roadmap` with a Flask/HTMX preview scaffold.
  Evidence: `git branch --all --list *feat/pre-api-platform-roadmap*` shows the branch locally and on origin, but this plan keeps it out of scope.
- Observation: Playwright CLI can run through `npx`, but the bundled `.sh` wrapper is not usable in this Windows shell because `bash` is not installed.
  Evidence: `npx --package @playwright/cli playwright-cli --help` succeeds; `bash -lc ...playwright_cli.sh` fails with "bash is not recognized".
- Observation: Playwright default browser looked for system Chrome, which was not installed. System-level Chrome install failed due privileges, but cached Chromium installed and the final smoke used Microsoft Edge successfully.
  Evidence: `playwright-cli open` first failed with "Chromium distribution 'chrome' is not found"; `playwright-cli install-browser chrome` failed; `playwright-cli install-browser chromium` succeeded; final `playwright-cli open ... --browser msedge` passed.
- Observation: Test and Streamlit smoke runs append operational entries to `logs/app.log`.
  Evidence: `git diff -- logs/app.log` shows only timestamped log entries from 2026-06-29 verification commands.
- Observation: `core/services.py` is now a compatibility facade for policy behavior, while `UsageService` remains there for legacy imports.
  Evidence: `PolicyService` delegates to `PolicyQueryService` and `PolicyPersistenceService`; policy implementation methods now live in `core/application/policy_services.py`.
- Observation: The Streamlit telemetry page still preserves `_build_window`, `_coi_stats`, and `_extraction_stats` names as aliases for tests and internal compatibility.
  Evidence: `tests/test_telemetry.py` imports those private names; the aliases point to `core.application.telemetry_queries`.
- Observation: `views/process_policies.py` still owns UI state and PDF/form rendering, but backend review decisions can be isolated without changing extraction prompts, schemas, or persistence models.
  Evidence: `PolicyReviewService` now owns duplicate preview labels/actions, copy-on-save reviewed payloads, bulk save counts, manual save, endorsement save, and relationship save; the focused tests passed.
- Observation: Dashboard and database pages needed a higher-level read/use-case boundary instead of only lower-level query and persistence services.
  Evidence: `PortfolioService.dashboard()` now returns totals, daily usage spend, expiration buckets, carrier distribution, timeline data, and recent policies in one framework-neutral object; database-page search/count/update/delete/relationship calls now route through `AppRuntime.portfolio()`.
- Observation: Settings backup/import and audit-log pages were smaller, lower-risk seams than deep Create COI/Gmail state.
  Evidence: `BackupService` now wraps unified backup import/export, database import preview/merge, holder import/export, and operational audit/telemetry recording; `AdminService` owns user approval/denial and API-key audit behavior.
- Observation: Create COI can be narrowed without touching Gmail OAuth or persisted draft processing by routing only selection and payload/PDF orchestration through existing application services.
  Evidence: `views/create_coi.py` now gets `PolicyQueryService`, `TelemetryService`, and `COIWorkflowService` from `AppRuntime`; `COIWorkflowService` owns default descriptions, payload generation, single preview generation, bulk PDF preparation, and draft-retention cleanup.

## Decision Log

- Decision: Keep this phase backend-only and do not merge `feat/pre-api-platform-roadmap`.
  Rationale: The user asked to make the backend modular first, and the repo handoff says Streamlit Cloud must keep working while backfill and service boundaries are stabilized.
  Date/Author: 2026-06-29 / Codex.
- Decision: Add new platform/application APIs as compatibility wrappers before moving large methods.
  Rationale: This preserves current behavior and tests while giving future callers stable import paths. Deeper extraction can happen method group by method group with less risk.
  Date/Author: 2026-06-29 / Codex.
- Decision: Keep existing Gemini usage logging but exclude payment/billing features.
  Rationale: Usage logging is operational telemetry already used by the app; product billing is explicitly out of scope.
  Date/Author: 2026-06-29 / Codex.
- Decision: Add Playwright CLI instructions to validation but do not commit Playwright test specs.
  Rationale: The local Playwright skill recommends CLI-driven smoke tests unless the user explicitly asks for `@playwright/test` files.
  Date/Author: 2026-06-29 / Codex.
- Decision: Keep `PolicyService` import-compatible and use facade delegation instead of updating every Streamlit call site in the same pass.
  Rationale: The implementation moved to application services, but preserving old construction paths keeps the UI and existing tests stable while future pages migrate gradually.
  Date/Author: 2026-06-29 / Codex.
- Decision: Use a dedicated `PolicyReviewService` for `views/process_policies.py` instead of sending the page directly to `PolicyPersistenceService`.
  Rationale: The process-policies page coordinates review-specific choices such as duplicate action labels, review-queue routing, and bulk save summaries. Keeping that orchestration in one application service gives future HTMX/API callers a clearer use-case boundary while preserving the lower-level persistence service.
  Date/Author: 2026-06-29 / Codex.
- Decision: Add `PortfolioService` instead of wiring Dashboard and Database pages directly to `PolicyQueryService` plus `PolicyPersistenceService`.
  Rationale: The pages need a coherent portfolio use case: dashboard summary composition, database browsing, policy edits, relationship display, customer filters, and completeness scoring. A single service factory keeps Streamlit as an adapter and gives future HTMX/API callers a stable boundary.
  Date/Author: 2026-06-29 / Codex.
- Decision: Add a dedicated `BackupService` and extend existing admin/audit services for operational pages instead of decomposing `views/create_coi.py` next.
  Rationale: Backup, audit, and user approval workflows have clear backend boundaries and smaller blast radius. Create COI still mixes Gmail credentials, draft resumability, holder state, PDF preview, and bulk generation, so it should be handled in a later focused pass.
  Date/Author: 2026-06-29 / Codex.
- Decision: For the Create COI pass, move policy selection and COI payload/PDF/default-description orchestration behind `AppRuntime`, but leave Gmail credentials, OAuth connect/disconnect, draft matching, persisted batch processing, holder library mutations, and ZIP/session rendering in Streamlit.
  Rationale: This removes direct `PolicyService`, `COIService`, and generator construction from the page while avoiding the higher-risk Gmail/draft state that should be decomposed as a separate seam.
  Date/Author: 2026-06-29 / Codex.

## Outcomes & Retrospective

The first implementation pass created a modular service surface without changing user-facing workflows. The second pass moved policy implementation into application services, migrated telemetry/admin behavior onto service APIs, and routed more COI generation behavior through `COIWorkflowService`. The continuation pass added a policy review boundary and moved `views/process_policies.py` save/review orchestration to `PolicyReviewService` while leaving Streamlit rendering and session-state behavior in the view. The next continuation added a portfolio boundary for Dashboard and Database pages, so those views no longer construct `PolicyService` directly. The operational continuation added backup/import, user approval, API-key audit, and audit-log query boundaries while keeping Streamlit as the UI adapter. The Create COI continuation removed direct `PolicyService`, `COIService`, and PDF generator construction from the page for policy selection and payload/PDF orchestration, while deliberately leaving Gmail/draft and holder-library state in Streamlit for a later focused seam. Guardrails prevent Streamlit from leaking into `core.application`, `core.platform`, or `modules`.

## Context and Orientation

`app.py` is the Streamlit entry point. It owns page setup, authentication, Gmail OAuth callback handling, daily retention cleanup, admin settings, sidebar navigation, and page dispatch. Streamlit pages live in `views/`. They render widgets and frequently open database sessions directly through `core.database.get_session(st.session_state.db_engine)`.

`core/services.py` currently defines `UsageService` and a `PolicyService` compatibility facade. Policy search, customer search, dashboard metrics, policy save/update/delete, duplicate detection, relationship handling, endorsement save, customer matching, SQL question answering, and related helpers now live in `core.application.policy_services`. Review-specific extraction save orchestration now lives in `core.application.policy_review`. Dashboard and database-page portfolio orchestration now lives in `core.application.portfolio`. Backup/import and holder-library operations now live in `core.application.backup_service`.

`core/coi_payload.py` defines `COIService`, which builds canonical payloads for COI generation from ORM policies. `views/create_coi.py` currently contains both Streamlit rendering and pure COI helper behavior such as safe filenames, validation, email subject/body construction, and PDF generation caching. The new `core.application.coi_workflow` module extracts reusable non-UI behavior for new callers.

`modules/extraction/` contains the decomposed Gemini extraction pipeline. This phase must not change extraction prompts, schemas, cache versioning, or the one-shot `GeminiExtractionPipeline` architecture.

In this plan, "adapter" means code that talks to an external system or framework, such as Streamlit, Gmail, Gemini, SQLite, or a future Flask app. "Application service" means Python code that coordinates a use case, such as searching policies or preparing a COI, without depending on Streamlit widgets.

## Plan of Work

First, keep behavior stable and add the new backend surface. Create `core/platform/config.py` for runtime settings, `core/platform/runtime.py` for session scoping and service factories, and `core/application/context.py` for request context. These files must import no Streamlit code. They provide the construction path future HTMX routes will use.

Second, create `core/application/policy_services.py` with `PolicyQueryService` and `PolicyPersistenceService`. The first pass delegated to the existing facade; the second pass moved the implementation into application services and left `core.services.PolicyService` as a delegating compatibility layer.

Third, create `core/application/coi_workflow.py` with `COIWorkflowService`. It should call `core.coi_payload.COIService` and `modules.coi.COIGenerator`, expose deterministic helpers for subject/body/filename/validation, and offer a `prepare_draft_operation` method that uses `COIDraftOperationService.prepare` for persisted draft preparation.

Fourth, create `core/application/admin_service.py` and `core/application/telemetry_queries.py`. Admin service wraps usage reset and retention cleanup. Telemetry query service owns read-only dashboard aggregates now duplicated in `views/telemetry.py` so later UI migration can render the same data.

Fifth, add tests and guardrails. New tests should prove the modules work without Streamlit, session scopes close/rollback correctly, runtime factory methods return the intended services, COI workflow helpers match current behavior, admin actions record expected data, telemetry query summaries count events, and no forbidden Streamlit imports exist under backend packages.

Sixth, continue the backend boundary by creating `core/application/policy_review.py` and exposing it from `AppRuntime.policy_review(session, actor=None)`. This service owns extraction review use cases: duplicate preview, reviewed save, bulk skip-review save, manual policy save, endorsement save, relationship save, account-type lookup, and completeness scoring. `views/process_policies.py` should call this service for backend decisions while retaining Streamlit-only rendering, PDF preview, widget, toast, session-state, and rerun behavior.

Seventh, continue the backend boundary by creating `core/application/portfolio.py` and exposing it from `AppRuntime.portfolio(session, actor=None)`. This service owns dashboard composition and database-page backend calls: policy/customer search and count, dashboard totals and timelines, policy lookup/update/delete, related-policy display data, and policy completeness scoring. `views/dashboard.py`, `views/database_page.py`, and `views/edit_dialog.py` should call this service while retaining Streamlit rendering, grids, dialogs, tabs, form state, downloads, delete confirmation, and rerun behavior.

Eighth, continue the backend boundary by creating `core/application/backup_service.py` and exposing it from `AppRuntime.backup(session, actor=None)`. This service owns backup/import/holder-library backend work and operational audit/telemetry side effects. Extend `AdminService` for user approvals and API-key audit recording, and extend `AuditService` for audit-log filter options and export recording. `views/settings_backup.py`, `views/admin_users.py`, and `views/audit_log.py` should call these services while retaining Streamlit rendering, upload/download controls, pagination state, modal behavior, and reruns.

Ninth, continue the backend boundary inside `views/create_coi.py` by passing `AppRuntime` into `page_create_coi(app_runtime)`. The page should call `AppRuntime.policy_queries(session)` for policy selection and `AppRuntime.coi_workflow(session, actor=None)` for default descriptions, payload building, validation-compatible PDF generation, bulk PDF preparation, and daily draft-retention cleanup. Streamlit continues to own forms, holder widgets, PDF viewer, Gmail connect/disconnect and draft action fragments, holder library UI state, bulk ZIP rendering, session state, and reruns.

## Concrete Steps

Run commands from `C:\Users\Lutfy\Projects\coi-app-tni`.

1. Inspect current status:

        git status --short --branch

2. Run focused tests while editing:

        python -m pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py -v

3. Run existing focused suites that cover preserved behavior:

        python -m pytest tests/test_policy_search.py tests/test_policy_update_diff.py tests/test_policy_limits.py tests/test_bulk_logic.py tests/test_coi_gmail_actions.py tests/test_audit.py tests/test_telemetry.py tests/test_db_import.py -v

4. Run the repo suite excluding live Gemini accuracy:

        python -m pytest tests/ -v --ignore=tests/test_accuracy.py

5. Start the Streamlit app:

        streamlit run app.py

Expected result: the app starts without import errors, and the existing login or dashboard appears.

## Validation and Acceptance

Acceptance for this phase is internal but observable. The new tests must pass. Existing policy search, policy update diff, coverage/COI payload, Gmail action, audit, telemetry, and backup import tests must continue passing. Streamlit must start without import errors.

Playwright browser smoke validation can run through `npx`. The bundled `.sh` wrapper is not usable in this Windows shell because `bash` is not installed. If `npx` is missing on a future machine, install Node/npm first:

        node --version
        npm --version
        npm install -g @playwright/cli@latest
        playwright-cli --help

Then run the CLI directly or through the wrapper if `bash` is available. The passing Windows command shape was:

        streamlit run app.py
        npx --yes --package @playwright/cli playwright-cli open http://localhost:8501 --browser msedge
        npx --yes --package @playwright/cli playwright-cli run-code "(page) => page.waitForTimeout(7000)"
        npx --yes --package @playwright/cli playwright-cli snapshot
        npx --yes --package @playwright/cli playwright-cli screenshot --filename output/playwright/streamlit-sign-in.png --full-page
        npx --yes --package @playwright/cli playwright-cli console warning

A successful smoke test shows either the configured login screen or the app dashboard, then allows navigation through the visible Streamlit sidebar pages permitted for the current user.

## Idempotence and Recovery

The new modules are additive and do not change database schema or existing migrations. If a test fails, revert only the specific new module or wiring change under investigation; do not reset the worktree. Because this phase does not modify production data, retrying tests and imports is safe. Runtime artifacts such as logs, caches, local SQLite databases, and Playwright screenshots should not be committed unless a future task explicitly asks for evidence artifacts.

## Artifacts and Notes

The key files introduced by this phase are:

        core/platform/config.py
        core/platform/runtime.py
        core/application/context.py
        core/application/backup_service.py
        core/application/policy_services.py
        core/application/policy_review.py
        core/application/portfolio.py
        core/application/coi_workflow.py
        core/application/admin_service.py
        core/application/telemetry_queries.py
        tests/test_platform_runtime.py
        tests/test_application_services.py
        tests/test_architecture_boundaries.py

This implementation keeps `core.services.PolicyService` as a small compatibility facade so old imports continue to work while future callers use `PolicyQueryService`, `PolicyPersistenceService`, `PolicyReviewService`, `PortfolioService`, and `BackupService` directly.

## Interfaces and Dependencies

`core.platform.config.RuntimeSettings` is a dataclass with `gemini_api_key`, `gmail_token_encryption_key`, `admin_emails`, `auto_approved_domains`, `audit_retention_days`, and `event_retention_days`. It has `from_env()` for non-Streamlit callers.

`core.platform.runtime.AppRuntime` accepts an engine and settings. It exposes `session_scope()`, `policy_queries(session)`, `policy_persistence(session, actor=None)`, `policy_review(session, actor=None)`, `portfolio(session, actor=None)`, `backup(session, actor=None)`, `coi_workflow(session, actor=None)`, `coi_delivery(session, actor=None)`, `auth_workflow(session)`, `extraction_runs(session, actor=None)`, `telemetry_queries()`, `gmail_credentials(session, oauth_config, encryption_key)`, `coi_draft_operations(session)`, `audit(session)`, `telemetry(session)`, and `usage(session)`.

`views/coi/page_context.CreateCOPageContext` bundles `AppRuntime`, `CreateCOIServices`, `COIWorkflowService`, `PolicyQueryService`, and `COIDeliveryService` for one Create COI page render. Build it with `build_create_coi_context(app_runtime, session, actor=...)`.

`core.application.context.RequestContext` carries optional actor, correlation id, user email, and admin flag for future Streamlit/HTMX/API call sites.

`core.application.coi_workflow.COIWorkflowService` exposes `build_generation_payload(policy, overrides=None)`, `default_description(policy, coi_type, selected_vehicle_objs, holder_name)`, `purge_expired_drafts()`, `validate_generation(payload, holder, coi_type, selected_vehicles)`, `generate_pdf(policy, holder, options)`, `generate_pdf_from_payload(policy_data, holder, options, policy_id=None)`, `prepare_bulk_pdf(...)`, and `prepare_draft_operation(...)`.

`core.application.policy_services.PolicyQueryService` exposes read methods matching the policy/search/dashboard methods already used by views. `core.application.policy_services.PolicyPersistenceService` exposes save/update/delete/duplicate/relationship methods. `core.services.PolicyService` delegates to these services for legacy callers.

`core.application.policy_review.PolicyReviewService` exposes `preview(extraction_result)`, `save_reviewed(extraction_result, has_existing_policy=None)`, `save_extracted_batch(items)`, `save_with_relationship(extraction_result, related_policy_id, relationship_type)`, `save_manual_policy(policy_payload)`, `save_endorsement(payload)`, `search_policies(term, limit=..., offset=...)`, `get_policy_by_number(policy_number)`, `completeness_score(policy_data, document_type)`, and `account_type_for_policy_type(policy_type)`.

`core.application.portfolio.PortfolioService` exposes `dashboard(days_soon=30, days_later=60, recent_limit=5, timeline_months=6)`, `search_policies(...)`, `count_policies(...)`, `get_policy_by_id(policy_id)`, `get_policy(policy_id)`, `search_customers(...)`, `count_customers(...)`, `delete_policy(policy)`, `update_policy(policy, payload)`, `get_policy_relationships(policy_id)`, and `record_database_export(scope=...)`.

`core.application.coi_delivery.COIDeliveryService` exposes `record_coi_audit(...)`, `record_gmail_draft_audit(event_data)`, `record_telemetry(...)`, `record_telemetry_with_log(...)`, `record_gmail_draft_event(...)`, and `record_bulk_draft_outcome(...)`.

`core.application.auth_workflow.AuthWorkflowService` exposes login/session and Gmail OAuth callback persistence helpers used by `app.py`.

`core.application.extraction_runs.ExtractionRunService` exposes extraction lifecycle audit and batch telemetry recording used by `views/process_policies.py`.

`core.application.backup_service.BackupService` exposes `build_unified_backup()`, `import_unified_backup(data)`, `preview_database_import(data)`, `merge_database_import(data)`, `export_holder_library()`, `merge_holder_library(data)`, `load_holder_library()`, `holder_library_path_display()`, `record_backup_export(action, outcome, metadata)`, and `record_holder_reload()`.

`core.application.admin_service.AdminService` additionally exposes `user_approval_overview(admin_email)`, `approve_app_user(user_id, admin_email)`, `deny_app_user(user_id, admin_email)`, and `record_api_key_updated()`. `core.audit.AuditService` additionally exposes `filter_options()` and `record_export(actor=None, source="audit_page")`.

Revision note, 2026-06-29: Created the initial living ExecPlan and marked the additive service-boundary implementation as complete. The remaining direct method migration is explicitly tracked as future work because moving the entire god service in one pass would create unnecessary production risk.

Revision note, 2026-06-29: Continued the plan by adding the policy review boundary and moving `views/process_policies.py` save/review backend calls to `PolicyReviewService`. This keeps the page as a Streamlit adapter and preserves the compatibility facade for other views.

Revision note, 2026-06-29: Continued the plan by adding the portfolio/database boundary and moving `views/dashboard.py` and `views/database_page.py` backend calls to `PortfolioService`. This keeps dashboard and database UI concerns in Streamlit while future HTMX/API callers get a reusable portfolio use-case service.

Revision note, 2026-06-29: Continued the plan by adding the operational admin/backup boundary and moving settings backup/import, user approvals, API-key audit recording, and audit-log backend calls into application/audit services. This keeps operational UI concerns in Streamlit while future HTMX/API callers can reuse the same service contracts.

Revision note, 2026-06-29: Continued the plan by narrowing Create COI selection and payload/PDF orchestration. `views/create_coi.py` now receives `AppRuntime`, uses runtime-created policy query and COI workflow services, and no longer constructs the legacy `PolicyService`, `COIService`, or PDF generator directly for the migrated paths. Gmail OAuth, persisted draft processing, holder library state, and bulk ZIP/session rendering remain in the Streamlit adapter for later seams.

Revision note, 2026-07-01: Gap audit found this ExecPlan overstates method parity in several services. `PolicyReviewService` still lacked relationship, endorsement, completeness, and account-type helpers; `PortfolioService` still lacked the database-page methods listed in Interfaces; telemetry dashboard reads bypassed `AppRuntime`; Create COI and Process Policies still contained direct Gmail/draft/holder/audit/telemetry backend orchestration; app shell still contained auth and Gmail callback persistence/audit logic. Gap-fill plan is tracked in `docs/execplans/backend_domain_gap_fill_2026-07-01.md`.

Revision note, 2026-07-01: Boundary cleanup completed COI delivery audit/telemetry migration (`COIDeliveryService`, `CreateCOPageContext`), decomposed Create COI into `views/coi/*`, routed endorsement parent lookup through `PolicyReviewService`, added `record_database_export` on portfolio, extended audit metadata allowlist for export `scope`, and hardened AST guardrails. Tracked in `docs/execplans/backend_domain_boundary_cleanup_2026-07-01.md`.

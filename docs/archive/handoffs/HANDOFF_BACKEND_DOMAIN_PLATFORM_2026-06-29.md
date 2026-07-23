# Handoff - Backend/Domain Platform Decoupling Chat - 2026-06-29

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

## Current State

Branch: `main`, tracking `origin/main` (up to date as of 2026-07-02 EOD; HEAD `a6cf68d`). Former `wip/extraction-pipeline-decompose` was fast-forward promoted to `main`.

**2026-07-01 continuation:** Boundary cleanup completed — see `docs/execplans/completed/backend_domain_boundary_cleanup_2026-07-01.md`. Create COI decomposed into `views/coi/*`; audit/telemetry migrated to `COIDeliveryService`; auth shell uses `AuthWorkflowService`; extraction lifecycle uses `ExtractionRunService`.

**2026-07-02 continuation:** Extraction review UI extracted to `views/process_policies_extraction.py` (`4ac1b40`); database reports menu via `DatabaseReportService` (`a6cf68d`). See `docs/execplans/completed/backend_domain_polish_2026-07.md` and `docs/execplans/completed/database_report_menu_2026-07.md`.

Goal implemented in this chat: backend/domain decoupling pass while preserving Streamlit + SQLite behavior. No billing/payment features, no HTMX/Postgres cutover, no Alembic migration changes, no Gemini prompt/schema/cache changes.

The second-stage pass moved policy behavior into application services, migrated telemetry/admin behavior onto application services, and routed more COI PDF/email workflow behavior through `COIWorkflowService`. Runtime logs may change during validation; do not treat `logs/app.log` as implementation.

## Files Added

- `docs/execplans/completed/backend_domain_platform.md`
- `core/platform/__init__.py`
- `core/platform/config.py`
- `core/platform/runtime.py`
- `core/platform/streamlit_adapter.py`
- `core/application/__init__.py`
- `core/application/context.py`
- `core/application/policy_services.py`
- `core/application/coi_workflow.py`
- `core/application/admin_service.py`
- `core/application/telemetry_queries.py`
- `tests/test_platform_runtime.py`
- `tests/test_application_services.py`
- `tests/test_architecture_boundaries.py`

## Files Modified

- `views/create_coi.py`
  - COI input signature, safe filenames, validation, email subject/body, Gmail compose URL, single PDF payload generation, and bulk holder PDF preparation now call `core.application.coi_workflow`.
  - Stateful Streamlit fragments, Gmail draft action rendering, ZIP assembly, and page rendering remain in the view.
- `views/telemetry.py`
  - Renders `TelemetryQueryService` dashboard/read-model data instead of owning SQL query behavior.
- `app.py`
  - Creates `AppRuntime` from Streamlit settings and routes admin reset/retention and sidebar usage service construction through runtime factories.
- `core/services.py`
  - Keeps `PolicyService` as a compatibility facade and leaves `UsageService` available for legacy imports.
- `docs/DATABASE.md`
  - Notes `AppRuntime.session_scope()` as the backend session boundary.
- `docs/TODO.md`
  - Adds 2026-06-29 implementation note for the backend-first service boundary.
- `docs/HANDOFF_2026-06.md`
  - Adds a dated backend/domain platform decoupling section with verification evidence.
- `logs/app.log`
  - Runtime log append only; leave out of commits unless explicitly requested.

## New Backend Interfaces

- `core.platform.config.RuntimeSettings`
  - Env-backed framework-neutral settings: Gemini key, Gmail encryption key, admin emails, auto-approved domains, audit retention, event retention.
- `core.platform.runtime.AppRuntime`
  - `session_scope()`
  - `policy_queries(session)`
  - `policy_persistence(session, actor=None)`
  - `coi_workflow(session, actor=None)`
  - `admin(session, actor=None)`
  - `audit(session)`
  - `telemetry(session)`
  - `usage(session)`
- `core.application.context.RequestContext`
  - Small DTO for actor/correlation/user/admin data.
- `core.application.policy_services.PolicyQueryService`
  - Read/query policy and customer implementation for UI/API callers.
- `core.application.policy_services.PolicyPersistenceService`
  - Save/update/delete/duplicate/relationship implementation for UI/API callers.
- `core.application.coi_workflow.COIWorkflowService`
  - Framework-neutral COI payload, validation, filename, signature, PDF generation, Gmail compose helper, and draft-preparation methods.
- `core.application.admin_service.AdminService`
  - Usage reset and audit/telemetry retention cleanup use cases.
- `core.application.telemetry_queries.TelemetryQueryService`
  - Read-only telemetry dashboard aggregates and dataframes.

Important design choice: `core.services.PolicyService` remains import-compatible and delegates to `PolicyQueryService` / `PolicyPersistenceService`. Existing callers can migrate gradually without behavior changes.

## Verification Completed

Commands run from `C:\Users\Lutfy\Projects\coi-app-tni`:

- `python -m pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py -v`
  - 11 passed.
- `python -m pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py tests/test_bulk_logic.py tests/test_coi_gmail_actions.py tests/test_create_coi_gmail_ui.py -v`
  - 49 passed.
- `python -m pytest tests/test_policy_search.py tests/test_policy_update_diff.py tests/test_policy_limits.py tests/test_bulk_logic.py tests/test_coi_gmail_actions.py tests/test_audit.py tests/test_telemetry.py tests/test_db_import.py -v`
  - 81 passed.
- `python -m pytest tests/ -v --ignore=tests/test_accuracy.py`
  - 312 passed, 1 skipped.
- Streamlit startup smoke:
  - Started `python -m streamlit run app.py --server.headless=true --server.port=8599 --server.address=127.0.0.1`
  - `Invoke-WebRequest http://127.0.0.1:8599` returned HTTP 200.
  - Temporary process was stopped.
- `git diff --check`
  - Passed with line-ending warnings only.

Second-stage focused validation:

- `python -m pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py tests/test_policy_search.py tests/test_policy_update_diff.py tests/test_policy_limits.py -v`
  - 39 passed.
- `python -m pytest tests/test_application_services.py tests/test_audit.py tests/test_telemetry.py tests/test_db_import.py -v`
  - 29 passed.
- `python -m pytest tests/test_coi_gmail_actions.py tests/test_create_coi_gmail_ui.py tests/test_bulk_logic.py -v`
  - 38 passed.
- `python -m pytest tests/ -v --ignore=tests/test_accuracy.py`
  - 317 passed, 1 skipped.
- Streamlit startup smoke:
  - `http://127.0.0.1:8611` returned HTTP 200 and the temporary process was stopped.
- Playwright CLI smoke:
  - `http://127.0.0.1:8612` rendered the Sign in screen in Microsoft Edge and console check reported 0 warnings/errors.

## Playwright Status

The Playwright skill was read and incorporated into the ExecPlan. After Node/npm was fixed, Playwright CLI smoke testing ran successfully through `npx`.

Notes:

- The bundled `.sh` wrapper cannot run in this Windows shell because `bash` is unavailable.
- Default `playwright-cli open` looked for system Chrome and failed.
- `playwright-cli install-browser chrome` failed due insufficient privileges.
- `playwright-cli install-browser chromium` succeeded, but the final smoke used installed Microsoft Edge via `--browser msedge`.

Passing smoke command shape:

    npx --yes --package @playwright/cli playwright-cli open http://127.0.0.1:8605 --browser msedge
    npx --yes --package @playwright/cli playwright-cli run-code "(page) => page.waitForTimeout(7000)"
    npx --yes --package @playwright/cli playwright-cli snapshot
    npx --yes --package @playwright/cli playwright-cli screenshot --filename output/playwright/streamlit-sign-in.png --full-page
    npx --yes --package @playwright/cli playwright-cli console warning

Result:

- Streamlit responded on `http://127.0.0.1:8605`.
- Snapshot showed the rendered `Sign in` screen with password field and Continue button.
- Screenshot saved to `output/playwright/streamlit-sign-in.png`.
- Console check reported 0 warnings/errors.

## Known Caveats

- `logs/app.log` is modified by runtime logging from tests and smoke checks.
- `git status` emits permission warnings for existing `.pytest_tmp_*` / `.test-tmp-*` directories. These pre-existing permission warnings did not block tests.
- Existing source still has large Streamlit views; `views/create_coi.py` was reduced to orchestration (~714 lines) in `1ab9b84` with UI in `views/coi/*`. `views/process_policies.py` remains large; optional `process_policies_extraction.py` extraction deferred.
- `PolicyQueryService` and `PolicyPersistenceService` currently inherit a shared implementation base, so they are behavior-owned by `core.application` but not yet method-hidden from each other.

## Recommended Next Steps

1. Restore/ignore `logs/app.log` runtime appends before committing unless runtime evidence is intentionally being committed.
2. Commit the backend decoupling pass without generated Playwright artifacts unless explicitly requested.
3. Continue decomposition later by migrating remaining large Streamlit-only areas, especially COI Gmail rendering and process-policy save/review flows.
4. Use Playwright CLI with `--browser msedge` for future Windows smoke checks.

## Do Not Do Yet

- Do not start Postgres cutover.
- Do not merge `feat/pre-api-platform-roadmap` as part of this pass.
- Do not add payment, billing, Stripe, pricing, or SaaS metering features.
- Do not edit existing Alembic migration files.
- Do not change extraction prompts, schemas, cache-version logic, or Gemini model settings.
- Do not alter coverage ontology validation behavior.

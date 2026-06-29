# Handoff - Backend/Domain Platform Decoupling Chat - 2026-06-29

## Current State

Branch: `wip/extraction-pipeline-decompose`, tracking `origin/wip/extraction-pipeline-decompose`.

Goal implemented in this chat: first backend/domain decoupling pass while preserving Streamlit + SQLite behavior. No billing/payment features, no HTMX/Postgres cutover, no Alembic migration changes, no Gemini prompt/schema/cache changes.

The worktree intentionally has source/doc/test changes plus runtime log noise. `logs/app.log` changed because test and Streamlit smoke runs append log entries; do not treat it as part of the implementation unless you intentionally want to commit runtime logs.

## Files Added

- `docs/execplans/backend_domain_platform.md`
- `core/platform/__init__.py`
- `core/platform/config.py`
- `core/platform/runtime.py`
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
  - Low-risk helper delegation only: COI input signature, safe COI PDF filename, safe bulk ZIP filename, and COI validation now call `core.application.coi_workflow`.
  - Stateful Streamlit fragments, Gmail draft logic, PDF caching, and page rendering remain in the view.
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
  - Read/query facade over current `PolicyService`.
- `core.application.policy_services.PolicyPersistenceService`
  - Write/persistence facade over current `PolicyService`.
- `core.application.coi_workflow.COIWorkflowService`
  - Framework-neutral COI payload, validation, filename, signature, PDF generation, Gmail compose helper, and draft-preparation methods.
- `core.application.admin_service.AdminService`
  - Usage reset and audit/telemetry retention cleanup use cases.
- `core.application.telemetry_queries.TelemetryQueryService`
  - Read-only telemetry dashboard aggregates and dataframes.

Important design choice: `PolicyQueryService` and `PolicyPersistenceService` currently delegate to `core.services.PolicyService` rather than moving all methods at once. This is intentional to keep behavior stable and make the first decoupling pass reviewable.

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
- Existing source still has large files:
  - `core/services.py` remains the compatibility facade and implementation holder.
  - `views/create_coi.py` remains large; only a narrow helper slice was delegated.
- Email subject/body helpers in `views/create_coi.py` were not delegated because the existing file has mojibake around the emoji suffix; changing that now would create avoidable behavior/encoding risk.

## Recommended Next Steps

1. Review the added backend boundary files and tests.
2. Decide whether to leave `logs/app.log` modified or restore/ignore the runtime append before committing.
3. Commit the backend decoupling pass without runtime logs or generated Playwright artifacts unless you intentionally want to keep them.
4. Continue decomposition in small PRs:
   - Move policy query methods from `PolicyService` into `PolicyQueryService` directly.
   - Move save/update/delete methods into `PolicyPersistenceService` directly.
   - Move more pure COI workflow helpers out of `views/create_coi.py`, especially where encoding is not risky.
   - Refactor telemetry page to consume `TelemetryQueryService`.
   - Refactor admin settings buttons to consume `AdminService`.
5. Use Playwright CLI with `--browser msedge` for future Windows smoke checks.

## Do Not Do Yet

- Do not start Postgres cutover.
- Do not merge `feat/pre-api-platform-roadmap` as part of this pass.
- Do not add payment, billing, Stripe, pricing, or SaaS metering features.
- Do not edit existing Alembic migration files.
- Do not change extraction prompts, schemas, cache-version logic, or Gemini model settings.
- Do not alter coverage ontology validation behavior.

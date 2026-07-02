# Backend/Domain Gap Fill Plan (2026-07-01)

Superseded/continued by `docs/execplans/completed/backend_domain_thermo_remediation_2026-07-01.md`. Thermo remediation removed the thin `GmailDraftWorkflowService` direction, moved extraction audit/telemetry to `ExtractionRunService`, removed hidden Create COI runtime lookup, and tightened guardrails.

## Context

User asked to continue backend/domain decoupling ExecPlan and identify completed vs incomplete sections before filling gaps. Existing source is on `wip/extraction-pipeline-decompose`. Original ExecPlan is `docs/execplans/completed/backend_domain_platform.md`.

Current backend boundary work is substantial but not complete. Completed sections include `AppRuntime`, application services, policy query/persistence split, review boundary start, portfolio dashboard start, backup/admin/audit boundary, COI payload/PDF boundary, and Bitrix premium import runtime wiring.

Known gaps found so far:

- `core.application.policy_review.PolicyReviewService` does not expose every method promised by ExecPlan (`save_with_relationship`, `save_endorsement`, `completeness_score`, `account_type_for_policy_type`). Some Process Policies flows still call lower-level query/persistence services directly.
- `core.application.portfolio.PortfolioService` only exposes `dashboard()`, while ExecPlan promised database/search/update/delete/customer/relationship/completeness methods. Current tests for customer search/delete still instantiate `PolicyQueryService` and `PolicyPersistenceService` directly instead of `PortfolioService`.
- `views/database_page.py` still wires `policy_queries` and `policy_persistence` directly, plus direct `AuditService` for export audit.
- `views/telemetry.py` still constructs `TelemetryQueryService` directly and `app.py` still calls `page_telemetry()` without runtime injection.
- `AppRuntime.telemetry()` returns low-level `TelemetryService`, but no runtime factory exists for `TelemetryQueryService` dashboard reads.
- `views/create_coi.py` remains largest seam (~2285 lines) and still owns Gmail credential/service orchestration, `COIDraftOperationService`, holder library mutation/loading, direct audit/telemetry calls, and many raw sessions.
- `views/process_policies.py` remains large (~1617 lines) and still owns worker/session/audit/telemetry fragments around extraction and review UI.
- `app.py` still owns auth/Gmail callback/session/audit orchestration directly in the Streamlit shell.
- `tests/test_architecture_boundaries.py` only bans Streamlit imports in backend modules. It does not detect direct service construction, raw sessions, or low-level audit/telemetry calls inside views.

## Approach

Recommended approach: finish missing application-service contracts first, then move one remaining seam at a time without changing UI behavior, database schema, extraction prompts, or production Streamlit deployment.

Priority order:

1. Reconcile original ExecPlan promises with actual service methods.
2. Fill `PolicyReviewService` and `PortfolioService` method gaps.
3. Runtime-inject Telemetry page.
4. Extract Gmail/draft backend orchestration from Create COI into a dedicated application service.
5. Extract holder-library backend calls from Create COI into existing `BackupService` or a small holder service.
6. Move Process Policies audit/telemetry/session helper behavior behind `PolicyReviewService` or a process-policy workflow service.
7. Move auth/Gmail callback backend logic from `app.py` into `Admin/Auth/Gmail` application services.
8. Tighten architecture tests so future gaps do not regress.

## Files to modify

- `docs/execplans/completed/backend_domain_platform.md`
- `core/application/policy_review.py`
- `core/application/portfolio.py`
- `core/application/telemetry_queries.py`
- `core/application/coi_workflow.py`
- `core/application/backup_service.py`
- `core/platform/runtime.py`
- `views/process_policies.py`
- `views/database_page.py`
- `views/telemetry.py`
- `views/create_coi.py`
- `app.py`
- `tests/test_application_services.py`
- `tests/test_platform_runtime.py`
- `tests/test_architecture_boundaries.py`
- focused behavior tests for touched pages

## Reuse

- `AppRuntime.session_scope()` and service factories in `core/platform/runtime.py`
- `PolicyQueryService` in `core/application/policy_query.py`
- `PolicyPersistenceService` in `core/application/policy_persistence.py`
- `PolicyReviewService` in `core/application/policy_review.py`
- `PortfolioService` in `core/application/portfolio.py`
- `COIWorkflowService` in `core/application/coi_workflow.py`
- `BackupService` in `core/application/backup_service.py`
- `AdminService` in `core/application/admin_service.py`
- `TelemetryQueryService` in `core/application/telemetry_queries.py`
- `COIDraftOperationService` in `core/coi_draft_operations.py`
- Gmail credential helpers in `core/gmail_credentials.py` and `core/gmail_service.py`
- Existing tests: `tests/test_application_services.py`, `tests/test_platform_runtime.py`, `tests/test_architecture_boundaries.py`, `tests/test_create_coi_gmail_ui.py`, `tests/test_coi_gmail_actions.py`, `tests/test_telemetry.py`, `tests/test_policy_search*.py`

## Steps

- [x] Confirm exact current direct-backend calls in `views/`, `app.py`, and `core/application`.
- [x] Update original ExecPlan with completed vs gap status.
- [x] Add missing `PolicyReviewService` methods promised by ExecPlan and migrate matching `views/process_policies.py` calls.
- [x] Expand `PortfolioService` to expose database-page operations promised by ExecPlan and migrate `views/database_page.py`/`views/dashboard.py` to it.
- [x] Change `page_telemetry(app_runtime)` to use `app_runtime.telemetry_queries()` or equivalent runtime factory.
- [x] Add `GmailDraftWorkflowService` or extend `COIWorkflowService` for Gmail credential/draft operation orchestration currently in `views/create_coi.py`.
- [x] Move holder-library load/append calls from Create COI to backend service methods.
- [x] Extract Process Policies event/audit recording helpers into application services where non-UI.
- [x] Extract app-shell auth/Gmail callback persistence/audit logic into services; leave Streamlit login/widgets/query-param handling in `app.py`.
- [x] Add/expand guardrail tests for direct backend construction in views.
- [x] Run focused tests and full non-accuracy suite.

## Verification

- [x] `.venv\\Scripts\\python.exe -m pytest tests/test_platform_runtime.py tests/test_application_services.py tests/test_architecture_boundaries.py -q` — 35 passed.
- [x] `.venv\\Scripts\\python.exe -m pytest tests/test_create_coi_gmail_ui.py tests/test_coi_gmail_actions.py tests/test_bulk_logic.py tests/test_telemetry.py tests/test_audit.py tests/test_db_import.py tests/test_policy_search.py tests/test_policy_search_bounded.py tests/test_policy_update_diff.py tests/test_duplicate_detection.py -q` — 94 passed.
- [x] `.venv\\Scripts\\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py` — 389 passed, 1 skipped.
- [x] `.venv\\Scripts\\python.exe -m streamlit run app.py --server.port 8620 --server.headless true` — HTTP 200 startup smoke.
- [ ] Manual smoke: Dashboard, Process Policies save/review, Database edit/delete/export, Create COI single + bulk Gmail draft flow, Telemetry, Audit Log, Settings backup/import, Bitrix Premiums.

## Recommended decisions

- Stop this gap-fill at backend service-boundary parity and safe wiring. Do not split large Streamlit view files into UI submodules unless needed to remove backend orchestration.
- Add separate Gmail-oriented application service(s) instead of bloating `COIWorkflowService`: use `GmailConnectionService` for OAuth/credential lifecycle and `COIDraftWorkflowService` for draft-operation orchestration.
- Keep Streamlit responsible for widgets, query params, session state, sidebar/page navigation, reruns, dialogs, and user-visible messages.
- Keep production data and schema unchanged. No Postgres/HTMX cutover in this plan.

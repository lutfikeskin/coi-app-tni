# Backend Domain Thermo Remediation Plan (2026-07-01)

**Superseded by** `docs/execplans/completed/backend_domain_boundary_cleanup_2026-07-01.md` (2026-07-01). Thermo remediation stabilized runtime injection, extraction audit ownership, and guardrails; boundary cleanup finished COI delivery migration, view decomposition, and remaining review routing.

## Context

Thermo-nuclear review of the recent uncommitted backend decoupling gap-fill found that the branch is behavior-green in tests but not quality-green for commit. The branch moved more Streamlit behavior behind `AppRuntime`, but several changes used thin wrappers or wrong ownership boundaries instead of deleting complexity.

Current project constraints still apply:

- Streamlit + SQLite remains production path.
- No Postgres, HTMX, schema, Gemini prompt, or extraction-schema cutover in this remediation.
- Keep existing user behavior stable for extraction, review/save, Create COI, Gmail drafts, database, telemetry, audit, backup, and Bitrix.
- Keep business/use-case logic in `core/application/*`; Streamlit views remain UI adapters.
- Do not commit local logs, generated PDFs, local holder edits, DBs, caches, or runtime artifacts.

Primary issues to remediate:

1. `GmailDraftWorkflowService` is mostly a pass-through wrapper and currently has method-signature drift with `views/create_coi.py` Gmail calls.
2. `views/create_coi.py` introduced hidden runtime lookup through `st.session_state["_app_runtime"]`, undercutting explicit `page_create_coi(app_runtime)` injection.
3. Extraction audit/batch telemetry was placed in `PolicyReviewService`, which is the wrong layer and already caused `_record_extraction_audit()` call-site drift.
4. `PortfolioService` gained generic `*args/**kwargs` pass-through methods, which move complexity without creating a stronger use-case boundary.
5. Architecture guardrail test is string-token based and brittle; it can be gamed by aliases/wrappers and missed the real runtime issue.
6. Uncommitted runtime artifacts are present: `logs/app.log`, `data/coi_holders.json`, and generated COI PDF under `docs/`.
7. `views/create_coi.py` (~2285 lines) and `views/process_policies.py` (~1613 lines) remain above healthy size, so any new logic must reduce or isolate complexity, not add more branches.

## Approach

Use a two-tier remediation:

1. **Stabilize and clean the branch**: remove runtime artifacts, fix immediate call-signature issues, restore explicit runtime injection, and move extraction audit/telemetry to the correct application boundary.
2. **Replace thin wrappers with earned boundaries**: keep existing canonical low-level services (`GmailCredentialService`, `COIDraftOperationService`, `PolicyQueryService`, `PolicyPersistenceService`) where directness is clearer, and introduce higher-level services only when they own a complete use case.

Recommended code-judo moves:

- Replace hidden `_app_runtime` lookup with an explicit per-page service bundle passed to Create COI helper functions.
- Remove `GmailDraftWorkflowService` pass-through aliases unless it becomes a real scenario-level workflow. Prefer either:
  - `AppRuntime.gmail_credentials(...)` + `AppRuntime.coi_draft_operations(...)` for direct low-level access, or
  - a real `CreateCOIDraftWorkflow` that owns single-draft/bulk-draft states end-to-end.
- Move extraction lifecycle recording out of `PolicyReviewService` into `ExtractionRunService` / `ExtractionAuditService` under `core/application/extraction_runs.py`, or into existing `core/extraction_service.py` if that gives fewer concepts.
- Replace `PortfolioService` generic pass-throughs with either explicit typed use-case methods or a separate `PolicyDatabaseService`; do not keep `*args/**kwargs` wrappers.
- Upgrade guardrails to AST-based checks for direct construction/import violations and hidden runtime global usage.

## Files to modify

Critical:

- `views/create_coi.py`
- `views/process_policies.py`
- `app.py`
- `core/platform/runtime.py`
- `core/application/gmail_draft_workflow.py` (likely remove or redesign)
- `core/application/auth_workflow.py`
- `core/application/policy_review.py`
- `core/application/portfolio.py`
- `core/application/backup_service.py`
- `tests/test_architecture_boundaries.py`
- `tests/test_create_coi_gmail_ui.py`
- `tests/test_platform_runtime.py`
- `tests/test_application_services.py`

Likely new/reworked:

- `core/application/extraction_runs.py`
- `core/application/policy_database.py` (if replacing portfolio pass-throughs)
- `views/coi/gmail_draft_ui.py` (if extracting Create COI Gmail UI seam)
- `views/process_policies/extraction_run_ui.py` or flat equivalent (if extracting Process Policies upload/extraction seam without package shadowing)

Clean only / do not commit unless intentionally changed:

- `logs/app.log`
- `data/coi_holders.json`
- `docs/COI - CHR1ST ENTERPRISE LLC - 2131 TRANSPORTATION LLC.pdf`

## Reuse

- `core/platform/runtime.AppRuntime`
- `core/gmail_credentials.GmailCredentialService`
- `core/coi_draft_operations.COIDraftOperationService`
- `core/application/coi_workflow.COIWorkflowService`
- `core/extraction_service.ExtractionService`
- `core/application/policy_review.PolicyReviewService` for review/save only
- `core/application/policy_query.PolicyQueryService`
- `core/application/policy_persistence.PolicyPersistenceService`
- `core/application/portfolio.PortfolioService` for dashboard composition only unless upgraded to typed database use cases
- `core/application/backup_service.BackupService` holder-library load/export/import helpers
- `core/audit.AuditService`
- `core/telemetry.TelemetryService` and `core.telemetry.log_event`
- existing tests around Gmail UI, COI actions, telemetry, audit, extraction, policy search/update, architecture boundaries

## Steps

### M0 — Hygiene and branch safety

- [x] Revert or exclude runtime artifacts: `logs/app.log`, generated COI PDF under `docs/`, and `data/coi_holders.json` unless user explicitly wants holder-library data committed.
- [x] Re-run `git status --short` and confirm only code/docs/tests remain.
- [x] Confirm all generated files belong in ignored output paths, not `docs/`.

### M1 — Immediate runtime regression fix

- [x] Fix `GmailDraftWorkflowService.get_status()` and `get_credentials()` signature drift if service remains temporarily.
- [x] Verify every `_record_extraction_audit(...)` call passes expected arguments.
- [x] Add focused regression test for failed extraction audit path that previously raised `TypeError`.
- [x] Add focused regression test for Create COI Gmail status/credentials path using expected email/subject.

### M2 — Remove hidden runtime global from Create COI

- [x] Delete `st.session_state["_app_runtime"]` dependency and any fallback direct application-service construction in `views/create_coi.py`.
- [x] Create explicit `CreateCOIServices` / `CreateCOIBackend` lightweight dataclass near `page_create_coi()` or in `views/coi/*`.
- [x] Build it from the `app_runtime` parameter once per page/session block.
- [x] Pass this object to helper functions that need backend access (`_gmail_connect_url`, `_gmail_credentials_for_current_user`, `_render_gmail_connect_prompt`, `render_gmail_sidebar_section`, holder load/append helpers, draft action fragments).
- [x] Keep Streamlit-owned state/messages/buttons in views; backend object owns only service access and use-case calls.

### M3 — Replace or redesign `GmailDraftWorkflowService`

Choose one path before coding:

**Preferred path A — direct canonical services:**

- [x] Remove `GmailDraftWorkflowService` if it remains mostly pass-through.
- [x] Add runtime factories only if helpful: `app_runtime.gmail_credentials(session, oauth_config, encryption_key)` and `app_runtime.coi_draft_operations(session)`.
- [x] Update Create COI helpers to call direct canonical services through explicit service bundle.

**Path B — earned workflow service:**

- [x] Rename to `CreateCOIDraftWorkflowService` or `COIDraftWorkflowService`.
- [x] Remove duplicate aliases (`get` vs `get_operation`, `process` vs `process_operation`, `enqueue` vs `enqueue_draft_operation`).
- [x] Expose scenario-level methods, not pass-throughs:
  - `load_user_gmail_status(...)`
  - `load_cached_or_stored_credentials(...)`
  - `build_connect_url(...)`
  - `disconnect_current_user(...)`
  - `find_matching_single_draft(...)`
  - `create_or_resume_single_draft(...)`
  - `queue_bulk_drafts(...)`
  - `resume_prepared_batch(...)`
- [x] Keep all Gmail audit side effects inside this workflow if they are backend concerns.

### M4 — Move extraction lifecycle events to canonical extraction layer

- [x] Remove `record_extraction_audit()` and `record_batch_event()` from `PolicyReviewService`.
- [x] Create `core/application/extraction_runs.py` with `ExtractionRunService` or extend `core/extraction_service.py` if simpler.
- [x] Service owns:
  - `record_started(content, correlation_id, metadata)`
  - `record_completed(content, correlation_id, source, cache_hit, metadata)`
  - `record_failed(content, correlation_id, error_class, metadata)`
  - `record_batch_started(...)`
  - `record_batch_summary(...)`
- [x] Add `AppRuntime.extraction_runs(session, actor=None)` if using new service.
- [x] Update `views/process_policies.py` to call extraction-run service, not policy-review service, for audit/telemetry.
- [x] Add regression test covering sequential failure path and parallel failure path.

### M5 — Replace portfolio pass-through bag

- [x] Remove generic `PortfolioService.search_policies(*args, **kwargs)` style wrappers.
- [x] Decide ownership:
  - Dashboard stays with `PortfolioService.dashboard()`.
  - Database page either uses `PolicyQueryService` / `PolicyPersistenceService` directly from runtime, or gets a real `PolicyDatabaseService` with typed methods and view-model results.
- [x] If creating `PolicyDatabaseService`, it should own complete database-page use cases: search page, relationship display data, table/export rows, delete batch cleanup summary, update policy.
- [x] Update `views/dashboard.py` and `views/database_page.py` accordingly.
- [x] Keep tests aligned with the chosen boundary; avoid testing identity wrappers.

### M6 — Guardrails that enforce real boundaries

- [x] Replace string-token guardrail with AST-based checks.
- [x] Check forbidden direct imports/constructions in `views/` and `app.py`, with explicit allowlist for UI-only helpers.
- [x] Add guardrail banning hidden runtime global lookup (`st.session_state["_app_runtime"]`, `st.session_state.get("_app_runtime")`) in views.
- [x] Add guardrail for backend packages importing Streamlit (already exists; keep it).
- [x] Add guardrail for generated files in `docs/` if feasible, or ensure `.gitignore` covers output artifacts.

### M7 — File-size pressure without risky rewrite

- [x] Do not expand `views/create_coi.py` or `views/process_policies.py` further.
- [x] If touching Create COI Gmail code materially, extract to `views/coi/gmail_draft_ui.py` in same pass.
- [x] If touching Process Policies extraction run code materially, extract upload/extraction-run UI helpers to a focused module. Avoid `views/process_policies/` package name because existing notes show that package shadows `views/process_policies.py`.
- [x] Keep extracted modules UI-only; backend orchestration remains in `core/application/*`.

### M8 — Documentation sync

- [x] Update `docs/execplans/completed/backend_domain_platform.md` with final remediation decisions.
- [x] Update `docs/execplans/completed/backend_domain_gap_fill_2026-07-01.md` or supersede it with this remediation plan.
- [x] Note any deliberate waiver if `data/coi_holders.json` is intentionally committed.

## Verification

Run from `C:\Users\Lutfy\Projects\coi-app-tni` using the project venv.

Focused structure/tests:

- `.venv\Scripts\python.exe -m pytest tests/test_architecture_boundaries.py -q`
- `.venv\Scripts\python.exe -m pytest tests/test_platform_runtime.py tests/test_application_services.py -q`

Focused behavior:

- `.venv\Scripts\python.exe -m pytest tests/test_create_coi_gmail_ui.py tests/test_coi_gmail_actions.py tests/test_bulk_logic.py -q`
- `.venv\Scripts\python.exe -m pytest tests/test_telemetry.py tests/test_audit.py tests/test_db_import.py -q`
- `.venv\Scripts\python.exe -m pytest tests/test_policy_search.py tests/test_policy_search_bounded.py tests/test_policy_update_diff.py tests/test_duplicate_detection.py -q`

Extraction regression:

- Add/run focused test for extraction failed audit path.
- If practical, run a local extraction smoke with a known fixture and invalid/keyless failure path to confirm no UI `TypeError`.

Full suite:

- `.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py`

App smoke:

- `.venv\Scripts\python.exe -m streamlit run app.py --server.port 8620 --server.headless true`
- Confirm HTTP 200.
- Manual smoke if credentials/data available:
  - Process Policies upload failure and success paths.
  - Create COI Gmail connect prompt/status/sidebar.
  - Create COI single draft resume/retry/history.
  - Bulk COI draft queue/resume/discard.
  - Dashboard quick lookup/edit.
  - Database search/edit/delete/export.
  - Telemetry page.

Final repository hygiene:

- `git status --short`
- Confirm no `logs/app.log`, local DBs, generated PDFs, cache files, or accidental holder-library edits unless intentionally included.

## Acceptance criteria

- No runtime artifact committed unintentionally.
- No hidden `_app_runtime` lookup in Streamlit session state.
- No thin workflow wrapper with mostly one-line pass-through aliases.
- Extraction audit/telemetry no longer lives in `PolicyReviewService`.
- Portfolio/database boundary is explicit and typed, or deliberately direct through existing query/persistence services.
- Guardrails catch the actual architectural smells this review found.
- Full non-accuracy suite passes.
- Streamlit starts.
- Existing user behavior unchanged.


## Outcomes / Completion Notes

- Runtime artifacts removed from commit scope: log, holder-library data, and generated COI PDF are not present in final status.
- Thin `GmailDraftWorkflowService` removed; runtime now exposes direct canonical `gmail_credentials()` and `coi_draft_operations()` factories.
- Create COI no longer uses hidden `st.session_state["_app_runtime"]`; helpers receive explicit `CreateCOIServices` bundle from `views/coi/gmail_draft_ui.py`.
- Extraction audit/batch telemetry moved from `PolicyReviewService` to `ExtractionRunService`.
- Portfolio generic `*args/**kwargs` wrappers replaced with explicit method signatures.
- Guardrails upgraded to AST checks and hidden runtime lookup ban.
- Process Policies extraction UI was not split into a new module in this pass because remediation changed backend event ownership and call signatures, not the upload UI structure; avoid `views/process_policies/` package shadowing remains documented.
- Validation: focused Create COI/runtime/application/architecture tests passed (`47 passed`); focused behavior suites passed (`95 passed`); full non-accuracy suite passed (`393 passed, 1 skipped`); Streamlit startup smoke returned HTTP 200 on `127.0.0.1:8620`.

# Backend Domain Boundary Cleanup (2026-07-01)

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document follows `.agent/PLANS.md` from the repository root. It supersedes the remaining open items from `docs/execplans/completed/backend_domain_thermo_remediation_2026-07-01.md` and closes the quality gaps identified in the 2026-07-01 thermo-nuclear review of uncommitted backend decoupling work on branch `wip/extraction-pipeline-decompose`.

## Purpose / Big Picture

The Streamlit app already routes most policy, COI, backup, and admin behavior through `AppRuntime` and `core.application.*` services. This cleanup finishes the migration without changing extraction prompts, database schema, or user-visible workflows.

After this change, Streamlit views act as UI adapters: they receive `AppRuntime` (or a page context built from it), render widgets, and call application services for audit, telemetry, save, and delivery side effects. Create COI is decomposed into `views/coi/*` submodules. Architecture tests block direct `AuditService`, `TelemetryService`, and `log_event` construction inside views.

Developers can verify success by running the full non-accuracy pytest suite (398+ passed) and starting Streamlit on port 8620.

## Progress

- [x] (2026-07-01) M0 — Hygiene: reverted `logs/app.log` test noise; fixed Gmail sidebar test mock target; reverted `process_policies` completeness session-scope wrapper regression.
- [x] (2026-07-01) M1 — Added `views/coi/page_context.py` with `CreateCOPageContext` and `build_create_coi_context()`; typed `CreateCOIServices` in `views/coi/gmail_draft_ui.py`; replaced `backend:` threading with `ctx:` across `views/create_coi.py`.
- [x] (2026-07-01) M2 — Added `core/application/coi_delivery.py` (`COIDeliveryService`) and `AppRuntime.coi_delivery()`; migrated Create COI audit/telemetry off direct `AuditService`/`TelemetryService`/`log_event`; database export audit routes through `PortfolioService.record_database_export()`.
- [x] (2026-07-01) M3 — Removed `PortfolioService.policy_completeness` wrapper; views call `compute_completeness_score` directly; endorsement parent-policy lookup routes through `PolicyReviewService.search_policies` / `get_policy_by_number` instead of `app_runtime.policy_queries` in the view.
- [x] (2026-07-01) M4 — Extracted Create COI UI into `views/coi/form_state.py`, `holder_ui.py`, `preview_ui.py`, `bulk_ui.py`; `create_coi.py` reduced to orchestration (~714 lines).
- [x] (2026-07-01) M5 — Extended `tests/test_architecture_boundaries.py` with AST bans on `AuditService()`, `TelemetryService()`, and `log_event()` in views; added behavior tests for `COIDeliveryService`, `ExtractionRunService`, and `PortfolioService.record_database_export`.
- [x] (2026-07-01) M6 — Synced `docs/execplans/completed/backend_domain_platform.md`, `AGENTS.md`, and this ExecPlan; marked thermo remediation superseded; full non-accuracy pytest green.

## Surprises & Discoveries

- Observation: `sanitize_audit_metadata` dropped `scope` from database export audit until `scope` was added to `_SAFE_METADATA_KEYS`.
  Evidence: `test_portfolio_records_database_export` failed with `metadata_json == {'source': 'database_page'}` before the fix in `core/audit.py`.
- Observation: `PolicyReviewService` already owns a `queries` attribute; thin `search_policies` / `get_policy_by_number` delegates on the review service are enough to remove the last `policy_queries` call from `views/process_policies.py` without exposing internals to the view.
  Evidence: endorsement parent-picker block now uses `review_service.search_policies` and `review_service.get_policy_by_number`.
- Observation: `preview_ui.py` imports fragment helpers from `views.create_coi` so existing test monkeypatches on `create_coi._*` continue to work after extraction.
  Evidence: COI Gmail UI tests pass without retargeting every patch path.

## Decision Log

- Decision: Introduce `COIDeliveryService` instead of extending `COIWorkflowService` with audit/telemetry.
  Rationale: Delivery side effects (COI download audit, Gmail draft audit, bulk outcomes) are orthogonal to payload/PDF generation; a dedicated service keeps workflow methods pure and gives views one injection point via `CreateCOPageContext.delivery`.
  Date/Author: 2026-07-01 / Cursor agent.
- Decision: Use `CreateCOPageContext` dataclass rather than growing `CreateCOIServices` with every page dependency.
  Rationale: Page context bundles runtime, Gmail services, COI workflow, policy queries, and delivery without hidden `st.session_state["_app_runtime"]` lookup.
  Date/Author: 2026-07-01 / Cursor agent.
- Decision: Keep `compute_completeness_score` as a direct import in views instead of `PortfolioService.policy_completeness` or `PolicyReviewService.completeness_score` wrappers.
  Rationale: Completeness is a pure function; session-scoped wrappers added call-site confusion without stronger boundaries.
  Date/Author: 2026-07-01 / Cursor agent.
- Decision: Decompose Create COI into `views/coi/*` flat modules, not a `views/coi/` package `__init__` that shadows imports.
  Rationale: Existing imports and test patches target `views.create_coi` and `views.coi.gmail_draft_ui`; flat siblings avoid package shadowing called out in thermo remediation.
  Date/Author: 2026-07-01 / Cursor agent.

## Outcomes & Retrospective

Boundary cleanup is complete for the scoped seams: Create COI audit/telemetry, database export audit, endorsement review routing, view decomposition, and AST guardrails. `AuthWorkflowService`, `ExtractionRunService`, and direct Gmail/draft runtime factories from thermo remediation remain in place and are documented in `backend_domain_platform.md`.

Remaining optional work (not in this plan): `views/process_policies_extraction.py` extraction UI submodule, manual click-through smoke on port 8620 for every sidebar page, and Postgres/HTMX migration tracked elsewhere.

## Context and Orientation

`AppRuntime` in `core/platform/runtime.py` is the construction path for application services. Streamlit pages receive it from `app.py` and open sessions through `get_session(st.session_state.db_engine)` or `app_runtime.session_scope()`.

Create COI entry: `page_create_coi(app_runtime)` builds `CreateCOPageContext` once per render block via `build_create_coi_context()`. Submodules under `views/coi/` own holder widgets, preview PDF fragments, bulk ZIP UI, Gmail sidebar, and form dataclasses.

Process Policies endorsement review uses `PolicyReviewService` for both save and parent-policy lookup. Database page export uses `PortfolioService.record_database_export(scope=...)`.

## Validation

From `C:\Users\Lutfy\Projects\coi-app-tni`:

    .venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py

Expected: 398 passed, 1 skipped.

    .venv\Scripts\python.exe -m streamlit run app.py --server.port 8620 --server.headless true

Expected: HTTP 200 on startup; stop the process after smoke.

    git status --short

Expected: no modified `logs/app.log`, no generated PDFs or installer binaries staged.

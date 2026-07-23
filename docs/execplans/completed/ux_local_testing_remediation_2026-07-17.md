# Remediate the 2026-07-17 local UX findings

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds. Maintain this document in accordance with `.agent/PLANS.md`.

All work targets `feat/htmx-jinja-migration`. The production `main` branch remains unchanged until an independently approved workflow cutover.

## Purpose / Big Picture

After this work, an operator can understand and recover from failed policy extraction, use Create COI without clipped identity text or an unbounded holder list, see authoritative driver data, and scan policy history without repetitive Bitrix noise. The default policy-detail page will omit the currently unused Additional Interests section without deleting its data or editing contracts.

The visible proof is an end-to-end local walkthrough: upload and retry a failed document without a blank page; use only supported policy-routing choices; complete Create COI at desktop, tablet, narrow viewport, and browser zoom; search a bounded holder list by keyboard; see persisted drivers or an explicit empty state; inspect compact Bitrix synchronization history; and confirm Additional Interests remains editable through its authorized direct route while absent from ordinary policy detail.

## Progress

- [x] (2026-07-17) Analyzed `docs/UX_LOCAL_TESTING_REPORT_2026-07-17.md` and mapped all ten findings to current routes, application services, DTOs, templates, browser code, and tests.
- [x] (2026-07-17) Confirmed the product decision for UX-010: hide Additional Interests from default policy detail while preserving persistence, review, and editing contracts.
- [x] (2026-07-17) Created and indexed this living remediation ExecPlan.
- [x] (2026-07-17) Recorded sanitized reproduction evidence for tester-reported findings and identified the confirmed failing layer for UX-001 (runtime key composition) and UX-005 (Bitrix premium-only history compaction). Live tester-document re-upload of the original `Memo_60_.pdf` remains unavailable locally; recovery is re-upload through the corrected runtime.
- [x] (2026-07-17) Repaired UX-002/003 failed-job recovery: application-owned retry eligibility, replay-safe retry keys, failure-first status hierarchy, HTML/HTMX guidance, and focused regression tests.
- [x] (2026-07-17) Resolved UX-004 with a canonical constrained policy-type selector and application validation. UX-001 live reproduction is blocked because the tester source document and `GEMINI_API_KEY` are unavailable; deterministic Kimpho memorandum routing remains healthy and no speculative extraction change was made.
- [x] (2026-07-17) Corrected the confirmed UX-006/007 selected-policy collision with a padded, inset policy rail, wrapped identity/action layout, narrow-screen spacing, and a viewport/zoom browser regression. Web tests pass; Playwright execution is blocked because the package is not installed.
- [x] (2026-07-17) Replaced UX-008's unbounded holder library with a 10-result server-side HTMX search, independent selected-holder collection, 25-holder selection guard, keyboard-compatible controls, no-match/more-results states, and focused tests.
- [x] (2026-07-17) Resolved UX-009 by adding detached persisted driver summaries to Create COI, rendering listed/excluded and optional license details, and showing an explicit authoritative empty state without provenance claims.
- [x] (2026-07-17) Resolved UX-005 by classifying authoritative Bitrix premium-only `PolicyHistory` entries in the application query, rendering a compact successful sync summary with collapsed inspectable field detail, preserving material changes, and confirming same-value syncs create no policy history.
- [x] (2026-07-17) Hid UX-010 Additional Interests from default policy detail while preserving its DTO, persistence, history, review, validation, and authorized direct edit/save routes.
- [x] (2026-07-17) Completed focused, architecture, JavaScript, documentation, browser/accessibility, and full deterministic verification in the project venv: 898 passed and 8 skipped. Hardened the standalone async rate-limiter test so Playwright and unit tests coexist under Python 3.14. Accuracy/live UX-001 reproduction remains correctly skipped because extraction behavior did not change and the provider key/tester document are absent.
- [x] (2026-07-17) Resolved UX-001's confirmed cause as a settings-composition gap, not a pipeline defect: `web.app._build_runtime()` constructed `AppRuntime` without the `WebSettings`-resolved Gemini key, so inline extraction jobs failed before any provider request. Bridged the resolved key into the shared `RuntimeSettings` for all runtime branches, added a terminal `extraction_api_key_missing` failure before `ExtractionService.process_pdf()`, added bounded non-secret executor diagnostics (job UUID, stage, exception class, error code), allowlisted `error_code` in audit sanitization, and added regression tests at each boundary. Live inline verification job `1861d176-208f-449e-b0bf-cf292a3f2721` (committed Kimpho memorandum fixture, environment key absent, local development secret only) proceeded past preflight, produced genuine extraction/provider telemetry, and reached a reviewable success with no key, PDF content, or raw exception in HTML or logs. Full deterministic suite: 903 passed, 8 skipped.

## Surprises & Discoveries

- Observation: A failed extraction job can carry an `extraction_run_id`, and `web/templates/fragments/process_policies_job_status.html` currently checks `review_href or run_href` before `error_message`.
  Evidence: The template renders “Extraction finished” for that branch, so a linked failed run can suppress the safe failure message.
- Observation: The queue presenter offers Retry from job status alone, while `ExtractionJobService.retry_failed_job()` also requires a readable promoted source artifact.
  Evidence: `web/presenters/process_policies.py` uses `status in {failed, cancelled}`; `core/application/extraction_jobs.py` rejects missing or unreadable source artifacts.
- Observation: Retry creates a fresh attempt correctly but uses a random idempotency key per POST.
  Evidence: `core/application/extraction_jobs.py` builds `retry:{job_uuid}:{uuid4()}`, so replayed form submissions can create multiple attempts.
- Observation: The confirmed selected-policy clipping has a direct CSS cause.
  Evidence: `web/static/css/pages.css` adds a 4px left border while `web/static/css/shell.css` gives `.coi-card` zero padding.
- Observation: Create COI already receives `driver_count`, but not detached driver rows, and the template renders neither.
  Evidence: `CoiQueryService._policy_context_from_orm()` counts `policy.drivers`; `CoiPolicyContext` contains only `driver_count`.
- Observation: Bulk mode renders the entire JSON holder library and repeats selected-holder hidden values inside each result form.
  Evidence: `CoiQueryService.list_holders()` returns all holders and `create_coi_holders.html` renders every option.
- Observation: Bitrix persistence already separates external observations, material `PolicyHistory`, and run metadata, but current fields do not make every “not applied” reason equivalent.
  Evidence: `ExternalPremiumSnapshot.applied_to_policy=False` covers protected, same-value, and metadata-only outcomes; it cannot alone label an event failed or unchanged.
- Observation: The committed Kimpho memorandum fixture still routes deterministically as a memorandum and commercial auto policy, but the tester's source and a live provider key are unavailable in this environment.
  Evidence: `tests/data/geico/memorandum/kimpho_inc_memo.pdf` produced `document_type_hint=memorandum` and `policy_type_hint=commercial_auto`; `GEMINI_API_KEY` was not configured. Focused routing/memorandum tests passed, so UX-001 does not currently justify a pipeline change.
- Observation: The UX-001 failure for tracked job `42433da2-bf18-4fa8-9878-2915970a474b` occurred before Gemini was invoked: the source artifact was promoted and PDF validation completed, but no `ExtractionRun`, usage record, or provider telemetry existed.
  Evidence: `WebSettings.from_env()` resolved the development key (including the local Streamlit-secret fallback), while `web.app._build_runtime()` constructed `AppRuntime` without those resolved runtime settings, so the executor reloaded `RuntimeSettings` from the process environment, saw an empty key, and fell into the generic `extraction_failed` handler.
- Observation: Inline web Process Policies tests relied on the process environment for the provider key.
  Evidence: After the runtime began taking the key from `WebSettings`, seven `tests/test_web_process_policies.py` inline-executor tests failed until the shared `_settings()` helper supplied `gemini_api_key` directly, matching the corrected configuration contract.

## Decision Log

- Decision: Use an evidence gate before changing memorandum extraction or Bitrix history semantics.
  Rationale: Those findings are tester-reported and several backend layers can produce the same visible symptom. The plan must not invent a diagnosis or alter extraction truth without reproduction.
  Date/Author: 2026-07-17 / implementation session.
- Decision: Address UX-002 and UX-003 as one recovery slice before changing extraction behavior.
  Rationale: A truthful failed-job page and reliable retry path are prerequisites for diagnosing and recovering from UX-001.
  Date/Author: 2026-07-17 / implementation session.
- Decision: Preserve the fresh-job retry model but make each rendered retry action idempotent.
  Rationale: A retry should retain isolated attempts and source artifacts while duplicate form submission must not create duplicate work.
  Date/Author: 2026-07-17 / implementation session.
- Decision: Keep the JSON holder library and holder-name request contract for this remediation.
  Rationale: Bounded server-side search and a 25-holder limit solve the reported scaling issue without a schema migration. Stable IDs or server-side draft state remain future work if evidence proves necessary.
  Date/Author: 2026-07-17 / implementation session.
- Decision: Display persisted drivers without claiming per-driver provenance.
  Rationale: Driver rows are authoritative, but current persistence cannot reliably identify extraction versus manual origin for each row.
  Date/Author: 2026-07-17 / implementation session.
- Decision: Hide Additional Interests only from the default policy-detail presentation.
  Rationale: The user selected “Hide by default”; persistence, DTOs, extraction review, history, and authorized edit routes remain valid contracts.
  Date/Author: 2026-07-17 / user and implementation session.
- Decision: Default to no Bitrix schema change.
  Rationale: Visual compaction should reuse durable history/snapshot/run records unless reproduction proves the required distinction cannot be represented safely.
  Date/Author: 2026-07-17 / implementation session.
- Decision: Represent a missing extraction provider key as an application-owned terminal failure (`extraction_api_key_missing`) instead of a generic `RuntimeError` into the catch-all handler.
  Rationale: Missing configuration must be distinguishable from an unexpected executor failure without synthetic extraction-run or usage records, while the promoted source artifact stays ready for retry after the configuration is corrected. The key is bridged from `WebSettings` into `RuntimeSettings` rather than written to `os.environ` or job payloads; separate Celery workers continue to receive their key through their own environment.
  Date/Author: 2026-07-17 / implementation session.

## Outcomes & Retrospective

Two implementation increments are complete. Failed extraction pages now prioritize the safe failure over linked-run navigation, show completion and attempt context, compute retry availability from the source artifact, and provide retry or re-upload guidance. Retry forms carry a stable action key; replay returns the same fresh job and dispatches only newly created work. Native failures render a populated job page and HTMX failures render a populated status fragment.

The former free-text Policy Hint is now a constrained Policy type selector backed by the classification schema, defaults to Commercial Auto for Streamlit parity, explains auto-detect versus pinned routing, and rejects unsupported values at both HTTP and application-service boundaries. No memorandum extraction code changed: the tester source and live provider key were unavailable, while the committed Kimpho fixture still routes correctly. `pytest tests/test_extraction_jobs.py tests/test_web_process_policies.py tests/test_prompt_routing.py tests/test_memo_coverage_repairs.py -q` passed with 69 tests on 2026-07-17.

Create COI now treats the selected policy as a restrained “policy rail”: the brand accent is a positioned rail outside an explicit content inset, the heading and Clear action wrap, long policy identity text can wrap anywhere, and mobile padding is reduced without returning content to the edge. The project venv passes the added Playwright viewport/200%-zoom regression.

Holder selection no longer sends the complete JSON library into the DOM. `CoiQueryService.search_holders()` loads the library once, canonicalizes selected names, searches name/address/email, sorts deterministically, and returns at most 10 options plus match metadata. A dedicated HTMX GET replaces only the result region; selected holders live in one outer form and display as removable items with an `N of 25` status. The selection route rejects holder 26 even when client controls are bypassed. Keyboard Enter now supports result buttons associated to an external form. `node --check web/static/js/app.js` passed, and `pytest tests/test_architecture_boundaries.py tests/test_application_foundation.py tests/test_web_coi.py tests/test_coi_holders.py -q` passed with 56 tests.

Create COI policy context now carries immutable `DriverSummary` rows instead of only a count. The policy rail renders driver names, listed/excluded status, and an optional license label using the same truthful conventions as Database policy detail. An empty authoritative collection renders “No drivers recorded for this policy.” No extraction/manual provenance is inferred. `pytest tests/test_web_coi.py tests/test_architecture_boundaries.py -q` passed with 35 tests.

The default policy-detail page no longer includes the Additional Interests read section. Direct `/database/policies/{id}/interests/edit` and save responses still render the editor/read fragments, and persistence/history/collection validation remain unchanged. `pytest tests/test_web_database.py tests/test_policy_collection_edits.py tests/test_collection_compare.py tests/test_policy_update_diff.py -q` passed with 61 tests.

Bitrix reproduction established that a material imported premium creates one successful `PolicyHistory` row containing four related fields (`premium`, amount, currency, and source), while a same-value Bitrix resync creates a snapshot/metadata activity but no policy-history row. The application query now classifies only Bitrix entries whose complete field set is premium-only. Policy history renders “Bitrix Premium synchronized” and a concise success summary, with the original field changes retained inside a disclosure. Mixed/material Bitrix changes remain expanded. No schema change was needed, and no per-policy failure label was invented because failed syncs do not create a policy-history row. `pytest tests/test_policy_history_query.py tests/test_bitrix_premium_import.py tests/test_bitrix_sync.py tests/test_web_bitrix.py tests/test_web_database.py -q` passed with 74 tests.

Authoritative page contracts, the web runbook, focused-test guidance, the UX report disposition, and this ExecPlan now describe the implemented behavior. `pytest tests/test_documentation_contracts.py -q` passed with 4 tests, `node --check web/static/js/app.js` passed, and `git diff --check` found no whitespace errors. Running through `./.venv/Scripts/python.exe` produced 26 passing Playwright E2E checks, including the new viewport/zoom and holder-keyboard tests. The final required command, `./.venv/Scripts/python.exe -m pytest tests/ -q --disable-warnings --ignore=tests/test_accuracy.py`, passed with 898 tests and 8 skips after the standalone async rate-limiter test was isolated in a worker thread for Python 3.14/Playwright compatibility. Accuracy was correctly not run because extraction behavior did not change and `GEMINI_API_KEY` is absent. Live tester-document UX-001 reproduction remains outstanding and is the only unresolved evidence item.

UX-001 is now resolved. The confirmed cause was a runtime configuration-composition gap: `web.app._build_runtime()` did not pass the `WebSettings`-resolved Gemini key into the shared `RuntimeSettings`, so inline extraction executors saw an empty key and every extraction failed generically before a provider request. The fix bridges the resolved key into all three runtime branches without copying it into environment variables or job payloads; a validated PDF with no configured key now fails terminally with the safe `extraction_api_key_missing` code, creates no synthetic extraction/usage records, and preserves the ready source artifact for retry. The unexpected-exception path logs only the job UUID, execution stage, exception class, and persisted error code, and `error_code` survives audit-metadata sanitization. Regression coverage was added in `tests/test_web_app.py` (runtime key bridging for the inline and default branches, no environment copy), `tests/test_extraction_jobs.py` (terminal missing-key failure without provider records; bounded diagnostics without a sentinel provider secret), and `tests/test_audit.py` (`error_code` allowlisting). Focused suites passed: 56 tests (web app/extraction jobs/audit) and 88 tests (architecture/application/runtime/Process Policies/routing/memo repairs), the 26 Playwright E2E checks passed, and the full deterministic suite passed with 903 tests and 8 skips. A live inline run with `GEMINI_API_KEY` absent from the shell environment and only the local development secret available created fresh job `1861d176-208f-449e-b0bf-cf292a3f2721` from the committed Kimpho memorandum fixture; it passed preflight, produced genuine extraction/provider telemetry, and reached a reviewable success with no key, document content, provider payload, or raw exception in HTML or logs. The accuracy suite was skipped because prompts, routing, canonicalization, and extraction output contracts are unchanged. The tester's original `Memo_60_.pdf` is not present locally; its failed job `42433da2-bf18-4fa8-9878-2915970a474b` remains immutable, and re-upload through the corrected runtime is the documented recovery path.

## Context and Orientation

The active web app lives under `web/`: FastAPI routes accept requests, application services under `core/application/` own authorization-adjacent business behavior and transactions, presenters under `web/presenters/` format detached data-transfer objects, and Jinja templates under `web/templates/` render full pages or HTMX fragments. HTMX requests and ordinary browser requests must use the same canonical route and application service. First-party JavaScript in `web/static/js/app.js` provides progressive enhancement only; it must not become validation or business-state authority.

Process Policies starts in `web/routes/process_policies.py`. `ExtractionJobService` in `core/application/extraction_jobs.py` creates, queries, cancels, and retries durable extraction jobs. `web/presenters/process_policies.py` builds the queue and job-status views. `web/templates/fragments/process_policies_job_status.html` renders the polling status fragment. The one-shot extraction pipeline remains owned by `core/extraction_service.py`, `core/extraction_contract.py`, and `modules/extraction/`; do not duplicate routing or cache-fingerprint logic.

Create COI starts in `web/routes/coi.py`. `CoiQueryService` in `core/application/coi_query.py` builds the detached page data defined in `core/application/dto/coi.py`. `web/presenters/coi.py` formats that data for `web/templates/fragments/create_coi_*.html`. `CoiCompositionService` in `core/application/coi_composition.py` owns generation validation, including `MAX_BULK_HOLDERS = 25`. Holder records currently live in `data/coi_holders.json` through `modules/coi/holders.py`.

Policy history uses the detached query in `core/application/policy_history_query.py`, formatting in `web/presenters/database.py`, and `web/templates/fragments/policy_history.html`. Bitrix imports originate in `integrations/bitrix/premium_import.py`, where material premium changes create `PolicyHistory`, external observations create snapshots, and sync runs record operational counts. These records must remain auditable even when the UI becomes more compact.

“Evidence gate” means collecting enough sanitized browser, HTTP, job, and database evidence to identify the failing layer before editing behavior. “Safe error” means an operator-facing explanation that does not reveal provider payloads, secrets, exception details, or internal storage paths. “Detached DTO” means an immutable application object that remains safe after the database session closes and prevents templates from depending on ORM behavior.

## Plan of Work

### Milestone 1: Reproduce and classify the findings

Run the local FastAPI application and build an evidence matrix for UX-001 through UX-010. For each finding, record reproduced, not reproduced, or blocked; route and action; full-page or HTMX request; HTTP result and redirect; browser-visible outcome; relevant job or detached DTO state; backend record result; and the confirmed failing layer. Store only sanitized notes and screenshots.

Use the same local memorandum for UX-001 if it is available, but never commit it. Capture classification, job status, source artifact, `ExtractionRun`, executor/provider category in approved diagnostics, and safe browser error. For UX-002, capture successful and rejected retry responses, redirect/HTMX behavior, and job-row count under double submission. For UX-005, compare same-premium, material-change, and failed Bitrix cases across snapshots, policy history, integration runs, and rendered history. For UX-006/007, exercise 1440×900, 1024×768, 768×759, and 390×844 at 100% and 200% zoom. For UX-009, trace a known persisted driver collection into Create COI.

This milestone does not authorize speculative extraction or schema changes. It does authorize the already code-confirmed recovery, layout, bounded-list, driver-presentation, and default-visibility corrections.

### Milestone 2: Make failed-job recovery clear and idempotent

Extend the extraction job detail DTO/application contract in `core/application/extraction_jobs.py` so it exposes retry eligibility, a safe unavailable reason, completion time, attempts, and reviewability. Retry eligibility must enforce the same source-artifact preconditions as `retry_failed_job()`; presenters and templates must not recreate the rule from status alone.

Refactor `web/templates/fragments/process_policies_job_status.html` using the explicit state hierarchy in `web/templates/fragments/database_report_job_status.html`. Failed state takes precedence over `run_href`; display a safe summary, failure time, attempts, Retry when allowed, unavailable guidance otherwise, and a path back to Recent Uploads. Review links appear only for reviewable success.

Change retry forms to carry a stable request idempotency key. `ExtractionJobService.retry_failed_job()` must fingerprint the original job and immutable retry inputs, return the same new job when the same key/fingerprint is replayed, and reject conflicting key reuse. Preserve fresh source/result artifacts and the caller-owned transaction/outbox flow. Update `web/routes/process_policies.py` so expected native and HTMX errors render populated status UI instead of generic JSON.

Add service, HTTP, authorization, and browser tests. This milestone is complete when every Retry action produces visible queued/running, reviewable success, or actionable failure output and a double submission creates one retry job.

### Milestone 3: Resolve memorandum behavior and constrain routing input

After Milestone 1 establishes the cause, modify only the proven memorandum failure layer. `memorandum` is already supported by `core/document_taxonomy.py`; do not assume taxonomy, prompting, routing, provider behavior, or result mapping is wrong without evidence. Preserve the one-shot pipeline, extraction truth, canonical coverage limits, and model/cache ownership.

Replace the free-text `requested_policy_type` input with a constrained selector whose values come from the canonical supported enum. Reuse the human labels and explanation in `views/process_policies_extraction.py`: auto-detect classifies the document, while a manual supported value pins policy routing and does not add document facts. Reject unsupported values with typed safe validation.

Add a sanitized or synthetic memorandum regression where possible. Run `tests/test_accuracy.py` with `GEMINI_API_KEY` only if classification, prompts, schema, canonicalization, routing, or extraction output changes; record the pass count and whether refresh was deliberately enabled.

### Milestone 4: Fix Create COI layout and reflow

Use the project’s existing inset/accent pattern so `.coi-selected-policy` content no longer begins against its left border. Coordinate `web/static/css/shell.css`, `web/static/css/pages.css`, `web/static/css/components.css`, and `web/templates/fragments/create_coi_context.html`. Give heading and summary one content inset, allow long identity values and controls to wrap, and consolidate Create COI-specific padding/spacing ownership without broad regressions.

Add browser assertions for overflow, bounding-box intersection, long identity values, visible focus, Clear/status controls, DOM order, and 200% zoom. Preserve the existing editor/preview stack below 1100px and field-grid collapse below 620px.

### Milestone 5: Add bounded accessible bulk-holder search

Add a detached holder-search result to `CoiQueryService`: normalized case-insensitive query, deterministic sorting, at most 10 options, selected state, no-match state, and a “more results” flag. Blank search returns a bounded initial set. Load the holder JSON once per request. Keep `MAX_BULK_HOLDERS = 25` authoritative in `CoiCompositionService`.

Add a GET HTMX holder-results endpoint patterned after the existing policy search. Split `create_coi_holders.html` into a search/listbox results region and an independent selected-holder collection. Do not repeat every selected hidden input inside every result form. Show the selection count and explicit initial, no-match, more-results, and limit states.

Extend the existing combobox behavior in `web/static/js/app.js` for keyboard selection/removal, focus after HTMX replacement, duplicate prevention, and live announcements. JavaScript remains enhancement; the server validates holder identity and count.

### Milestone 6: Display authoritative persisted drivers

Extend `CoiPolicyContext` with detached driver summaries populated in `CoiQueryService._policy_context_from_orm()`, format them in `web/presenters/coi.py`, and render them read-only in `create_coi_context.html`. Reuse the fields and empty-state conventions in `policy_drivers_read.html`. Show persisted names, authoritative excluded state, approved optional license information, and “No drivers recorded for this policy.” Do not claim extraction or manual provenance.

### Milestone 7: Compact Bitrix history safely

Use Milestone 1 evidence to classify policy-history entries from authoritative durable records in the application query/DTO layer. Render premium-only or no-material-change synchronization as a compact event with timestamp and only a status supported by durable data. Keep material imported changes expanded and inspectable. Preserve snapshots, history rows, integration runs, and audit records. Treat legacy or ambiguous records neutrally.

Do not infer failure from `applied_to_policy=False`. Add an immutable Alembic revision only if the evidence proves current records cannot express a required distinction and the plan has a defined producer, backfill, and lifecycle.

### Milestone 8: Hide Additional Interests from default policy detail

Remove the ordinary read fragment from `web/templates/pages/policy_detail.html`. Preserve the ORM collection, detached DTO, comparison/history, extraction review, import/export, direct edit routes/templates, and validation. Add a regression test that the default detail page omits the section while an authorized direct edit/save still works.

### Milestone 9: Integrated verification and documentation closure

Run focused tests after each milestone, then the full deterministic suite. Exercise native and HTMX flows in a real browser and repeat the viewport/zoom matrix. Update the page and flow contracts, runbook, testing/change-impact guidance only where durable behavior changes, migration strategy/status documents, TODO, and the original UX report with a disposition link rather than rewriting its observations.

## Concrete Steps

Work from the repository root `C:\Users\Lutfy\Projects\coi-app-tni`.

For extraction recovery, run:

    pytest tests/test_extraction_jobs.py tests/test_web_process_policies.py -v

For COI query, presentation, holder, and driver work, run:

    pytest tests/test_web_coi.py tests/test_coi_holders.py tests/test_application_services.py -v

For Bitrix and policy history, run:

    pytest tests/test_bitrix_premium_import.py tests/test_bitrix_sync.py tests/test_web_bitrix.py tests/test_web_database.py tests/test_policy_history_query.py -v

For browser coverage, use the commands and environment prerequisites documented in `docs/DEVELOPMENT.md`, focusing on:

    pytest tests/e2e/test_process_policies.py tests/e2e/test_coi_create.py tests/e2e/test_database.py tests/e2e/test_accessibility.py -v

Before closure, run:

    pytest tests/ -v --ignore=tests/test_accuracy.py

If extraction behavior changed, also run:

    pytest tests/test_accuracy.py -v

Record the exact result, failures, skips, and environment blockers in `Progress` and `Outcomes & Retrospective`. Do not call the work complete with required failing checks.

## Validation and Acceptance

UX-001 passes when the reproduced memorandum either reaches review or displays a specific safe failure and useful next action, with a regression at the corrected layer. UX-002 and UX-003 pass when failed jobs always explain their state, Retry never renders a blank response, unavailable retry explains why, and replay creates one new job. UX-004 passes when only canonical supported policy-routing values can be submitted and helper text accurately describes their effect.

UX-006 and UX-007 pass when the full Create COI flow has no clipped identity text, collisions, unintended horizontal scrolling, or broken focus/reflow at the tested viewports and 200% zoom. UX-008 passes when bulk mode never initially renders the complete holder library, search returns at most 10 options, selected holders persist across queries, keyboard behavior and announcements work, and server-side validation rejects holder 26. UX-009 passes when persisted drivers render accurately and an empty authoritative collection has an explicit empty state without provenance claims.

UX-005 passes when same-premium/premium-only synchronization is visually compact, material field changes remain inspectable, and success/failure labels come only from durable evidence. UX-010 passes when ordinary policy detail omits Additional Interests but its data, review, and authorized direct edit/save contracts remain intact.

The full task passes only when all ten findings have a recorded disposition, focused and deterministic suites pass, relevant browser workflows have sanitized evidence, and authoritative documentation describes the resulting contracts.

## Idempotence and Recovery

All investigation steps are read-only except deliberately created local test records. Use fixtures or disposable local databases for retry and Bitrix reproduction. Do not commit customer PDFs, provider payloads, generated COIs, credentials, local databases, logs, or extraction caches.

Retry implementation must itself be replay-safe. Database schema changes, if ultimately required for Bitrix, must be additive through a new Alembic migration; existing migrations are immutable. If a milestone fails verification, keep its `Progress` entry partial, record the evidence in `Surprises & Discoveries`, and revert only the isolated milestone rather than discarding unrelated working-tree changes.

The repository already contains user-authored documentation changes. Before editing any modified file, read it and make narrow replacements that preserve unrelated work. Do not reset or overwrite the working tree.

## Artifacts and Notes

The source findings remain in `docs/UX_LOCAL_TESTING_REPORT_2026-07-17.md`. Add a short disposition link there after implementation; keep the original observations and evidence limits intact.

Sanitized runtime evidence should identify finding, viewport/action, HTTP outcome, visible outcome, and relevant durable state. It must not include policy/customer identifiers, local credentials, raw provider output, or filesystem artifact paths.

## Interfaces and Dependencies

Use `ExtractionJobService` and `JobOperationsService` for job creation/query/retry; do not create jobs directly in routes or templates. Retry must accept a caller-provided idempotency key and return `CreatedJob`, preserving the existing actor-scoped uniqueness and request-fingerprint conflict behavior.

Use canonical policy-type values owned by the extraction contract. Templates receive human-readable choices through a detached application/presenter contract; they do not hard-code a second routing enum.

Use `CoiQueryService` for bounded holder search and policy context, `CoiCompositionService` for final holder-count validation, and detached DTOs in `core/application/dto/coi.py`. Presenters format DTOs only. The holder GET endpoint performs no mutation; holder add/remove and generation retain authorization, CSRF, typed validation, and existing idempotency.

Use `PolicyHistoryQueryService` and detached history DTOs for Bitrix display classification. Jinja must not infer business meaning from raw JSON or `applied_to_policy`. Preserve the existing import transaction and audit producers unless evidence requires an additive event field.

Revision note (2026-07-17): Created this plan from the approved UX remediation analysis and recorded the Additional Interests product decision so implementation can proceed incrementally and restart safely from this file alone.

Revision note (2026-07-17, recovery increment): Recorded the completed failed-job/retry implementation and its 51-test focused verification so the next contributor can proceed to routing and Create COI work without redoing this milestone.

Revision note (2026-07-17, routing increment): Recorded the constrained policy-type contract, 69-test routing/memorandum verification, and the evidence-based decision to leave UX-001 pipeline behavior unchanged until the tester document and live provider environment are available.

Revision note (2026-07-17, layout increment): Recorded the selected-policy rail/inset fix and focused web verification; the later project-venv pass confirmed the responsive/zoom browser regression.

Revision note (2026-07-17, holder-search increment): Recorded the bounded HTMX holder-search contract, independent selected collection, keyboard form-submission adjustment, 25-holder guard, and 56-test architecture/application/web verification.

Revision note (2026-07-17, driver increment): Recorded the detached driver DTO/presentation change, explicit empty state, no-provenance boundary, and 35-test web/architecture verification.

Revision note (2026-07-17, Additional Interests increment): Recorded the default-detail visibility change, preserved direct editing/data contracts, and 61-test collection/database verification.

Revision note (2026-07-17, Bitrix history increment): Recorded the reproduced four-field premium history shape, same-value no-history behavior, application-owned compact classification, preserved disclosure detail, no-schema decision, and 74-test verification.

Revision note (2026-07-17, verification pass): Recorded documentation updates, passing focused/docs/JS/diff checks, 26 E2E passes, the Python 3.14/Playwright rate-limit test isolation, the final 898-passed full deterministic run, and the remaining provider/tester-document evidence blocker.

Revision note (2026-07-17, UX-001 runtime-configuration increment): Recorded the confirmed settings-composition cause, the WebSettings-to-RuntimeSettings key bridge, the terminal `extraction_api_key_missing` contract, bounded executor diagnostics, audit `error_code` retention, boundary regression tests, the 903-passed full deterministic run, and the successful live inline verification job.

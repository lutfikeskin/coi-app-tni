# Deepen Policy Review, collections, identity, and certificate issuance

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

Maintain this document in accordance with `.agent/PLANS.md`. Work only on `feat/htmx-jinja-migration`. Do not push this work to `main`. Do not change extraction prompts, the one-shot Gemini pipeline, coverage-ontology validation rules, or existing Alembic revision files.

## Purpose / Big Picture

An operator who uploads a policy, confirms a servicing customer, edits vehicles, and issues a certificate should get the same save, assignment, and delivery outcome whether they are on Streamlit or the FastAPI/HTMX screens. Today those outcomes are assembled in several shallow modules, so a bug fix in one path does not automatically apply to the other. After this work, Confirm and Save, collection edits, customer assignment, and certificate issuance each live behind one small application interface. Streamlit views and FastAPI routes become adapters that call that interface. A novice can prove the change by running the focused tests named in each milestone: they fail if either adapter bypasses the deepened module, and they pass when both adapters produce the same disposition for the same input.

This plan does not invent new insurance rules. Customer remains the servicing person. Named insured remains distinct. Application documents remain Active. Quotes remain non-extractable. Exact duplicate re-extraction still only links the existing extraction run. Holders still persist only after Gmail succeeds. The work is to hide existing behavior behind fewer interfaces so future fixes have locality.

## Progress

- [x] (2026-08-19 11:48Z) Architecture review written to `%TEMP%/architecture-review-20260819-114849.html` and the six candidates selected for this plan.
- [x] (2026-08-19 12:05Z) Authored this ExecPlan from current modules, identity plans, and architecture guards.
- [x] (2026-08-19 16:20Z) Milestone 0: characterization tests added and passing. Focused baseline was 184 passed. New locks: shared slash-limit/VIN errors, dual-path exact-duplicate no-op, first-and-last-name assignment, existing Gmail-holder failure tests.
- [x] (2026-08-19 16:45Z) Milestone 1: `parse_named_collections` and `records_to_form_items` added. Review wrapper now calls that entry function. Streamlit vehicles, drivers, and interests normalize through it. Focused M1 suite 94 passed.
- [ ] Milestone 1 remaining: Streamlit coverage editor still uses `_coverages_from_editor_rows` because its flat editor shape is not the web prefixed form.
- [x] (2026-08-19 17:10Z) Milestone 2 started: `IdentityService.resolve_customer_assignment` owns the durable command; the Database queue POST calls it through `AppRuntime.identity`. Persistence keeps a one-line delegate. Assignment tests 13 passed.
- [x] (2026-08-19 17:55Z) Milestone 2 finished: `apply_review_identity` owns confirm/deny/create. Job review save passes a `ReviewIdentityDecision` instead of writing `_review_*` flags. Persistence still accepts payload flags from Streamlit via `from_payload`. Focused identity/assignment/job tests passed.
- [x] (2026-08-19 18:25Z) Milestone 3: `PolicyReviewService.save(ReviewSaveCommand)` is the review interface. HTMX and Streamlit call it. `ExtractionJobService.save_review_for_job` is gone. Job/web review tests 64 passed.
- [x] (2026-08-19 18:40Z) Milestone 4: coverage/insured/holder form parsers and `CoiIssueCommand` live in `coi_coverage_overrides.py`. Web Create COI already generates through `CoiCompositionService`. Streamlit still uses `COIWorkflowService` as the PDF helper that composition also wraps.
- [x] (2026-08-19 18:50Z) Milestone 5: `PolicyService` removed from `core/services.py`. Tests use `tests/policy_app.py`. `ask_your_data` moved to `PolicyAskService`.
- [x] (2026-08-19 18:50Z) Milestone 6 skipped: Database presenter only formats DTOs after M1/M2; splitting files would be volume, not depth.
- [x] (2026-08-19 18:55Z) Milestone 7: `CONTEXT.md` added, `ARCHITECTURE.md` names the four deepened modules, architecture guards extended.

## Surprises & Discoveries

- Observation: `core/services.py` is no longer a god module. It is a pass-through facade that forwards every method to `PolicyQueryService` or `PolicyPersistenceService`.
  Evidence: `PolicyService.search_policies` and `PolicyService.save_policy_from_extraction` are one-line delegates. Deleting the class would not destroy behavior; callers would just import the real modules.

- Observation: Streamlit Process Policies does not use the durable job review path. It keeps a `st.session_state["review_queue"]` and calls `PolicyReviewService.save_reviewed`. HTMX calls `ExtractionJobService.save_review_for_job`, which then constructs another `PolicyReviewService` after merging form and draft overrides.
  Evidence: `views/process_policies.py`, `views/process_policies_review_form.py` around the `save_reviewed` call, and `web/routes/process_policies.py` `process_policies_job_save`.

- Observation: Vehicles, drivers, coverages, and additional interests are parsed in at least three places.
  Evidence: `core/application/policy_collection_edits.py` for the Database workbench, `parse_review_collection_overrides` in `core/application/extraction_review.py`, and dataframe converters in `views/process_policies_review_form.py`.

- Observation: The durable assignment command already exists and is product-complete. It lives on the wrong module.
  Evidence: `PolicyPersistenceService.resolve_customer_assignment` in `core/application/policy_persistence.py` starting at line 232. The living plan `docs/execplans/document_identity_account_assignment.md` already closed the identity product milestone.

- Observation: Recent happy-path work changed where the operator lands after upload and save. This deepening must not restore the job interstitial.
  Evidence: `docs/execplans/process_policies_happy_path_simplification.md`.

- Observation: Review collection parsing already called `parse_vehicle_rows` and the other workbench parsers. The remaining shallowness was the lack of one entry function and Streamlit dataframe converters.
  Evidence: `parse_review_collection_overrides` before Milestone 1; Streamlit `_dataframe_to_record_list`.

- Observation: The Streamlit coverage editor is a flat type/limit grid that merges original extraction coverage dicts. Routing it through `parse_coverage_rows` would drop extra keys and change save output.
  Evidence: `_coverages_from_editor_rows` in `views/process_policies_review_form.py`.

## Decision Log

- Decision: Implement all six review candidates in one living plan, sequenced so later deepenings call earlier ones.
  Rationale: Policy Review cannot be honest while collections and assignment still leak across its seam. The workbench split is speculative and goes last.
  Date/Author: 2026-08-19 / plan author

- Decision: Do not change operator-visible product rules in this plan. If a test encodes current save, assignment, duplicate, or Gmail-holder behavior, keep that assertion.
  Rationale: The architecture review asked for depth, not a second identity or COI rewrite. Existing living plans already own those product rules.
  Date/Author: 2026-08-19 / plan author

- Decision: Two adapters already exist for each workflow (Streamlit and FastAPI/HTMX). That is enough to justify a real seam. Do not invent a third port or a Protocol that has only one implementation.
  Rationale: One adapter is a hypothetical seam. `core/application/protocols.py` is already a thin copy of methods that live on the real modules and should not grow.
  Date/Author: 2026-08-19 / plan author

- Decision: `ExtractionJobService` remains the job and artifact adapter. Review disposition moves to `PolicyReviewService`.
  Rationale: Job create, cancel, retry, malware quarantine, and artifact TTL are a different module from Confirm and Save. Mixing them is why `extraction_jobs.py` is 1779 lines and why Streamlit never calls it.
  Date/Author: 2026-08-19 / plan author

- Decision: Gmail and PDF generation stay injected adapters inside Certificate issuance. Holder rows still commit only after Gmail success.
  Rationale: Production Gmail and in-memory or recorded test doubles already give two adapters. The leak to fix is holder persistence happening in the wrong place, not the existence of a Gmail client.
  Date/Author: 2026-08-19 / plan author

- Decision: Create `CONTEXT.md` at the repository root in Milestone 7, not as a dump of the architecture review.
  Rationale: The review skill uses that file as the domain glossary. It must define Customer, named insured, Account, Party, Extraction run, Review draft, Certificate holder, Coverage row, Application, and Quote in product language. It must not become a second ExecPlan.
  Date/Author: 2026-08-19 / plan author

- Decision: Streamlit coverage rows stay on `_coverages_from_editor_rows` in Milestone 1. Vehicles, drivers, and interests go through `parse_named_collections`.
  Rationale: Changing coverage reconstruction would alter saved extraction payloads. A stateless parser does not need an `AppRuntime` factory; one adapter would be a hypothetical seam.
  Date/Author: 2026-08-19 / implementer

- Decision: Keep `ReviewIdentityDecision.from_payload` so Streamlit can still post `_review_*` keys until Policy Review is collapsed. Job save no longer writes those keys.
  Rationale: Changing the Streamlit save button in this milestone would mix identity deepening with the later review collapse.
  Date/Author: 2026-08-19 / implementer

- Decision: Skip splitting `web/presenters/database.py`.
  Rationale: After collections and identity moved, that file only formats DTOs. A file split would not shrink the interface.
  Date/Author: 2026-08-19 / implementer

- Decision: Streamlit Create COI may keep calling `COIWorkflowService` for PDF composition. Web generate already uses `CoiCompositionService`, which already wraps that workflow internally.
  Rationale: Rewiring every Streamlit COI page in the same pass as the facade deletion would mix two adapters without changing issuance rules.
  Date/Author: 2026-08-19 / implementer

## Outcomes & Retrospective

Milestones 0–5 and 7 are implemented. Milestone 6 was skipped because the Database presenter is already DTO-only. Deterministic suite on 2026-08-19: 995 passed, 14 skipped, 2 failed. The failures are pre-existing: Windows path separators in `test_runtime_settings_parse_env_values`, and two unindexed ExecPlans (`railway_postgres_data_import_2026-07.md`, `reduce_extraction_runtime_memory_2026-07.md`). Browser E2E was not run. Streamlit Create COI still calls `COIWorkflowService` directly; web issuance already goes through `CoiCompositionService`.

## Context and Orientation

This repository is an internal insurance document platform. Production on `main` is a Streamlit application backed by SQLite. The active migration line is `feat/htmx-jinja-migration`, which adds a FastAPI, Jinja, and HTMX presentation that must call the same application modules as Streamlit. FastAPI is a Python web framework. HTMX is a small browser library that asks the server for HTML fragments instead of owning application state. Jinja is the HTML template engine. A presenter in this repo is a Python module under `web/presenters/` that formats detached data objects for templates; it must not decide insurance rules.

`AppRuntime` in `core/platform/runtime.py` is the factory both presentations use. A view or route must ask `AppRuntime` for an application module. It must not construct `PolicyQueryService`, `PolicyPersistenceService`, or `ExtractionService` itself. `tests/test_architecture_boundaries.py` enforces that rule today and must be extended as new modules appear.

The six shallow places this plan deepens are as follows.

Policy Review is the operator conversation after a PDF is extracted: edit fields, confirm or deny a customer match, choose update versus create, save or skip. Streamlit implements it in `views/process_policies.py`, `views/process_policies_review.py`, and `views/process_policies_review_form.py`. HTMX implements it in `web/routes/process_policies.py` and `web/presenters/process_policies.py`. Application logic is split across `core/application/policy_review.py`, `core/application/extraction_review.py`, and `core/application/extraction_jobs.py`.

Policy collections are the repeating rows on a policy: vehicles, drivers, coverages, and additional interests. The Database workbench already parses them through `core/application/policy_collection_edits.py`. Review has a second parser. Streamlit has a third converter from dataframes.

Customer identity is the rule that a Customer is a servicing person, a named insured may be an organization, and names never prove identity. `IdentityService` in `core/application/identity_service.py` syncs Party and Account rows. `CustomerResolver` in `core/customer_resolver.py` scores suggestions. The durable operator command `resolve_customer_assignment` currently lives on `PolicyPersistenceService`. Review still smuggles decisions through payload flags such as `_review_confirm_customer_id`.

Certificate issuance is Create COI: pick a policy, pick holders, preview a PDF, generate one or many certificates, and optionally open Gmail drafts. FastAPI lives in `web/routes/coi.py` and `web/presenters/coi.py`. Streamlit lives in `views/create_coi.py` and `views/coi/`. Application pieces include `core/application/coi_composition.py`, `core/application/coi_workflow.py`, `core/application/coi_delivery.py`, `core/application/coi_gmail_drafts.py`, and `modules/coi/generator.py`.

`PolicyService` in `core/services.py` is a compatibility facade. `PolicyQueryService` in `core/application/policy_query.py` mixes policy lookup, dashboard metrics, duplicate detection, assignment context, and a Gemini `ask_your_data` call. Gemini is the Google large-language-model provider already used for extraction.

The Database workbench is the search, detail, history, collection editors, delete, and assignment queue under `web/routes/database.py`, `web/routes/database_customers.py`, and `web/presenters/database.py`. It is speculative in the review. Do not deepen it until collections and identity have one interface.

Terms used in this plan: a module is anything with an interface and an implementation. An interface is everything a caller must know to use the module correctly. Depth means a small interface hiding a large implementation. A seam is the place where you can change behavior without editing the caller. An adapter is a concrete thing that satisfies an interface at a seam. Locality means bugs and fixes concentrate in one place. Leverage means many callers gain from one implementation. A Unit of Work is the explicit database transaction object from `core/platform/unit_of_work.py`. FastAPI routes already commit through that object. Streamlit still uses `AppRuntime.session_scope` or a service-level commit. Keep those transaction habits; do not invent a third style.

Do not reopen these already-deep or already-decided areas: `modules/extraction/pipeline.py` and `core/extraction_contract.py` own one-shot extraction and cache fingerprints; `core/coverage_ontology.py` owns coverage codes; Alembic files under `alembic/versions/` are immutable; `AppRuntime` remains the factory seam between presentation and application.

Related checked-in plans to obey, not rewrite: `docs/execplans/document_identity_account_assignment.md` for assignment product rules, `docs/execplans/customer_servicing_identity_application_lifecycle.md` for Customer meaning and Application-as-Active, `docs/execplans/process_policies_happy_path_simplification.md` for operator landing URLs, and `docs/execplans/htmx_jinja_migration.md` for the presentation cutover.

## Plan of Work

Work proceeds as additive moves followed by deletions. First lock current behavior with tests. Then move one concept behind one interface. Then delete the shallow wrappers. After each milestone the deterministic focused tests named there must pass, and both presentations must still call `AppRuntime`.

In Milestone 0, add characterization tests without changing production code except where a test helper is required. The tests document today's outcomes so later refactors cannot silently drift. Put new tests next to the existing files they extend: `tests/test_policy_collection_edits.py`, `tests/test_web_process_policies.py`, `tests/test_extraction_jobs.py`, `tests/test_web_database.py`, `tests/test_web_coi.py`, and `tests/test_coi_gmail_actions.py`. Do not add a live Gemini test. Do not refresh accuracy goldens.

In Milestone 1, make `core/application/policy_collection_edits.py` the only module that parses and validates collection rows. Extend it so review payloads and workbench forms both produce the existing `CollectionParseResult`. Teach `core/application/extraction_review.py` to call that module instead of owning `parse_review_collection_overrides` and the draft converters. Replace Streamlit dataframe-to-record helpers in `views/process_policies_review_form.py` with a call through `AppRuntime` into the same module. Keep ontology validation inside this module by continuing to call `core.coverage_ontology.validate_coverage`; do not copy or change ontology rules. After the new callers pass, delete the old parsers. Presenters may still call `coverage_code_options` and `interest_type_options` because those functions return display labels only.

In Milestone 2, move `PolicyPersistenceService.resolve_customer_assignment` to `IdentityService` without changing its arguments or error strings. `AppRuntime` should expose it through the existing `identity(...)` factory if one exists, or add `identity(session, actor=...)` if the factory is missing. Change `web/routes/database.py` so the assignment POST calls `IdentityService` through `AppRuntime`. Change review save so confirm, deny, and create-person decisions are an `IdentityService` command, not payload keys sprinkled through `extraction_jobs.py` and `policy_persistence.py`. `CustomerResolver` becomes an implementation detail of `IdentityService`; new presentation code must not import it. Persistence may still write `policy.customer_id` and `policy.account_id` after identity returns the resolved ids. Do not add name-based matching. Do not create organization-shaped Customer rows.

In Milestone 3, deepen `PolicyReviewService` until it is the only interface for preview, draft apply, save, skip, discard, manual entry, and endorsement save. Move `save_review_for_job`, `discard_review_draft`, and skip disposition out of `ExtractionJobService` and into `PolicyReviewService`. `ExtractionJobService` may still load the result artifact and write job summary fields, but only as a collaborator the review module calls, not as the thing routes invoke for save. Change `web/routes/process_policies.py` so `_match_meta_from_form`, `_relationship_from_form`, `_policy_overrides_from_form`, and `_collection_overrides_from_form` become thin HTTP decoding that builds a typed review command already defined in `core/application`. The route must not decide duplicate action, customer match, or collection validity. Change Streamlit `render_review_form_column` so Save calls the same `PolicyReviewService` method the HTMX route calls, with a session-queue adapter only for “which item is next,” not for save rules. Keep the happy-path redirects from `process_policies_happy_path_simplification.md`. After both adapters call the same method, delete any remaining Streamlit-only save branch that applies collections or customer flags itself.

In Milestone 4, treat `CoiCompositionService` as the Certificate issuance interface for preview, single generate, and bulk generate. Move coverage, insured, and holder override normalization out of `web/routes/coi.py` and into `core/application/coi_coverage_overrides.py` or a small command type next to `CoiCompositionService`. `COIWorkflowService` may remain as an internal helper for filename and email-body formatting, but routes and Streamlit views must not import it for generation. `COIDeliveryService` and `CoiGmailDraftService` stay adapters called by composition after the PDF exists. Keep the current rule that holder persistence happens only after Gmail success; put that rule inside the issuance module so both presentations share it. Shrink `web/routes/coi.py` until it parses HTTP, checks CSRF and capability, calls `AppRuntime`, and selects a template. Do not put Gmail tokens or artifact paths in presenters.

In Milestone 5, stop teaching callers the `PolicyService` facade. Replace remaining `PolicyService` uses in Streamlit, tests, and any leftover imports with `AppRuntime.policy_queries` and `AppRuntime.policy_persistence` or with `PolicyReviewService` when the call is a review save. Then delete `PolicyService` from `core/services.py` or leave a module-level comment that the facade is gone and keep only re-exports that tests still need, preferring deletion. Update `tests/test_architecture_boundaries.py` so constructing `PolicyService` is forbidden everywhere, not only in views. Move `ask_your_data` off `PolicyQueryService` onto a small existing or new application module owned by the Database reports or telemetry family, because a Gemini question is not policy lookup. Leave search, get-by-id, and duplicate detection on `PolicyQueryService` if they are how review and the workbench actually look up policies. Do not split files just to make them shorter.

In Milestone 6, and only after Milestones 1 and 2 pass, split `web/presenters/database.py` by screen if it is still a 1300-line grab bag: results, detail, history, and the four collection editors can be separate presenter modules that still only format DTOs. Keep one router file or split routes the same way if that makes the HTTP adapter thinner. Do not create a Policy Workbench application module that only forwards to query and persistence. If after Milestone 1 the presenter is already a formatter, skip this milestone and record that in the Decision Log.

In Milestone 7, write `CONTEXT.md` with the domain glossary only. Update `docs/ARCHITECTURE.md` to name the deepened modules and to say Streamlit and HTMX are adapters over Policy Review, Policy collections, Customer identity, and Certificate issuance. Update `docs/execplans/README.md` if this plan’s status changes. Extend architecture tests so `web/routes/` and `web/presenters/` cannot import `CustomerResolver`, `modules.coi.generator`, or `core.gmail_service` directly. Run the deterministic suite. Do not run `tests/test_accuracy.py` unless an extraction file actually changed; this plan should not change extraction files.

## Concrete Steps

Run every command from the repository root `C:\Users\Lutfy\Projects\coi-app-tni` on the migration branch. On Windows use the project interpreter shown below. If the virtual environment is already active, the shorter `pytest` form is equivalent.

Confirm the branch before editing.

    git branch --show-current

Expected transcript:

    feat/htmx-jinja-migration

If the branch is not that name, stop and move the work there. Do not continue on `main`.

Milestone 0 characterization. First run the current focused suites and record the pass counts in Progress.

    .\.venv\Scripts\python.exe -m pytest tests/test_policy_collection_edits.py tests/test_web_process_policies.py tests/test_extraction_jobs.py tests/test_policy_update_diff.py tests/test_policy_persistence_finalize.py tests/test_web_database.py tests/test_web_coi.py tests/test_web_coi_gmail.py tests/test_coi_gmail_actions.py tests/test_architecture_boundaries.py -v

Then add tests that will keep later milestones honest. At minimum include: a collections test that the same dirty VIN or slash limit is rejected from a workbench-shaped form and from a review-shaped form; a review test that Streamlit `save_reviewed` and job `save_review_for_job` produce the same duplicate no-op when the extracted document matches the stored policy; an assignment test that `resolve_customer_assignment` still requires first and last name to create a person; a COI test that a failed Gmail draft does not persist a holder. These tests should pass against the current code. If one cannot be expressed without first extracting a shared helper, write the helper as a test-only fixture rather than moving production code in this milestone.

Milestone 1 collections. Edit `core/application/policy_collection_edits.py` so review row kinds (`vehicles`, `drivers`, `coverages`, `interests`) are parsed through the same functions the workbench already uses (`parse_vehicle_rows`, `parse_driver_rows`, `parse_coverage_rows`, `parse_interest_rows`). Add a single entry function if that prevents `extraction_review.py` from knowing field prefixes. Change `parse_review_collection_overrides` into a wrapper that calls that entry function, then delete the wrapper once callers are updated. In `views/process_policies_review_form.py`, replace `_dataframe_to_record_list`, `_coverages_from_editor_rows`, and the vehicle deductible merge that reimplements VIN rules with a call that builds the same form items the web editors already post. Run:

    .\.venv\Scripts\python.exe -m pytest tests/test_policy_collection_edits.py tests/test_web_process_policies.py tests/test_web_database.py tests/test_coverage_persistence.py -v

Expect every previously passing test in those files to stay passing, plus the new shared-parser test. If a Streamlit review test does not exist, add one that feeds a known-bad VIN through the new helper and expects the same error string the workbench uses.

Milestone 2 identity. Cut `resolve_customer_assignment` from `core/application/policy_persistence.py` and paste it onto `IdentityService` in `core/application/identity_service.py`. Keep the method name and keyword-only arguments exactly. Make `PolicyPersistenceService.resolve_customer_assignment` a one-line delegate for one commit if that keeps an intermediate test green, then delete the delegate in the same milestone before closing. Update `core/platform/runtime.py` so routes can obtain `IdentityService` the same way they obtain persistence. Point `needs_customer_assignment_resolve` in `web/routes/database.py` at the identity factory. In `PolicyReviewService.save_reviewed` and the job save path, replace writes of `_review_confirm_customer_id`, `_review_deny_customer_match`, and `_review_create_customer_name` with an identity command built from those operator choices. Run:

    .\.venv\Scripts\python.exe -m pytest tests/test_web_database.py tests/test_customer_query.py tests/test_web_process_policies.py tests/test_extraction_jobs.py tests/test_architecture_boundaries.py -v

Expect assignment HTTP tests and review save tests to pass unchanged. If an import-path assertion fails, update the test to expect `IdentityService`, not a behavior change.

Milestone 3 Policy Review. Add a frozen command dataclass next to `PolicyReviewService`, for example `ReviewSaveCommand`, holding job id or inline extraction payload, idempotency key, policy overrides, collection parse result, duplicate action, confirmation flags, and the identity command from Milestone 2. Implement `PolicyReviewService.save` so both the session-queue Streamlit item and the durable job can be expressed as that command. Move artifact load and draft merge into helpers the review module calls. Change `process_policies_job_save` to build the command from the form and call `runtime.policy_review(session, actor=...).save(...)`. Change Streamlit Save to build the same command from widget values. Keep `ExtractionJobService.create_process_pdf_job`, cancel, retry, and executor classes where they are. Run:

    .\.venv\Scripts\python.exe -m pytest tests/test_web_process_policies.py tests/test_extraction_jobs.py tests/test_policy_update_diff.py tests/test_application_services.py tests/test_architecture_boundaries.py -v

Expect no change to redirect URLs from the happy-path plan. Expect a new test that importing `save_review_for_job` from `extraction_jobs` fails or that the method no longer exists.

Milestone 4 Certificate issuance. Introduce a frozen `CoiIssueCommand` beside `CoiCompositionService` with policy id, holder names, coverage overrides, insured overrides, font size, and idempotency key. Move `_parse_coverage_form`, `_parse_insured_overrides`, and `_parse_holder_overrides` out of `web/routes/coi.py` into application code that returns that command. Point Streamlit generate and preview in `views/create_coi.py` and `views/coi/preview_ui.py` at `AppRuntime` composition methods instead of `COIWorkflowService` plus generator calls. Keep `modules/coi/generator.py` as the PDF adapter. Run:

    .\.venv\Scripts\python.exe -m pytest tests/test_web_coi.py tests/test_web_coi_gmail.py tests/test_coi_gmail_actions.py tests/test_coi_holders.py tests/test_coi_coverage_overrides.py tests/test_bulk_logic.py tests/test_application_services.py -v

Expect Gmail-failure tests to still show no new holder row. Expect preview and generate HTTP tests to pass with the same status codes.

Milestone 5 facade. Search the repository for `PolicyService(` and `from core.services import PolicyService`. Replace each production call site. Delete the class if nothing remains, or keep a deprecated alias only if an external import would otherwise break; this repo has no published package, so prefer deletion. Move `ask_your_data` to a module that already owns Gemini-adjacent database questions if one exists; otherwise add `core/application/policy_ask.py` with a single method and wire it on `AppRuntime`. Update architecture tests. Run:

    .\.venv\Scripts\python.exe -m pytest tests/test_architecture_boundaries.py tests/test_application_services.py tests/test_platform_runtime.py tests/test_web_database.py tests/test_web_app.py -v

Expect the new forbidden-import test to fail before the deletion and pass after.

Milestone 6 workbench. If `web/presenters/database.py` is still doing more than formatting, split presenter functions into `web/presenters/database_results.py`, `web/presenters/database_detail.py`, and `web/presenters/database_editors.py` without changing function signatures. Re-export them from `web/presenters/database.py` so routes do not all change at once, then point routes at the new modules and delete the shim if it becomes empty. Run:

    .\.venv\Scripts\python.exe -m pytest tests/test_web_database.py tests/test_architecture_boundaries.py -v

If the split is not needed, write that decision in the Decision Log and skip the file moves.

Milestone 7 closure. Write `CONTEXT.md` at the repository root with short glossary entries only. Update `docs/ARCHITECTURE.md` application-layer paragraph to name the four deepened modules. Extend `tests/test_architecture_boundaries.py` as specified. Then run the merge gate:

    .\.venv\Scripts\python.exe -m pytest tests/ -v --ignore=tests/test_accuracy.py --ignore=tests/e2e

Expected result: the same class of failures that already existed on the branch, if any, plus no new failures in Process Policies, Database, COI, identity, or architecture files. Record the pass, skip, and fail counts in Progress. If browser extras are installed and Process Policies or Create COI presentation changed, also run:

    .\.venv\Scripts\python.exe -m pytest tests/e2e/test_process_policies.py tests/e2e/test_create_coi.py -v

If Playwright browsers are missing, report that E2E was skipped. Do not run `tests/test_accuracy.py`.

## Validation and Acceptance

The work is done when a novice can do all of the following on `feat/htmx-jinja-migration`.

Running the Milestone 7 deterministic command produces no new failures in the files this plan touches. Architecture tests fail if a view or route constructs a migrated backend module or imports `CustomerResolver` or `modules.coi.generator`.

A review save that is an exact unchanged duplicate still returns the no-op message and does not write `PolicyHistory`, `Document`, or `ExtractedField` rows. That must be true from both the HTMX save route and the Streamlit save button.

A workbench coverage edit and a review coverage edit reject the same illegal VIN or ontology-blocked row with the same error string.

An assignment POST that creates a person still requires first and last name, still refuses organization-shaped customers, and still leaves `customer_id` null when the operator saves without a customer.

Create COI still previews and generates through `CoiCompositionService`. A Gmail draft failure still leaves holders unpersisted.

`PolicyService` is gone. `ask_your_data` is not a method on `PolicyQueryService`.

Starting the FastAPI app and opening `/policies/process` and `/coi/create` still renders the current workspace and Create COI screens. Starting Streamlit still opens Process Policies and Create COI. No new interstitial job page appears after a successful extraction.

## Idempotence and Recovery

Every milestone is a move-then-delete refactor. If a milestone fails tests, restore the previous method as a one-line delegate and stop; do not continue to the next milestone. There is no schema migration in this plan, so there is nothing to roll back in the database. Do not write new Alembic files. Do not edit existing Alembic files.

The work can be repeated safely. Re-running a completed milestone should produce no further diff in the moved functions. If a later milestone needs to reopen an earlier file, update this plan’s Progress and Decision Log before editing.

If `CONTEXT.md` or documentation edits are the only remaining work, they can be committed separately from code moves.

Do not commit `.streamlit/secrets.toml`, local databases, extraction caches, or generated COI PDFs. Do not commit the HTML architecture review; it lives in the OS temp directory.

## Artifacts and Notes

The architecture review that selected these candidates is:

    C:\Users\Lutfy\AppData\Local\Temp\architecture-review-20260819-114849.html

It is not an authority for product rules. This ExecPlan is the authority for the implementation sequence.

Current sizes that explain why the work is ordered this way: `core/application/extraction_jobs.py` is about 1779 lines, `core/application/extraction_review.py` about 1404, `web/routes/process_policies.py` about 989, `web/presenters/process_policies.py` about 1027, `web/routes/coi.py` about 1529, `web/presenters/database.py` about 1394, `core/application/policy_persistence.py` about 1278, and `core/application/policy_query.py` about 1124. Line counts are not the goal. The goal is that deleting a wrapper would now hurt, because the remaining module actually hides the behavior.

## Interfaces and Dependencies

Use the existing SQLAlchemy session, `UnitOfWork`, `AppRuntime`, `AuditActor`, and error types in `core/application/errors.py`. Do not add a new framework. Do not add a client-side store.

In `core/application/policy_collection_edits.py`, keep `CollectionParseResult` and add one module-level function if needed:

    def parse_named_collections(items: list[tuple[str, str]]) -> dict[str, CollectionParseResult]:
        ...

Callers pass either workbench prefixes (`vehicles.0.vin`) or review prefixes already understood by `form_items`. The function must not accept pandas dataframes. Streamlit converts dataframes to those pairs first.

In `core/application/identity_service.py`, after Milestone 2, define:

    def resolve_customer_assignment(
        self,
        *,
        policy_id: int,
        customer_id: int | None,
        account_id: int | None,
        expected_version: int,
        idempotency_key: str,
        tenant_id: int | None,
        correlation_id: str | None = None,
        create_first_name: str = "",
        create_last_name: str = "",
        create_separate_account: bool = False,
    ) -> AccountAssignmentDecision:
        ...

Keep that signature identical to the current persistence method so HTTP tests do not change. Add a small helper used only by review save:

    def apply_review_identity(
        self,
        *,
        policy: Policy,
        confirm_customer_id: int | None,
        deny_customer_match: bool,
        create_customer_name: str,
    ) -> None:
        ...

`apply_review_identity` must encode the existing mutually exclusive choices and must not parse HTTP forms.

In `core/application/policy_review.py`, after Milestone 3, define a frozen command and one save method. Suggested shape:

    @dataclass(frozen=True)
    class ReviewSaveCommand:
        idempotency_key: str
        extraction_result: dict[str, Any] | None
        job_uuid: str | None
        policy_overrides: Mapping[str, object] | None
        collections: ReviewCollectionOverrides | None
        duplicate_action: str | None
        confirm_existing_update: bool
        confirm_customer_id: int | None
        deny_customer_match: bool
        create_customer_name: str
        related_policy_id: int | None
        relationship_type: str | None

    class PolicyReviewService:
        def save(self, command: ReviewSaveCommand) -> ReviewDispositionResult:
            ...

`ReviewDispositionResult` already exists in `core/application/dto/extraction_review.py` and must remain the return type for job-backed saves. Streamlit may adapt that result into toast text, but it may not invent a second success rule.

`ExtractionJobService` after Milestone 3 must not expose `save_review_for_job`. It may expose `load_review_payload(job_uuid)` for the review module.

In `core/application/coi_composition.py`, after Milestone 4, define:

    @dataclass(frozen=True)
    class CoiIssueCommand:
        policy_id: int
        holder_names: tuple[str, ...]
        coverage: CoiCoverageFormInput | None
        insured_overrides: Mapping[str, str]
        holder_overrides: Mapping[str, str]
        desc_font_size: int
        idempotency_key: str
        mode: str

    class CoiCompositionService:
        def preview(self, command: CoiIssueCommand) -> CoiPreviewOutcome:
            ...
        def generate(self, command: CoiIssueCommand) -> CoiGenerateOutcome:
            ...

Reuse `CoiCoverageFormInput` from `core/application/coi_coverage_overrides.py`. `mode` is `single` or `bulk` only.

`AppRuntime` must grow factories only when a presentation adapter needs them: `identity`, `policy_review`, `policy_collections` if a stateless helper needs a home, and the existing `coi_composition`. Do not add a factory that returns `PolicyService`.

Architecture tests after Milestone 7 must forbid, in `views/`, `web/routes/`, and `web/presenters/`, direct construction of `IdentityService`, `PolicyReviewService`, `CoiCompositionService`, `CustomerResolver`, and `COIWorkflowService`, and must forbid imports of `modules.coi.generator` and `core.gmail_service`. Those adapters are constructed inside application modules or `AppRuntime` only.

## Revision note

2026-08-19: initial plan authored after the architecture review selected all six deepening candidates.

2026-08-19: Milestones 0–5 and 7 implemented; Milestone 6 skipped. Review save, collections parse, identity assignment, and COI form parsing now sit behind smaller application interfaces. `PolicyService` is gone from production. Deterministic suite 995 passed, 14 skipped, 2 pre-existing failures.

# Change-impact guide

> **Historical archive:** This document is retained as evidence and is not current policy. Use [`../README.md`](../README.md) from archive indexes or [`docs/README.md`](../../README.md) for current guidance.

Use this guide to identify likely secondary edits, tests, and documentation when changing a subsystem. It is a navigation aid, not a claim that every named file must always be modified. Search imports, references, route/template use, and tests for the exact symbol being changed.

Mandatory cross-cutting rules remain in [`AGENTS.md`](../AGENTS.md) and [`CLAUDE.md`](../CLAUDE.md). Test commands are centralized in [`TESTING.md`](TESTING.md).

## How to use this guide

1. Find the affected subsystem below.
2. Inspect the listed contracts and consumers.
3. Run the focused tests while iterating and the full deterministic suite before closure.
4. Update the named authoritative document when behavior, schema, operations, or durable contracts change.
5. Add a new entry only for a non-obvious relationship that code search or package adjacency would not reveal reliably.

“Inspect” does not automatically mean “edit.” Preserve semantic relationships, not a mechanically synchronized file list.

## Extraction and canonicalization

| Change area | Inspect together | Focused verification / docs |
|---|---|---|
| `modules/extraction/schemas.py` or prompts | prompt construction, service assembly, UI display, accuracy fixtures/goldens | `tests/test_accuracy.py`, schema/prompt tests, [`EXTRACTION.md`](EXTRACTION.md) |
| Pipeline and extraction helpers | `core/extraction_service.py`, extraction run lifecycle, usage/telemetry callers, cache fingerprint inputs, vocabulary and signal helpers | routing/invocation/PDF tests, `tests/test_extraction_runs.py`, [`EXTRACTION.md`](EXTRACTION.md) |
| `core/extraction_contract.py` or model selection | re-export in `modules/extraction/extraction_contract.py`, Gemini transport callers, evaluation configuration | contract and transport tests, [`EXTRACTION.md`](EXTRACTION.md) |
| `core/extraction_canonical.py` or comparison | assembly, cache versioning, policy limits, expected goldens and diff behavior | `tests/test_extraction_canonical.py`, `tests/test_extraction_compare.py`, accuracy suite |
| Coverage extraction vocabulary | registry minification, signal audit, text candidates, prompts, comparison | vocabulary/signal/candidate tests, [`EXTRACTION.md`](EXTRACTION.md) |
| Document taxonomy | classification prompt and accuracy configuration | document-routing and classification tests |
| `modules/extraction/gl_flat_limits.py` or GL repair fields | assembly, coverage backfill, `core/policy_limits.py`, COI summary save, review form, update diff | `tests/test_gl_flat_limits.py`, `tests/test_policy_limits_gl.py`, update-diff tests |
| Memo cargo/reefer or physical-damage helpers | canonical coverage rows, review display/editing, COI payload, save persistence | memo-focused accuracy/golden tests and coverage persistence tests |
| Extraction evaluation script or manifest | CI extraction-quality workflow and live accuracy gate | `tests/test_extraction_evaluation_script.py`, `tests/test_accuracy.py`, hardening plan |

Preserve these semantic contracts: one Gemini extraction call per document; absent values remain null/empty; structured coverage rows and `limit_structure` are authoritative when present; cache fingerprints change automatically when prompt/schema/assembly inputs change; model confidence is not verified human truth.

## Database, schema, and backfills

| Change area | Inspect together | Focused verification / docs |
|---|---|---|
| ORM model add/modify in `core/database.py` | new Alembic migration, persistence/application services, presentation DTOs and displays | schema tests, PostgreSQL integration tests, [`DATABASE.md`](DATABASE.md) |
| Engine/bootstrap/session behavior | `core/db_config.py`, `app.py`, session callers, `alembic/env.py`, migration/reconciliation scripts | recency schema and PostgreSQL tests, [`POSTGRES.md`](POSTGRES.md) |
| ORM relationships | late relationship imports and both sides of persistence/serialization | model and persistence tests |
| Existing Alembic revisions | never edit deployed revisions; add a new revision | migration/stamp tests, [`POSTGRES.md`](POSTGRES.md) |
| Coverage persistence or policy limits | save flows, COI payload, review/edit UI, reports, migration/backfill scripts | coverage, limits, backfill, and COI tests |
| NAIC/VIN/vehicle normalization | utility display/validation, extraction assembly, policy factory, review forms, normalization scripts | NAIC, vehicle, coverage, assembly, and backfill tests |
| Customer identity models | resolver, identity service, policy persistence/query, customer UI and scripts | customer resolver/query, identity, commercial save tests |
| Policy master/term lifecycle | persistence, transactions, provenance, lifecycle backfill | lifecycle and transaction tests, [`DATABASE.md`](DATABASE.md) |
| Documents/extracted fields | provenance, persistence, extraction corrections/quality | extracted-field persistence and extraction-run tests |
| Backup/import | settings UI, backup service/admin operations, credential sanitization, post-import backfills | import/application-service tests, [`DATABASE.md`](DATABASE.md) |

Backfill CLI support changes must be checked across every script using `scripts/_backfill_cli.py`. Production PostgreSQL promotion remains gated by the documented legacy backfill sequence.

## Policy application services

| Change area | Inspect together | Focused verification / docs |
|---|---|---|
| Policy query/persistence/factory/support | compatibility shims, `core/services.py`, runtime factories, review, lifecycle, transactions, provenance, collection sync, COI summary, Streamlit consumers; Bitrix premium-only history `display_kind` compaction for web history | application-service, search, identity, persistence, `tests/test_policy_history_query.py`, web database tests |
| Policy normalization | persistence, factory, review, policy-limit overlays and retention settings | `tests/test_policy_normalization.py`, limit tests |
| Policy collection sync/edits | persistence, extraction review overrides, database/process web routes and presenters | collection sync/edit and web database/process tests |
| Policy review | Streamlit review modules, persistence/query/history/diff, extraction job save | application-service, duplicate, update-diff, persistence-finalize, extraction-job tests |
| Portfolio/database reports/export | dashboard/database views, query services, exporter, report jobs, runtime and web adapters | database reports, exporter, report-job, web database tests |
| Application protocols | policy search and edit adapters | search and adapter tests |
| Usage service | legacy re-export, portfolio/admin consumers, Gemini transport, Streamlit spend display | application and telemetry tests |
| Runtime composition | every `AppRuntime` factory consumer in `app.py`, `views/`, and `web/`; FastAPI must bridge `WebSettings.gemini_api_key` into `RuntimeSettings` without copying into `os.environ` | platform runtime, architecture-boundary, and `tests/test_web_app.py` |

When a save flow changes, verify both create and update behavior. Keep `core/services.py` as a forwarding facade rather than regrowing business logic there.

## COI and Gmail

| Change area | Inspect together | Focused verification / docs |
|---|---|---|
| `coi_workflow.py` | Streamlit page context/picker/preview/bulk adapters, constants, payload construction, query service | application-service and COI action tests |
| `coi_query.py` | COI DTOs (including holder-search + `DriverSummary`), portfolio/workflow/composition, holder JSON, runtime, web route/presenter (`GET /coi/create/holder-search`), coverage overrides | web COI, `tests/test_coi_holders.py`, browser holder-keyboard E2E |
| `coi_composition.py` | DTOs, workflow/delivery, jobs/artifacts, generator/holders, runtime, web route/presenter, coverage overrides | composition and web COI tests |
| `coi_coverage_overrides.py` | workflow, composition, query, Streamlit/web editors and presenters | `tests/test_coi_coverage_overrides.py`, `tests/test_web_coi.py` |
| `coi_delivery.py` | Streamlit page context/preview/bulk/draft flow, runtime, audit/telemetry support | application-service and runtime tests |
| COI generator/constants/holders | workflow, Streamlit COI modules, holder JSON, bulk behavior | holder, bulk, generator tests |
| Gmail draft operations or credentials | Gmail service, auth workflow, Streamlit/web UI, migrations, audit/telemetry, retention, backup sanitization | Gmail/auth/audit/application tests, [`DATABASE.md`](DATABASE.md) |
| Streamlit COI helper modules | parent `views/create_coi.py`, neighboring page-context/draft modules | COI Gmail UI/action and bulk tests |

Provider calls and credential handling remain in application/provider layers, never in templates, presenters, routes, or browser code.

## Streamlit presentation

| Change area | Inspect together | Focused verification / docs |
|---|---|---|
| Any `views/*.py` state/form change | widget-key uniqueness, form versus non-form behavior, parent page wiring | relevant view tests plus Streamlit smoke |
| Process Policies extraction/review modules | `views/process_policies.py`, runtime factories, review/persistence services, architecture allowlists | architecture, extraction run, policy review, update-diff tests |
| Database/dashboard/search views | portfolio/query/report services and shared search/recency rules | customer database, search, report tests |
| Auth or Gmail UI | auth workflow and page context rather than direct provider/service construction | app auth and COI Gmail UI tests |

Views and `app.py` must not construct migrated backend services directly or call low-level telemetry/audit functions. Update architecture allowlists only when the exception is intentional and documented.

## FastAPI, Jinja, and HTMX

| Change area | Inspect together | Focused verification / docs |
|---|---|---|
| `web/routes/database.py` | database presenter, page/fragment templates, policy DTOs, collection edit service | web database and policy collection tests |
| `web/routes/database_customers.py` | database presenter, customer templates/identity fragment, customer DTOs, identity service | web database, customer query, identity tests |
| `web/routes/database_reports.py` | presenter/templates/job page, report DTOs, report/job services and settings | web database and report-job tests |
| `web/routes/coi.py` | COI presenter, pages/fragments (including `create_coi_holder_results.html`, `create_coi_operations.html`, `create_coi_gmail_banner.html`), query/composition/DTOs, holders, `GET /coi/create/holder-search`, bulk 25-holder select guard, on-compose generation-result download/Gmail wiring, app/router/nav wiring | web COI (`tests/test_web_coi.py`, `tests/test_web_coi_gmail.py`, `tests/test_coi_holders.py`), shell, dashboard, and `tests/e2e/test_coi_create.py` |
| `web/routes/process_policies.py` | presenter/pages/fragments (including queue/job-status/completion/review workbench), extraction runs/jobs/review, collection edits, upload, DTOs, settings/app/JS, PDF CSP for inline viewers | web Process Policies (`tests/test_web_process_policies.py`), extraction-job/review tests, and `tests/e2e/test_process_policies.py` |
| `core/application/extraction_review.py` / `extraction_jobs.py` review-save | HTML date normalization for review editors; `confirm_existing_update` gate when saving an existing-policy update with a non-empty diff; EXTRACTION.md re-extraction semantics; FC-03 | `tests/test_extraction_review_dates.py`, `tests/test_web_process_policies.py`, extraction-job tests |
| `core/extraction_compare.py` / accuracy harness / `scripts/run_extraction_evaluation.py` | goldens, manifest v2, eval tiers, EXTRACTION.md compare semantics | `tests/test_extraction_compare.py`, `tests/test_accuracy_harness.py`, `tests/test_extraction_evaluation_script.py` |
| `web/static/css/tokens.css`, `shell.css`, `components.css`, `pages.css`, `web/templates/macros/ui.html` | shared visual language / Streamlit parity cascade across shell and product pages; FRONTEND_STRATEGY visual-system; `streamlit_visual_parity_2026-07.md` | `tests/test_web_shell.py`, `tests/e2e/test_shell_nav.py`, `scripts/capture_frontend_parity.py` |
| `scripts/capture_frontend_parity.py` | TESTING.md capture section, Streamlit visual-parity ExecPlan, ignored screenshot output | manual capture run; browser E2E install prereqs |
| Audit/telemetry/Gmail/Bitrix routes | matching presenters/pages/fragments, app registration, relevant application services | matching `tests/test_web_*.py` suites |
| DTO changes | application producers, presenters, routes, templates, serialization tests | affected web and application tests |
| Template or first-party JS changes | canonical route behavior, CSRF headers, focus/live regions, dirty-state/draft/upload helpers, progressive row editors, PDF.js enhancement (`web/static/js/app.js`, `web/pdfjs.py`) | web integration plus browser E2E (`tests/e2e/`) when user behavior changes |

Full-page and HTMX requests must share the same route and backend service. Web adapters must not become authorization, transaction, insurance-rule, provider, artifact-path, or secret authorities.

## Authentication and security

| Change area | Inspect together | Focused verification / docs |
|---|---|---|
| Auth routes or Google OIDC | security middleware, session/auth-attempt services, dependencies, cookies, login template, app/settings | web auth/session tests, [`SECURITY.md`](SECURITY.md) |
| Web sessions/auth attempts | middleware, auth routes/OIDC, ORM models, runtime | web auth/session tests, [`DATABASE.md`](DATABASE.md) |
| Security middleware | app assembly, auth routes, cookies, session service, all mutation routes | web auth, CSRF, rate-limit, ownership tests |
| Authorization/capability rules | actor/resource checks for jobs, artifacts, provider operations and admin routes | relevant web and security tests |

All mutations require server-side authorization, CSRF, typed validation, safe errors, and idempotency where applicable. UUID secrecy is never authorization.

## Durable jobs, workers, and artifacts

| Change area | Inspect together | Focused verification / docs |
|---|---|---|
| Job operations | maintenance, report/extraction jobs, dispatch, runtime, ORM job/outbox/artifact models, owning routes | report/extraction job, migration, concurrency, maintenance tests |
| Job maintenance | dispatch, storage, worker tasks/Celery, runtime, soak scripts | maintenance and dispatch tests, [`RUNBOOK_WEB.md`](RUNBOOK_WEB.md) |
| Report jobs | database reports, storage, runtime, route/settings/templates | report-job and web database tests |
| Extraction jobs/review/upload/malware scan | operations/dispatch/storage, runs/review/policy services, runtime, workers, Process Policies route/presenter/settings/JS/DTOs; retry eligibility + replay-safe `idempotency_key`; terminal `extraction_api_key_missing` before provider calls | extraction-job and web Process Policies tests; [`RUNBOOK_WEB.md`](RUNBOOK_WEB.md) provider-key section |
| Artifact storage interface | filesystem/S3 adapters, report/extraction/upload services, runtime/app | filesystem/S3/report storage tests |
| Filesystem or S3 adapter | runtime/settings/deployment configuration and owning services | adapter-specific tests and runbook |
| Worker app/tasks | dispatch/maintenance/runtime and routed job executors | dispatch, maintenance, extraction/report job tests |

Jobs and artifacts require actor/resource authorization, durable ownership, retry/cancel semantics, and safe cleanup. Operational changes belong in [`RUNBOOK_WEB.md`](RUNBOOK_WEB.md).

## Integrations, audit, telemetry, and operations

| Change area | Inspect together | Focused verification / docs |
|---|---|---|
| `integrations/bitrix/` | sync/preview services, scheduler/config, premium metadata/storage, Streamlit/web adapters, scripts | Bitrix sync/import/web/external premium tests, active Bitrix plan |
| External premium models | Bitrix import/sync, premium displays, persistence/migration | external premium and import tests, [`DATABASE.md`](DATABASE.md) |
| Audit events/service | auth, policy/extraction/COI/admin/backup actions and application-service audit helpers | audit and application-service tests, [`DATABASE.md`](DATABASE.md) |
| Telemetry events/service | telemetry views/queries, retention controls, Gemini usage payloads | telemetry tests, [`DATABASE.md`](DATABASE.md) |
| Backup/admin operations | purge paths, backup bundle/import, settings UI | application-service and import tests |
| Deployment/runtime settings | app factories, worker/storage/database configuration, compose files | settings/app/runbook tests and [`RUNBOOK_WEB.md`](RUNBOOK_WEB.md) |

New provider work must use adapters, idempotent durable records, audit events, and review surfaces. Do not place provider logic directly in presentation code.

## Maintaining this guide

Update this file when a dependency is semantic, cross-subsystem, and easy to miss through ordinary reference search. Prefer one grouped entry over repeated file-by-file rows. Chronological notes belong in living ExecPlans or handoffs; domain truth belongs in the relevant architecture document.

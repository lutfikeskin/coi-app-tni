# Insurance Document Platform — Agent Guide

Agent context for Claude, Cursor and Codex **Production branch:** `main`. **Active frontend-migration branch:** `feat/htmx-jinja-migration`. Production continues to deploy from `main`; unfinished migration work must not alter that deployment.

This file holds **constraints, blast-radius dependencies, and verification**. Domain detail lives in linked docs — read those before large changes.

**Repo assets:** Sample policy PDFs are not in git (`assets/` is static files only). Use local PDFs or golden fixtures under `tests/`.

---

## Documentation index

| Topic | Read |
|-------|------|
| Local run, Streamlit Cloud, Gmail/OAuth setup | [`README.md`](README.md) |
| Extraction pipeline, caching, canonical limits | [`docs/EXTRACTION.md`](docs/EXTRACTION.md) |
| Schema, audit, coverage, Gmail drafts, NAIC/VIN | [`docs/DATABASE.md`](docs/DATABASE.md) |
| Phased roadmap and backfill checklists | [`docs/TODO.md`](docs/TODO.md) |
| FastAPI/Jinja/HTMX migration strategy and production continuity | [`docs/FRONTEND_STRATEGY.md`](docs/FRONTEND_STRATEGY.md) |
| Web architecture, security, and operations | [`docs/WEB_ARCHITECTURE.md`](docs/WEB_ARCHITECTURE.md), [`docs/SECURITY.md`](docs/SECURITY.md), [`docs/RUNBOOK_WEB.md`](docs/RUNBOOK_WEB.md) |
| HTMX/Jinja migration execution (living) | [`docs/execplans/htmx_jinja_migration.md`](docs/execplans/htmx_jinja_migration.md) |
| Customer identity web writes (living) | [`docs/execplans/customer_identity_web_writes.md`](docs/execplans/customer_identity_web_writes.md) |
| HTMX migration handoff (2026-07-14) | [`docs/HANDOFF_HTMX_JINJA_MIGRATION_2026-07-14.md`](docs/HANDOFF_HTMX_JINJA_MIGRATION_2026-07-14.md) |
| Historical June 2026 handoff (superseded; do not merge its webapp) | [`docs/HANDOFF_2026-06.md`](docs/HANDOFF_2026-06.md) |
| Kimpho memo extraction completeness (living) | [`docs/execplans/kimpho_memo_extraction_completeness.md`](docs/execplans/kimpho_memo_extraction_completeness.md) |
| Review screen memo coverage integrity (living) | [`docs/execplans/review_screen_memo_coverage_integrity.md`](docs/execplans/review_screen_memo_coverage_integrity.md) |
| Extraction enterprise hardening (living) | [`docs/execplans/extraction_enterprise_hardening.md`](docs/execplans/extraction_enterprise_hardening.md) |
| Re-extraction diff integrity (living) | [`docs/execplans/re_extraction_diff_integrity.md`](docs/execplans/re_extraction_diff_integrity.md) |
| Thermos production hardening (living) | [`docs/execplans/thermos_production_hardening_2026-07.md`](docs/execplans/thermos_production_hardening_2026-07.md) |
| ExecPlan index (completed archive) | [`docs/execplans/completed/README.md`](docs/execplans/completed/README.md) |
| Backend service boundaries (`AppRuntime`, `core/application`) | [`docs/execplans/completed/backend_domain_platform.md`](docs/execplans/completed/backend_domain_platform.md) |
| Backend boundary cleanup (2026-07-01) | [`docs/execplans/completed/backend_domain_boundary_cleanup_2026-07-01.md`](docs/execplans/completed/backend_domain_boundary_cleanup_2026-07-01.md) |
| Backend domain polish (2026-07) | [`docs/execplans/completed/backend_domain_polish_2026-07.md`](docs/execplans/completed/backend_domain_polish_2026-07.md) |
| Phase 1 legacy backfill (2026-07) | [`docs/execplans/completed/phase1_legacy_backfill_2026-07.md`](docs/execplans/completed/phase1_legacy_backfill_2026-07.md) |
| Enterprise integrity hardening (2026-07) | [`docs/execplans/completed/enterprise_integrity_hardening_2026-07-02.md`](docs/execplans/completed/enterprise_integrity_hardening_2026-07-02.md) |
| Thermo maintainability remediation (2026-07) | [`docs/execplans/completed/thermo_maintainability_remediation_2026-07-02.md`](docs/execplans/completed/thermo_maintainability_remediation_2026-07-02.md) |
| GL extraction remediation (2026-07) | [`docs/execplans/completed/gl_extraction_remediation_2026-07.md`](docs/execplans/completed/gl_extraction_remediation_2026-07.md) |
| Enterprise database evolution (2026-07) | [`docs/execplans/enterprise_database_evolution.md`](docs/execplans/enterprise_database_evolution.md) |
| Enterprise DB design reference (2026-07) | [`docs/database report.md`](<docs/database report.md>) |
| Backend decoupling session log (2026-06-29) | [`docs/HANDOFF_BACKEND_DOMAIN_PLATFORM_2026-06-29.md`](docs/HANDOFF_BACKEND_DOMAIN_PLATFORM_2026-06-29.md) |
| Thermos remediation (2026-06-29) | [`docs/execplans/completed/thermos_remediation_2026-06-29.md`](docs/execplans/completed/thermos_remediation_2026-06-29.md) |
| Extraction accuracy hardening (2026-06-29) | [`docs/execplans/completed/progressive_accuracy_hardening_2026-06-29.md`](docs/execplans/completed/progressive_accuracy_hardening_2026-06-29.md), [`docs/execplans/completed/extraction_prompt_signal_audit_2026-06-29.md`](docs/execplans/completed/extraction_prompt_signal_audit_2026-06-29.md) |
| Code quality review (June 2026) | [`docs/CODE_QUALITY_REVIEW_2026-06-26.md`](docs/CODE_QUALITY_REVIEW_2026-06-26.md) |
| ExecPlan authoring format | [`.agent/PLANS.md`](.agent/PLANS.md) |

**Branch policy:** `main` is the canonical production line. `feat/htmx-jinja-migration` is the approved migration line. Historical branches `feat/htmx-parity`, `codex/htmx-ui-polish`, and `coi-app-tni-htmx` remain deprecated and must not be merged; the current migration is a fresh implementation against current services and contracts.

---

## Module entry points

| Area | Start here | Details |
|------|------------|---------|
| App shell | `app.py`, `core/platform/config.py`, `core/platform/runtime.py` (`AppRuntime`), `core/platform/streamlit_adapter.py`, `core/application/auth_workflow.py` | [`README.md`](README.md) |
| Shared application services | `core/application/policy_services.py` (shim), `core/application/policy_query.py`, `core/application/policy_persistence.py`, `core/application/policy_review.py`, `core/application/portfolio.py`, `core/application/database_reports.py`, `core/application/policy_export.py`, `core/application/coi_workflow.py`, `core/application/coi_query.py`, `core/application/coi_composition.py`, `core/application/coi_delivery.py`, `core/application/auth_workflow.py`, `core/application/extraction_runs.py`, `core/application/document_provenance.py`, `core/application/extraction_corrections.py`, `core/application/extraction_quality.py`, `core/application/bitrix_sync.py`, `core/application/backup_service.py`, `core/application/admin_service.py`, `core/application/admin_operations.py`, `core/application/usage_service.py`, `core/application/telemetry_queries.py` | [`docs/execplans/completed/backend_domain_platform.md`](docs/execplans/completed/backend_domain_platform.md) |
| Web auth + sessions (migration) | `web/routes/auth.py`, `web/security/google_oidc.py`, `web/security/authorization.py`, `web/security/rate_limit.py`, `web/security/cookies.py`, `web/middleware/security.py`, `web/dependencies.py`, `core/application/web_sessions.py`, `core/application/web_auth_attempts.py`, `core/application/authorization.py`, `core/application/context.py`, `core/application/errors.py` | [`docs/SECURITY.md`](docs/SECURITY.md), [`docs/WEB_ARCHITECTURE.md`](docs/WEB_ARCHITECTURE.md), [`docs/DATABASE.md`](docs/DATABASE.md) § Web sessions |
| Durable operations | `core/application/job_operations.py`, `core/application/job_maintenance.py`, `core/application/report_jobs.py`, `core/application/extraction_jobs.py`, `core/application/extraction_review.py`, `core/application/pdf_upload.py`, `core/application/malware_scan.py`, `core/application/artifact_storage.py`, `core/application/artifact_storage_fs.py`, `core/application/artifact_storage_s3.py`, `core/application/job_dispatch.py`, `worker/celery_app.py`, `worker/tasks.py`, `core/application/dto/operations.py`, `core/application/dto/reports.py`, `core/application/dto/extraction_review.py` | [`docs/DATABASE.md`](docs/DATABASE.md) § Durable jobs, [`docs/execplans/htmx_jinja_migration.md`](docs/execplans/htmx_jinja_migration.md) |
| Web presentation (migration) | `web/app.py`, `web/settings.py`, `web/errors.py`, `web/dto/errors.py`, `web/routes/` (`shell`, `database`, `database_customers`, `database_reports`, `process_policies`, `coi`, `audit`, `telemetry`, `gmail`, `bitrix`, `auth`, `health`), `web/presenters/` (`database`, `dashboard`, `process_policies`, `coi`, `audit`, `telemetry`, `gmail`, `bitrix`), `web/templates/`, `web/static/`, `core/application/dto/policies.py`, `core/application/dto/customers.py`, `core/application/dto/coi.py`, `core/application/dto/extraction_runs.py`, `core/application/dto/extraction_review.py`, `core/application/dto/common.py` | [`docs/FRONTEND_STRATEGY.md`](docs/FRONTEND_STRATEGY.md), [`docs/WEB_ARCHITECTURE.md`](docs/WEB_ARCHITECTURE.md), [`docs/execplans/htmx_jinja_migration.md`](docs/execplans/htmx_jinja_migration.md) |
| Legacy service facade | `core/services.py` (forwards to `core/application/`) | [`docs/DATABASE.md`](docs/DATABASE.md) |
| Extraction | `core/extraction_service.py` → `modules/extraction/pipeline.py` | [`docs/EXTRACTION.md`](docs/EXTRACTION.md) |
| ORM / schema | `core/database.py` | [`docs/DATABASE.md`](docs/DATABASE.md) |
| COI + Gmail | `core/application/coi_workflow.py`, `core/application/coi_query.py`, `core/application/coi_composition.py`, `core/application/coi_delivery.py`, `views/create_coi.py`, `views/coi/` (`page_context`, `gmail_draft_ui`, `holder_ui`, `preview_ui`, `bulk_ui`, `coi_draft_flow`, `policy_picker`), `modules/coi/generator.py`, `core/gmail_service.py`, `core/gmail_credentials.py`, `core/coi_draft_operations.py`, `web/routes/coi.py`, `web/presenters/coi.py` | [`README.md`](README.md), [`docs/DATABASE.md`](docs/DATABASE.md), [`docs/execplans/htmx_jinja_migration.md`](docs/execplans/htmx_jinja_migration.md) |
| Extraction review UI | `views/process_policies.py`, `views/process_policies_extraction.py`, `views/process_policies_review.py`, `views/process_policies_review_form.py`, `views/process_policies_review_duplicate.py`, `views/process_policies_review_relationships.py`, `views/process_policy_limit_fields.py`, `views/policy_update_diff_display.py`, `core/application/policy_review.py`, `core/application/extraction_runs.py`, `core/extraction_service.py` | [`docs/EXTRACTION.md`](docs/EXTRACTION.md) |
| Extraction provenance / quality | `core/application/extraction_runs.py`, `core/application/document_provenance.py`, `core/application/extraction_corrections.py`, `core/application/extraction_quality.py`, `modules/extraction/extraction_evidence.py`, `modules/extraction/extraction_contract.py`, `core/extraction_contract.py` | [`docs/EXTRACTION.md`](docs/EXTRACTION.md), [`docs/DATABASE.md`](docs/DATABASE.md), [`docs/execplans/extraction_enterprise_hardening.md`](docs/execplans/extraction_enterprise_hardening.md) |
| Policy update diff | `core/history_service.py`, `core/collection_compare.py`, `core/policy_limits.py`, `views/policy_update_diff_display.py` | [`docs/EXTRACTION.md`](docs/EXTRACTION.md) § GL flat limits |
| Integrations (Bitrix) | `integrations/bitrix/`, `core/application/bitrix_sync.py`, `core/platform/bitrix_scheduler.py`, `core/premium_metadata.py`, `views/bitrix_premiums.py`, `web/routes/bitrix.py`, `web/presenters/bitrix.py`, `core/platform/bitrix_config.py` | [`docs/TODO.md`](docs/TODO.md) §9, [`docs/execplans/bitrix_scheduled_premium_sync.md`](docs/execplans/bitrix_scheduled_premium_sync.md) |
| Policy search | `core/policy_search.py`, `views/policy_search_ui.py` | [`docs/DATABASE.md`](docs/DATABASE.md) § Policy discovery |
| Coverage / COI payload | `core/coverage_persistence.py`, `core/coverage_ontology.py`, `core/coverage_normalization.py`, `core/coi_payload.py`, `core/policy_limits.py`, `core/extraction_canonical.py` | [`docs/DATABASE.md`](docs/DATABASE.md) § Coverage |
| Coverage extraction vocabulary | `core/coverage_extraction_vocabulary.py`, `modules/extraction/coverage_signal_audit.py`, `modules/extraction/coverage_text_candidates.py` | [`docs/EXTRACTION.md`](docs/EXTRACTION.md) |
| Telemetry / audit | `core/telemetry.py`, `core/audit.py`, `core/application/telemetry_queries.py` | [`docs/DATABASE.md`](docs/DATABASE.md) § Audit events |
| Backup / import | `core/backup_bundle.py`, `core/db_import.py`, `core/application/backup_service.py`, `views/settings_backup.py` | [`docs/DATABASE.md`](docs/DATABASE.md) |

---

## Hard constraints

- **Stack:** Production is Streamlit + SQLite today; migration target is FastAPI + Jinja2 + HTMX with shared PostgreSQL before web writes, Celery/Redis workers, private object storage, SQLAlchemy, and **Gemini 3.1 Flash-Lite** for routing/extraction (`modules/extraction/gemini_transport.py`: `ROUTING_MODEL` / `EXTRACTION_MODEL`)
- **Extraction:** One-shot `GeminiExtractionPipeline` in `pipeline.py` — preserve architecture; see [`docs/EXTRACTION.md`](docs/EXTRACTION.md)
- **Canonical limits:** When `coverages[]` is non-empty, integer coverage rows + `limit_structure` are authoritative; flat `policy.*` limit display is derived in assembly (`core/extraction_canonical.py`, `core/policy_limits.py`) — do not goldens/compare raw LLM limit strings independently
- **Data integrity:** Extract only what is present; null for absent fields; never invent data
- **Coverage ontology** validation logic must not change
- **Alembic:** Existing migration files are immutable — only add new ones
- **Token efficiency** is a hard constraint, not optional
- **Cache invalidation:** Prompt/schema/assembly canonicalization changes auto-bump `cache_version.py` (do not duplicate hash logic). Local cache: `.cache/extraction_cache/`; Gemini context cache: `gemini_transport.py`
- **Secrets/runtime data:** Never commit `.streamlit/secrets.toml`, local SQLite DBs, logs, extraction cache, generated COI PDFs, OAuth tokens, or API keys; Gmail credentials are excluded from downloadable backups
- **Production continuity:** Keep the Streamlit + SQLite app usable for CCM teams on `main`; build FastAPI/Jinja/HTMX only on the migration line and cut over one approved workflow at a time — see [`docs/FRONTEND_STRATEGY.md`](docs/FRONTEND_STRATEGY.md)
- **Branch isolation:** Do not push migration commits directly to `main` or repoint the production deployment. Hosted migration previews require a separate staging service and hostname.
- **Backfill gate:** Finish and verify legacy coverage/vehicle/NAIC backfill before production Postgres/schema migration work; see [`docs/TODO.md`](docs/TODO.md) §1 and [`docs/DATABASE.md`](docs/DATABASE.md) deploy order
- **Service boundaries:** Keep business logic in `core/application/*` and shared services — Streamlit views and FastAPI routes call `AppRuntime` factories; Jinja presenters format DTOs only; do not re-grow monolithic `core/services.py` or put provider logic in presentation code
- **View adapters:** `views/*.py` and `app.py` must not construct `AuditService`, `TelemetryService`, `PolicyService`, or related backend services directly, and must not call `log_event()` — route audit/telemetry through application services (`coi_delivery`, `extraction_runs`, `portfolio`, etc.); enforced by AST tests in `tests/test_architecture_boundaries.py`
- **Web adapters:** `web/routes/*`, `web/templates/*`, `web/presenters/*`, and browser JavaScript must not own insurance rules, authorization truth, transactions, provider calls, artifact paths, or secrets. Full-page and HTMX requests use the same canonical route and backend service.
- **Minimal JavaScript:** Vendor HTMX and PDF.js locally. First-party JavaScript is limited to HTMX CSRF headers, focus/live-region behavior, narrowly scoped dirty-leave warnings, debounced HTMX review-draft autosave, progressive-enhancement add/remove row cloning for server-rendered collection editors (no client validation store), multipart upload submit helpers, and PDF.js startup. Do not add a client state store or duplicate backend validation.
- **HTTP security:** All mutations require server authorization, CSRF, typed validation, safe errors, and idempotency where applicable. UUID secrecy is not authorization; jobs, artifacts, and provider operations require actor/resource checks.
- **Integrations:** Add Bitrix/EZLynx/IVANS-style work through adapters, idempotent job records, audit events, and review screens; do not put provider logic directly in views
- **Noop re-extraction:** Exact duplicate matches link the existing `ExtractionRun` only — no `PolicyHistory`, `Document`, or `ExtractedField` rows; see [`docs/execplans/re_extraction_diff_integrity.md`](docs/execplans/re_extraction_diff_integrity.md)
- **Application promotion:** Application-sourced policies stay pending until explicit bound-evidence promotion via `PolicyReviewService.promote_application_to_active`
- **Extraction quality:** Human correction deltas only — never treat model confidence or an unchanged save as verified ground truth

---

## Change blast radius

When changing any row below, also update the listed downstream files.

| Change this | Must also update |
|-------------|------------------|
| `modules/extraction/schemas.py` | `prompts.py`, `services.py`, goldens, UI display, [`docs/EXTRACTION.md`](docs/EXTRACTION.md) |
| `modules/extraction/prompts.py` | goldens (`test_accuracy.py`), [`docs/EXTRACTION.md`](docs/EXTRACTION.md) |
| `core/database.py` (model add/modify) | Alembic migration, `services.py`, UI display, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `core/database.py` (engine/init/bootstrap) | `app.py` (`get_db_engine`), `get_session` callers, `core/db_config.py`, `alembic/env.py`, [`docs/DATABASE.md`](docs/DATABASE.md), [`docs/POSTGRES.md`](docs/POSTGRES.md), `tests/test_policy_recency_schema.py`, `tests/test_postgres_integration.py` |
| `core/database.py` (relationship change) | Late imports at file bottom (PolicyHistory pattern) |
| Extraction pipeline + helpers (`pipeline.py`, `cache_version.py`, `gemini_transport.py`, `extraction_assembly.py`, `extraction_response.py`, `extraction_postprocess.py`, `extraction_invoke.py`, `extraction_outcomes.py`, `extraction_hints.py`, `document_routing.py`, `extraction_local_cache.py`, `extraction_types.py`, `extraction_contract.py`, `extraction_evidence.py`, `product_profiles.py`, `coverage_registry_minify.py`, `coverage_signal_audit.py`, `coverage_text_candidates.py`, `gl_flat_limits.py`, `memo_text.py`, `memo_cargo_reefer.py`, `memo_physical_damage.py`, `pdf_ops.py`, `core/extraction_canonical.py`, `core/extraction_contract.py`, `core/coverage_extraction_vocabulary.py`) | Grep call sites; `gemini_transport.py` → `core/application/usage_service.py`, `core/telemetry.py`; UI → `core/extraction_service.py`; `extraction_runs.py` run lifecycle; vocabulary/signal tests; `tests/test_extraction_runs.py` when run/provenance changes |
| `views/*.py` | No key collisions; form vs non-form consistency |
| `core/services.py` (save flow) | Both new-save **and** update-save branches |
| Policy recency/search | `core/policy_search.py`, `core/constants.py`, `views/policy_search_ui.py`, `views/coi/policy_picker.py`, `views/create_coi.py`, `views/database_page.py`, `views/dashboard.py`, `tests/test_policy_search*.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `core/coverage_persistence.py` / `core/coi_payload.py` / `core/policy_limits.py` | `services.py` save flow, `views/process_policies.py`, `views/edit_dialog.py`, `reporting/acord_view.py`, `scripts/migrate_policy_limits_to_coverages.py`, `scripts/backfill_policy_naic.py`, `tests/test_coverage_persistence.py`, `tests/test_policy_limits.py`, `tests/test_backfill_scripts.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `scripts/backfill_policy_naic.py` / `scripts/normalize_vehicle_records.py` | `utils/naic_utils.py`, `utils/vehicle_display.py`, `utils/vehicle_utils.py`, `tests/test_backfill_scripts.py`, `tests/test_vehicle_utils.py`, [`docs/DATABASE.md`](docs/DATABASE.md) (`--overflow-gvw-only`), [`docs/execplans/completed/phase1_legacy_backfill_2026-07.md`](docs/execplans/completed/phase1_legacy_backfill_2026-07.md) |
| `scripts/backfill_commercial_customer_cleanup.py` | `core/insured_entity.py`, `core/database.py` (`Customer`, `CustomerEntity`), `tests/test_backfill_scripts.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `scripts/_backfill_cli.py` | `scripts/backfill_party_account_from_customers.py`, `scripts/backfill_policy_master_term.py`, `scripts/backfill_policy_transactions.py`, `scripts/backfill_premium_source.py`, `tests/test_backfill_scripts.py` |
| `core/extraction_canonical.py` / `core/extraction_compare.py` | `extraction_assembly.py`, `cache_version.py`, `tests/test_accuracy.py`, `tests/test_extraction_canonical.py`, `tests/test_extraction_compare.py`, Progressive goldens, [`docs/EXTRACTION.md`](docs/EXTRACTION.md) |
| `core/coverage_extraction_vocabulary.py` | `coverage_registry_minify.py`, `coverage_signal_audit.py`, `coverage_text_candidates.py`, `extraction_compare.py`, `prompts.py`, `tests/test_coverage_extraction_vocabulary.py`, `tests/test_coverage_signal_audit.py`, `tests/test_coverage_text_candidates.py`, [`docs/EXTRACTION.md`](docs/EXTRACTION.md) |
| `core/document_taxonomy.py` | `prompts.py` classification prompt, `accuracy_config.py` |
| Customer model fields | `customer_resolver.py`, UI display, `services.py` save flow |
| `core/telemetry.py` / `AppEvent` | `views/telemetry.py`, `app.py` retention controls, `gemini_transport.py` `log_event` payloads, `tests/test_telemetry.py` |
| `core/audit.py` / `AuditEvent` | Auth/user actions, policy save/edit, extraction UI, COI/Gmail actions, admin audit UI, backup bundle, `coi_delivery.py`, `portfolio.record_database_export`, `tests/test_audit.py`, `tests/test_application_services.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `core/coi_draft_operations.py` / `COIEmailOperation` | `core/gmail_service.py`, `views/create_coi.py`, `views/coi/gmail_draft_ui.py`, Alembic migration, audit/telemetry metadata, retention controls, tests, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `core/gmail_credentials.py` / `GmailOAuthCredential` | `app.py`, `views/create_coi.py`, `views/coi/gmail_draft_ui.py`, `auth_workflow.py`, Alembic migration, backup sanitization, auth/audit tests, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `core/backup_bundle.py` / `core/db_import.py` | `views/settings_backup.py`, `app.py` backup section, `tests/test_db_import.py`, post-import backfill scripts (`scripts/backfill_party_account_from_customers.py`, `backfill_policy_master_term.py`, `backfill_policy_transactions.py`), [`docs/DATABASE.md`](docs/DATABASE.md) § Backup import |
| `scripts/stamp_alembic_head_if_current.py` | `alembic/`, `docs/POSTGRES.md`, `tests/test_stamp_alembic_head.py` |
| `utils/policy_number_utils.py` | `core/duplicate_detection.py`, `core/application/policy_lifecycle.py`, `integrations/bitrix/premium_import.py`, `tests/test_policy_number_utils.py`, `tests/test_duplicate_detection.py` |
| `modules/coi/holders.py` | `views/create_coi.py`, `data/coi_holders.json`, `tests/test_coi_holders.py` |
| `utils/naic_utils.py` | `core/services.py`, `core/coi_payload.py`, `views/process_policies.py`, `views/create_coi.py`, `utils/exporter.py`, `tests/test_naic_utils.py`, `tests/test_policy_update_diff.py`, [`docs/DATABASE.md`](docs/DATABASE.md), [`docs/TODO.md`](docs/TODO.md) |
| `utils/vehicle_utils.py` (VIN/GVW/year contract) | `modules/extraction/cache_version.py`, `core/coverage_persistence.py`, `extraction_assembly.py`, `utils/vehicle_display.py`, `core/application/policy_factory.py`, `views/create_coi.py`, `views/edit_dialog.py`, `views/process_policies_review_form.py`, `scripts/normalize_vehicle_records.py`, `tests/test_vehicle_utils.py`, `tests/test_coverage_persistence.py`, `tests/test_extraction_assembly.py`, [`docs/TODO.md`](docs/TODO.md) §3, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `core/coverage_ontology.py` | `coverage_normalization.py`, `coverage_persistence.py`, `coi_payload.py`, `policy_limits.py`, `modules/coi/{constants,generator}.py`, `modules/extraction/{schemas,coverage_backfill,extraction_assembly}.py`, `views/create_coi.py`, `views/process_policies_review_form.py`, `tests/test_policy_limits.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `modules/coi/generator.py` | `coi_workflow.py`, `views/create_coi.py`, `views/coi/*`, `modules/coi/constants.py`, `tests/test_bulk_logic.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `core/application/policy_query.py` / `policy_persistence.py` / `policy_factory.py` / `policy_service_support.py` | `policy_services.py` shim, `core/services.py` facade, `AppRuntime` factories, `policy_review.py`, `portfolio.py`, `identity_service`, `policy_lifecycle`, `document_provenance`, `policy_transactions`, `policy_collection_sync`, `coi_summary_save`, `views/database_page.py`, `views/process_policies.py`, `tests/test_application_services.py`, `tests/test_policy_search*.py`, `tests/test_commercial_identity_save.py` |
| `core/application/policy_collection_sync.py` | `policy_persistence.py`, `tests/test_policy_collection_sync.py` |
| `core/application/policy_collection_edits.py` | `web/routes/database.py`, `web/presenters/database.py`, `core/application/extraction_review.py` (review collection overrides), `tests/test_policy_collection_edits.py`, `tests/test_web_database.py`, `tests/test_web_process_policies.py`, [`docs/execplans/htmx_jinja_migration.md`](docs/execplans/htmx_jinja_migration.md) |
| `core/application/coi_summary_save.py` | `policy_persistence.py`, `tests/test_coi_summary_save.py` |
| `core/customer_resolver.py` / `core/insured_entity.py` | `policy_persistence`, `identity_service`, `process_policies`, `database_page`, `tests/test_customer_resolver.py`, `tests/test_commercial_identity_save.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `core/application/identity_service.py` | `policy_persistence`, `portfolio`/`policy_query` search, `runtime.identity()`, `scripts/backfill_party_account_from_customers.py`, `tests/test_identity_service.py`, `Customer.version` / Alembic `k7f8g9h0i1j2`, [`docs/DATABASE.md`](docs/DATABASE.md), [`docs/execplans/customer_identity_web_writes.md`](docs/execplans/customer_identity_web_writes.md) |
| `policy_masters` / `policy_terms` / `policy_lifecycle.py` | `policy_persistence`, `policy_transactions`, `document_provenance`, `scripts/backfill_policy_master_term.py`, `tests/test_policy_lifecycle.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `documents` / `extracted_fields` / `document_provenance.py` | `policy_persistence`, `tests/test_extracted_field_persistence.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `policy_transactions` / `policy_links` / `policy_transactions.py` | `policy_persistence`, `scripts/backfill_policy_transactions.py`, `tests/test_policy_transactions.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `core/db_config.py` | `core/database.py`, `alembic/env.py`, `scripts/migrate_sqlite_to_postgres.py`, `scripts/reconcile_sqlite_postgres.py`, [`docs/POSTGRES.md`](docs/POSTGRES.md) |
| `core/application/policy_normalization.py` | `policy_persistence.py`, `policy_factory.py`, `core/services.py`, `policy_review.py`, `core/policy_limits.py` (`overlay_coi_policy_row`), `tests/test_policy_normalization.py`, [`docs/DATABASE.md`](docs/DATABASE.md) retention env names |
| `core/application/protocols.py` | `core/policy_search.py`, `views/policy_search_ui.py`, `views/edit_dialog.py` |
| `core/application/usage_service.py` | `core/services.py` re-export, `portfolio.py`, `admin_service.py`, `gemini_transport.py` callers, `app.py` sidebar spend |
| `modules/coi/constants.py` | `coi_workflow.py`, `views/create_coi.py`, `views/coi/*`, `modules/coi/generator.py` |
| `core/application/coi_workflow.py` | `views/create_coi.py`, `views/coi/policy_picker.py`, `views/coi/page_context.py`, `views/coi/preview_ui.py`, `views/coi/bulk_ui.py`, `modules/coi/constants.py`, `core/coi_payload.py`, `core/application/coi_query.py`, `tests/test_application_services.py`, `tests/test_coi_gmail_actions.py` |
| `core/application/coi_query.py` | `core/application/dto/coi.py`, `portfolio.py`, `coi_workflow.py` (`build_generation_payload`), `modules/coi/holders.py`, `core/platform/runtime.py`, `web/routes/coi.py`, `web/presenters/coi.py`, `tests/test_web_coi.py`, [`docs/execplans/htmx_jinja_migration.md`](docs/execplans/htmx_jinja_migration.md) |
| `core/application/coi_composition.py` | `core/application/dto/coi.py`, `coi_workflow.py`, `coi_delivery.py`, `job_operations.py`, `artifact_storage.py`, `portfolio.py`, `modules/coi/holders.py`, `modules/coi/generator.py`, `core/platform/runtime.py`, `web/routes/coi.py`, `web/presenters/coi.py`, `tests/test_web_coi.py`, [`docs/execplans/htmx_jinja_migration.md`](docs/execplans/htmx_jinja_migration.md) |
| `core/application/coi_delivery.py` | `views/coi/page_context.py`, `views/create_coi.py`, `views/coi/preview_ui.py`, `views/coi/bulk_ui.py`, `views/coi/coi_draft_flow.py`, `core/platform/runtime.py`, `tests/test_application_services.py`, `tests/test_platform_runtime.py`, [`docs/execplans/completed/backend_domain_platform.md`](docs/execplans/completed/backend_domain_platform.md) |
| `views/coi/coi_draft_flow.py` | `views/coi/preview_ui.py`, `views/coi/bulk_ui.py`, `tests/test_coi_gmail_actions.py`, `tests/test_create_coi_gmail_ui.py` |
| `core/application/audit_telemetry_support.py` | `coi_delivery.py`, `extraction_runs.py`, `tests/test_application_services.py` |
| `views/coi/page_context.py` | `views/create_coi.py`, `views/coi/gmail_draft_ui.py`, `tests/test_coi_gmail_actions.py`, `tests/test_create_coi_gmail_ui.py` |
| `views/coi/gmail_draft_ui.py` | `views/create_coi.py`, `views/coi/page_context.py`, `auth_workflow.py`, `tests/test_create_coi_gmail_ui.py`, `tests/test_coi_gmail_actions.py` |
| `views/coi/{holder_ui,preview_ui,bulk_ui,form_state}.py` | `views/create_coi.py`, `tests/test_coi_gmail_actions.py`, `tests/test_bulk_logic.py` |
| `core/application/auth_workflow.py` | `app.py`, `views/coi/gmail_draft_ui.py`, `core/platform/runtime.py`, `tests/test_application_services.py`, `tests/test_app_auth.py` |
| `core/application/extraction_runs.py` | `views/process_policies.py`, `views/process_policies_extraction.py`, `core/platform/runtime.py`, `core/application/dto/extraction_runs.py`, `web/routes/process_policies.py`, `web/presenters/process_policies.py`, `tests/test_application_services.py`, `tests/test_architecture_boundaries.py`, `tests/test_web_process_policies.py` |
| `ExtractionRun` / `extracted_fields.extraction_run_id` | Alembic `c9f0a1b2d3e4` / `d0e1f2a3b4c5`, `core/application/{extraction_runs,document_provenance,extraction_corrections,extraction_quality,policy_review}.py`, `modules/extraction/{pipeline,extraction_evidence}.py`, `policy_persistence.py`, `tests/test_{extraction_runs,extraction_corrections,extracted_field_persistence}.py`, [`docs/DATABASE.md`](docs/DATABASE.md), [`docs/execplans/extraction_enterprise_hardening.md`](docs/execplans/extraction_enterprise_hardening.md), [`docs/execplans/re_extraction_diff_integrity.md`](docs/execplans/re_extraction_diff_integrity.md) |
| `core/application/document_provenance.py` | `extraction_corrections.py`, `policy_persistence.py`, `policy_review.py`, `tests/test_extracted_field_persistence.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `scripts/run_extraction_evaluation.py` / `tests/accuracy_manifest.json` | `.github/workflows/extraction-quality.yml`, `tests/test_extraction_evaluation_script.py`, `tests/test_accuracy.py` (live), [`docs/execplans/extraction_enterprise_hardening.md`](docs/execplans/extraction_enterprise_hardening.md) |
| `views/process_policies_extraction.py` | `views/process_policies.py`, `core/platform/runtime.py`, `tests/test_architecture_boundaries.py` |
| `core/application/policy_review.py` | `views/process_policies.py`, `views/process_policies_review.py`, `views/process_policies_review_form.py`, `views/process_policies_review_duplicate.py`, `views/process_policies_review_relationships.py`, `views/process_policies_endorsement.py`, `views/policy_update_diff_display.py`, `policy_normalization.py`, `policy_persistence.py`, `policy_query.py` (via delegates), `history_service.py`, `core/application/extraction_jobs.py` (as-extracted web save), `tests/test_application_services.py`, `tests/test_policy_update_diff.py`, `tests/test_policy_update_diff_display.py`, `tests/test_duplicate_detection.py`, `tests/test_policy_persistence_finalize.py`, `tests/test_extraction_jobs.py` |
| `views/process_policies_review.py` / `process_policies_review_*.py` | `views/process_policies.py`, `tests/test_architecture_boundaries.py` (CustomerResolver allowlist) |
| `core/application/portfolio.py` | `views/dashboard.py`, `views/database_page.py`, `views/database_reports_ui.py`, `views/edit_dialog.py`, `policy_query.py`, `database_reports.py`, `tests/test_application_services.py`, `tests/test_customer_database.py`, `tests/test_policy_search*.py`, `tests/test_database_reports.py` |
| `core/application/database_reports.py` | `policy_export.py`, `policy_query.py`, `portfolio.py`, `utils/exporter.py`, `views/database_reports_ui.py`, `report_jobs.py`, `core/platform/runtime.py`, `web/routes/database_reports.py`, `web/presenters/database.py`, `tests/test_database_reports.py`, `tests/test_report_jobs.py`, `tests/test_web_database.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `core/application/policy_export.py` | `database_reports.py`, `views/database_page.py`, `tests/test_database_reports.py` |
| `utils/exporter.py` | `views/database_page.py`, `database_reports.py`, `tests/test_exporter.py`, `tests/test_database_reports.py` |
| `core/platform/runtime.py` / `streamlit_adapter.py` | All `AppRuntime` factory consumers in `app.py` and `views/*`, `tests/test_platform_runtime.py`, `tests/test_architecture_boundaries.py`, [`docs/execplans/completed/backend_domain_platform.md`](docs/execplans/completed/backend_domain_platform.md) |
| `core/application/backup_service.py` | `views/settings_backup.py`, `core/application/admin_operations.py`, `core/backup_bundle.py`, `tests/test_application_services.py` |
| `core/application/admin_operations.py` | `backup_service.py`, `admin_service.py` purge paths |
| `integrations/bitrix/*` | `core/application/bitrix_sync.py`, `core/application/bitrix_preview_store.py`, `core/platform/bitrix_scheduler.py`, `core/premium_metadata.py`, `core/external_premium.py`, `core/platform/runtime.py`, `core/platform/config.py`, `core/platform/bitrix_config.py`, `views/bitrix_premiums.py`, `views/bitrix_premiums_support.py`, `integrations/bitrix/preview_support.py`, `web/routes/bitrix.py`, `web/presenters/bitrix.py`, `app.py`, `scripts/preview_bitrix_premiums.py`, `scripts/run_bitrix_sync.py`, `scripts/backfill_premium_source.py`, tests, [`docs/TODO.md`](docs/TODO.md) §9 |
| `core/external_premium.py` / `external_premium_snapshots` / `bitrix_premium_*` | `integrations/bitrix/premium_import.py`, `bitrix_sync.py`, `views/bitrix_premiums.py`, `tests/test_external_premium.py`, `tests/test_bitrix_premium_import.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `core/application/bitrix_sync.py` | `SyncRunSummary` DTO, `core/platform/runtime.py`, `core/platform/bitrix_scheduler.py`, `views/bitrix_premiums.py`, `web/routes/bitrix.py`, `web/presenters/bitrix.py`, `scripts/run_bitrix_sync.py`, `tests/test_bitrix_sync.py`, `tests/test_web_bitrix.py`, [`docs/execplans/bitrix_scheduled_premium_sync.md`](docs/execplans/bitrix_scheduled_premium_sync.md) |
| `core/premium_metadata.py` | `core/application/policy_factory.py`, `core/application/policy_persistence.py`, `integrations/bitrix/premium_import.py`, `scripts/backfill_premium_source.py`, tests |
| `modules/extraction/gl_flat_limits.py` | `extraction_assembly.py`, `cache_version.py`, `coverage_backfill.py`, `core/policy_limits.py`, `core/application/coi_summary_save.py`, `views/process_policies_review_form.py`, [`docs/EXTRACTION.md`](docs/EXTRACTION.md), [`docs/execplans/completed/gl_extraction_remediation_2026-07.md`](docs/execplans/completed/gl_extraction_remediation_2026-07.md), `tests/test_gl_flat_limits.py`, `tests/test_extraction_assembly.py`, `tests/test_policy_limits_gl.py` |
| `core/policy_limits.py` (`GL_FLAT_REPAIR_FIELDS`, `derive_legacy_gl_flat_fields`, `overlay_coi_policy_row`, `build_limit_field_diff_changes`) | `gl_flat_limits.py`, `policy_normalization.py`, `coi_summary_save.py`, `process_policies_review_form.py`, `history_service.py`, `policy_update_diff_display.py`, `tests/test_policy_update_diff.py`, tests |
| `core/collection_compare.py` (`sig_bool`, `driver_compare_sig`, `driver_record_from_row`, `normalize_driver_record`, `policy_collection_payload`) | `history_service.py`, `policy_factory.py`, `policy_query.py`, `policy_update_diff_display.py`, `process_policies_review_duplicate.py`, `process_policies_review_form.py`, `tests/test_collection_compare.py`, `tests/test_policy_update_diff.py`, `tests/test_policy_update_diff_display.py` |
| `core/application/job_operations.py` | `job_maintenance.py`, `report_jobs.py`, `extraction_jobs.py`, `job_dispatch.py`, `core/platform/runtime.py`, `core/database.py` (`Job`, `JobOutbox`, `Artifact`), `web/routes/database_reports.py`, `web/routes/process_policies.py`, `tests/test_report_jobs.py`, `tests/test_extraction_jobs.py`, `tests/test_job_artifact_migration.py`, `tests/test_job_concurrency.py`, `tests/test_job_maintenance.py`, [`docs/DATABASE.md`](docs/DATABASE.md) |
| `core/application/job_maintenance.py` | `job_operations.py`, `job_dispatch.py`, `artifact_storage.py`, `worker/tasks.py`, `worker/celery_app.py`, `core/platform/runtime.py`, `scripts/soak_job_infra.py`, `tests/test_job_maintenance.py`, [`docs/RUNBOOK_WEB.md`](docs/RUNBOOK_WEB.md) |
| `core/application/report_jobs.py` | `job_operations.py`, `job_maintenance.py`, `database_reports.py`, `artifact_storage.py`, `artifact_storage_fs.py`, `core/platform/runtime.py`, `web/routes/database_reports.py`, `web/settings.py`, `web/templates/pages/database_reports.html`, `web/templates/fragments/database_customer_directory_estimate.html`, `web/templates/fragments/database_full_policy_database_estimate.html`, `web/templates/fragments/database_search_results_estimate.html`, `web/templates/fragments/database_report_job_status.html`, `tests/test_report_jobs.py`, `tests/test_web_database.py` |
| `core/application/extraction_jobs.py` / `extraction_review.py` / `pdf_upload.py` / `malware_scan.py` | `job_operations.py`, `job_dispatch.py`, `artifact_storage.py`, `extraction_runs.py`, `policy_review.py` (`preview` + `save_reviewed` with optional policy scalar / collection overrides), `policy_collection_edits.py`, `core/platform/runtime.py`, `worker/tasks.py`, `web/routes/process_policies.py` (save/skip/draft upsert/discard + override parse), `web/presenters/process_policies.py`, `web/settings.py`, `web/app.py`, `web/static/js/app.js` (dirty-leave + draft autosave + row editors), `core/application/dto/extraction_review.py` (`ReviewDispositionResult`, editable fields/collections, `draft_version`), `tests/test_extraction_jobs.py`, `tests/test_web_process_policies.py`, [`docs/execplans/htmx_jinja_migration.md`](docs/execplans/htmx_jinja_migration.md) |
| `core/application/artifact_storage.py` | `artifact_storage_fs.py`, `artifact_storage_s3.py`, `report_jobs.py`, `extraction_jobs.py`, `pdf_upload.py`, `core/platform/runtime.py`, `web/app.py`, `tests/test_report_jobs.py`, `tests/test_artifact_storage_fs.py`, `tests/test_artifact_storage_s3.py` |
| `core/application/artifact_storage_fs.py` | `artifact_storage.py`, `report_jobs.py`, `core/platform/runtime.py`, `web/app.py`, `web/settings.py`, `tests/test_artifact_storage_fs.py`, `tests/test_report_jobs.py` |
| `core/application/artifact_storage_s3.py` | `artifact_storage.py`, `core/platform/runtime.py`, `web/app.py`, `web/settings.py`, `deploy/docker-compose.yml`, `tests/test_artifact_storage_s3.py` |
| `core/application/job_dispatch.py` | `job_operations.py`, `job_maintenance.py`, `report_jobs.py`, `extraction_jobs.py`, `worker/tasks.py`, `core/platform/runtime.py`, `web/app.py`, `web/routes/database_reports.py`, `web/routes/process_policies.py`, `tests/test_job_dispatch.py`, `tests/test_job_maintenance.py` |
| `worker/celery_app.py` / `worker/tasks.py` | `job_dispatch.py`, `job_maintenance.py`, `core/platform/runtime.py`, `report_jobs.py`, `extraction_jobs.py` (`RoutedJobExecutor`), `tests/test_job_dispatch.py`, `tests/test_job_maintenance.py`, `tests/test_extraction_jobs.py`, [`docs/RUNBOOK_WEB.md`](docs/RUNBOOK_WEB.md) |
| `web/routes/database.py` | `web/presenters/database.py`, `web/templates/pages/database_policies.html`, `web/templates/pages/policy_detail.html`, `web/templates/fragments/policy_*.html`, `core/application/dto/policies.py`, `core/application/policy_collection_edits.py`, `tests/test_web_database.py`, `tests/test_policy_collection_edits.py` |
| `web/routes/database_customers.py` | `web/presenters/database.py`, `web/templates/pages/database_customers.html`, `web/templates/pages/customer_detail.html`, `web/templates/fragments/customer_*.html` (including `customer_identity.html`), `core/application/dto/customers.py`, `core/application/identity_service.py`, `tests/test_web_database.py`, `tests/test_customer_query.py`, [`docs/execplans/customer_identity_web_writes.md`](docs/execplans/customer_identity_web_writes.md) |
| `web/routes/database_reports.py` | `web/presenters/database.py`, `web/templates/pages/database_reports.html`, `web/templates/pages/database_report_job.html`, `web/templates/fragments/database_*.html` (including `database_customer_directory_estimate.html`, `database_full_policy_database_estimate.html`, `database_search_results_estimate.html`, `database_report_job_status.html`), `web/settings.py`, `core/application/dto/reports.py`, `report_jobs.py`, `job_operations.py`, `tests/test_web_database.py`, `tests/test_report_jobs.py` |
| `web/routes/{audit,telemetry,gmail,bitrix}.py` | `web/presenters/{audit,telemetry,gmail,bitrix}.py`, `web/templates/pages/{audit_log,telemetry,bitrix_premiums}.html`, `web/templates/fragments/{audit_results,telemetry_content,gmail_status,bitrix_sync_status,bitrix_preview_criteria,bitrix_preview_results,bitrix_preview_workspace}.html`, `web/app.py`, `core/application/bitrix_preview_store.py`, `tests/test_web_{audit,telemetry,gmail,bitrix}.py` |
| `web/routes/coi.py` | `web/presenters/coi.py`, `web/templates/pages/create_coi.html`, `web/templates/pages/create_coi_job.html`, `web/templates/fragments/create_coi_*.html`, `core/application/coi_query.py`, `core/application/coi_composition.py`, `core/application/dto/coi.py`, `modules/coi/holders.py`, `web/app.py`, `web/routes/shell.py` (nav only), `tests/test_web_coi.py`, `tests/test_web_shell.py`, `tests/test_web_dashboard.py`, [`docs/execplans/htmx_jinja_migration.md`](docs/execplans/htmx_jinja_migration.md) |
| `web/routes/process_policies.py` | `web/presenters/process_policies.py`, `web/templates/pages/process_policies.html`, `web/templates/pages/process_policies_run_detail.html`, `web/templates/pages/process_policies_job.html`, `web/templates/pages/process_policies_review.html`, `web/templates/fragments/process_policies_*.html`, `core/application/extraction_runs.py`, `core/application/extraction_jobs.py` (`save_review_for_job` / `skip_review_for_job` / `upsert_review_draft` / `discard_review_draft` + policy/collection overrides), `core/application/extraction_review.py` (`ALLOWED_REVIEW_POLICY_OVERRIDE_KEYS`, collection override parse), `core/application/policy_collection_edits.py`, `core/application/pdf_upload.py`, `core/application/dto/extraction_runs.py`, `core/application/dto/extraction_review.py` (editable fields / collections / disposition), `core/application/dto/operations.py`, `web/settings.py`, `web/app.py`, `web/static/js/app.js` (multipart CSRF + dirty-leave + draft autosave + row editors), `web/routes/shell.py` (nav only), `tests/test_web_process_policies.py`, `tests/test_extraction_jobs.py` |
| `web/routes/auth.py` / `web/security/google_oidc.py` | `web/middleware/security.py`, `core/application/web_sessions.py`, `core/application/web_auth_attempts.py`, `web/dependencies.py`, `web/security/cookies.py`, `web/templates/pages/login.html`, `web/app.py`, `web/settings.py`, `tests/test_web_auth.py` |
| `core/application/web_sessions.py` / `web_auth_attempts.py` | `web/middleware/security.py`, `web/routes/auth.py`, `web/security/google_oidc.py`, `core/database.py` (`WebSession`, `WebAuthAttempt`), `core/platform/runtime.py`, [`docs/DATABASE.md`](docs/DATABASE.md), `tests/test_web_auth.py` |
| `web/middleware/security.py` | `web/app.py`, `web/routes/auth.py`, `web/security/cookies.py`, `core/application/web_sessions.py`, all `web/routes/*.py` (session/CSRF resolution) |
| `core/application/dto/policies.py` / `dto/customers.py` / `dto/coi.py` / `dto/operations.py` / `dto/reports.py` / `dto/common.py` | `policy_query.py`, `portfolio.py`, `coi_query.py`, `coi_composition.py`, `database_reports.py`, `job_operations.py`, `report_jobs.py`, `web/presenters/database.py`, `web/presenters/dashboard.py`, `web/presenters/coi.py`, `web/routes/database.py`, `web/routes/database_customers.py`, `web/routes/database_reports.py`, `web/routes/coi.py`, `tests/test_web_database.py`, `tests/test_web_coi.py`, `tests/test_customer_query.py`, `tests/test_report_jobs.py` |

**When to update this file:** Add or change blast-radius rows when new cross-module dependencies are discovered. Chronological feature notes belong in [`docs/HANDOFF_2026-06.md`](docs/HANDOFF_2026-06.md) or [`docs/TODO.md`](docs/TODO.md), not here.

---

## Design principles (agent-relevant)

- Personal name is the customer anchor (not business name)
- Document type is classified before policy type
- Customer resolution: confirmed → auto-link, suggested → human review, none → create new
- Field confidence is per-field, not policy-level
- COI/Memorandum extraction includes vehicles/drivers when present; absent fields stay null/empty
- Telemetry: 90-day retention (`app_events`); user audit trail: 365-day default (`audit_events`) — see [`docs/DATABASE.md`](docs/DATABASE.md)

---

## Verification

Before merging or closing work:

1. `pytest tests/ -v --ignore=tests/test_accuracy.py` — all green (includes AST guardrails in `tests/test_architecture_boundaries.py`, `tests/test_application_services.py`, `tests/test_platform_runtime.py`; use project `.venv` on Windows)
2. `streamlit run app.py` — starts without errors
3. Click through main flows: upload/review, COI, database, telemetry, backup export/import
4. If extraction behavior changed: `pytest tests/test_accuracy.py` with `GEMINI_API_KEY` — note pass count; use `ACCURACY_FORCE_REFRESH=1` when re-baselining goldens
5. If extraction run/provenance/noop behavior changed: `pytest tests/test_extraction_runs.py tests/test_extraction_corrections.py tests/test_extracted_field_persistence.py -v`
6. Update linked docs under `docs/` when behavior or schemas change

### Local run (Windows, password-only dev)

When Google OIDC is not configured, `app.py` falls back to `APP_PASSWORD` (see `ensure_google_app_auth()`). Password login grants local admin (`current_app_user_is_admin = True`). Do not commit passwords; use env or local `.streamlit/secrets.toml` (gitignored).

PowerShell (note `$env:NAME`, not `$env.NAME`):

```powershell
cd C:\Users\Lutfy\Projects\coi-app-tni
$env:APP_PASSWORD = "123"
.\.venv\Scripts\python.exe -m streamlit run app.py
```

One-liner:

```powershell
$env:APP_PASSWORD = "123"; .\.venv\Scripts\python.exe -m streamlit run app.py
```

Sign-in screen password: value of `APP_PASSWORD` (local dev default in team secrets: `123`). Also set `GEMINI_API_KEY` for extraction smoke tests.

---

## Maintenance policy

Production-safe fixes for the internal COI app land here. Larger product work starts in the main `InsuranceProject` repository and is ported selectively. Roadmap detail: [`docs/TODO.md`](docs/TODO.md).

---

## # ExecPlans

When writing complex features or significant refactors, use an ExecPlan (as described in `.agent/PLANS.md`) from design to implementation. Keep the active ExecPlan current at every stopping point: update `Progress`, record discoveries in `Surprises & Discoveries`, and document every deviation or change of course and its rationale in `Decision Log`.

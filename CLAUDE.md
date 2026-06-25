# Insurance Document Platform

## Current Implementation Phase

- [x] Phase 1: Schema Foundation
- [x] Phase 2: Auto Cache Versioning
- [x] Phase 3: Document Taxonomy
- [x] Phase 4: COI Summary Extraction
- [x] Phase 5: Variant Tracker
- [x] Phase 6: Field Confidence Scoring
- [x] Phase 7: Premium Sanity Audit
- [x] Phase 8: Customer Resolver
- [x] Phase 9: Policy Relationship Detection
- [x] Phase 10: Endorsement Lightweight Capture
- [x] Phase 11: Carrier Knowledge Base Bidirectional
- [x] Phase 12: Golden Set Infrastructure
- [x] Phase 13: Customer UI
- [x] Phase 14: Related Policies UI
- [ ] Phase 15: Documentation Updates

## Change Blast Radius Map

When changing any of the following, ALSO update the listed downstream files. This table reflects real dependencies discovered during implementation.

| Change This                              | Must Also Update                                                |
|------------------------------------------|------------------------------------------------------------------|
| modules/extraction/schemas.py            | prompts.py, services.py, goldens, docs/PROMPTS.md, ui display    |
| modules/extraction/prompts.py            | goldens (test_accuracy.py), docs/PROMPTS.md                      |
| core/database.py (model add/modify)      | Alembic migration, services.py, ui display, docs/DATABASE.md     |
| core/database.py (relationship change)   | Late imports at file bottom (PolicyHistory pattern)              |
| modules/extraction/pipeline.py and pipeline helpers (`cache_version.py`, `gemini_transport.py`, `extraction_assembly.py`, `extraction_response.py`, `extraction_local_cache.py`, `coverage_registry_minify.py`, `extraction_types.py`) | Backing module exists, grep for refactored locations |
| views/*.py (Streamlit widgets)           | No key collisions, form vs non-form consistency                  |
| core/services.py (save flow)             | Both new-save AND update-save branches                           |
| Policy recency/search behavior            | `core/policy_search.py`, `core/constants.py`, `views/policy_search_ui.py`, `views/coi/policy_picker.py`, `views/create_coi.py`, `views/database_page.py`, `views/dashboard.py`, `tests/test_policy_search*.py`, `docs/DATABASE.md` |
| `core/coverage_persistence.py` / `core/coi_payload.py` / `core/policy_limits.py` | `core/services.py` save flow, `views/process_policies.py`, `views/edit_dialog.py`, `reporting/acord_view.py`, `scripts/migrate_policy_limits_to_coverages.py`, `tests/test_coverage_persistence.py`, `tests/test_policy_limits.py`, `docs/DATABASE.md` |
| modules/coi/holders.py                   | `views/create_coi.py`, `data/coi_holders.json`, `tests/test_coi_holders.py` |
| core/backup_bundle.py / core/db_import.py | `views/settings_backup.py`, `app.py` unified backup section, `tests/test_db_import.py` |
| core/document_taxonomy.py                | prompts.py classification prompt, accuracy_config.py             |
| Customer model fields                    | customer_resolver.py, ui display, services.py save flow          |
| core/audit.py / `AuditEvent` model       | Auth/user actions, policy save/edit paths, extraction UI, COI/Gmail actions, admin audit UI, backup bundle, `tests/test_audit.py`, docs/DATABASE.md |
| `core/coi_draft_operations.py` / `COIEmailOperation` | `core/gmail_service.py`, `views/create_coi.py`, Alembic migration, audit/telemetry metadata, retention controls, tests, docs/DATABASE.md |
| `core/gmail_credentials.py` / `GmailOAuthCredential` | `app.py`, `views/create_coi.py`, Alembic migration, backup sanitization, auth/audit tests, docs/DATABASE.md |

## Cache Version Hash Dependencies

The auto-cache version derives from prompt + schema hash. Files that trigger cache invalidation when modified:
- modules/extraction/prompts.py (any function)
- modules/extraction/schemas.py (any schema dict)

Hash implementation: `modules/extraction/cache_version.py` (imports the above; do not duplicate hash logic elsewhere).

This is INTENTIONAL. Old cache entries become stale and rebuild on next run.

## Architecture Constraints (Do Not Violate)

- Stack: Streamlit + SQLite (PostgreSQL planned) + SQLAlchemy + Gemini 2.5 Flash
- Coverage ontology validation logic must not change
- Existing Alembic migration files are immutable — only add new ones
- One-shot extraction architecture in pipeline.py is preserved
- Token efficiency is a hard constraint, not a nice-to-have
- Extract only what is present; null for absent fields; never invent data

## Verification Standard (Future Phases)

Before merging or closing a phase, run this checklist:

1. Run `pytest tests/ -v --ignore=tests/test_accuracy.py` — must be all green.
2. Run `streamlit run app.py` — must start without errors.
3. Click through main UI flows — must not crash.
4. If accuracy tests are relevant for the change, run with `GEMINI_API_KEY` set — note pass count (e.g. `5/5`).

## Key Design Decisions

- Personal name is always the customer anchor (not business name)
- Document type is classified before policy type
- Variant tracker composite key: fingerprint + document_type + policy_type
- Customer resolution: confirmed = auto-link, suggested = human review, none = create new
- Cache version is auto-derived from prompt+schema hash
- COI/Memorandum extraction includes vehicles/drivers when present; absent fields must stay null/empty
- Field confidence is per-field, not policy-level
- Goldens organized by carrier/document_type with `_meta` routing
- Operational telemetry and the user-attributed audit trail are separate; audit metadata is redacted and retained for 365 days by default

## Active Modules

- Customer
- CustomerEntity
- PolicyRelationship
- PolicyEndorsement
- core/document_taxonomy.py
- core/customer_resolver.py
- modules/extraction/knowledge_base.py
- core/audit.py and views/audit_log.py

## Feature History

- **2026-06 — Persistent progressive Google authorization.** Native 30-day OIDC login, one-time Gmail compose connection, encrypted refresh-token persistence, explicit disconnect, and credential-free downloadable backups.

- **2026-06 — Reliable COI Gmail drafts.** Persisted/resumable operations with strict recipients, idempotent reconciliation, sequential batches, bounded attachment retention, and a two-step bulk review/confirmation flow using durable `prepared` operations.

- **2026-06 — Policy discovery and recency.** Database-backed Create COI search, literal wildcard handling, deterministic recently-modified ordering, `Policy.updated_at` migration/backfill, backward-compatible import upgrades, and shared bounded search via `core/policy_search.py` + `views/policy_search_ui.py`.

- **2026-06 — Coverage persistence consolidation.** Extracted `coverage_persistence` and `coi_payload`; canonical integer limits on `coverages` rows; policy flags derived from coverages; K/M limit shorthand in display and migration script (no Gemini deps).

- **2026-06 — Production user audit logging.** Added Google-user attribution for critical actions, admin audit browsing/export, independent retention, and backup format v2 support.

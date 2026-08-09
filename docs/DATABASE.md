# Database

Mandatory agent constraints: [`AGENTS.md`](../AGENTS.md). Cutover, backfill commands, and recovery: [`OPERATIONS.md`](OPERATIONS.md). Local setup and verification: [`DEVELOPMENT.md`](DEVELOPMENT.md).

This document states durable data invariants. Current schema truth lives in ORM models under `core/models/` and Alembic revisions under `alembic/versions/`; verify migrations and code before relying on prose.

## Datastore roles

Production Streamlit uses SQLite through SQLAlchemy. PostgreSQL is the target shared durable database for Streamlit and FastAPI; production remains on SQLite until documented cutover gates pass. Both presentations must share managed PostgreSQL before a new-web write workflow is cut over.

Existing Alembic migration files are immutable; schema changes require a new migration. `init_db()` remains the compatibility bootstrap for direct SQLite deployments: create missing tables, apply additive legacy column upgrades, and serialize initialization with an exclusive lock. On PostgreSQL, `init_db()` never creates tables: it requires the database to be stamped at the sole repository Alembic head and tells the operator to run `python -m alembic upgrade head` otherwise.

Application callers obtain sessions through `get_db_engine()` / `AppRuntime.session_scope()`; this boundary does not change schema history.

## Authoritative data concepts

**Policy recency and search.** `policies.created_at` records first creation; `updated_at` records latest successful mutation. Default lists order by recency. Policy-number, insured-name, vehicle-VIN, Additional Interest name, and Additional Interest type lookup is case-insensitive with literal wildcard handling via `PolicyService.search_policies()` / `PolicyQueryService`. VIN and Additional Interest matching use relationship existence filters so multi-match policies are not duplicated. Additional Interest addresses are not searchable.

**Display status.** Lifecycle display (`Active`, `Future`, `Expired`, inactive values) is derived by application logic and does not mutate stored rows unless an explicit lifecycle action occurs.

**COI-generated additional interests.** Previewing a COI does not mutate the policy. The holder is recorded through `COIWorkflowService.record_generated_interest()` only after an explicit PDF/ZIP download or Gmail draft request. Persistence is append-only, deduped by the normalized `(name, address, interest_type)` signature from `core/collection_compare.py`, updates policy recency, records a `COI_Generation` / `COI_INTEREST_ADDED` history delta, and emits a redacted `coi.additional_interest_recorded` audit event (no holder names, addresses, recipients, policy numbers, or PDF bytes). No migration is required.

**Additional Interests report.** The database reports menu can export one row per policy–interest relationship with optional name/type filters (`DatabaseReportService.build_additional_interests_report`). Export audit metadata records scope, format, and `additional_interest_count` only.

**Canonical coverage storage.** Policy-level string limit columns were removed. Canonical limit amounts live as integers on `coverages` rows; non-numeric descriptors (e.g. Med Pay **Included**) use `coverages.limit_descriptor`. UI and COI format at display time via `core/policy_limits.py`. Extraction assembly derives flat `policy.*` display from `coverages[]` when present so review JSON matches persistence output.

**NAIC.** `policies.naic_number` stores a normalized 5-digit carrier code resolved before persistence through `utils/naic_utils.normalize_policy_naic_fields()`. Legacy rows may require the documented NAIC backfill gate before PostgreSQL promotion.

**Premium dual storage.** Display premium (`policies.premium`, `premium_source`) is authoritative and may be protected from CRM overwrite. Bitrix sync caches latest CRM premium separately with append-only snapshot history; priority rules live in `core/premium_metadata.py`.

## Lifecycle semantics

Application documents are bound evidence and save as Active policies, same as declaration pages. Quotes remain non-extractable.

Enterprise identity bridges legacy `customers` to normalized `parties`, `accounts`, and role tables. Policy master/term tables model stable identity and effective windows across renewals. New saves dual-write through application services; legacy rows require documented backfill before promotion gates.

Personal name is the customer anchor. Optimistic concurrency on web writes uses `policies.version` and `customers.version` on the migration branch.

### Servicing-customer assignment

`Customer` remains the compatibility model for a servicing person/contact; it is not the commercial named insured. Commercial named-insured identity is an organization `Party` related to a commercial `Account`. Names and other document facts may produce bounded suggestions, but only an operator-selected durable ID or an explicit create action may establish identity.

The Needs customer assignment queue is intentionally scoped to policies with `Policy.customer_id IS NULL`. Other legacy party/account inconsistencies do not enter this mutation workflow. Operators resolve a queued policy through `GET/POST /database/needs-customer-assignment/{policy_id}` by selecting an existing person, creating a person with explicit first/last names, retaining/selecting a commercial account, or explicitly creating a separate account.

`AccountAssignmentDecision` records the tenant-scoped, idempotent decision. Decision, servicing role, policy version, and redacted audit writes share one Unit of Work. Assignment-only changes on an exact duplicate do not create `Document`, `ExtractedField`, `PolicyHistory`, or extraction-provenance rows.

`scripts/backfill_party_account_from_customers.py` is a read-only diagnostic despite its compatibility filename. It emits deterministic counts and durable row IDs only; `--apply` and `backfill_party_accounts(..., apply=True)` are rejected. It must never output names, policy numbers, contacts, VINs, or addresses, and it never repairs or merges records.

## Provenance and audit boundaries

**Document-core metadata.** M03 adds `pipeline_component_runs`, `document_pages`, and `document_regions` as provider-neutral metadata only. Tenant and document lineage is enforced by composite `RESTRICT` foreign keys; pages/regions contain geometry and quality metadata but no text or raw provider payload. Downgrade drops only the new tables and index, retaining parent tenant uniqueness. M07R-B (`q3r4s5t6u7v8`) makes `document_pages.component_run_id` NOT NULL and replaces page uniqueness with `(tenant_id, document_id, component_run_id, page_number)` so multiple processor runs can coexist. M07R-C (`r4s5t6u7v8w9`) adds nullable `entity_type` / `entity_key` / `ordinal` on `extraction_candidates` plus index `ix_extraction_candidates_document_field_entity` (no uniqueness; no backfill).

**Candidate and evidence metadata.** M05 adds `extraction_candidates` and `extraction_candidate_evidence` as dormant, provider-neutral candidate/evidence storage, plus seven nullable resolution-metadata columns on `extracted_fields` (`selected_candidate_id`, `resolution_method`, `resolver_name`, `resolver_version`, `system_confidence`, `review_required`, `reason_codes_json`). M07R-D adds required `extracted_fields.tenant_id`, backfilled from `documents.tenant_id`, and `uq_extracted_fields_tenant_id` on `(tenant_id, id)`. Its `fk_extracted_fields_selected_candidate` is a three-column `RESTRICT` foreign key from `(tenant_id, document_id, selected_candidate_id)` to `(tenant_id, document_id, id)` on `extraction_candidates`; the old M05 D7 plain foreign key and M05 R2 application-only tenant-consistency deferral are superseded for this link. Candidate lineage uses composite `RESTRICT` foreign keys through `pipeline_component_runs` via `component_run_id`; evidence links candidates to `document_regions` without text or snippet columns. No runtime writer selects or writes resolution metadata: `selected_candidate_id` remains NULL until the separately approved M08d write slice. Downgrade drops the M07R-D additions and restores the M05 plain foreign key before any later M05 downgrade.

**Audit events** (`audit_events`) are append-only, user-attributed records of critical actions—separate from operational telemetry and detailed policy diffs in `policy_history`. Metadata must never contain OAuth credentials, API keys, email bodies, complete policy payloads, policy numbers, VINs, driver license numbers, or raw edit values. Policy edits store changed field names only; detailed values remain in `policy_history`.

**Extraction runs** (`extraction_runs`) record each PDF attempt: SHA-256, contract identity, token/cost/latency, outcome, and nullable document/policy links—not raw PDF bytes or model response text.

**Documents and extracted fields.** `documents` identify source PDFs; `extracted_fields` retain raw and saved values, correction flags, producing run, and bounded page evidence. Exact no-op re-extraction links the existing `ExtractionRun` only—no new `PolicyHistory`, `Document`, or `ExtractedField` row—and emits idempotent `extraction.noop_matched` audit/telemetry without customer or policy content.

**Telemetry** (`app_events`, `api_usage`) uses a shorter default retention window than audit; retention is configurable—see current settings, not this document.

**Gmail and secrets.** Gmail OAuth refresh tokens are encrypted and excluded from portable backups. COI Gmail draft operations store durable provider state without recipients, bodies, OAuth data, or PDF bytes in audit/telemetry.

## Import safety

The Settings merge importer remains a compatibility workflow for SQLite and runs additive upgrades only on its temporary uploaded copy. It is not the PostgreSQL cutover tool.

One-time PostgreSQL conversion uses `scripts/migrate_sqlite_to_postgres.py`. It reads a version-2 unified bundle or raw SQLite through an immutable temporary copy, verifies SHA-256 and SQLite integrity, requires an empty Alembic-current target, preserves source IDs, and records every source row in `data_migration_runs` / `data_migration_row_maps`. Names never merge identities. A clearly personal legacy Customer receives a unique person Party and Account; ambiguous or organization-shaped Customer links become `Policy.customer_id IS NULL` assignment work. Commercial policies receive separate named-insured accounts when source facts permit it.

Credentials, OAuth state, sessions, authentication attempts, nonterminal jobs/outbox rows, artifact bytes, and obsolete mutation receipts are excluded from the active target and counted in the ID-only report. Terminal job history is retained; its artifact metadata is marked expired with a non-routable legacy storage key so unavailable source bytes cannot be served or deleted from the active artifact store. Legacy overflow GVW values are normalized with `parse_gvw_pounds`; the unchanged source remains the forensic record. COI holder data is copied to the ignored path configured by `COI_HOLDERS_PATH`.

## Durable jobs and artifacts (migration branch)

Generic job schema (`jobs`, `job_outbox`, `artifacts`) holds authoritative operation state, transactional outbox envelopes, and private artifact metadata. Workers must claim jobs safely under at-least-once delivery. Artifact bytes use environment-selected storage adapters; browser routes authorize before streaming.

Web session and authentication state tables (`web_sessions`, `web_auth_attempts`, extended `oauth_states`) support server-side sessions bound to OIDC and Gmail OAuth flows.

## PostgreSQL promotion gates

Do not promote production PostgreSQL or cut over write workflows until:

1. Legacy coverage, vehicle, NAIC, and enterprise backfill gates are finished and verified on production data copies.
2. A rehearsed SQLite export/import, row-count and referential-integrity verification, application smoke tests, backup/restore rehearsal, and explicit rollback decision point have passed.

The local-beta converter and strict reconciler satisfy the implementation portion of this gate. Promotion still requires a rehearsal of the newest authoritative bundle, manual sample review, hosted recovery evidence, and the documented soak.

Executable cutover, rollback, migration script order, and Alembic stamping procedures belong in [`OPERATIONS.md`](OPERATIONS.md) and completed ExecPlans—not here.

## Evidence

| Concern | Authority |
|---------|-----------|
| ORM models | `core/models/` |
| Migrations | `alembic/versions/` |
| Coverage persistence | `core/coverage_persistence.py`, `core/coverage_normalization.py` |
| COI payload limits | `core/coi_payload.py`, `core/policy_limits.py` |
| COI-generated interests | `core/application/coi_workflow.py` (`record_generated_interest`) |
| Additional Interests report | `core/application/database_reports.py`, `utils/exporter.py` |
| Identity and lifecycle | `core/application/identity_service.py`, `core/application/policy_persistence.py`, `core/application/policy_lifecycle.py` |
| Identity diagnostics | `scripts/backfill_party_account_from_customers.py` (read-only) |
| Other backfill scripts | `scripts/backfill_*.py`, `scripts/migrate_*.py` |

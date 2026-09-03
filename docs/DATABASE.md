# Database

Mandatory agent constraints: [`AGENTS.md`](../AGENTS.md). Cutover, backfill commands, and recovery: [`OPERATIONS.md`](OPERATIONS.md). Local setup and verification: [`DEVELOPMENT.md`](DEVELOPMENT.md).

This document states durable data invariants. Current schema truth lives in ORM models under `core/models/` and Alembic revisions under `alembic/versions/`; verify migrations and code before relying on prose.

## Datastore roles

Production Streamlit uses SQLite through SQLAlchemy. PostgreSQL is the target shared durable database for Streamlit and FastAPI; production remains on SQLite until documented cutover gates pass. Both presentations must share managed PostgreSQL before a new-web write workflow is cut over.

Existing Alembic migration files are immutable; schema changes require a new migration. `init_db()` remains the compatibility bootstrap for direct SQLite deployments: create missing tables, apply additive legacy column upgrades, and serialize initialization with an exclusive lock. On PostgreSQL, `init_db()` never creates tables: it requires the database to be stamped at the sole repository Alembic head and tells the operator to run `python -m alembic upgrade head` otherwise.

Application callers obtain sessions through `get_db_engine()` / `AppRuntime.session_scope()`; this boundary does not change schema history.

## Persistence authority

Present-state operational persistence is mutable `Policy` plus retained legacy `PolicyHistory` / `PolicyTransaction` tables. Revision-authoritative history diffs use immutable `PolicyRevision` / `PolicyRevisionChange` rows; `PolicyHistory` is read only for terms with zero revisions. Canonical v1 content-changing writes append a matching `PolicyRevision` and do not add legacy canonical-history or canonical-state transaction rows.

A versioned `CanonicalPolicyDraft` / `CanonicalPolicySnapshot` contract exists in `core/canonical_policy.py` for source-neutral in-memory comparison and writer input. Milestone 15 routes all canonical v1 content-changing writes through `CanonicalPolicyWriter` (`PolicyReviewService.save_reviewed`, direct and batch extraction, manual create/update, Bitrix premium sync, and COI-generated additional interests). The seam mutates the current `Policy` projection through `PolicyPersistenceService._persist_canonical_projection`, then appends a matching `PolicyRevision` in the same transaction after an explicit child-collection equivalence check. It is a global canonical write cutover; `PolicyQueryService.list_policy_history()` now reads `PolicyRevision` for terms that have revisions and falls back to `PolicyHistory` only for zero-revision terms. Exact no-op and identity-only reviewed saves, endorsement summaries, and policy-relationship linking remain revision-free.

Milestone 14 adds `PolicyDraftApplicationService` (`core/application/policy_drafts.py`) as the source-neutral `ApplyPolicyDraft` boundary. The reviewed content-changing save path now builds a `CanonicalPolicyDraft` and routes the canonical projection through this service. The reviewed extraction payload is treated as an explicitly allowlisted operational sidecar: it may carry classification, confidence, provenance, review context, and the raw `policy_number` formatting exception, but it cannot override canonical scalar facts, child collections, or product extensions. Canonical draft content is authoritative; `CanonicalPolicyWriter` still coordinates the current `Policy` projection and `PolicyRevision` in the caller's transaction and never commits or rolls back itself. No schema or Alembic change was required.

The immutable `policy_revisions` table now exists through Alembic migration `o0p1q2r3s4t5_add_policy_revisions.py` (Milestone 3), together with a minimal tenant-scoped create/read service (`PolicyRevisionService`) that derives deterministic revision numbers, validates same-term predecessors, rejects canonical no-ops (matching snapshot schema version plus equal canonical bytes), and takes actor attribution only from its trusted service actor. Milestone 4 (`p1q2r3s4t5u6_add_revision_provenance.py`) extends newly created revisions with bounded provenance while leaving existing rows untouched:

- `policy_revision_changes` stores exactly one bounded predecessor-change row per revision (revision 1 records a null predecessor). Both endpoints are composite foreign keys into `(tenant_id, policy_term_id, policy_revisions.id)`, so a change row can never cross tenants or terms; predecessor deletion is restricted and target-revision deletion cascades. Stored metadata is derived in-service from canonical content comparison: sorted deduplicated field paths (scalar sections recurse to `section.field`; collections and `product_extensions` stay atomic; `$` marks an initial revision, `$schema_version` a schema-only move), capped at 128 paths of at most 255 characters each (rejected, never truncated), plus a fixed non-sensitive summary `{initial, changed_path_count}`. Changed values are never stored.
- Nullable `policy_revisions.source_document_id` / `source_extraction_run_id` plus one row in the deliberately narrow `document_links` table (revision-source links only) record validated source provenance. Source references resolve only through existing tenant-scoped `documents` / `extraction_runs` rows via composite `(tenant_id, id)` foreign keys; missing and cross-tenant references are indistinguishable from absent, the document must belong to the target policy term (service-enforced — the database cannot prove term membership), a declared document must agree with the referenced run's document, any declared `source_document_sha256` must match both stored hashes, and a linked run and document must agree on their stored hashes even when no hash is declared. Referenced documents/runs cannot be deleted while a revision points at them (`ON DELETE RESTRICT`). Sources without durable identifiers remain supported.
- Existing pre-M4 revisions keep reading correctly with empty provenance metadata. No backfill is performed or planned as part of M4.

Milestone 5 adds a deliberately narrow, all-or-nothing backfill from the current `Policy` projection into `PolicyRevision #1` (`core/application/policy_revision_backfill.py`, CLI `scripts/backfill_policy_revisions.py`). It is an explicitly invoked representation migration, not production write authority: it never modifies existing `Policy` / child rows, never infers or defaults tenant (the term tenant must be positive and equal the master tenant), requires exactly one policy per policy term, and builds snapshots only through `snapshot_from_policy_projection` with import provenance `policy-projection-backfill/v1`, change kind `backfill`, no actor/document/run/correlation/occurred-at metadata, and null `effective_at`. The CLI binds an explicit target URL, defaults to dry-run, requires `--apply` to write, and prints aggregate counts only. Preflight validates every policy before any write; apply then reconciles under one transaction with deterministically ordered per-term locks: zero existing revisions creates revision #1 through `PolicyRevisionService`, exactly one full Milestone 5 match (identity, schema version, canonical bytes, hash, source fields, one initial change row with `["$"]` and `{initial: true, changed_path_count: 1}`, zero document links; recorded time ignored) is skipped without writing, and any other state aborts and rolls back everything with no retry. A canonical no-op rejection alone is never treated as rerun success.

The reviewed content-changing save path now calls `PolicyRevisionService` through `CanonicalPolicyWriter` inside the existing commit/UoW boundary. Writer and revision service never commit or roll back; any post-mutation projection, equivalence, provenance, or revision failure raises so the caller rolls back projection, history, provenance, extracted fields, documents, transactions, audit/telemetry, revisions, changes, and links together. The reviewed-save boundary does not persist failure AppEvent/AuditEvent rows after that rollback, and a conflicting `create_new` reviewed save leaves those tables unchanged. Updates require an existing latest revision that canonically equals the pre-write projection (Milestone 5 baseline or a prior writer revision). Missing or divergent history fails before mutation; the writer does not manufacture a baseline. Issuance requires a locked term with no policy and no revision so a reviewed create is always revision `#1`. Tenant is never inferred: term, master, draft, and every linked account (`Policy.account_id` and `PolicyMaster.account_id`), document, and extraction-run tenant must be positive and equal, the policy must be the only row on the locked term, and a reused document with a null `policy_term_id` may be completed to that term in the same transaction. The projection seam returns the exact persisted or reused document; declared extraction-run and document-hash provenance is preserved fail-closed so `PolicyRevisionService` raises on disagreement instead of dropping the run or substituting another document's hash. Existing `policies` and child tables remain the current operational projection. Schema changes continue to land only through new Alembic migrations. Legacy SQLite deployments receive the new nullable columns and unique indexes additively through `init_db()`; composite foreign keys on an existing `policy_revisions` table require `alembic upgrade head`. Such partially initialized schemas are never stamped as current head — `schema_matches_head()` verifies the source foreign keys and check constraint — and `alembic upgrade head` completes them to full parity instead of skipping them. The migration's batch rewrite of a populated `policy_revisions` table temporarily lifts SQLite foreign-key enforcement (via an autocommit block, since the pragma is ignored inside a transaction) and verifies integrity with `PRAGMA foreign_key_check` once enforcement is restored.

Until that cutover:

- a canonical no-op re-extraction still creates no new `PolicyHistory`, `Document`, or `ExtractedField` row
- extraction provenance remains on `ExtractionRun`, `Document`, and `ExtractedField`
- related policy, collection, history, provenance, and audit writes succeed or fail together
- renewal continues to use `PolicyMaster` / `PolicyTerm` effective windows
- tenant isolation remains required on every tenant-owned relationship
- existing Alembic files stay immutable

Production Streamlit remains on SQLite until documented PostgreSQL cutover gates pass. Those datastore roles do not change in Milestone 0.

## Authoritative data concepts

**Policy recency and search.** `policies.created_at` records first creation; `updated_at` records latest successful mutation. Default lists order by recency. Policy-number, insured-name, vehicle-VIN, Additional Interest name, and Additional Interest type lookup is case-insensitive with literal wildcard handling via `PolicyService.search_policies()` / `PolicyQueryService`. VIN and Additional Interest matching use relationship existence filters so multi-match policies are not duplicated. Additional Interest addresses are not searchable.

**Display status.** Lifecycle display (`Active`, `Future`, `Expired`, inactive values) is derived by application logic and does not mutate stored rows unless an explicit lifecycle action occurs.

**COI-generated additional interests.** Previewing a COI does not mutate the policy. The holder is recorded through `COIWorkflowService.record_generated_interest()` only after an explicit PDF/ZIP download or Gmail draft request. Persistence is append-only, deduped by the normalized `(name, address, interest_type)` signature from `core/collection_compare.py`, updates policy recency, and records a `coi_interest_added` `PolicyRevision`; a legacy term without its deployment-time M5 baseline fails closed. Each delivery also appends a `document_issuances` row (`document_kind=certificate_of_insurance`) so print/email counts are not collapsed by that dedupe. Streamlit-era `coi_issuances` rows import into `document_issuances` via the converter or `scripts/import_document_issuances.py`; missing additional-interest FKs are stored as null holder snapshots, not dropped. The flow emits a redacted `coi.additional_interest_recorded` audit event (no holder names, addresses, recipients, policy numbers, or PDF bytes).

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

**Audit events** (`audit_events`) are append-only, user-attributed records of critical actions—separate from operational telemetry and detailed policy diffs in `policy_history`. Metadata must never contain OAuth credentials, API keys, email bodies, complete policy payloads, policy numbers, VINs, driver license numbers, or raw edit values. Policy edits store changed field names only; detailed values remain in `policy_revisions` for revision-backed terms and in `policy_history` for operational/legacy timeline events.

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

## Milestone 15: revision-backed history

`PolicyRevision` is the sole canonical v1 write-path history authority for terms that have one or more revisions. `PolicyHistory` and `PolicyTransaction` are retained for compatibility. `PolicyQueryService.list_policy_history()` merges legacy operational `PolicyHistory` events with non-baseline revisions when both exist (hiding synthetic M5 `import`/`backfill` rows), falls back to revision-only history when legacy rows are absent, and uses legacy rows alone for terms with zero revisions.

Canonical content mutations (reviewed extraction create/update, direct and batch extraction, manual create and collection edits, Bitrix premium sync, and COI-generated additional interests) create exactly one `PolicyRevision` and one `PolicyRevisionChange` in the caller's transaction. The projection callback mutates the current `Policy` / child rows without adding legacy canonical history and without adding canonical-state `PolicyTransaction` rows. Legacy policies that already have a `PolicyTerm` but no `PolicyRevision` fail closed on canonical content updates until the explicit M5 backfill has populated baselines for all existing terms. Non-canonical operational events, metadata changes, deletion state, endorsement summaries, policy relationships, and replacement lifecycle flags continue to use existing tables.

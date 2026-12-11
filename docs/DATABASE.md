# Database

This document describes the database behavior currently implemented by the FastAPI application. The runtime schema is defined by the SQLAlchemy models in [`core/database.py`](../core/database.py) and [`core/history_model.py`](../core/history_model.py), and by the revisions in [`alembic/versions/`](../alembic/versions/).

## Runtime database setup

When `DATABASE_URL` points to PostgreSQL, `init_db()` connects to that database and verifies that it is at the repository's single Alembic head, currently `b9c0d1e2f3a4`. It does not create or alter PostgreSQL tables. Initialize or update a PostgreSQL database with:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

When `DATABASE_URL` is absent, local development uses SQLite. SQLite is only for temporary local development and feature testing. `init_db()` creates the SQLAlchemy metadata and applies additive compatibility upgrades to legacy SQLite files. SQLite schema bootstrap is serialized with an exclusive lock. SQLite compatibility does not replace the Alembic history used by PostgreSQL.

Application code obtains sessions through `get_db_engine()` and the application runtime/session services. Provider calls and other external work must stay outside open database transactions; the caller owns commit and rollback boundaries.

Existing Alembic revisions are immutable. Every PostgreSQL schema change requires a new revision, followed by verification from the previous head to the new head and on a clean database where the change warrants it.

## Data model

The current ORM metadata contains 61 tables, including the late-loaded `policy_history` model and optional assistant/Bitrix bot tables. The principal groups are:

- Identity and access: `app_users`, `web_sessions`, `web_auth_attempts`, `oauth_states`, `gmail_oauth_credentials`, `customers`, `customer_entities`, `parties`, `party_aliases`, `accounts`, `account_party_roles`, `account_assignment_decisions`, `external_references`, and `party_contact_points`.
- Policy identity and operations: `policy_masters`, `policy_terms`, `policies`, `policy_history`, `policy_links`, `policy_relationships`, `policy_transactions`, `policy_endorsements`, `policy_cancellation_events`, `vehicles`, `drivers`, `coverages`, `additional_interests`, and `coi_holders`.
- Source and extraction evidence: `documents`, `extracted_fields`, `extraction_runs`, `policy_revisions`, `policy_revision_changes`, and `document_links`.
- Delivery, notifications, and integrations: `document_issuances`, `document_fingerprints`, `letter_previews`, `notifications`, `integration_sync_runs`, `external_premium_snapshots`, `coi_email_operations`, `bitrix_deal_index`, `bitrix_bot_links`, `bitrix_bot_conversations`, `bitrix_bot_inbox`, and `bitrix_bot_state`.
- Jobs, artifacts, audit, and telemetry: `jobs`, `job_outbox`, `artifacts`, `audit_events`, `app_events`, `api_usage`, `data_migration_runs`, and `data_migration_row_maps`.
- In-app assistant: `agent_sessions`, `agent_runs`, `agent_messages`, `agent_tool_calls`, `agent_actions`, `agent_budgets`, and `agent_skills`.

Migration `b9c0d1e2f3a4` (Phase 1 DB hygiene) completes tenant-scoping, indexing, and multi-term schema readiness:

- Drops the legacy global `UNIQUE(policy_number)` constraint on `policies` so renewals keeping the same policy number across `PolicyTerm` rows, NTL/Bobtail group enrollment certificates sharing a master policy, and multi-tenant isolation all work without collision.
- Adds `policies.policy_number_normalized` (backfilled deterministically via uppercase alphanumeric stripping) with composite `(tenant_id, policy_number_normalized)` and single-column lookup indexes.
- Enforces 1:1 operational projection per term with partial unique index `uq_policies_policy_term_id` (`WHERE policy_term_id IS NOT NULL`) and term sequence uniqueness with `uq_policy_terms_master_sequence` on `policy_terms(policy_master_id, term_sequence)`.
- Adds `tenant_id` (`INTEGER NOT NULL DEFAULT 1`) and tenant-scoped indexes to `policies`, `vehicles`, `drivers`, `coverages`, `additional_interests`, `customers`, `customer_entities`, `policy_endorsements`, `policy_relationships`, and `policy_history`.
- Adds all missing foreign-key and search indexes across policy, child, document, and party/account relationship tables.
- Adds nullable `master_policy_number` and `certificate_number` columns (with `(tenant_id, master_policy_number, certificate_number)` indexes) on both `policy_terms` and `policies`, widens `policy_terms.written_premium_cents` and `policy_transactions.premium_delta_cents` to `BIGINT`, and stores `policy_revisions.canonical_snapshot` as `JSONB` on PostgreSQL (`JSON` on SQLite).

Newer application services validate tenant ownership explicitly, and tenant-scoped composite foreign keys protect revision provenance. Do not infer tenant identity from a default in a caller; pass and validate it at the application boundary.

`PolicyMaster` identifies the long-lived policy, and `PolicyTerm` identifies an effective period such as a renewal. The mutable `Policy` row and its child rows are the current operational projection. `PolicyRevision` stores immutable canonical snapshots for revision-backed terms. `PolicyHistory` and `PolicyTransaction` remain for compatibility and operational events.

## Canonical policy writes and history

Source-neutral `CanonicalPolicyDraft` and `CanonicalPolicySnapshot` contracts live under [`core/canonical_policy/`](../core/canonical_policy/). The tenant-free content types they carry (`CanonicalPolicyContent` and its parts) live in [`policyextract/model/`](../policyextract/model/); `core.canonical_policy` re-exports them. `ApplyPolicyDraft` and `CanonicalPolicyWriter` coordinate a projection write and its immutable revision within the caller's transaction. The writer does not commit or roll back.

Content-changing reviewed extraction, manual policy writes, batch extraction, collection edits, Bitrix premium updates, and COI-generated additional interests use this canonical write boundary. A successful content change appends one `PolicyRevision` and one `PolicyRevisionChange`. A canonical no-op does not create a revision. Metadata-only operations, policy relationships, endorsement summaries, deletion state, and other operational events continue to use their existing tables.

Revision creation is tenant-scoped and serialized per term. Revision numbers are deterministic and unique for `(tenant_id, policy_term_id)`. The latest revision must match the current projection before an update; the writer fails closed when a baseline is missing or divergent rather than manufacturing one. A new term must have no policy or revision before a reviewed create can become revision 1.

Each `PolicyRevisionChange` stores bounded changed field paths and a non-sensitive summary. It never stores changed values. `DocumentLink` and the optional source document/run fields record validated source provenance. Composite foreign keys and service checks require the source rows to belong to the same tenant; referenced documents and extraction runs cannot be deleted while a revision points to them.

The explicit projection-to-revision backfill service in [`core/application/policy_revision_backfill.py`](../core/application/policy_revision_backfill.py) is a representation migration for legacy terms. It is dry-run by default, requires `--apply` to write, validates all rows before writing, and reports aggregate counts. It does not mutate the existing policy projection. Use the corresponding operational runbook before running it against a real database.

`PolicyQueryService.list_policy_history()` reads revision-backed history for terms with revisions and retains the compatibility history path for terms that do not have one. This lets older rows remain readable while new canonical content changes use immutable revisions.

## Policy and identity behavior

Policy search is case-insensitive for policy number, insured name, VIN, additional-interest name, and additional-interest type, with literal wildcard handling. Relationship filters avoid duplicate policies when several children match. Additional-interest addresses are not a search field.

Policy lifecycle display is derived by application logic. A lifecycle action is required to mutate stored lifecycle fields. Quotes are not persisted as extracted policies. Application and declaration documents can create active policy records through the review workflow.

`Customer` remains the compatibility model for a servicing person/contact. Commercial named-insured identity uses an organization `Party` linked to an `Account`. The customer-assignment queue is intentionally limited to policies whose `customer_id` is null. An operator must select an existing durable identity or explicitly create one; names from documents are suggestions only.

Coverage limit amounts are stored as integers on `coverages`. Non-numeric values use `coverages.limit_descriptor`; display formatting is handled by [`policyextract/ontology/display.py`](../policyextract/ontology/display.py) and [`policyextract/ontology/limits.py`](../policyextract/ontology/limits.py); [`core/policy_limits.py`](../core/policy_limits.py) keeps the ORM-facing helpers. Policy-level string limit columns are no longer part of the active model.

The display premium on `policies` is kept separately from Bitrix's latest snapshot. Bitrix synchronization records `integration_sync_runs` and `external_premium_snapshots`; the precedence and protection rules are implemented in [`core/premium_metadata.py`](../core/premium_metadata.py).

Previewing a certificate does not mutate a policy. A generated additional interest is persisted only after an explicit PDF/ZIP download or Gmail draft request. Interests are deduplicated by normalized name, address, and type. Each delivered certificate receives its own append-only `document_issuances` row.

## Evidence, audit, and retention

`documents` identify uploaded PDFs and their storage metadata. `extracted_fields` retain extracted and normalized field values, correction state, producing run, and bounded evidence. `extraction_runs` retain a SHA-256, contract/model identity, routing and outcome data, token/cost/latency totals, bounded steps, and optional saved entity links. They do not retain raw provider responses or PDF bytes.

Audit events are append-only, user-attributed records of critical actions. Telemetry and API usage are operational records. Audit metadata, telemetry, logs, and error details must not contain raw policy documents, provider responses, policy numbers, VINs, names, addresses, OAuth credentials, API keys, or raw edit values.

`letter_previews` (migration `z1a2b3c4d5e6`) records each generated cancellation request or Statement of No Loss PDF: who generated it, the policy and insured name it was built from, and when it expires (one hour). The bytes live in the artifact store under the row's `storage_key`. Preview and download routes resolve the row by its UUID, refuse other people's previews and expired ones, take the issuance details from the row rather than the URL, and record at most one document issuance per preview. The scheduled cleanup task deletes expired rows and their bytes.

`external_references` and `party_contact_points` (migration `a2b3c4d5e6f7`) hold contact data imported from outside systems. An external reference maps one outside record (for example Bitrix contact 123) to exactly one local party or account; the pair `(tenant_id, source_system, external_type, external_id)` is unique, and composite foreign keys to `parties (tenant_id, id)` and `accounts (tenant_id, id)` keep both sides in one tenant. A contact point is one phone number or email address of a party with a label, a primary flag, and the `source` that supplied it. Each source manages only its own rows: at most one active row per party, kind, normalized value, and source, and at most one active primary per party and kind. Ending a row sets `ended_at` instead of deleting it.

`policy_cancellation_events` and `notifications` (migration `b3c4d5e6f7a8`). A cancellation event is one append-only step in a policy's cancellation lifecycle: `canceled` (who canceled, `insured` or `carrier`, a reason code, an effective date), `reinstated` (an effective date), or `pending_dismissed` (a pending cancellation letter that will not lead to a cancellation). Every event needs a non-empty comment, records its `source` (`manual` or `bitrix`) and actor, and is unique per tenant and idempotency key. The latest `canceled` or `reinstated` event is the policy's current state and is mirrored onto `policies.policy_status` and a transaction on the policy term. A notification is one in-app message for one recipient, unique per recipient and dedupe key, unread while `read_at` is null; its link is always a local path. The same migration adds `app_users.bitrix_user_id` (unique when set; the Bitrix user a staff member is, matched by email) and `policies.bitrix_sales_manager_id` (the deal's Bitrix sales manager) so notifications can reach the sales manager without calling Bitrix.

`bitrix_deal_index` (migration `c4d5e6f7a8b9`) lists every eligible Bitrix deal (a sold-stage deal with a policy number) with its normalized policy number, stage, and Bitrix modified time. Since `d5e6f7a8b9c0` it also keeps the raw text of the deal's policy number field (which may include a staff note) and `number_issue`: `note` when a note after the number was ignored, `unreadable` when the field could not be read safely (two numbers, words first); unreadable deals have no number and never match. Bitrix → Premiums lists both for fixing in Bitrix. The nightly full sync rebuilds it from its complete listing; the hourly changed-only sync upserts changed eligible deals and removes deals that left the eligible stages. A changed-only sync links a deal to a policy only when this index shows it is the only eligible deal with that number, the same rule the full sync applies to its complete listing. It holds no other customer data.

Assistant tables (`agent_sessions`, `agent_runs`, `agent_messages`, `agent_tool_calls`, `agent_actions`, `agent_budgets`, `agent_skills`) hold private conversations, run leases and usage, safe tool-call metadata, pending proposals and agency skills. They never hold business truth; confirmed actions write through the normal services. Retention is described in [`IN_APP_AGENT.md`](IN_APP_AGENT.md).

Jobs are durable records claimed under an expiring lease. `job_outbox` provides transactional delivery records, and `artifacts` stores private artifact metadata while bytes remain behind the configured storage adapter. Browser routes authorize before serving an artifact. Gmail refresh tokens are stored encrypted with `GMAIL_TOKEN_ENCRYPTION_KEY`; a database dump includes them, and only the same key can decrypt them.

## Imports and migration safety

There is no backup import or restore in the application. The one-time SQLite-to-PostgreSQL import finished in September 2026 and its converter was removed; `data_migration_runs` and `data_migration_row_maps` keep the row-level lineage of that import.

Cutover, backup/restore, migration ordering, and recovery procedures belong in [`OPERATIONS.md`](OPERATIONS.md). Local installation and test commands belong in [`DEVELOPMENT.md`](DEVELOPMENT.md).

## Source of truth

| Concern | Authority |
| --- | --- |
| ORM tables and relationships | [`core/database.py`](../core/database.py), [`core/history_model.py`](../core/history_model.py) |
| PostgreSQL schema version check | [`core/postgres_schema.py`](../core/postgres_schema.py) |
| Alembic history | [`alembic/versions/`](../alembic/versions/) |
| Canonical projection and revision writes | [`core/application/policy_drafts.py`](../core/application/policy_drafts.py), [`core/application/canonical_policy_writer.py`](../core/application/canonical_policy_writer.py), [`core/application/policy_revisions.py`](../core/application/policy_revisions.py) |
| Coverage persistence and formatting | [`core/coverage_persistence.py`](../core/coverage_persistence.py), [`core/policy_limits.py`](../core/policy_limits.py), [`policyextract/ontology/limits.py`](../policyextract/ontology/limits.py), [`policyextract/ontology/display.py`](../policyextract/ontology/display.py) |
| Revision backfill | [`core/application/policy_revision_backfill.py`](../core/application/policy_revision_backfill.py), [`scripts/backfill_policy_revisions.py`](../scripts/backfill_policy_revisions.py) |

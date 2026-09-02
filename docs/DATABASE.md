# Database

The application uses SQLite through SQLAlchemy. Existing Alembic migrations are immutable; schema changes require a new migration. `init_db()` remains the compatibility bootstrap path for direct SQLite deployments: it creates missing tables, applies additive legacy column upgrades, and serializes schema initialization with a SQLite-exclusive lock so concurrent Streamlit workers cannot race on `create_all()`. Streamlit should obtain the engine through `get_db_engine()` so one initialized engine is reused per process. Backend service callers can use `core.platform.runtime.AppRuntime.session_scope()` to open short-lived SQLAlchemy sessions against the same engine, and Streamlit can build runtime settings through `core.platform.streamlit_adapter.runtime_settings_from_streamlit()`. This is an application boundary only and does not change the SQLite schema, Alembic history, or Streamlit Cloud deployment path.

## Policy discovery and recency

`policies.created_at` records when a policy row was first created. `policies.updated_at` records its latest successful mutation, including extraction updates, manual scalar edits, collection-only fleet/driver changes, customer confirmation, and relationship-driven status changes. Default policy lists use `updated_at DESC, id DESC`, so recently updated existing policies remain visible alongside newly created policies.

Policy-number, insured-name, vehicle-VIN, Additional Interest name, and Additional Interest type lookup is case-insensitive, treats `%`, `_`, and `\` as literal input, and is executed by `PolicyService.search_policies()`. VIN and Additional Interest matching use relationship existence filters so policies with multiple matching vehicles or interests are not duplicated. Additional Interest addresses are not searchable. The Policy Database tab and COI picker share `core/policy_search.bounded_policy_search()` for bounded result sets (`POLICY_SEARCH_PAGE_LIMIT`, currently 100) with `count_policies()` truncation feedback. Shared search UI (`views/policy_search_ui.py`) uses a text box that queries the full database server-side, then a matching-policies selectbox listing those results (not a static recent-only combobox). The database table uses `search_policies(..., eager=True)` to batch-load vehicles, drivers, coverages, and Additional Interests for the visible rows, and displays matching interest names/types in dedicated columns. Empty searches return recently modified policies; non-empty searches query the full database before applying the result limit. Direct COI navigation remains ID-based via `coi_policy_id` and injects the requested policy into the bounded result set through `focus_policy_id`.

Policy status shown on the Database page and report exports is display-derived by `core/application/policy_lifecycle.py`: explicit inactive lifecycle values such as `canceled`, `replaced`, or `lapsed` win, otherwise future effective dates show `Future`, past expiration dates show `Expired`, and current terms show `Active`. This does not mutate stored policy rows.

The composite `ix_policies_updated_at_id` index supports deterministic recency scans. Existing databases backfill `updated_at` from `created_at`, falling back to the migration time when the creation timestamp is absent. Backup imports preserve both timestamps when available. For the planned PostgreSQL deployment, keep the service interface stable and add a database-native text-search index when policy volume makes contains-search latency material.

## Database page reports

The Policy Database page (`views/database_page.py`) shows a bounded policy table (`POLICY_SEARCH_PAGE_LIMIT`, currently 100) plus a **Reports** expander above the Policies / Customers tabs. Reports are built by `DatabaseReportService` (`core/application/database_reports.py`) via `AppRuntime.database_reports()` and paginate the full database with `iter_policy_search_pages()` / `iter_customer_pages()` (`DATABASE_REPORT_PAGE_SIZE`, currently 100).

| Report | Scope | Excel | CSV |
|--------|-------|-------|-----|
| Full Policy Database | All policies | 4 sheets (Summary, Vehicles, Coverages, Drivers) | ZIP of 4 CSVs |
| Search Results (All Matches) | Current Policies-tab search term | Same as full | Same as full |
| Portfolio Summary | Dashboard aggregates | Overview, Carrier Distribution, Expiration Timeline | ZIP of 3 CSVs |
| Expiring Policies | 30 / 60 / 90 day window | Single sheet | Single CSV |
| Customer Directory | All customers (`orphan_filter=all`) | Single sheet | Single CSV |
| Additional Interests | One row per policy-interest relationship; optional name/type filters | Single sheet | Single CSV |

The Additional Interests report queries relationship rows directly, includes policy number, insured, interest name/type/address, effective and expiration dates, and display-derived policy status, and uses deterministic full-database pagination. Name and controlled type filters are combined when both are selected. Changing report filters invalidates the visible cached download, and export audit metadata records only scope, format, and `additional_interest_count`, never raw party filters or report contents.

Generation is two-step: **Generate report** (spinner, caches bytes in session state) then **Download Excel** or **Download CSV**. The Policies tab footer **Export Current View** still exports only the loaded table rows (≤100). Each download records `database.exported` with `scope`, `format`, relevant row counts, and optional policy `search_term` in audit metadata (`core/audit.py` allowlist).

Database and bundle imports extract uploads to a temporary working database and run `init_db()` compatibility upgrades on that copy before ORM reads. This keeps older backups importable after additive schema changes without modifying the uploaded archive.

**Enterprise FK safety (2026-07-02):** Policy merge does not copy `account_id`, `policy_master_id`, or `policy_term_id` from the source database, and new imported customers do not copy `party_id` or `account_id`. Enterprise foreign keys are always nulled on import so IDs from another installation cannot point at wrong rows. After importing policies from a backup, re-run enterprise backfill scripts (dry-run first):

```powershell
.\.venv\Scripts\python.exe scripts/backfill_party_account_from_customers.py --db insurance_data.db
.\.venv\Scripts\python.exe scripts/backfill_policy_master_term.py --db insurance_data.db
.\.venv\Scripts\python.exe scripts/backfill_policy_transactions.py --db insurance_data.db
```

Add `--apply` when counts look correct. See [`docs/execplans/completed/enterprise_integrity_hardening_2026-07-02.md`](execplans/completed/enterprise_integrity_hardening_2026-07-02.md).

## Audit events

`audit_events` is the append-only, user-attributed record of critical application actions. It is separate from operational `app_events` telemetry and from `policy_history`, which retains detailed policy diffs.

Each event stores a UUID, UTC timestamp, optional `app_users` reference, normalized actor email snapshot, role, action/category/outcome, correlation ID, safe object reference, and allowlisted redacted metadata. Actor snapshots remain readable to admins when imported records cannot be linked to a local user.

Audit metadata must never contain OAuth credentials, API keys, generated files, email bodies or recipients, complete policy payloads, policy numbers, VINs, driver license numbers, or raw policy edit values. Policy edits store only changed field names in audit metadata; detailed values remain in `policy_history`.

Statement of No Loss downloads record `no_loss.downloaded` with category `document` and metadata `source=no_loss_pdf` only. Cancellation downloads record `cancellation.downloaded` with category `document` and metadata `source=cancellation_pdf` only. Both events reference the policy id and never store insured names, policy numbers, or PDF bytes.

## Extraction run provenance

`extraction_runs` is the durable operational history for each PDF attempt. It stores the real PDF SHA-256, correlation ID, routing/extraction contract identity, step-status summary, aggregate routing-plus-extraction input/cached-input/output/total token data, cost, latency, outcome, and nullable document/policy links. It complements 90-day operational telemetry and does not contain raw PDF bytes or model response text.

`documents` identifies a source PDF; many extraction runs may reference one document. `extracted_fields.extraction_run_id` identifies the run that produced a value. New extraction saves retain both original extracted value and reviewed/saved value, mark human corrections when they differ, and store bounded page evidence plus a non-sensitive deterministic repair-source category in the document-scoped provenance JSON. Older fields remain valid with a null run link.

An exact no-op re-extraction is deliberately different from an extraction save. It links the existing `ExtractionRun` to the matched `Policy` and, only when that policy already has a `Document` with the exact source SHA-256, to that document. It creates no `PolicyHistory`, `PolicyTransaction`, `Document`, or `ExtractedField` row. One bounded audit action (`extraction.noop_matched`) and one telemetry event (`extraction_noop_matched`) record the match idempotently by correlation ID and policy; their metadata contains only the fixed match source, never customer or policy content.

The default audit retention is 365 days and can be changed with `AUDIT_RETENTION_DAYS`. Cleanup is independent from telemetry retention. Unified backup format v2 includes audit events, deduplicates them by UUID, and remaps actors by normalized email. Version-1 bundles remain importable.

## Telemetry retention

Operational `app_events` and `api_usage` rows use a default 90-day retention window. `RuntimeSettings.event_retention_days` (and auto-purge in admin settings) resolve the retention period in this order: `EVENT_RETENTION_DAYS` if set, else `APP_EVENT_RETENTION_DAYS`, else the module default (90). `EVENT_RETENTION_DAYS` is the canonical name for new deployments; `APP_EVENT_RETENTION_DAYS` remains supported for existing Streamlit Cloud secrets.

## Coverage limit migration (integer-backed coverages)

Policy-level string limit columns (`liability_limit`, `cargo_limit`, etc.) were removed from the `policies` model. Canonical limit amounts live as integers on `coverages` rows; UI and COI format at display time via `core/policy_limits.py`. Extraction assembly also derives flat `policy.*` limit display strings from `coverages[]` when present so review JSON matches DB/COI output. Non-numeric values such as Med Pay **Included** use `coverages.limit_descriptor`.

**Reefer Breakdown (2026-07-09):** Flat display slots `reefer_limit` / `reefer_deductible` / `has_reefer` are separate from Motor Truck Cargo (`cargo_*` / `has_cargo`). Ontology code `CARGO_REEFER` is synthesized at save time by `coverage_backfill` from those flats (same pattern as `CARGO_LEGAL_LIAB` from cargo flats). No Alembic or deploy-order change — new saves only.

**Deploy order (required for existing Streamlit Cloud databases):**

1. Export a SQLite backup from Settings.
2. Dry-run: `python scripts/migrate_policy_limits_to_coverages.py --db insurance_data.db`
3. Dry-run: `python scripts/normalize_vehicle_records.py --db insurance_data.db` (optional `--skip-nhtsa` to avoid NHTSA API calls). The script persists normalized `vehicles.vin` via `refine_vehicle_type` / `_vin_for_storage`. After the 2026-07-08 GVW overflow fix, use `--overflow-gvw-only` to target legacy rows whose stored GVW is out of range (dry-run first, then `--apply`).
3b. Dry-run: `python scripts/backfill_policy_naic.py --db insurance_data.db`
4. Apply: re-run all three scripts with `--apply`.
5. `alembic upgrade head` (drops legacy `policies.*_limit` columns if still present).
6. Deploy application code.
7. Dry-run enterprise identity/lifecycle backfills (2026-07-02 schema):
   - `scripts/backfill_party_account_from_customers.py --db insurance_data.db`
   - `scripts/backfill_policy_master_term.py --db insurance_data.db`
   - `scripts/backfill_policy_transactions.py --db insurance_data.db`
8. Dry-run Bitrix premium source backfill: `scripts/backfill_premium_source.py --db insurance_data.db`
9. Re-run steps 7–8 with `--apply` when counts look correct.

Do not deploy code that expects dropped columns before step 4 completes on production data. After migration, import older backups through Settings and re-run the migration scripts on the imported copy if limit strings were restored.

**Alembic note (2026-07-02):** Six additive revisions landed after Phase 1 (`d2e3f4a5b6c7` party/account through `b6c7d8e9f0a1` external premium snapshots). SQLite deployments that already match head via `init_db()` column patches should run `scripts/stamp_alembic_head_if_current.py` before `alembic upgrade head` to avoid duplicate DDL. See [`docs/POSTGRES.md`](POSTGRES.md) and [`docs/execplans/enterprise_database_evolution.md`](execplans/enterprise_database_evolution.md).

**Alembic note (2026-07-09):** Two additive revisions: `c9f0a1b2d3e4` (`extraction_runs`, `extracted_fields.extraction_run_id`) and `d0e1f2a3b4c5` (`api_usage` token breakdown columns; current Alembic head). The extraction-run migration detects a pre-created compatible table from `init_db()` and completes indexes/FKs safely — still run `scripts/stamp_alembic_head_if_current.py` on SQLite before `alembic upgrade head`. The stamp helper expects head `d0e1f2a3b4c5` and includes `extraction_runs` in its schema check. See [`docs/execplans/extraction_enterprise_hardening.md`](execplans/extraction_enterprise_hardening.md).

The migration script imports only `core/coverage_persistence` and `core/coverage_normalization` — it does not require Gemini or extraction dependencies. String limits such as `$1M`, `500K`, and **Included** coerce to integer columns or `limit_descriptor` via `coerce_limit_int`.

## Policy NAIC normalization

`policies.naic_number` stores a 5-digit NAIC carrier code. New saves, re-extraction previews, and manual edits resolve NAIC in place through `utils/naic_utils.normalize_policy_naic_fields()` before persistence or history diff. Resolution order: valid explicit NAIC from extraction or edit → local carrier registry (`NAIC_MAPPINGS`) by underwriter then carrier name → empty when unresolved.

The review UI (`resolve_review_naic`) warns when extraction supplied an invalid NAIC (replaced from registry) or when NAIC is missing before COI issuance. Legacy policies created before the 2026-06 consolidation may still hold null or pre-registry values; run [`scripts/backfill_policy_naic.py`](../scripts/backfill_policy_naic.py) (dry-run default, `--apply` to commit) per deploy order above. New saves already normalize — backfill is required only for existing rows on production SQLite copies.

## Coverage persistence

Canonical coverage dict ↔ ORM mapping lives in `core/coverage_persistence.py`. Save paths in `PolicyService` call `append_coverage_from_dict`, `clone_coverage_row`, and `coverage_to_dict` for both new and update flows. Integer coercion uses `core/coverage_normalization.coerce_limit_int`; non-numeric descriptors (e.g. Med Pay **Included**) persist in `coverages.limit_descriptor`.

COI generation payloads are built by `core/coi_payload.COIService.build_generation_payload()`, which resolves display limits and policy flags from coverage rows through `core/policy_limits.py`. Human-facing limit strings (including K/M/B shorthand) are formatted in `core/display_format.py` at render time — the database stores integers only.

## COI-generated additional interests

A valid single or bulk COI may be previewed without changing the policy. Its holder is recorded through `COIWorkflowService.record_generated_interest()` only after the user explicitly downloads the PDF/ZIP or requests Gmail draft creation. Single downloads save the displayed holder, bulk ZIP downloads save every successfully generated holder, and bulk draft confirmation saves the holders represented by the prepared drafts. The row uses the selected COI relationship type (`Certificate Holder`, `Additional Insured`, or `Lienholder`) and the same holder name and composed mailing address used for generation.

Persistence is append-only and preserves manually maintained additional interests. The normalized `(name, address, interest_type)` signature from `core/collection_compare.py` makes Streamlit reruns and repeated generation idempotent while allowing the same party to hold distinct relationship types. New relationships update policy recency, add a `COI_Generation` policy-history version containing the collection delta, and emit a redacted `coi.additional_interest_recorded` audit event. Audit metadata excludes holder names, addresses, recipients, policy numbers, and PDF bytes. The existing `additional_interests` schema already stores the required fields, so this behavior requires no migration.

## COI issuance ledger

`coi_issuances` stores one append-only row for each delivered COI, including downloads and Gmail drafts. The row
keeps the holder and policy snapshot, relationship type, actor and correlation metadata, and delivery channel
(`single_pdf`, `bulk_zip`, `gmail_draft`, or `bulk_gmail_draft`). Repeated deliveries of an already-known holder
therefore create additional issuance rows without duplicating the `additional_interests` relationship.

Telemetry **Top Additional Insureds** counts distinct policies and customers from `additional_interests` for all
time, while its delivered COI count comes from `coi_issuances` within the selected time window.

## COI Gmail draft operations

`coi_email_operations` stores durable state for single and bulk Gmail draft creation: unique application and RFC 822 message IDs, optional batch/policy/user references, normalized recipients, frozen email/PDF content, attachment hash and size, provider identifiers, attempt count, status, safe errors, and lifecycle timestamps.

Single-draft status transitions are `queued -> processing -> succeeded|ambiguous|failed`. Bulk generation first stores valid-recipient operations as `prepared`; explicit user confirmation atomically promotes only that user's policy/batch operations through `prepared -> queued` before sequential processing. Unconfirmed prepared batches can be discarded without affecting queued or completed work. Claiming uses an atomic conditional update and never claims `prepared` rows. Transport, 429, and 5xx outcomes become `ambiguous` and are reconciled by deterministic Message-ID; the same operation is never automatically recreated. Definite failures may be explicitly retried. Audit and telemetry may contain operation IDs, batch IDs, counts, attempts, and outcomes, but never recipients, bodies, OAuth data, or PDF bytes.

PDF bytes expire after `COI_DRAFT_PDF_RETENTION_DAYS` (30 by default), and operation metadata after `COI_DRAFT_OPERATION_RETENTION_DAYS` (365 by default). The raw SQLite database in a unified backup contains these rows, but policy-merge imports do not resume Gmail operations from another installation because OAuth and provider state are user/install specific.

## Google identity and Gmail authorization

`app_users.google_subject` and `google_issuer` bind approved users to stable Google OIDC identities while retaining normalized email for display and authorization rules. Basic application login is cookie-backed by Streamlit and contains no Gmail scope.

`gmail_oauth_credentials` contains at most one Gmail compose authorization per app user. It stores the authorized Google identity, granted scopes, lifecycle state, and only a Fernet-encrypted refresh token. Access tokens, ID tokens, client secrets, authorization codes, and raw credential payloads are never stored. Definite `invalid_grant` responses invalidate the row; transient transport/provider failures leave it connected. Normal logout preserves the row and explicit disconnect revokes and deletes it.

Unified backup generation copies and compacts the SQLite database after deleting every `gmail_oauth_credentials` row from the temporary copy. Credential rows are therefore never downloadable or imported. The live database and `GMAIL_TOKEN_ENCRYPTION_KEY` must be protected through deployment-level secret and database controls.

## Enterprise identity (party / account)

Commercial and personal insureds are bridged from the legacy `customers` table into normalized identity tables:

| Table | Role |
|-------|------|
| `parties` | Legal or natural person (organization vs personal) |
| `party_aliases` | DBA, owner name, search aliases |
| `accounts` | Book-of-business account anchor |
| `account_party_roles` | Party roles on an account (named insured, owner, etc.) |

Legacy `customers.party_id` and `customers.account_id` bridge to the new model. `policies.account_id` links policies to accounts. `IdentityService` (`core/application/identity_service.py`) dual-writes on extraction save via `policy_persistence._sync_identity_bridge()`.

Backfill existing rows:

```powershell
.\.venv\Scripts\python.exe scripts\backfill_party_account_from_customers.py --db insurance_data.db
.\.venv\Scripts\python.exe scripts\backfill_party_account_from_customers.py --db insurance_data.db --apply
```

Customer search in the Policy Database tab includes account and party alias matches.

## Policy lifecycle (master / term)

| Table | Role |
|-------|------|
| `policy_masters` | Stable policy identity (number + carrier) across renewals |
| `policy_terms` | Effective/expiration window for a master |

`policies.policy_master_id` and `policies.policy_term_id` bridge legacy rows. `PolicyLifecycleService` ensures master/term rows on save. Renewal terms use `create_renewal_term()`.

Backfill:

```powershell
.\.venv\Scripts\python.exe scripts\backfill_policy_master_term.py --db insurance_data.db --apply
```

## Document provenance

| Table | Role |
|-------|------|
| `documents` | Source document metadata (hash, type, channel) |
| `extracted_fields` | Per-field raw/normalized values and confidence |

Written on extraction save by `DocumentProvenanceService` after policy flush. Dates are stored as ISO strings in JSON columns.

## Policy transactions

| Table | Role |
|-------|------|
| `policy_transactions` | Issuance, endorsement, cancellation ledger per term |
| `policy_links` | Cross-policy relationships |

New policy saves record an `issuance` transaction. Endorsement saves record `endorsement`. Backfill from legacy endorsements:

```powershell
.\.venv\Scripts\python.exe scripts\backfill_policy_transactions.py --db insurance_data.db --apply
```

## Bitrix premium dual storage

Bitrix sync always caches the latest CRM premium on matched policies, even when the display premium is protected.

| Field / table | Role |
|---------------|------|
| `policies.premium` + `premium_source` | Authoritative display value (extraction/manual protected) |
| `policies.bitrix_premium*` | Latest CRM premium from Bitrix (always updated on auto-match) |
| `policies.bitrix_deal_id`, `premium_synced_at`, `premium_match_status` | Link + sync metadata |
| `external_premium_snapshots` | Append-only history per sync (`applied_to_policy` when display premium updated) |

Priority rules live in `core/premium_metadata.py` (`should_apply_bitrix_premium`). Mismatch detection: `core/external_premium.py` (`is_premium_mismatch`).

## PostgreSQL cutover

Production Streamlit remains on SQLite until cutover. Local/staging Postgres uses `DATABASE_URL` (see [`docs/POSTGRES.md`](POSTGRES.md)).

**Cutover runbook (staging or future production):**

1. Export SQLite backup from Settings.
2. Set `DATABASE_URL` to the target Postgres instance.
3. `alembic upgrade head`
4. `python scripts/migrate_sqlite_to_postgres.py --sqlite insurance_data.db`
5. `python scripts/reconcile_sqlite_postgres.py --sqlite insurance_data.db --json` — expect 0 critical mismatches.
6. Run full pytest suite; run `pytest tests/test_postgres_integration.py -m postgres`.
7. Smoke: upload policy, save, create COI, backup export.
8. Keep SQLite file for one week before decommissioning.

Unset `DATABASE_URL` to roll back to SQLite.

# Database Design Review — 2026-07-29

## Executive verdict

Yesterday's work is meaningful and directionally correct. It fixed the most dangerous identity mistake in the previous behavior: an extracted name is no longer treated as proof that two people or companies are the same, and a commercial named insured is no longer silently turned into the servicing `Customer`. The new `Party`, `Account`, `AccountPartyRole`, `PolicyMaster`, `PolicyTerm`, `PolicyTransaction`, `Document`, `ExtractionRun`, `ExtractedField`, and `AccountAssignmentDecision` structures are the right building blocks.

The work is not yet a finished database redesign. It is a safe transition layer around the legacy `Policy` aggregate, which remains the actual source of truth. The next phase should finish that transition deliberately. Adding more product fields to `policies` would deepen duplication and make future home and life modules harder.

The recommended scope is narrower than a general agency-management-system schema:

- Keep policy servicing, premiums, coverages, insured/owner roles, documents, extracted/API evidence, corrections, lifecycle events, integrations, and audit.
- Do not build claims adjudication, billing schedules, payments, commissions, accounting ledgers, rating, or carrier underwriting internals.
- Preserve raw source values as evidence, but make normalized relational values authoritative only after an explicit acceptance step.

## What the branch accomplished

The reviewed work on `feat/document-identity-account-assignment` includes:

- `e752c7e`: separated servicing customer identity from commercial named-insured identity; allowed same-name people and organizations to remain distinct; added active account-role integrity and repair migration.
- `85ef8ea`: added a visible Needs customer assignment queue.
- `925b55f`: added durable, tenant-scoped, idempotent `AccountAssignmentDecision` records with version checks, master-account safeguards, and atomic audit behavior.
- `5e4d3fc`: added an authorized, CSRF-protected queue resolver with bounded ID-only candidate selection.
- `61de4d1`: completed existing-person, new-person, existing-account, and explicit separate-account assignment actions with queue/account safety.
- `3436225`: replaced legacy name/latest-policy inference with deterministic ID-only read-only diagnostics.
- `597c46d`: added independent assignment E2E fixtures, browser workflow coverage, and opt-in PostgreSQL contention tests.

These product decisions make sense:

1. `Customer` currently means the servicing person/contact, not the legal named insured.
2. A commercial named insured is represented as an organization `Party` associated with a commercial `Account`.
3. Names, VINs, addresses, policy numbers, hashes, and DBA text are candidate signals, not identity proof.
4. Exact-name people and same-name companies require operator confirmation; same-name companies default to separate accounts.
5. A commercial policy can be saved with `customer_id = NULL` and resolved later without inventing a person.
6. Application documents are bound evidence and create/update Active policy state; quotes remain non-extractable.

Those rules are particularly important for a document-extraction product and should remain non-negotiable.

## Verification evidence

| Check | Result |
|---|---|
| Focused identity, assignment, diagnostics, web database, and role migration tests | **80 passed, 2 warnings** |
| Deterministic suite: `pytest tests/ -v --ignore=tests/test_accuracy.py` | **1,007 passed, 10 skipped, 9 warnings** |
| Existing Process Policies Chromium E2E | **8 passed** |
| Assignment-queue-specific Chromium E2E | **1 passed** — existing-person and new-person plus separate-account paths |
| PostgreSQL assignment contention coverage | **2 skipped explicitly** — tests implemented, but no PostgreSQL `DATABASE_URL` is configured |
| Documentation contracts and diff hygiene | **11 passed**; `git diff --check` passed |
| Empty-database Alembic rehearsal | **Failed** — `f6f188f8df82_baseline_batch.py` alters `policy_history` before the table exists |
| Accuracy suite | Not applicable to this review; no extraction contract/model behavior was changed |

The empty-database failure is a real release-gate defect. [`docs/OPERATIONS.md`](../../OPERATIONS.md) requires Alembic to succeed against both an empty database and the supported baseline, but the current chain raises `sqlalchemy.exc.NoSuchTableError: policy_history` at [`alembic/versions/f6f188f8df82_baseline_batch.py`](../../../alembic/versions/f6f188f8df82_baseline_batch.py). Existing migration files are immutable under repository rules, so the repair needs an explicitly designed bootstrap/baseline strategy rather than editing history casually.

## Current model: strengths and weaknesses

### Strong foundations to keep

- `Party` separates a real person or organization from a servicing/account grouping.
- `AccountPartyRole` preserves role history with `effective_at`/`ended_at` and prevents duplicate active roles.
- `PolicyMaster`/`PolicyTerm`/`PolicyTransaction` provide the correct lifecycle vocabulary for renewals, endorsements, re-extractions, cancellations, and reinstatements.
- `Document`/`ExtractionRun`/`ExtractedField` preserve source hashes, routing/model metadata, raw and normalized values, confidence, bounded provenance, and human-correction flags.
- `PolicyHistory`, `AuditEvent`, telemetry, and business transactions are distinct mechanisms rather than one overloaded log.
- Coverage limits are integer-backed, canonical coverage codes exist, and raw string limits are no longer the canonical truth.
- Assignment commands use durable IDs, optimistic versions, idempotency keys, and redacted audit metadata.

### Transitional duplication that must not become permanent

The legacy [`Policy`](../../../core/database.py) row still owns carrier, policy number, dates, insured names/address, premium strings, multiple statuses, document/extraction metadata, and all vehicle/driver/coverage relationships. At the same time it points to `PolicyMaster` and `PolicyTerm`, which repeat several of those facts.

There are also parallel representations of:

- identity: `Customer` versus `Party`;
- customer grouping: `Customer.account_id` and `Policy.account_id` versus `Account`/roles;
- policy identity and dates: `Policy` versus `PolicyMaster`/`PolicyTerm`;
- premium: string fields on `Policy` and snapshots versus integer cents on `PolicyTerm`/`PolicyTransaction`;
- endorsements: `PolicyEndorsement` versus `PolicyTransaction`;
- relationships: `PolicyRelationship` versus `PolicyLink`;
- source-document metadata: fields on `Policy` versus `Document`/`ExtractionRun`.

This is acceptable during expand-and-contract migration, but every duplicated field needs an explicit authority rule, reconciliation check, and retirement milestone.

## Prioritized findings

### Blocker before PostgreSQL staging: create a valid database bootstrap path

The Alembic chain cannot construct an empty database even though the operations contract requires it. Decide and test two explicit paths:

1. a clean-install PostgreSQL baseline that creates the complete supported schema; and
2. an upgrade path from the current production SQLite baseline.

Both must end at the same Alembic revision and pass ORM/schema parity checks. Do not rely on `Base.metadata.create_all()` in production, and do not mutate old migration files without an approved baseline-reset decision.

### High: make one policy model authoritative

Use this long-term hierarchy:

```text
Account
  └── PolicyMaster
        └── PolicyTerm
              ├── PolicyTransaction
              ├── PolicyTermPartyRole
              ├── InsuredObject / product-specific risks
              ├── Coverage
              └── DocumentLink
```

During migration, keep `Policy` as a compatibility projection or legacy adapter. Stop widening it. Move writes one bounded workflow at a time to master/term children, compare both representations, switch reads, then retire duplicated columns/tables only after Streamlit retirement and backfill reconciliation.

### High: put insurance-contract roles on the term, not the account

`named_insured` is currently represented through `AccountPartyRole`. That helped separate commercial identity from `Customer`, but it is not the final semantic home. Named insured, policy owner, additional insured, driver, beneficiary, mortgagee, loss payee, and certificate holder are roles on a particular policy term or coverage—not permanent roles on the customer account.

Add `policy_term_party_roles` with at least:

- `tenant_id`, `policy_term_id`, `party_id`;
- `role_code`;
- `effective_at`, `ended_at`, `is_primary`;
- `source_document_id` / `source_extraction_run_id` when derived from evidence;
- optional source snapshot text for display when identity is not confirmed.

Keep `AccountPartyRole` for durable relationship roles such as servicing contact, account owner, authorized contact, or household member. Existing `named_insured` account roles can remain a compatibility bridge until term roles are populated.

This distinction becomes essential for life insurance, where policy owner, insured person, payor, and beneficiary may all be different parties.

### High: complete the evidence-to-canonical acceptance chain

The current provenance model records a document, extraction run, and extracted fields, but the accepted `PolicyTransaction` does not identify the document/run that caused it, and `human_corrected = true` does not say who accepted or changed a value, when, or where it was saved.

Add an explicit acceptance layer, for example `extraction_acceptances` plus accepted field mappings:

```text
Document
  → ExtractionRun
    → ExtractedField / FieldObservation
      → ExtractionAcceptance (actor, timestamp, decision, transaction)
        → PolicyTransaction
          → canonical term/role/risk/coverage rows
```

At minimum, link `PolicyTransaction` to nullable `document_id`, `extraction_run_id`, actor, idempotency key, and correlation ID. Record correction deltas with reviewer and accepted time. Preserve the existing exact no-op behavior: an exact duplicate links the existing run and must not create new policy history, document, extracted-field, or business-transaction rows.

### High: enforce natural keys and tenant integrity in the database

Current important gaps include:

- `Policy.policy_number` is globally unique, which is incorrect across carriers, tenants, and renewal terms.
- `PolicyMaster` has only a non-unique carrier/normalized-number index.
- `PolicyTerm` does not enforce a unique sequence/effective term per master or valid date ordering.
- Most tables lack `tenant_id`; tables that have it do not reference a `tenants` table.
- Foreign keys can associate rows belonging to different tenants because tenant equality is enforced only in selected service code.
- Most status, action, role, type, and currency fields have no database check/reference constraint.
- Many insurance child foreign keys are nullable even when the child cannot make sense without its parent.

Recommended constraints include:

- unique policy identity on `(tenant_id, carrier_id, normalized_policy_number)` at `PolicyMaster`;
- unique term identity on `(tenant_id, policy_master_id, term_sequence)` and, where reliable, effective date;
- `expiration_date > effective_date`, positive term sequence, ISO currency, non-negative canonical money;
- tenant-safe composite foreign keys or equivalent tenant-bound keys before PostgreSQL RLS;
- controlled lookup/reference tables for lifecycle statuses, role codes, lines of business, document types, transaction types, and coverage codes;
- database uniqueness for idempotency and active roles, retaining the good partial-index pattern already added.

If the product will permanently serve only one agency, explicitly choose single tenancy and remove the misleading partial tenant layer. The current half-multi-tenant state is riskier than either clear choice. Repository operations currently target shared-schema PostgreSQL tenancy, so completing tenant enforcement is the consistent choice.

### High: normalize coverage values for future products

The current `Coverage` table is a good intermediate design for auto, but it has several nullable amount columns and duplicate concepts such as `per_person` and `limit_per_person`. It also points to the legacy `Policy`, not `PolicyTerm`, and only supports optional vehicle scope.

Use:

- `coverage_definitions`: canonical code, family, line of business, allowed limit structure, display metadata;
- `policy_term_coverages`: term, definition, source label, selected/present state, optional insured-object scope;
- `coverage_amounts`: controlled `amount_kind` (`per_person`, `per_accident`, `aggregate`, `deductible`, `face_amount`, etc.), numeric amount, currency/unit, or bounded descriptor.

This is a controlled relational child model, not unrestricted EAV. It lets auto, property, umbrella, and life products share the policy shell without giving every coverage row dozens of nullable columns.

### Medium: introduce insured objects and line-specific extension tables

Do not put all future products into one giant policy table and do not use generic JSON/EAV as canonical storage. Share the stable shell and add line-specific tables:

- Auto: vehicle, driver, vehicle-driver assignment, garaging/use details.
- Property/home: property location, building, occupancy, construction, valuation, mortgagee roles.
- Life: life-term detail, insured-person role, owner role, beneficiary role, face amount, product subtype, cash-value facts when actually extracted.

An `insured_objects` supertype is useful when coverages, documents, and external identifiers need a common target. Product subtype tables should hold structured fields. JSON may preserve raw carrier/API extensions, but it should not replace queryable canonical facts.

### Medium: make premium term-level numeric truth

For this application's scope, no billing ledger is needed. Canonical premium can remain simple:

- `PolicyTerm.written_premium_cents` plus currency for the current full-term premium;
- `PolicyTransaction.premium_delta_cents` for endorsements and adjustments;
- raw extracted premium text in extracted fields;
- external snapshots for Bitrix/API provenance.

Retire `Policy.premium`, `Policy.premium_amount`, Bitrix string duplicates, and external string amounts after backfill and read cutover. Use integer minor units (or constrained decimal if a source truly requires fractional minor units), never floating point or canonical strings.

### Medium: separate document identity from document links

`Document` currently has one nullable `policy_id` and one nullable `policy_term_id`. A single immutable document may need to be linked to an account, master, term, transaction, endorsement, or multiple records without duplicating its hash/storage metadata.

Use immutable `documents` plus `document_links`. Enforce an appropriate document identity key such as tenant plus content hash, while allowing multiple typed links. Keep storage location/version, media type, size, page count, source channel, received time, retention class, and security-scan state on the document/artifact metadata—not on the policy.

### Medium: retire `Customer` as a second person identity

Yesterday's `Customer` semantics are safe for the current UI: it is a confirmed servicing person and may be absent. Long term, that person should be a `Party` with contact points and an `AccountPartyRole(servicing_contact)`. The account—not a separate `Customer` identity row—is the agency's customer relationship.

Keep `Customer` as a compatibility facade until all Streamlit/FastAPI workflows use `Account` and `Party` IDs. Do not add more identity fields to it. Map `primary_email`, `primary_phone`, and future addresses to typed party contact/address records only when the application needs them.

### Medium: protect append-only history

Keep three histories, each answering a different question:

- `PolicyTransaction`: what insurance business event occurred?
- `PolicyHistory`: what canonical values changed?
- `AuditEvent`: who performed/attempted a sensitive application action?

Add explicit actor/source references to business transactions, preserve correlation IDs, and prevent normal application roles from updating/deleting audit, extraction, acceptance, assignment-decision, and transaction rows. Prefer policy/account archival over hard deletion; current ORM delete cascades can otherwise remove history children.

`AccountAssignmentDecision.actor_id` should reference the application user (with `ON DELETE SET NULL`) while preserving an immutable actor display snapshot where required. Optional `document_id`/`extraction_run_id` should identify the evidence context without copying PII into audit metadata.

## Recommended scoped target model

```mermaid
erDiagram
    TENANT ||--o{ ACCOUNT : owns
    ACCOUNT ||--o{ ACCOUNT_PARTY_ROLE : has
    PARTY ||--o{ ACCOUNT_PARTY_ROLE : serves

    ACCOUNT ||--o{ POLICY_MASTER : groups
    CARRIER ||--o{ POLICY_MASTER : issues
    POLICY_MASTER ||--o{ POLICY_TERM : renews
    POLICY_TERM ||--o{ POLICY_TRANSACTION : changes
    POLICY_TERM ||--o{ POLICY_TERM_PARTY_ROLE : binds
    PARTY ||--o{ POLICY_TERM_PARTY_ROLE : participates

    POLICY_TERM ||--o{ INSURED_OBJECT : covers
    INSURED_OBJECT ||--o| VEHICLE_DETAIL : specializes
    INSURED_OBJECT ||--o| PROPERTY_DETAIL : specializes
    POLICY_TERM ||--o| LIFE_TERM_DETAIL : specializes

    POLICY_TERM ||--o{ POLICY_TERM_COVERAGE : contains
    COVERAGE_DEFINITION ||--o{ POLICY_TERM_COVERAGE : defines
    INSURED_OBJECT o|--o{ POLICY_TERM_COVERAGE : scopes
    POLICY_TERM_COVERAGE ||--o{ COVERAGE_AMOUNT : quantifies

    DOCUMENT ||--o{ DOCUMENT_LINK : links
    DOCUMENT ||--o{ EXTRACTION_RUN : parsed_by
    EXTRACTION_RUN ||--o{ EXTRACTED_FIELD : observes
    EXTRACTION_RUN ||--o{ EXTRACTION_ACCEPTANCE : reviewed
    EXTRACTION_ACCEPTANCE }o--|| POLICY_TRANSACTION : produces

    POLICY_TRANSACTION ||--o{ POLICY_HISTORY : changes
    POLICY_TRANSACTION ||--o{ AUDIT_EVENT : audited_by
```

## Recommended migration sequence

### 1. Stabilize and prove the current milestone

- Completed locally: preserve the identity/assignment commits; cover existing-person and create-person plus separate-account browser paths; retain stale-version, CSRF, invalid-combination, shared-master, and replay coverage in service/HTTP tests.
- Completed locally: add deterministic ID-only diagnostics for customer-party links, commercial policy/customer/account/role gaps, account/master mismatch, cross-tenant roles, and same-name candidate clusters.
- External release gate: run the implemented contention tests against PostgreSQL, not only collect their explicit local skips.
- Keep the assignment queue scoped to missing servicing customers. Do not turn broader diagnostics into automatic repair or queue mutations.

### 2. Fix schema bootstrapping and invariants

- Establish tested empty-PostgreSQL and legacy-upgrade Alembic paths.
- Add the highest-value unique/check/foreign-key constraints and schema-parity tests.
- Decide and implement tenant ownership/RLS consistently.

### 3. Add the missing canonical links

- Add policy-term party roles.
- Link transactions to document/run/actor/correlation/idempotency context.
- Add document links and acceptance/correction records.
- Add carrier/product/coverage-definition reference tables only to the depth used by the application.

### 4. Move canonical children off legacy `Policy`

- Premium first, because term/transaction integer fields already exist.
- Coverages next, preserving the current ontology and limit authority.
- Vehicles/drivers and then additional interests/contract roles.
- Switch one full-page/HTMX/application workflow at a time; dual-write with reconciliation only during the bounded transition.

### 5. Retire compatibility structures

- Retire `Customer` in favor of Party + Account role.
- Retire `PolicyEndorsement`/`PolicyRelationship` after transaction/link cutover.
- Remove duplicated policy identity, dates, premium, source, and lifecycle fields only after production backfill, one-business-week PostgreSQL soak, and Streamlit retirement gates.

### 6. Add future modules as extensions

- Add property/home and life modules only when their extraction/API contracts exist.
- Reuse account, party, policy shell, documents, evidence, transactions, audit, and integration mappings.
- Add line-specific tables and controlled coverage definitions; do not pre-create claims or billing subjects.

## What not to build now

- Claims, reserves, payments, litigation, or adjudication.
- Billing installments, payment processing, commission accounting, or general ledger.
- Carrier-grade rating/rules engines.
- Automatic identity merge based on names, addresses, VINs, policy numbers, document hashes, or DBA text.
- A universal insurance EAV schema.
- A permanent dual source of truth between `Policy` and master/term structures.
- Dozens of speculative home/life columns before real documents and API payloads define the contracts.

## Bottom line

Do not restart yesterday's work. It established the correct identity safety rules and several correct enterprise primitives. Treat it as the end of the identity-safety milestone and the beginning of an expand-and-contract database migration.

The next highest-value work is not more UI or more policy columns. It is:

1. repair the Alembic bootstrap/rehearsal path;
2. add term-level party roles and complete evidence-to-transaction provenance;
3. enforce database invariants and tenant ownership;
4. move canonical premium, coverage, risk, and document relationships from legacy `Policy` to the master/term model;
5. retire the compatibility tables only after verified cutover.

## Sources reviewed

- [Shared ChatGPT database-design conversation](https://chatgpt.com/share/6a69a1c4-01cc-83ed-b7f3-b3351a05f441)
- [`docs/handoffs/document_identity_account_assignment_handoff_latest.md`](../../handoffs/document_identity_account_assignment_handoff_latest.md)
- [`docs/db-report.md`](../../db-report.md)
- [`docs/DATABASE.md`](../../DATABASE.md)
- [`docs/ARCHITECTURE.md`](../../ARCHITECTURE.md)
- [`docs/ROADMAP.md`](../../ROADMAP.md)
- [`docs/OPERATIONS.md`](../../OPERATIONS.md)
- Current ORM models, Alembic migrations, application services, tests, recent commits, and uncommitted identity-assignment follow-up on `feat/document-identity-account-assignment`.

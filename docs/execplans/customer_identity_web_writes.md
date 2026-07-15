# Design conflict-safe customer identity writes for the FastAPI web migration

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept current as work proceeds. Maintain this document in accordance with [`.agent/PLANS.md`](.agent/PLANS.md).

Related migration context lives in [`docs/execplans/htmx_jinja_migration.md`](htmx_jinja_migration.md) Milestone 4. Do not implement Bitrix web surfaces in this plan; Bitrix remains blocked until identity write commands exist and pass their tests.

## Purpose / Big Picture

Today an operator can repair a customer's personal name and add alternate business or alias names in the Streamlit Database Customers view. Those edits change rows in SQLite (and later PostgreSQL) so the same person or company can be found again and policies stay linked to the right profile.

The FastAPI, Jinja, and HTMX migration already shows customers as read-only pages. Before the web app accepts the same edits, this repository must define how two operators editing the same customer at once are handled, which table is the source of truth for those edits, and which application commands perform them. Without that design, copying Streamlit's pattern (mutate the ORM object in a view and commit) would create lost updates and skip audit rules that the migration already requires for policy edits.

After this design plan is complete, a later implementation increment can add a version column on customers, application commands with expected-version checks, audited outcomes, and finally HTMX forms on customer detail. Operators will then repair names and add alternate entities on the web with the same conflict behavior they already see when editing policies (a clear conflict when someone else saved first).

## Progress

- [x] (2026-07-15) Inventoried Streamlit customer identity mutations in `views/database_page.py` and the IdentityService / CustomerResolver entry points they call.
- [x] (2026-07-15) Locked aggregate-root, versioning, Party/Account sync, command shapes, HTTP/audit/test expectations in this Decision Log.
- [x] (2026-07-15) Documented post-command ownership and orphan / missing Party bridge rules for implementers.
- [x] (2026-07-15) Added `customers.version` via Alembic `k7f8g9h0i1j2`, SQLAlchemy `version_id_col` on `Customer`, and SQLite `init_db` compatibility matching Policy.
- [x] (2026-07-15) Implemented application commands `repair_customer_personal_name` and `add_customer_alternate_entity` with expected-version checks, validation, and audit events (`customer.personal_name_repaired`, `customer.alternate_entity_added`). Streamlit Database Customers still uses ORM-in-view commits; web forms will call these commands.
- [x] (2026-07-15) Exposed `version` on `CustomerDetail` DTOs for future expected-version forms.
- [x] (2026-07-15) Added unit coverage for happy path, blank/invalid input, stale version, and missing customer. Opt-in Postgres contention coverage remains a follow-up; SQLite stale-version unit tests are the current gate.
- [ ] Expose conflict-safe web forms on customer detail (CSRF, capability, expected_version, 409/422) with HTMX and full-page parity.
- [ ] Add web tests for repair and alternate-entity flows; optionally add Postgres contention coverage under the existing concurrency mark.
- [ ] Only after commands exist: Bitrix web preview/apply/sync surfaces (separate work; not this ExecPlan's product scope).

## Surprises & Discoveries

- Observation: `Customer` has no integer version column, while `Policy` already uses SQLAlchemy optimistic concurrency via `version` and `__mapper_args__` with `version_id_col`.
  Evidence: `core/database.py` `Customer` versus `Policy` mapper args.

- Observation: Streamlit customer identity writes commit inside the view after mutating `Customer` fields or calling `IdentityService.add_customer_entity`, with no expected-version form field and no identity-change audit event comparable to policy edit audits.
  Evidence: `views/database_page.py` real-name Update button and Add entity button paths.

- Observation: `party_id` and `account_id` on `Customer` are nullable. Many profiles are "orphans" (no policies) or lack a Party/Account bridge. Streamlit still allows entity adds and name repair without requiring a Party row first.
  Evidence: Customer model foreign keys; customer filter "Orphans only" in Streamlit and web read-only customers.

- Observation: Personal-name repair both updates `Customer.full_name` / clears `needs_real_name_entry` and calls `identity.add_customer_entity(customer, clean_name, "personal")`, which delegates to `CustomerResolver.add_entity`. That is the existing sync path; a second parallel Party-write path must not be invented for web.
  Evidence: `views/database_page.py` and `IdentityService.add_customer_entity`.

## Decision Log

- Decision: Treat `Customer` as the aggregate root for web identity edits.
  Rationale: Streamlit identity UX is customer-centric (name on the customer row, entities under the customer). Party and Account are enterprise bridges already maintained by `IdentityService` during policy linking; web identity forms must not become a second admin UI for Party/Account.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Add an integer `customers.version` column with SQLAlchemy `version_id_col` / `version_id_generator=False`, matching `Policy`.
  Rationale: Reuses a proven conflict pattern already understood by operators and tests on policies. Stale concurrent saves raise SQLAlchemy's stale-data error, which application code maps to a recoverable conflict for HTTP 409.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Party and Account rows are never updated directly from web routes or presenters. Synchronization continues only through existing `IdentityService` / `CustomerResolver` helpers invoked by application commands.
  Rationale: Prevents divergent identity truth and keeps provider- and extraction-era bridge logic in one place.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: First web commands are exactly two application-layer operations (names are normative for the next implementation increment):
  `repair_customer_personal_name(customer_id, full_name, expected_version)` and
  `add_customer_alternate_entity(customer_id, entity_name, entity_type, expected_version)`.
  Rationale: These are the only Streamlit identity mutations in the Database Customers expander. Broader Party alias admin or email/phone edits are out of scope until those commands exist and are tested.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Future HTTP adapters follow the policy-edit pattern: CSRF, server capability check, hidden `expected_version`, 422 on validation, 409 on stale version, Jinja presenters format DTOs only.
  Rationale: Keeps authorization and concurrency truth in application services; matches PC-04 and architecture boundaries enforced by AST tests.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Audit via application services only. Normative action names for the next increment: `customer.personal_name_repaired` and `customer.alternate_entity_added` (category `database`, outcome success/failure as appropriate). Views and routes must not call `log_event()` or construct `AuditService` directly.
  Rationale: Matches architecture boundary tests and existing portfolio/policy audit patterns.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Tests for the implementation increment include unit coverage for happy path, blank/invalid input, stale expected_version, and wrong actor or missing customer; plus opt-in Postgres contention coverage under the existing concurrency mark where feasible. Web route tests land with the HTTP forms, not before.
  Rationale: Schema and commands can be proven without browser automation; HTMX parity tests follow the existing `tests/test_web_database.py` customer patterns.
  Date/Author: 2026-07-15 / Cursor agent.

- Decision: Leave Streamlit Database Customers on ORM-in-view identity commits for Increment 2; web forms will be the first callers of the new commands.
  Rationale: Avoids mixing a production Streamlit refactor with Alembic and command introduction; keeps Streamlit behavior unchanged until HTMX parity.
  Date/Author: 2026-07-15 / Cursor agent.

## Outcomes & Retrospective

As of 2026-07-15 Increment 2, `customers.version` and audited IdentityService write commands exist with unit coverage. Streamlit still commits identity edits in-view; web forms remain the next increment. Milestone 3 report-job work on the HTMX migration line remains separately verifiable and may still be uncommitted. Bitrix web stays blocked until web forms consume these commands successfully. Lessons: mirroring Policy's version column kept conflict handling familiar; keeping `add_customer_entity` as the sync path avoided inventing a second Party write.

## Context and Orientation

Production presentation is still Streamlit (`app.py`, `views/`). The migration presentation is `web/`. Both must call `AppRuntime` factories for business work. Customer read DTOs and routes already exist under `core/application/dto/customers.py`, `web/routes/database_customers.py`, and `web/presenters/database.py`.

Identity bridging for extraction and policy save lives in `core/application/identity_service.py` and `core/customer_resolver.py`. Customer rows are `customers`; alternate names are `customer_entities`; optional enterprise links are `parties`, `party_aliases`, and `accounts` via nullable `customers.party_id` and `customers.account_id`.

Streamlit parity source for identity mutations is `views/database_page.py` function `render_customer_row`: personal-name repair when `needs_real_name_entry` is true and the customer is not treated as an organization; alternate entity add with types `business`, `dba`, `maiden_name`, or `personal`.

Policy optimistic concurrency reference: `Policy.version` and mapper `version_id_col` in `core/database.py`, used by policy edit routes under `web/routes/database.py`.

## Plan of Work

### Milestone A: Schema and application commands (next coding increment)

Add a new Alembic revision only (existing migration files are immutable). Add `Customer.version` with default 1, SQLite bootstrap guard in `init_db` analogous to policies, and update stamp/enterprise table notes if required by existing scripts. Implement the two commands on an application service owned by `AppRuntime` (extend `IdentityService` or a thin `CustomerIdentityWriteService` that uses IdentityService helpers—prefer extending IdentityService to avoid a second facade). Each command loads the customer, compares `expected_version`, applies the Streamlit-equivalent field changes, bumps version via SQLAlchemy versioning, records audit, and leaves commit to the caller's unit of work. Prove with unit tests before any HTTP work.

### Milestone B: Web forms

Add POST routes on the customer detail surface with CSRF and an appropriate capability (reuse the capability already used for customer reads unless a dedicated write capability already exists; do not invent route-local role checks). Present expected_version from the read DTO. On 409, re-render the detail with a conflict message and fresh version. Do not put insurance or identity rules in Jinja or first-party JavaScript beyond existing HTMX CSRF headers.

### Milestone C: Bitrix (explicitly later)

Bitrix web preview/apply/sync is not part of this ExecPlan's deliverable. It may start only after Milestone A commands exist and the HTMX migration ExecPlan's Wave 2 Bitrix bullet is unblocked.

## Sync rules after a successful command

Personal-name repair must set `Customer.full_name` to the cleaned non-empty name, set `needs_real_name_entry` to false when it was true, and call the same `IdentityService.add_customer_entity(customer, clean_name, "personal")` path Streamlit uses so `CustomerEntity` and any resolver side effects stay consistent. It must not create a Party or Account solely because a name was repaired unless `add_customer_entity` / resolver already does so today (they currently add a customer entity; they do not invent a Party for orphan customers).

Alternate-entity add must call `IdentityService.add_customer_entity` with the operator-supplied name and allowed type (`business`, `dba`, `maiden_name`, `personal`) and source `manual`. It must not write Party or Account columns from the route.

Orphans and missing bridges: customers with no policies or with null `party_id` / `account_id` remain editable for these two commands. Writes must not invent Party/Account rows unless an existing IdentityService helper already does for that call. Extraction-time Party creation remains `sync_after_customer_link` and related paths, not these web commands.

## Concrete Steps (implementation increment)

Work from the repository root on `feat/htmx-jinja-migration`.

Before coding, re-read this Decision Log and the Surprises section. Update Progress checkboxes as work lands. Add Decision Log entries if implementation must deviate.

For verification after schema and commands:

    .\.venv\Scripts\python.exe -m pytest tests/test_identity_service.py tests/test_customer_resolver.py -q

After web forms:

    .\.venv\Scripts\python.exe -m pytest tests/test_web_database.py -q --tb=short

Full gate before merging:

    .\.venv\Scripts\python.exe -m pytest tests/ -q --ignore=tests/test_accuracy.py

## Validation and Acceptance

Design acceptance for this Increment 1 is met when this ExecPlan exists, the Decision Log locks the table above, sync rules are explicit, and the HTMX migration ExecPlan plus handoff point here. Coding acceptance for later increments is met when an operator can repair a name and add an alternate entity on the web against a concurrent stale version and receive a conflict instead of a silent overwrite, with one sanitized audit event per successful command.

## Interfaces and Dependencies

Commands take detached identifiers and plain strings plus `expected_version: int`. They return detached customer detail DTOs or raise application errors already used by the web layer (`ApplicationValidationError`, stale/conflict errors matching policy edit). They must not import FastAPI, Starlette, Jinja, or Streamlit. Alembic owns schema evolution; do not edit old migration files.

## Revision notes

Revision note (2026-07-15): Created this living ExecPlan as Milestone 4 Increment 1 of the HTMX migration to lock customer identity aggregate design before schema or HTTP work. No Alembic, ORM version column, or web write routes shipped in that increment.

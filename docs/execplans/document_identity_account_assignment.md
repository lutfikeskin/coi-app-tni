# Organize extracted policy identity without treating names as proof

This ExecPlan is a living document. Maintain `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` under [`.agent/PLANS.md`](../../.agent/PLANS.md).

## Purpose / Big Picture

This plan organizes facts extracted from insurance documents without inventing identity. An operator can save a commercial policy whose named insured is Ayaz LLC under servicing customer Ari Galli, save it without a servicing customer, or explicitly select an existing commercial account. Same names, drivers, VINs, addresses, policy numbers, and document text provide candidates only. They never prove two people or companies are identical.

After completion, the review screen separates three facts: named insured organization, commercial account, and servicing Customer. Customer remains person/contact. Organization remains Party/Account. A missing servicing Customer creates a visible Needs customer assignment item. Application documents continue to save Active; quotes remain non-extractable.

This scope intentionally excludes external trusted identifiers and automatic name-based merge. No Bitrix, carrier, state-registration, or FEIN identifier is assumed available. Name-only duplicate clusters stay separate and become operator-review candidates.

## Progress

- [x] (2026-07-28) Completed Application-as-bound lifecycle: Application routes as `full_policy` and saves Active; quote remains non-extractable.
- [x] (2026-07-28) Recorded user rules: Customer is servicing person; match needs confirmation; named insured is distinct; LLC-only policy may save unassigned.
- [x] (2026-07-28) Reviewed `docs/db-report.md` (now archived at `docs/execplans/historical/db-report-2026-07.md`), current schema, and commercial identity changes with oracle.
- [x] (2026-07-28) Removed uncommitted Party legal-name uniqueness migration/ORM constraint and name-based commercial account reuse/retry. Existing-policy account IDs remain retention context; new same-name organization saves create separate accounts. Focused identity/resolver tests passed 17; Process Policies HTTP tests passed 24.
- [x] (2026-07-28) Added active-role integrity: partial unique index and Alembic migration remediate duplicate active AccountPartyRole rows, preserve history, audit remediation, and restore only migration-ended rows on downgrade. Durable assignment decision record remains.
- [x] (2026-07-29) Document-fact commercial account resolution retains same-policy account context, creates separate same-name organizations, and permits explicit duplicate assignment without policy-history/document/field writes. Durable assignment decision record remains.
- [x] (2026-07-29) Added typed route/job/persistence create-person flow (required first/last name), explicit existing-person confirmation, organization-shaped Customer rejection, final save-without-Customer behavior, existing-account selection, and explicit create-separate-account action.
- [x] (2026-07-28) Milestone 1 verification passed: 81 focused identity/web/migration tests, then 993 deterministic tests with 8 skipped. FastAPI review remains one Unit of Work; direct/Streamlit saves retain durable default commits.
- [x] (2026-07-29) Added read-only Needs customer assignment count/reminder and Database tab scoped to policies whose `customer_id` is null. Other legacy inconsistencies remain outside the mutation queue and appear only in diagnostics.
- [x] (2026-07-29) Finished durable assignment-decision command: tenant-scoped validation, idempotency-before-version replay, IntegrityError savepoint race reload, PolicyMaster consistency, audit-inside-savepoint atomicity, and migrated index parity tests.
- [x] (2026-07-29) Wired authorized queue detail + POST resolver under `/database/needs-customer-assignment/{policy_id}` with CSRF, expected version, idempotency key, and bounded ID-only customer/account candidate search. Focused assignment/web/migration tests passed 15.
- [x] (2026-07-29) Added create-new-person (required first/last) and create-separate-account actions on the assignment command and queue page. Shared PolicyMaster blocks separate-account creation; single-policy masters can remaster. Focused create/select tests passed 12.
- [x] (2026-07-29) Added Chromium E2E for existing-person selection and new-person plus separate-account creation; the workflow passed once and each action removed only its resolved policy from the queue.
- [~] (2026-07-29) Added two PostgreSQL-marked contention tests for identical replay and conflicting assignments. Both collect and skip explicitly without a PostgreSQL `DATABASE_URL`; execution against real PostgreSQL remains an external release gate.
- [x] (2026-07-29) Replaced the legacy name/latest-policy identity backfill with deterministic ID-only diagnostics. The compatibility entry point and CLI reject apply mode before opening a database; 12 focused backfill tests passed.
- [x] (2026-07-29) Closure evidence: focused acceptance 80 passed; assignment Chromium E2E 1 passed; PostgreSQL contention 2 skipped; deterministic suite 1,007 passed, 10 skipped, 9 warnings; documentation contracts 11 passed; `git diff --check` passed.

## Surprises & Discoveries

- Observation: Current dirty migration `l8g9h0i1j2k3_unique_party_identity.py` makes `(tenant_id, party_type, legal_name)` unique.
  Evidence: This forbids legitimate same-name people and organizations, contrary to user requirements.
- Observation: Current `IdentityService.sync_commercial_named_insured()` reuses first case-insensitive Party-name match.
  Evidence: Same-name companies can silently share a commercial account despite no identity proof.
- Observation: Existing `Policy.account_id` is safe only for re-extraction of that existing policy. It does not prove same company across new policies.
  Evidence: Internal IDs identify existing rows, not external organization identity.
- Observation: `docs/db-report.md` describes Party/Account/PolicyMaster/Term structures as future design, but this branch already implements portions.
  Evidence: `core/database.py` already defines Party, Account, AccountPartyRole, PolicyMaster, PolicyTerm, Document, and transactions. Do not duplicate them.
- Observation: The legacy party/account script could not run directly because it imported `core` before adding the repository root to `sys.path`.
  Evidence: The new CLI rejection test initially exited with `ModuleNotFoundError`; moving path bootstrap ahead of project imports makes both dry-run and rejection behavior observable.

## Decision Log

- Decision: Customer means servicing person/contact, not named insured or legal owner.
  Rationale: Ari may service both personal policy in her name and commercial policy issued to Ayaz LLC.
  Date/Author: 2026-07-28 / user
- Decision: Exact personal-name match requires operator confirmation.
  Rationale: Same names and stale document names are not proof.
  Date/Author: 2026-07-28 / user
- Decision: Commercial policy without confirmed servicing person saves with null `customer_id` and Needs customer assignment state.
  Rationale: Preserve document truth and intake continuity; do not invent person.
  Date/Author: 2026-07-28 / user
- Decision: Same-name companies default to separate commercial accounts unless operator selects an existing account.
  Rationale: Name collision is expected and no trusted organization identifier exists in current data.
  Date/Author: 2026-07-28 / user/oracle review
- Decision: Automatic merge is limited to future deterministic evidence. Name-only clusters never auto-merge.
  Rationale: A merge moves policies and can corrupt unrelated businesses.
  Date/Author: 2026-07-28 / user/oracle review
- Decision: This phase uses extracted-document facts and existing IDs only; external identifiers are deferred.
  Rationale: Bitrix deal ID, NAIC, Customer ID, Policy ID, VIN, driver data, and names do not prove company identity across unrelated policies.
  Date/Author: 2026-07-28 / user
- Decision: The mutation queue means only “missing confirmed servicing customer” (`Policy.customer_id IS NULL`).
  Rationale: Missing accounts, cross-tenant roles, and other legacy anomalies require investigation, not an overloaded assignment workflow.
  Date/Author: 2026-07-29 / user
- Decision: Legacy party/account reconciliation is permanently read-only in this milestone; `--apply` and `apply=True` are rejected.
  Rationale: Existing names and latest-policy ordering cannot safely prove identity or justify automatic repair.
  Date/Author: 2026-07-29 / user
- Decision: PostgreSQL contention coverage is implemented now, but a real PostgreSQL run remains an external release gate.
  Rationale: No PostgreSQL `DATABASE_URL` is configured locally, so explicit skips are evidence of test availability, not concurrency validation.
  Date/Author: 2026-07-29 / user

## Outcomes & Retrospective

The local identity and account-assignment milestone is complete. Operators can confirm an existing person, create a person from explicit first/last input, retain or select a commercial account, or explicitly create a separate account. Mutually exclusive inputs, organization-shaped servicing customers, cross-tenant IDs, stale versions, and unsafe shared-master changes are rejected. Decision, role, policy, and redacted audit writes share one transaction; idempotent replay precedes stale-version rejection; assignment-only exact duplicates do not create extraction or policy-history artifacts.

No name-only automatic reuse, repair, or merge remains. The former identity backfill now emits deterministic ID-only diagnostics and refuses apply mode. The queue remains intentionally narrow at `Policy.customer_id IS NULL`.

Local evidence is 80 focused tests passed, 1 assignment Chromium E2E passed, 2 PostgreSQL contention tests explicitly skipped without a configured URL, and 1,007 deterministic tests passed with 10 skipped and 9 warnings. The real-PostgreSQL contention run and the known empty-database Alembic bootstrap repair remain open release gates outside this milestone.

## Context and Orientation

`core/database.py` contains existing `Party`, `Account`, and `AccountPartyRole` tables. `Party` represents a person or organization; `Account` groups policyholder context; roles describe relationship such as `named_insured` or `servicing_contact`. `Policy.customer_id` represents servicing Customer and `Policy.account_id` represents account context. `Customer.account_id` is legacy single-value bridge and must never be repointed from Ari’s personal account to a commercial account.

`core/application/policy_persistence.py` saves reviewed policies. `core/application/identity_service.py` owns Party/Account/role writes. `core/customer_resolver.py` finds candidate Customers. `core/application/extraction_jobs.py` carries review decisions to final save. Routes in `web/routes/process_policies.py`, presenters in `web/presenters/process_policies.py`, and `web/templates/fragments/process_policies_review.html` must only adapt typed application APIs.

Document extraction preserves text and provenance in `ExtractionRun`, `Document`, and `ExtractedField`. Extracted named insured, names, driver data, VINs, addresses, and policy numbers are evidence or search suggestions, not cross-policy identity keys. Existing document/policy exact match may retain that same policy’s account. It cannot select an account for a different policy.

## Plan of Work

First make current identity changes safe. Remove Party legal-name uniqueness from ORM and replace or compensate for uncommitted `l8g9h0i1j2k3` according to whether it was applied anywhere. Never edit a committed/applied migration. Remove name-only reuse and retry behavior. Name search remains available for candidates, but no write command can choose a Party/Account from name alone. Add regression tests for two John Smith people and two Ayaz LLC organizations.

Next add additive persistence for account-assignment decisions. Add an application-owned durable record containing policy, optional extraction run/document, selected/new account, optional servicing Customer, decision action, evidence categories, actor, timestamps, audit correlation, and supersession reference. It must store IDs and signal categories, never raw license, VIN, FEIN, policy number, or name in audit metadata. Add active `AccountPartyRole` integrity: duplicate active same account/party/role rows are forbidden while ended historical rows remain valid. Use a PostgreSQL partial unique index; mirror behavior in SQLite application tests.

Then add one typed application command for commercial identity resolution. It must retain existing policy account for re-extraction; allow explicitly selected account ID; create a separate organization/account from named-insured text; link confirmed Customer as servicing contact; or save with Customer null. It never creates Customer from LLC text and never modifies Customer’s personal `account_id`. Run policy/account/role/decision/audit writes in one Unit of Work. Explicit assignment on an exact duplicate is a permitted assignment-only mutation; it must not create PolicyHistory, Document, ExtractedField, or duplicate extraction provenance rows.

Build review UI from that command. Show named insured, suggested Customer, and account separately. Offer typed, CSRF-protected actions: select existing Customer; create a new person using required first/last name; select existing company account; create separate company account; save without Customer. Default a same-name company result to create separate account. Final Save without customer must save policy now and show Needs customer assignment; it cannot be a draft-only action. All action fields must be mutually exclusive at route and service boundaries. Full-page and HTMX paths use same command.

Add an authorized assignment queue only for policies with `customer_id` null. Queue resolution uses the same command and creates a superseding decision record. Do not silently rewrite legacy rows or overload the queue with other anomalies. Replace current name/latest-policy backfill scripts with deterministic, ID-only, read-only diagnostics; apply mode is unsupported.

Finally reconcile docs, page contracts, and migration evidence. Do not implement report-driven policy-key changes, external identifier storage, automatic merging, carrier registry, term migration, or license encryption inside this plan; list those separately after identity path is safe.

## Concrete Steps

Run from repository root after each milestone:

    .venv/bin/python -m pytest tests/test_identity_service.py tests/test_commercial_customer_assignment.py tests/test_customer_resolver.py tests/test_web_process_policies.py -v
    .venv/bin/python -m pytest tests/test_backfill_scripts.py tests/test_documentation_contracts.py -v
    PLAYWRIGHT_BROWSER_CHANNEL=none .venv/bin/python -m pytest -q -m e2e --browser chromium tests/e2e/test_process_policies.py
    DATABASE_URL=<postgres-test-url> .venv/bin/python -m pytest -m concurrency tests/ -v
    .venv/bin/python -m pytest tests/ -v --ignore=tests/test_accuracy.py

For every Alembic change, test fresh upgrade, upgrade from current managed head, downgrade, and explicit legacy duplicate-name fixture. Capture exact passed/skipped counts in Progress. `git diff --check` must pass.

## Validation and Acceptance

Ari’s personal policy remains under Ari personal account. An Ayaz LLC policy can use Ari as confirmed servicing Customer while its `Policy.account_id` references Ayaz LLC commercial account. Two different Ayaz LLC policies can create two different commercial accounts. Operator can explicitly select one of them later; no name-only save selects it.

When no person is confirmed, policy saves with `customer_id = null`, named insured remains visible, and policy appears in Needs customer assignment queue. Inline create Customer accepts only explicit first/last person name. Organization-shaped legacy Customer is rejected as servicing person and queued for remediation.

Re-extracting same policy preserves its current account. Explicit Customer/account change on an exact duplicate creates only assignment decision and audit record. Injected failure before terminal extraction disposition leaves no partial policy/account/role/decision/audit mutation.

Migration allows duplicate organization/person names. It prevents duplicate active role rows. Existing name-only duplicates are not merged; the diagnostic report flags ID-only candidate clusters for review. SQLite tests pass locally; PostgreSQL contention tests are present but require the external release-gate run.

## Idempotence and Recovery

Use review save idempotency key and existing optimistic draft version. The same final request must not duplicate Party, Account, AccountPartyRole, or decision record. Assignment command must share Unit of Work with terminal job disposition; no internal commits. On conflict, return safe retry/stale response, never select by name.

Before dropping any locally applied unsafe constraint, back up test/dev database and document whether migration is managed. For production rehearsal, run migration against a copy, execute the read-only diagnostics, and retain rollback migration. The identity diagnostic has no apply mode. No automatic name-only merge or delete exists, so recovery is review/reassignment rather than reverse merge.

## Artifacts and Notes

Required operator view:

    Named insured: Ayaz LLC
    Suggested servicing customer: Ari Galli (suggestion only)
    Commercial account: no confirmed account

    [Select existing customer] [Create new person] [Select existing company account]
    [Create separate company account] [Save without customer]

Document-only identity ranking:

    existing policy.account_id          -> retain for that policy
    exact same document/policy context  -> candidate for that policy only
    operator selected account/customer  -> explicit link
    name/driver/VIN/address/policy text -> suggestion only
    no explicit selection               -> create separate account or leave Customer unassigned

## Interfaces and Dependencies

`IdentityService` must expose a typed commercial-resolution command and return detached result DTO. Its input must include policy ID, extracted named-insured facts/provenance, mutually exclusive account action, selected account ID, and optional confirmed Customer ID. It must reject organization-shaped Customer as servicing contact and reject name-only automatic selection.

Add `AccountAssignmentDecision` as durable domain record. Required fields: tenant/policy IDs, nullable extraction/document IDs, action enum, account/customer IDs, evidence-category list, actor/correlation IDs, timestamps, superseded decision ID. It belongs to application/domain layer, not route/template.

The queue query returns detached DTOs only. It must authorize actor and hide raw driver/license detail. Database unique index applies to active AccountPartyRole relationship, not Party legal name. New migrations are additive except compensating removal of uncommitted unsafe constraint. Existing migrations remain immutable.

Plan revision 2026-07-28: created after oracle review of `docs/db-report.md`; it replaces unsafe name-based commercial identity behavior with document-fact-only, operator-confirmed account organization.

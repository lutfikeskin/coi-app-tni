# Preserve servicing-customer identity and accept Application documents as bound policies

This ExecPlan is a living document. Keep its `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` current under [`docs/execplans/PLANS.md`](PLANS.md).

## Purpose / Big Picture

Operators can file Ari Galli's personal and Ayaz LLC's commercial policy under Ari when they explicitly confirm Ari as servicing contact. Ayaz LLC remains named insured on a separate commercial account; it never replaces Ari as Customer or proves legal ownership. If no servicing person is confirmed, app saves commercial policy and named-insured account with `customer_id` empty and exposes it as needing assignment.

An Application document remains full-policy extractable and now saves as Active bound policy, same as declaration page. Quotes remain non-extractable.

## Progress

- [x] (2026-07-28) Inspected routing: `application` already maps to `full_policy`; `quote` maps to non-extractable skip.
- [x] (2026-07-28) Recorded product decisions: Customer is servicing person; personal-name extraction match requires operator confirmation; named insured is distinct; unknown commercial servicing customer stays unassigned; Application is bound evidence.
- [x] (2026-07-28) Removed Application pending/promotion gate and legacy Streamlit controls; extraction save forcibly persists Application as Active, legacy Pending Application can be edited Active, generic Application-title routing passes, and quote remains non-extractable even when title signals conflict. Focused tests passed 42; deterministic suite passed 973 with 8 skipped.
- [~] Initial commercial identity slice exposed unsafe name-based Party uniqueness and automatic same-name account reuse. Do not merge it unchanged; replacement scope is [`document_identity_account_assignment.md`](document_identity_account_assignment.md).
- [ ] Finish document-only commercial identity, queue, migration, concurrency, browser, and deterministic evidence under the successor plan; then archive this plan.

## Surprises & Discoveries

- Observation: Application already routed through `full_policy`, while quote was explicitly non-extractable; generic `Application` title text was not a deterministic routing hint.
  Evidence: `core/document_taxonomy.py`, `modules/extraction/document_routing.py`, and focused routing tests before the title-hint addition.
- Observation: Existing commercial persistence can create organization-shaped Customer records and reuse a Customer's personal `account_id` for commercial policy.
  Evidence: `core/application/policy_persistence.py` and `core/application/identity_service.py` identified by identity review.
- Observation: Review records customer-match denial, but persistence does not consistently apply it; UI wording claims a new customer is created although denied commercial policies can remain unassigned.
  Evidence: `core/application/extraction_jobs.py`, `core/application/policy_persistence.py`, and `web/presenters/process_policies.py`.

## Decision Log

- Decision: `Customer` is servicing person/contact, not legal owner or named insured.
  Rationale: One person can service personal and commercial policies whose named insured is an LLC. A policy document alone cannot prove legal ownership.
  Date/Author: 2026-07-28 / user
- Decision: Exact extracted personal name is only a suggested servicing-customer match; operator confirmation is required before assignment.
  Rationale: Exact names can be stale, ambiguous, or refer to different people.
  Date/Author: 2026-07-28 / user
- Decision: Commercial policy with organization named insured and no confirmed servicing person saves with null `customer_id` and is queued for assignment.
  Rationale: Preserve ingestion continuity without inventing a person or ownership claim.
  Date/Author: 2026-07-28 / user
- Decision: Application extraction counts as bound evidence and saves Active, same as declaration page.
  Rationale: User states extracted documents represent sold/bound policies; Applications contain equivalent policy data under a different title.
  Date/Author: 2026-07-28 / user
- Decision: Exact duplicate re-extraction may update an explicit servicing-customer assignment only; it must not create policy history, document, or extracted-field records.
  Rationale: Operator assignment is deliberate metadata correction, not new extraction evidence.
  Date/Author: 2026-07-28 / user
- Decision: Commercial named-insured Party identity is database-unique and concurrent first saves retry/reuse the winning account.
  Rationale: Avoid duplicate LLC accounts under concurrent ingestion.
  Date/Author: 2026-07-28 / user
- Decision: Create new customer requires inline first and last name; Save without customer is final save.
  Rationale: Never derive a person from named insured; preserve intake when servicing contact is unknown.
  Date/Author: 2026-07-28 / user

## Outcomes & Retrospective

Application lifecycle milestone completed: Application documents route as `full_policy`, extraction save forcibly persists Active without promotion, legacy Pending records can be edited Active, and legacy Streamlit pending controls are removed. Focused routing/persistence and documentation-contract tests passed. Commercial named-insured and servicing-customer work remains.

## Context and Orientation

`Customer` is current product anchor for servicing person. `Party`, `Account`, and `AccountPartyRole` already represent person/organization and account roles. `Policy.customer_id` and `Policy.account_id` are nullable, so desired unassigned commercial state needs no schema change.

`core/document_taxonomy.py` defines document eligibility. `application` is extractable with `full_policy`; `quote` has no goal and is non-extractable. `modules/extraction/document_routing.py` gives an explicit quote signal precedence over conflicting document labels. `core/application/policy_persistence.py` forces extracted Application status to Active at its save boundary. `core/application/extraction_jobs.py` carries review decisions into save. `core/customer_resolver.py` calculates candidates. FastAPI route/presenter/template files under `web/` adapt services and must not own domain rules.

A commercial account contains organization Party role `named_insured`. A confirmed servicing person gets `servicing_contact` role on that account and may also be `Policy.customer_id`. This is not legal ownership. Driver/VIN/coverage/policy similarity may suggest related policy or servicing candidate only; it cannot automatically assign Customer.

## Plan of Work

Application lifecycle milestone removed the application-only forced Pending status and promotion gate from `core/application/policy_persistence.py` while retaining normal validation and provenance. It adds generic Application-title routing and proves Application full-policy extraction persists Active; quote remains non-extractable and its save rejection test remains.

Next correct commercial persistence without changing Customer meaning. In `core/application/policy_persistence.py`, only assign `policy.customer_id` from explicit operator confirmation or a durable, previously confirmed servicing association. A name/entity/driver candidate remains suggested. When commercial named insured exists, use a narrow identity-service command to create/reuse organization Party and commercial Account, attach `named_insured`, and set `policy.account_id`. When an operator confirms a Customer, ensure person Party and `servicing_contact` role on commercial account. Never repoint `Customer.account_id` from personal account to commercial account.

Then make review decision semantics visible and durable. Preserve confirm/deny choice through draft and final save. Confirm assigns selected Customer. Deny suppresses all automatic Customer creation and saves unassigned. Update presenter/template language from owner/new-customer claims to servicing contact and leave-unassigned. Add queue/filter backed by application query service for policies with no customer, labelled Needs customer assignment. Keep routes/presenters DTO-only.

Finally add deterministic HTTP tests for both decision outcomes and browser tests for visible controls. Add Ari personal plus Ayaz LLC commercial regression proving separate accounts and roles. Update active docs, page contracts, and migration ExecPlans only after verification. Existing organization-shaped Customers require separate migration/remediation approval; do not transform them in this plan.

## Concrete Steps

Run from repository root:

    .venv/bin/python -m pytest tests/test_document_routing.py tests/test_extraction_runs.py -v
    .venv/bin/python -m pytest tests/test_commercial_identity_save.py tests/test_customer_resolver.py -v
    .venv/bin/python -m pytest tests/test_web_process_policies.py -v
    PLAYWRIGHT_BROWSER_CHANNEL=none .venv/bin/python -m pytest -q -m e2e --browser chromium tests/e2e/test_process_policies.py
    .venv/bin/python -m pytest tests/ -v --ignore=tests/test_accuracy.py

Expect Application routing and save tests to pass as Active; quote tests to remain non-extractable; Ari/Ayaz test to show separate accounts; unknown commercial contact to remain null; focused web tests and Chromium tests to pass. Record actual counts in Progress and documentation.

## Validation and Acceptance

An operator reviewing an Application sees extracted full-policy fields and can save an Active policy without later promotion. Quote upload produces non-extractable result and cannot save policy data.

For Ari/Ayaz, saving Ari personal policy creates or retains personal account. Saving Ayaz LLC commercial policy with confirmed Ari gives policy `customer_id=Ari`, commercial `account_id=Ayaz`, Ayaz named-insured role, and Ari servicing-contact role. Saving LLC-only document gives commercial account and null customer, then appears in Needs customer assignment. A name or driver-only candidate needs confirmation. Reloading review and save cannot silently change these decisions.

## Idempotence and Recovery

Commands must use existing idempotency and optimistic-concurrency safeguards. Repeating a save must not create duplicate Party, Account, AccountPartyRole, or assignment rows. A failed commercial save must roll back policy/account/role changes atomically. Existing legacy organization-shaped Customers remain unchanged. Do not run bulk backfill; first produce separate dry-run classification and explicit approval.

## Artifacts and Notes

Current extraction rule:

    application -> extractable=True, extraction_goal=full_policy
    quote       -> extractable=False, extraction_goal=None

Current desired commercial state:

    Customer: Ari Galli (servicing person)
    Commercial Account: Ayaz LLC
    Roles: Ayaz LLC=named_insured; Ari Galli=servicing_contact
    Policy: customer_id=Ari or null; account_id=Ayaz commercial account

## Interfaces and Dependencies

Use `core/application/identity_service.py` as sole owner of Party/Account/AccountPartyRole writes. Expose a narrow command that accepts policy, named-insured organization details, and optional confirmed Customer; it returns detached linkage result. `core/application/policy_persistence.py` calls command inside existing unit of work. `core/customer_resolver.py` returns detached suggested candidates with signal categories; it must not create Customer or treat commercial entity/driver data as confirmed.

`web/routes/process_policies.py` validates CSRF and typed form fields then delegates. `web/presenters/process_policies.py` formats servicing-contact and assignment DTOs. Templates render no authorization or matching truth. Use existing `PolicyReviewService` and extraction-job save boundary for confirmation/denial payloads.

Plan revision 2026-07-28: created after user clarified Customer semantics, mandatory confirmation, and Application-as-bound lifecycle; separate scope replaces need for broad customer-model redesign.

Plan revision 2026-07-28: implemented commercial named-insured account linkage and explicit servicing-customer creation/confirmation boundaries. Customer search/select and assignment-queue work remain separate follow-up slices.

# Handoff: document identity and customer assignment

## Start here

Worktree: `/Users/lutfikeskin/Documents/GitHub/coi-app-tni`

Branch: `feat/document-identity-account-assignment`

Milestone implementation commits:

```text
61de4d1 feat(identity): Complete customer assignment actions
3436225 fix(identity): Make legacy identity reconciliation read-only
597c46d test(identity): Cover assignment workflows and contention
```

Primary living plan: `docs/execplans/document_identity_account_assignment.md`.

## Product decisions

Customer is the servicing person/contact. Named-insured organization and commercial account are distinct. Names, VINs, driver data, addresses, policy numbers, hashes, and DBA text are suggestions only. Same-name entities coexist. Only `customer_id = NULL` enters Needs customer assignment; other legacy anomalies are read-only diagnostic findings. No automatic name-based repair or merge exists.

## Completed

1. Durable `resolve_customer_assignment` with tenant, version, idempotency, contention, and atomicity guards.
2. Canonical `GET/POST /database/needs-customer-assignment/{policy_id}` workflow.
3. Existing-person selection, new-person creation with required first/last names, account retention/selection, and explicit separate-account creation.
4. Rejection of mutually exclusive inputs, organization-shaped servicing customers, cross-tenant IDs, stale versions, and separate-account changes on shared policy masters.
5. Deterministic ID-only party/account diagnostics; both compatibility apply mode and CLI `--apply` are rejected.
6. Chromium E2E for two independent queued policies and PostgreSQL-marked contention coverage.

## Verification

- Focused identity/assignment/diagnostic set: **80 passed, 2 warnings**.
- Assignment Chromium E2E: **1 passed**.
- PostgreSQL contention tests without a configured URL: **2 skipped explicitly**.
- Deterministic suite: **1,007 passed, 10 skipped, 9 warnings**.
- Documentation contracts: **11 passed**; `git diff --check` passed.
- No extraction-accuracy run was required because extraction behavior did not change.

## Still open

1. Run `tests/test_identity_assignment_postgres.py` against a real PostgreSQL `DATABASE_URL` as an external release gate.
2. Repair and rehearse the known empty-database Alembic bootstrap path in a separate milestone; do not edit existing migration history.
3. Continue the broader policy master/term and provenance redesign described in the database design review only after these release gates are planned.

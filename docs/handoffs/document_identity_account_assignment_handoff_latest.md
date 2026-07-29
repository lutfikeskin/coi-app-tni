# Latest handoff — document identity assignment

## Branch / commits

Branch: `feat/document-identity-account-assignment`

```text
61de4d1 feat(identity): Complete customer assignment actions
3436225 fix(identity): Make legacy identity reconciliation read-only
597c46d test(identity): Cover assignment workflows and contention
```

The final documentation commit follows these three. The only intentional non-task worktree change is `.claude/settings.local.json`; do not modify or commit it.

Living plan: `docs/execplans/document_identity_account_assignment.md`.

## Product rules

- Customer is servicing person/contact, not named insured or legal owner.
- Commercial named insured is an organization Party plus commercial Account.
- Names and document/API facts are suggestions only; they never prove cross-policy identity.
- Same-name companies remain separate unless an operator selects an existing account ID.
- The assignment queue means only `Policy.customer_id IS NULL`.
- Other legacy identity/account anomalies are read-only diagnostic findings.
- Application documents are bound evidence and save Active; quotes stay non-extractable.
- No external identity key, automatic name reuse, automatic repair, or automatic merge is introduced.

## Completed behavior

- The canonical `GET/POST /database/needs-customer-assignment/{policy_id}` route supports selecting an existing person, creating a person with required first/last names, retaining/selecting a commercial account, and explicitly creating a separate account.
- The command rejects mutually exclusive inputs, organization-shaped servicing customers, cross-tenant IDs, stale versions, and separate-account changes on shared policy masters.
- Idempotency replay is checked before expected version. Decision, active servicing role, policy version, and redacted audit event commit atomically and roll back together on failure.
- Assignment-only exact duplicates create no `Document`, `ExtractedField`, `PolicyHistory`, or extraction-provenance rows.
- `scripts/backfill_party_account_from_customers.py` returns deterministic ID-only diagnostics and refuses all apply modes.
- Browser seed data contains two independent unassigned commercial policies plus a confirmed person candidate. The browser workflow resolves one by selecting that person and the other by creating a person plus separate account; each resolution removes only its policy from the queue.
- PostgreSQL-marked tests cover identical concurrent replay and conflicting assignments.

## Verification

```text
Focused acceptance:       80 passed, 2 warnings
Assignment Chromium E2E:  1 passed
PostgreSQL without URL:    2 skipped explicitly
Deterministic suite:       1,007 passed, 10 skipped, 9 warnings
Documentation contracts:  11 passed
git diff --check:          passed
```

Accuracy was not run because no extraction behavior changed.

## Remaining release gates

1. Run `.venv/bin/python -m pytest -m "postgres and concurrency" tests/test_identity_assignment_postgres.py -v` with a real PostgreSQL `DATABASE_URL`.
2. Design an additive repair for the existing empty-database Alembic bootstrap failure; do not modify historical migrations.
3. Keep billing, claims, term-level party roles, canonical coverage redesign, and broader master/term migration outside this completed milestone.

## Do not regress

- FastAPI mutations require CSRF, `POLICY_WRITE`, typed validation, idempotency, authorization, and Unit-of-Work atomicity.
- Route/presenter/template code does not own identity rules or commit transactions.
- Never put names, policy numbers, VINs, licenses, addresses, contacts, or other customer facts in audit or diagnostic output.
- Existing Alembic migrations are immutable.

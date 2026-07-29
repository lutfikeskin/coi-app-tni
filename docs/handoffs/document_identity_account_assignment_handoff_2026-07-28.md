# Handoff: document identity and customer assignment

## Start here

Worktree: `/Users/lutfikeskin/Documents/GitHub/coi-app-tni`

Branch: `feat/document-identity-account-assignment`

Latest committed history:

```text
85ef8ea feat(web): add customer assignment queue
 e752c7e feat(identity): separate customer and named insured
61ed883 feat(web): harden policy review and activate applications
```

Do **not** discard current dirty work. It is a partial, uncommitted assignment-resolution foundation:

```text
M  core/application/policy_persistence.py
M  core/database.py
M  tests/test_commercial_customer_assignment.py
?? alembic/versions/m9n0o1p2q3r4_add_account_assignment_decisions.py
```

Current implementation is not ready to commit. It has high-severity correctness blockers listed below.

Primary living plan: `docs/execplans/document_identity_account_assignment.md`.

Database analysis source: `docs/db-report.md`.

## Product decisions approved by user

1. `Customer` means servicing person/contact, not legal owner and not named insured.
2. A commercial named insured such as `Ayaz LLC` is an organization + commercial account.
3. Example desired state:
   - Ari Galli personal policy: Ari Customer/person + personal account.
   - Ayaz LLC commercial policy: Ayaz organization + commercial account.
   - Ari may be explicit `servicing_contact` on Ayaz account and `Policy.customer_id`.
4. Exact extracted person name is a suggestion only. Operator confirmation is required.
5. Driver, VIN, address, policy number, document hash, company name, and DBA text are suggestions only. They never prove cross-policy identity.
6. Same-name companies/persons can coexist. New same-name company defaults to a separate account unless operator explicitly selects an existing account.
7. Commercial policy with no confirmed servicing person saves with `customer_id = NULL`, then appears in Needs customer assignment queue.
8. “Create new customer” requires operator-entered first + last person name. Never derive a Customer from LLC/named-insured text.
9. Application documents are bound evidence: extract as `full_policy`, save Active. Quotes stay non-extractable.
10. No external trusted IDs, automatic reuse, or automatic merge in current scope. Name-only records never merge.
11. Existing identity duplicates: only deterministic duplicate active roles are remediated by migration. Name-only duplicate Party/Account records require future review.
12. Queue placement approved: compact dashboard reminder plus Database tab beside Policies, Customers, Reports.

## Completed and committed

### Wave 3 + Application

Commit `61ed883`:

- Manual entry and endorsement HTTP coverage.
- Evidence page jump and restore-extracted browser coverage.
- Autosave reliability/retry/accessibility hardening.
- Application title routes as full-policy extraction and saves Active.
- Quotes remain non-extractable even with conflicting Application/Quote text.

### Identity milestone 1

Commit `e752c7e`:

- Removed name-based Party uniqueness and account reuse.
- Same-name person/organization records can coexist.
- Commercial named insured does not auto-create Customer.
- Explicit person creation/confirmation and save-without-Customer flow.
- Existing policy account retention.
- AccountPartyRole active-role migration with audit and downgrade restoration.
- FastAPI UoW atomicity plus Streamlit direct-save commit boundary fixes.

### Read-only assignment queue

Commit `85ef8ea`:

- Dashboard reminder when `Policy.customer_id IS NULL` records exist.
- Database tab: `GET /database/needs-customer-assignment?page=N`.
- Read-only, `POLICY_READ`, HTMX/full-page parity, safe pagination and return URLs.
- 996 deterministic tests passed, 8 PostgreSQL tests skipped without `DATABASE_URL`.

## Current partial work: assignment-resolution foundation

Files:

- `core/database.py`: partial `AccountAssignmentDecision` ORM.
- `alembic/versions/m9n0o1p2q3r4_add_account_assignment_decisions.py`: partial migration.
- `core/application/policy_persistence.py`: partial `resolve_customer_assignment(...)`.
- `tests/test_commercial_customer_assignment.py`: only happy-path direct-service test.

Do not build UI against this command until these blockers are fixed.

### Required fixes

1. **Idempotency ordering**
   - Current command checks policy version before existing idempotency decision.
   - Same-key successful replay then raises stale-version error.
   - Find/validate matching idempotency decision and fingerprint before stale validation for replay.
   - Same key with a different command/policy/actor/tenant/fingerprint must raise idempotency conflict.

2. **Concurrency errors**
   - Convert `StaleDataError` from flush to application `StaleVersionError`.
   - Handle same-key insert uniqueness race with a savepoint/reload: return matching prior decision only if fingerprint matches; otherwise conflict.
   - Do not commit or rollback caller-owned Unit of Work.

3. **Tenant safety**
   - Current app is documented single-tenant, but tenant-scoped rows must not be accepted cross-tenant.
   - Never hardcode `tenant_id=1`.
   - Derive tenant from authorized/current context or active resource. If no safe tenant exists, reject before mutation.
   - Filter `AccountPartyRole.tenant_id` as well as Party/Account tenant.

4. **Validate graph, not just IDs**
   - Selected Customer must be active person/contact, tenant-scoped.
   - Selected Account must be active commercial account.
   - Selected account must have active tenant-scoped organization `named_insured` role.
   - Explicit Customer selection must create/validate active `servicing_contact` role for that Customer person Party on that Account.
   - Reject inactive/mismatched/customer-as-organization/ended-role cases.

5. **PolicyMaster consistency**
   - If `PolicyMaster.account_id` is null, explicit account selection must set it in same UoW.
   - If it conflicts with selected account, reject with safe remediation error.
   - Never silently change a shared master’s existing account.

6. **Atomicity**
   - Assignment decision, policy version/account/customer, account role, audit event, and telemetry must use caller transaction. Call policy event helper with `commit=False` and shared correlation ID.
   - Add injected-failure rollback coverage.

7. **Migration/schema alignment**
   - `AccountAssignmentDecision` ORM declares indexes on policy/account/customer; migration currently differs. Make indexes identical and test migrated schema, not only `Base.metadata.create_all`.
   - Add request fingerprint column/index and tenant-scoped idempotency uniqueness as needed.
   - Fresh Alembic upgrade currently has a pre-existing baseline chain failure at `f6f188f8df82_baseline_batch.py` (`policy_history` missing). Do not claim fresh-chain verification until that is independently fixed/rehearsed.

8. **Real caller after core is safe**
   - Add authorized queue-resolution POST under `web/routes/database.py`.
   - Require `POLICY_WRITE`, CSRF, expected policy version, idempotency key, typed selected customer/account IDs.
   - Use one UoW and call `resolve_customer_assignment`.
   - Add full page/HTMX UI only after core contracts/tests pass.

## Next implementation milestones

1. Finish and review core command above.
2. Add migration upgrade/downgrade/schema tests and concurrency tests (PostgreSQL when `DATABASE_URL` exists).
3. Add Database queue detail page and bounded explicit Customer/account search.
4. Add final POST resolver: Customer-only, Account-only with null Customer, both, and explicit separate-account creation. No name-driven selection.
5. Add Chromium E2E: queue item → select exact candidate IDs → save → item leaves queue/dashboard count refreshes.
6. Add diagnostic-only legacy reconciliation. Do not run name/latest-policy backfills or auto-merge.

## Useful commands

```bash
# Current status
git status --short
git diff -- core/application/policy_persistence.py core/database.py \
  tests/test_commercial_customer_assignment.py \
  alembic/versions/m9n0o1p2q3r4_add_account_assignment_decisions.py

# Existing focused tests
.venv/bin/python -m pytest tests/test_commercial_customer_assignment.py -v
.venv/bin/python -m pytest tests/test_web_database.py -v

# Before commit / merge
.venv/bin/python -m pytest tests/ -q --ignore=tests/test_accuracy.py
PLAYWRIGHT_BROWSER_CHANNEL=none .venv/bin/python -m pytest -q -m e2e --browser chromium tests/e2e

git diff --check
```

## Architecture rules

- Business logic stays in `core/application/`; routes/presenters/templates only adapt DTOs.
- Existing Alembic migrations are immutable. Partial uncommitted migration may be rewritten before commit.
- Every mutation: authorization, CSRF, typed validation, safe errors, idempotency, audit.
- Use one writer/UoW. Never add internal commits to FastAPI paths.
- Streamlit direct paths still need explicit default commits; preserve both contracts.
- Do not place raw names, policy numbers, VINs, driver licenses, or identifiers in audit metadata.
- Keep `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` current in `docs/execplans/document_identity_account_assignment.md`.

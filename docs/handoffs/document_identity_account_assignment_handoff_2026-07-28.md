# Handoff: document identity and customer assignment

## Start here

Worktree: `/Users/lutfikeskin/Documents/GitHub/coi-app-tni`

Branch: `feat/document-identity-account-assignment`

Latest committed history before this continuation:

```text
925b55f feat(identity): Persist explicit account assignment decisions
85ef8ea feat(web): add customer assignment queue
e752c7e feat(identity): separate customer and named insured
```

Primary living plan: `docs/execplans/document_identity_account_assignment.md`.

## Product decisions (unchanged)

Customer is servicing person/contact. Named insured organization + commercial account are distinct. Names/VIN/driver/address are suggestions only. Same-name entities coexist. Null `customer_id` enters Needs customer assignment. No automatic name-based merge.

## Completed in this continuation

1. Core `resolve_customer_assignment` blockers closed:
   - Idempotency replay before stale-version check
   - IntegrityError race via savepoint reload + fingerprint match
   - Tenant/role-graph/PolicyMaster validation
   - Audit event inside savepoint for SQLite/UoW atomicity
2. Authorized queue detail + POST:
   - `GET/POST /database/needs-customer-assignment/{policy_id}`
   - `POLICY_WRITE`, CSRF, expected version, idempotency key
   - Bounded customer/account candidate search; selection by ID only
3. Focused tests: commercial assignment, migration indexes, web queue detail/POST (15 passed)

## Still open

1. Create-new-person (explicit first/last) and create-separate-account actions on assignment page
2. Chromium E2E: queue item → select IDs → save → leaves queue / dashboard count refreshes
3. PostgreSQL migration/concurrency rehearsal when `DATABASE_URL` is available
4. Diagnostic-only legacy reconciliation (no name/latest-policy backfills)

## Useful commands

```bash
.venv/bin/python3.14 -m pytest tests/test_commercial_customer_assignment.py tests/test_web_database.py tests/test_account_party_role_migration.py -v
.venv/bin/python3.14 -m pytest tests/ -q --ignore=tests/test_accuracy.py
PLAYWRIGHT_BROWSER_CHANNEL=none .venv/bin/python3.14 -m pytest -q -m e2e --browser chromium tests/e2e
```

# Implementation Task Packet Template

## Task identity

- Milestone:
- Task:
- Repository: `lutfikeskin/coi-app-tni`
- Base branch: `new-extraction-pipeline`
- Milestone branch:
- Authority effect: `none | shadow | review_suggestion | authoritative`
- Checklist coverage required: schema | security | cost/latency | docs/ExecPlan | authority/flags | rollback | merge evidence

## Required reading

1. `AGENTS.md`
2. Accepted ADR:
3. Active ExecPlan:
4. Architecture roadmap sections:
5. Relevant implementation files:
6. Relevant tests:
7. Database/security/operations docs when applicable:

## Verified current behavior

- Entry point:
- Current authoritative path:
- Current persistence:
- Current feature flags:
- Current tests:
- Current telemetry:
- Known limitations:

## Objective

> One measurable outcome.

## Scope

Allowed files/modules:

-
-

Expected additions or changes:

-
-

## Non-goals

Do not:

-
-
- change canonical save behavior;
- remove the current Gemini baseline;
- add unrelated future architecture.

## Architecture invariants

- Provider outputs map into provider-neutral contracts.
- Missing evidence does not become invented data.
- New behavior defaults to disabled or shadow mode.
- Previous extraction and policy history remains immutable.
- External calls do not occur inside DB transactions.
- Tenant boundaries remain enforceable.
- Old Alembic revisions are immutable.

## Expected interfaces

```python
# Add exact signatures or accepted pseudocode.
```

## Database impact

- New migration required: yes/no
- Tables:
- Columns:
- Constraints:
- Indexes:
- Backfill:
- Upgrade behavior:
- Downgrade/rollback:
- Tenant isolation:
- Binary/artifact handling:

## Feature flags and authority

- Flag:
- Default:
- Disabled behavior:
- Shadow behavior:
- Promotion not included:

## Telemetry

Record:

- stage;
- implementation/version;
- provider/model when applicable;
- latency;
- retries;
- tokens/cost;
- route;
- result status;
- reason codes.

## Test matrix

| Case | Test type | Expected result |
|---|---|---|
| Success | | |
| Empty/missing | | |
| Invalid | | |
| Duplicate/idempotent | | |
| Feature flag disabled | | |
| Provider failure | | |
| Tenant mismatch | | |
| Baseline unchanged | | |
| Evidence integrity | | |
| Migration | | |

## Verification commands

```text
pytest <focused> -v
pytest tests/ -v --ignore=tests/test_accuracy.py
```

Additional commands:

```text
<migration/type/lint/browser/live accuracy commands>
```

## Acceptance criteria

- [ ]
- [ ]
- [ ]
- Baseline remains available.
- Canonical save behavior is unchanged.
- Required tests pass.
- Documentation and ExecPlan are updated.
- Rollback is documented.

## Stop conditions

Stop when:

- repository contradicts the packet;
- an old migration would need editing;
- authority would change;
- required fixture/credential is unavailable;
- scope expands materially;
- rollback cannot be defined.

## Required final report

1. Summary
2. Files changed
3. Schema impact
4. Feature flags and authority
5. Tests added
6. Commands and outcomes
7. Skipped checks
8. Security/tenant considerations
9. Performance/cost impact
10. Risks
11. Rollback
12. Next bounded task

# Milestone Playbook

## 1. Open milestone

- Update `new-extraction-pipeline`.
- Create milestone branch.
- Confirm branch-level `AGENTS.md`.
- Create or update ExecPlan.
- Orchestrator records milestone state as `SCOUTING`.

## 2. Scout

Scout returns repository map, current behavior, test inventory, schema inventory, contradictions, and unknowns.

Gate: no material unknown blocks planning.

## 3. Plan

Planner creates one task packet.

Gate: objective fits one PR, rollback exists, tests are defined, authority effect is explicit.

## 4. Implement

Worker uses Luna XHigh/maximum reasoning.

Gate: code, tests, telemetry, docs, and migrations are complete within packet scope.

## 5. Verify

Test Engineer independently runs focused and deterministic verification.

Gate: failures are resolved or explicitly classified.

## 6. Review

Sol Reviewer performs adversarial review.

Conditional gates:

- database;
- security;
- performance/cost;
- documentation.

## 7. Fix

Orchestrator accepts or rejects findings. Worker fixes only accepted findings.

Repeat verification and review as required.

## 8. Integration

Integration Manager checks branch, tests, migrations, flags, authority, docs, and rollback.

Gate: merge-ready into `new-extraction-pipeline`.

## 9. Shadow evaluation

Run the integrated capability on approved segments. Record accuracy, evidence, latency, cost, review, and conflict results.

## 10. Close

Update ExecPlan outcomes, decision log, documentation, and next milestone.

## Milestone completion record

```yaml
milestone:
  id:
  branch:
  merged_commit:
  objective:
  authority:
  feature_flags:
  schema_revision:
verification:
  deterministic:
  focused:
  migration:
  accuracy:
  browser:
  security:
  performance:
outcome:
  status:
  remaining_risks:
  rollback:
  next_milestone:
```
